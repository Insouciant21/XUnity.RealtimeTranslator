from __future__ import annotations

import argparse
import json
import mimetypes
import os
import secrets
import socket
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from translator_config import (
    LEGACY_DEEPSEEK_SECTION,
    OPENAI_COMPATIBLE_SECTION,
    InstallContext,
    IniDocument,
    get_state,
    bulk_update_terms,
    merge_terms,
    migrate_legacy_config,
    read_terms,
    run_action,
    save_settings,
    write_terms,
)
from terminology_ai import (
    TERM_CATEGORIES,
    analyze_with_ai,
    collect_source_candidates_from_text,
    read_text_file,
    test_openai_compatible_translation,
    test_translation,
)
from translation_alignment import (
    align_candidates_with_ai,
    apply_alignment_changes,
    backup_translation_cache,
    collect_alignment_candidates,
)


APP_DIR = Path(__file__).resolve().parent
WEB_DIR = APP_DIR / "web"
DEFAULT_GAME_ROOT = APP_DIR.parents[1]
DEFAULT_PORT = 17873
SESSION_FILENAME = ".realtime-translator-configurator-session.json"


@dataclass
class Job:
    identifier: str
    kind: str
    status: str = "queued"
    progress: int = 0
    total: int = 1
    message: str = "正在准备"
    result: list[dict[str, Any]] = field(default_factory=list)
    auto_applied: int = 0
    error: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)

    def public(self) -> dict[str, Any]:
        return {
            "id": self.identifier,
            "kind": self.kind,
            "status": self.status,
            "progress": self.progress,
            "total": self.total,
            "message": self.message,
            "result": self.result,
            "autoApplied": self.auto_applied,
            "error": self.error,
            "meta": self.meta,
        }


class JobRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}

    def create(self, kind: str) -> Job:
        job = Job(secrets.token_urlsafe(10), kind)
        with self._lock:
            self._jobs[job.identifier] = job
            stale = sorted(self._jobs.values(), key=lambda item: item.created_at)[:-12]
            for item in stale:
                self._jobs.pop(item.identifier, None)
        return job

    def get(self, identifier: str) -> Job | None:
        with self._lock:
            return self._jobs.get(identifier)

    def update(self, identifier: str, **changes: Any) -> None:
        with self._lock:
            job = self._jobs.get(identifier)
            if not job:
                return
            for key, value in changes.items():
                setattr(job, key, value)

    def active(self) -> Job | None:
        with self._lock:
            active = [job for job in self._jobs.values() if job.status in {"queued", "running"}]
            return active[-1] if active else None


class ConfiguratorServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, address: tuple[str, int], context: InstallContext, token: str) -> None:
        super().__init__(address, ConfiguratorHandler)
        self.context = context
        self.token = token
        self.jobs = JobRegistry()


class ConfiguratorHandler(BaseHTTPRequestHandler):
    server: ConfiguratorServer

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/state":
            return self._api(lambda: get_state(self.server.context))
        if parsed.path.startswith(("/api/jobs/", "/api/terminology/jobs/")):
            identifier = parsed.path.rsplit("/", 1)[-1]

            def get_job() -> dict[str, Any]:
                job = self.server.jobs.get(identifier)
                if not job:
                    raise LookupError("任务不存在或已过期。")
                return job.public()

            return self._api(get_job)
        self._serve_static(parsed.path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if not self._authorized():
            return self._send_json({"error": "Unauthorized"}, HTTPStatus.FORBIDDEN)
        try:
            payload = self._read_json()
        except ValueError as exc:
            return self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

        routes = {
            "/api/config": lambda: self._save_config(payload),
            "/api/terms": lambda: self._save_terms(payload),
            "/api/terms/merge": lambda: self._merge_terms(payload),
            "/api/terms/bulk": lambda: self._bulk_terms(payload),
            "/api/terminology/extract": lambda: self._start_extraction(payload),
            "/api/translation/alignment": lambda: self._start_alignment(payload),
            "/api/translation/alignment/apply": lambda: self._apply_alignment(payload),
            "/api/test": lambda: self._test_api(payload),
            "/api/action": lambda: self._action(payload),
            "/api/shutdown": lambda: self._shutdown(),
        }
        handler = routes.get(parsed.path)
        if not handler:
            return self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
        self._api(handler)

    def _save_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        backup = save_settings(self.server.context, payload)
        state = get_state(self.server.context)
        state["backup"] = str(backup) if backup else ""
        return state

    def _save_terms(self, payload: dict[str, Any]) -> dict[str, Any]:
        terms = payload.get("terms", [])
        if not isinstance(terms, list):
            raise ValueError("terms 必须是数组。")
        write_terms(self.server.context, terms)
        return {"terms": read_terms(self.server.context)}

    def _merge_terms(self, payload: dict[str, Any]) -> dict[str, Any]:
        terms = payload.get("terms", [])
        if not isinstance(terms, list):
            raise ValueError("terms 必须是数组。")
        existing_sources = {
            item["source"]
            for item in read_terms(self.server.context)
            if item.get("source")
        }
        additions = [
            item for item in terms
            if str(item.get("source", "")).strip() not in existing_sources
        ]
        changed = merge_terms(self.server.context, additions)
        return {
            "changed": changed,
            "skipped": len(terms) - len(additions),
            "terms": read_terms(self.server.context),
        }

    def _bulk_terms(self, payload: dict[str, Any]) -> dict[str, Any]:
        sources = payload.get("sources", [])
        if not isinstance(sources, list):
            raise ValueError("sources 必须是数组。")
        action = str(payload.get("action", "")).strip().lower()
        changed = bulk_update_terms(self.server.context, sources, action)
        terms = read_terms(self.server.context)
        return {"action": action, "changed": changed, "terms": terms}

    def _start_extraction(self, payload: dict[str, Any]) -> dict[str, Any]:
        active = self.server.jobs.active()
        if active:
            raise ValueError(f"已有 {active.kind} 任务正在运行。")
        job = self.server.jobs.create("terminology-extraction")
        thread = threading.Thread(
            target=self._run_extraction,
            args=(job.identifier, dict(payload)),
            daemon=True,
            name=f"terminology-{job.identifier}",
        )
        thread.start()
        return job.public()

    def _run_extraction(self, identifier: str, payload: dict[str, Any]) -> None:
        context = self.server.context
        try:
            self.server.jobs.update(identifier, status="running", message="正在读取所选 TXT")
            state = get_state(context)
            general = state.get("general", {})
            api_key = str(payload.get("apiKey", "")).strip() or _stored_terminology_key(context)
            base_url = str(payload.get("baseUrl", "")).strip() or state["terminologyAi"]["baseUrl"]
            model = str(payload.get("model", "")).strip() or state["terminologyAi"]["model"]
            source_name, source_text = _resolve_extraction_source(context, payload)
            source_language = str(payload.get("sourceLanguage", general.get("fromLanguage", "auto")))
            language_policy = str(payload.get("languagePolicy", "")).strip() or context.profile.terminology_language_policy
            if language_policy.casefold() == "auto" and context.profile.terminology_language_policy != "auto":
                language_policy = context.profile.terminology_language_policy
            requested_limit = int(payload.get("candidateLimit", 0))
            limit = min(requested_limit, 100_000) if requested_limit > 0 else None
            minimum_support = max(1, min(int(payload.get("minimumSupport", 1)), 20))
            existing_terms = read_terms(context)
            existing_sources = {
                str(item.get("source", "")).strip()
                for item in existing_terms
                if str(item.get("source", "")).strip()
            }
            candidates = collect_source_candidates_from_text(
                source_text,
                limit=limit,
                minimum_support=minimum_support,
                excluded_sources=existing_sources,
                source_language=source_language,
                language_policy=language_policy,
            )
            if not candidates:
                raise RuntimeError("没有从所选 TXT 中筛选出可供 AI 审校的候选。")

            selected_categories = [
                str(item)
                for item in payload.get("categories", list(TERM_CATEGORIES))
                if str(item) in TERM_CATEGORIES
            ]
            if not selected_categories:
                raise ValueError("至少选择一个术语类型。")
            self.server.jobs.update(
                identifier,
                meta={
                    "sourceName": source_name,
                    "sourceLines": len(source_text.splitlines()),
                    "candidateTotal": len(candidates),
                },
            )

            def progress(current: int, total: int, message: str) -> None:
                self.server.jobs.update(identifier, progress=current, total=total, message=message)

            result = analyze_with_ai(
                candidates,
                base_url=base_url,
                api_key=api_key,
                model=model,
                source_language=_language_name(source_language),
                target_language=_language_name(payload.get("targetLanguage", general.get("language", "zh_cn"))),
                batch_size=int(payload.get("batchSize", 24)),
                categories=selected_categories,
                minimum_confidence=float(payload.get("minimumConfidence", 0.5)),
                existing_terms=existing_terms,
                extraction_instructions=context.profile.terminology_extraction_instructions,
                translation_instructions=context.profile.terminology_translation_instructions,
                use_json_mode=bool(payload.get("useJsonMode", state["terminologyAi"]["useJsonMode"])),
                progress=progress,
            )
            # A job can finish after another tab has saved the same term.  The
            # confirmation list must remain strictly incremental at completion.
            current_sources = {
                str(item.get("source", "")).strip()
                for item in read_terms(context)
                if str(item.get("source", "")).strip()
            }
            result = [item for item in result if str(item.get("source", "")).strip() not in current_sources]
            auto_applied = 0
            if bool(payload.get("autoApply", False)):
                threshold = max(0.7, min(float(payload.get("autoApplyThreshold", 0.9)), 1.0))
                additions = [
                    item for item in result
                    if item.get("confidence", 0) >= threshold and str(item.get("target", "")).strip()
                ]
                auto_applied = merge_terms(context, additions) if additions else 0
                result = [item for item in result if item not in additions]
            self.server.jobs.update(
                identifier,
                status="completed",
                progress=1,
                total=1,
                message=f"AI 已生成 {len(result)} 个术语",
                result=result,
                auto_applied=auto_applied,
                meta={
                    "sourceName": source_name,
                    "sourceLines": len(source_text.splitlines()),
                    "candidateTotal": len(candidates),
                    "categoryCounts": {
                        category: sum(1 for item in result if item.get("category") == category)
                        for category in selected_categories
                    },
                },
            )
        except Exception as exc:  # noqa: BLE001
            self.server.jobs.update(
                identifier,
                status="failed",
                message="术语抽取失败",
                error=str(exc),
            )

    def _start_alignment(self, payload: dict[str, Any]) -> dict[str, Any]:
        active = self.server.jobs.active()
        if active:
            raise ValueError(f"已有 {active.kind} 任务正在运行。")
        job = self.server.jobs.create("translation-alignment")
        thread = threading.Thread(
            target=self._run_alignment,
            args=(job.identifier, dict(payload)),
            daemon=True,
            name=f"alignment-{job.identifier}",
        )
        thread.start()
        return job.public()

    def _run_alignment(self, identifier: str, payload: dict[str, Any]) -> None:
        context = self.server.context
        try:
            backup = backup_translation_cache(
                context.translation_path,
                context.auto_translator / "TranslationBackups",
                "pre-alignment",
            )
            self.server.jobs.update(
                identifier,
                status="running",
                message="已备份缓存，正在用现有术语筛选",
                meta={"backup": str(backup)},
            )
            state = get_state(context)
            terms = read_terms(context)
            enabled_terms = [item for item in terms if item.get("enabled", True)]

            limit = max(12, min(int(payload.get("candidateLimit", 120)), 1000))
            candidates, total_candidates = collect_alignment_candidates(
                context.translation_path,
                enabled_terms,
                limit=limit,
            )
            self.server.jobs.update(
                identifier,
                meta={
                    "candidateTotal": total_candidates,
                    "candidateProcessed": len(candidates),
                    "enabledTerms": len(enabled_terms),
                    "backup": str(backup),
                },
            )
            if not candidates:
                self.server.jobs.update(
                    identifier,
                    status="completed",
                    progress=1,
                    total=1,
                    message="翻译缓存中的术语已经对齐",
                    result=[],
                    meta={
                        "candidateTotal": total_candidates,
                        "candidateProcessed": len(candidates),
                        "enabledTerms": len(enabled_terms),
                        "backup": str(backup),
                    },
                )
                return

            api_key = str(payload.get("apiKey", "")).strip() or _stored_terminology_key(context)
            base_url = str(payload.get("baseUrl", "")).strip() or state["terminologyAi"]["baseUrl"]
            model = str(payload.get("model", "")).strip() or state["terminologyAi"]["model"]

            def progress(current: int, total: int, message: str) -> None:
                self.server.jobs.update(identifier, progress=current, total=total, message=message)

            result = align_candidates_with_ai(
                candidates,
                base_url=base_url,
                api_key=api_key,
                model=model,
                batch_size=int(payload.get("batchSize", 12)),
                minimum_confidence=float(payload.get("minimumConfidence", 0.8)),
                source_language=_language_name(state["general"].get("fromLanguage", "ja")),
                target_language=_language_name(state["general"].get("language", "zh_cn")),
                additional_instructions=context.profile.alignment_instructions,
                use_json_mode=bool(payload.get("useJsonMode", state["terminologyAi"]["useJsonMode"])),
                progress=progress,
            )
            self.server.jobs.update(
                identifier,
                status="completed",
                progress=1,
                total=1,
                message=f"LLM 已生成 {len(result)} 条缓存修订",
                result=result,
                meta={
                    "candidateTotal": total_candidates,
                    "candidateProcessed": len(candidates),
                    "enabledTerms": len(enabled_terms),
                    "backup": str(backup),
                },
            )
        except Exception as exc:  # noqa: BLE001
            self.server.jobs.update(
                identifier,
                status="failed",
                message="翻译缓存术语对齐失败",
                error=str(exc),
            )

    def _apply_alignment(self, payload: dict[str, Any]) -> dict[str, Any]:
        changes = payload.get("changes", [])
        if not isinstance(changes, list):
            raise ValueError("changes 必须是数组。")
        result = apply_alignment_changes(
            self.server.context.translation_path,
            changes,
            self.server.context.auto_translator / "TranslationBackups",
        )
        result["cache"] = get_state(self.server.context)["cache"]
        return result

    def _test_api(self, payload: dict[str, Any]) -> dict[str, Any]:
        state = get_state(self.server.context)
        provider = str(payload.get("provider", state["realtime"]["provider"]))
        started = time.perf_counter()
        text = str(payload.get("text", "「アリサ」は星見亭へ向かった。"))
        terms = read_terms(self.server.context)
        if provider.casefold() in {"openaicompatible", "deepseekv4"}:
            api_key = str(payload.get("apiKey", "")).strip() or _stored_openai_compatible_key(self.server.context)
            compatible = state["openAiCompatible"]
            translation = test_openai_compatible_translation(
                base_url=str(payload.get("baseUrl", "")).strip() or compatible["baseUrl"],
                api_key=api_key,
                model=str(payload.get("model", "")).strip() or compatible["model"],
                source=_language_name(state["general"].get("fromLanguage", "auto")),
                target=_language_name(state["general"].get("language", "")),
                text=text,
                terms=terms,
                domain_prompt=str(payload.get("domainPrompt", state["realtime"]["domainPrompt"])),
                temperature=float(payload.get("temperature", compatible["temperature"])),
                max_tokens=int(payload.get("maxTokens", compatible["maxTokens"])),
                use_json_mode=bool(payload.get("useJsonMode", compatible["useJsonMode"])),
            )
        else:
            api_key = str(payload.get("apiKey", "")).strip() or _stored_qwen_key(self.server.context)
            translation = test_translation(
                base_url=str(payload.get("baseUrl", "")).strip() or state["qwen"]["baseUrl"],
                api_key=api_key,
                model=str(payload.get("model", "")).strip() or state["qwen"]["model"],
                source=_language_name(state["general"].get("fromLanguage", "auto")),
                target=_language_name(state["general"].get("language", "")),
                text=text,
                terms=terms,
            )
        return {"translation": translation, "latencyMs": round((time.perf_counter() - started) * 1000)}

    def _action(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = str(payload.get("action", ""))
        return {"target": run_action(self.server.context, action)}

    def _shutdown(self) -> dict[str, Any]:
        threading.Thread(target=self.server.shutdown, daemon=True).start()
        return {"ok": True}

    def _api(self, callback: Any) -> None:
        if not self._authorized():
            return self._send_json({"error": "Unauthorized"}, HTTPStatus.FORBIDDEN)
        try:
            result = callback()
            self._send_json(result)
        except LookupError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
        except (ValueError, FileNotFoundError) as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        except Exception as exc:  # noqa: BLE001
            _log_error(self.server.context.root, exc)
            self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def _serve_static(self, request_path: str) -> None:
        if request_path == "/favicon.ico":
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            return
        relative = "index.html" if request_path in {"", "/"} else urllib.parse.unquote(request_path.lstrip("/"))
        candidate = (WEB_DIR / relative).resolve()
        if WEB_DIR.resolve() not in candidate.parents and candidate != WEB_DIR.resolve():
            return self.send_error(HTTPStatus.FORBIDDEN)
        if not candidate.is_file():
            return self.send_error(HTTPStatus.NOT_FOUND)
        data = candidate.read_bytes()
        content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8" if content_type.startswith("text/") else content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self';",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self) -> bool:
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        supplied = self.headers.get("X-XUnity-Translator-Token", "") or (query.get("token", [""])[0])
        return secrets.compare_digest(supplied, self.server.token)

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ValueError("无效 Content-Length。") from exc
        if length > 64_000_000:
            raise ValueError("请求内容过大。")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("请求不是有效 JSON。") from exc
        if not isinstance(payload, dict):
            raise ValueError("JSON 顶层必须是对象。")
        return payload

    def _send_json(self, payload: Any, status: HTTPStatus = HTTPStatus.OK) -> None:
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            return

    def log_message(self, _format: str, *_args: Any) -> None:
        return


def _resolve_extraction_source(context: InstallContext, payload: dict[str, Any]) -> tuple[str, str]:
    mode = str(payload.get("sourceMode", "")).strip().lower()
    if mode == "upload":
        name = Path(str(payload.get("uploadedFileName", "uploaded.txt"))).name
        if Path(name).suffix.lower() != ".txt":
            raise ValueError("上传文件必须是 TXT。")
        text = payload.get("uploadedText", "")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("请选择包含文本的 TXT 文件。")
        return name, text

    if mode == "local":
        configured = os.path.expandvars(str(payload.get("localFilePath", "")).strip())
        if not configured:
            raise ValueError("请输入本地 TXT 路径。")
        path = Path(configured).expanduser()
        if not path.is_absolute():
            path = context.root / path
        path = path.resolve()
        if path.suffix.lower() != ".txt":
            raise ValueError("本地文件必须是 TXT。")
        if not path.is_file():
            raise FileNotFoundError(f"本地文本不存在：{path}")
        text = read_text_file(path)
        if not text.strip():
            raise ValueError("本地 TXT 没有可读取的文本。")
        return str(path), text

    raise ValueError("请选择上传 TXT 或读取本地文件。")


def _stored_qwen_key(context: InstallContext) -> str:
    return IniDocument.load(context.config_path).get("QwenMT", "APIKey", "")


def _stored_openai_compatible_key(context: InstallContext) -> str:
    ini = IniDocument.load(context.config_path)
    return ini.get(
        OPENAI_COMPATIBLE_SECTION,
        "APIKey",
        ini.get(LEGACY_DEEPSEEK_SECTION, "APIKey", ""),
    )


def _stored_terminology_key(context: InstallContext) -> str:
    return IniDocument.load(context.config_path).get("TerminologyAI", "APIKey", "")


def _language_name(value: Any) -> str:
    normalized = str(value or "").strip().lower().replace("_", "-")
    return {
        "ja": "Japanese",
        "jp": "Japanese",
        "zh": "Simplified Chinese",
        "zh-cn": "Simplified Chinese",
        "zh-hans": "Simplified Chinese",
        "zh-sg": "Simplified Chinese",
        "zh-tw": "Traditional Chinese",
        "en": "English",
    }.get(normalized, str(value or "").strip() or "the target language")


def _log_error(root: Path, exc: Exception) -> None:
    log_path = root / "AutoTranslator" / "RealtimeTranslatorConfigurator.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {type(exc).__name__}: {exc}\n")
        handle.write("".join(traceback.format_exception(exc)) + "\n")


def _session_file(root: Path) -> Path:
    return root / "AutoTranslator" / SESSION_FILENAME


def _write_session(root: Path, port: int, token: str) -> None:
    session_file = _session_file(root)
    session_file.parent.mkdir(parents=True, exist_ok=True)
    payload = {"port": port, "token": token, "pid": os.getpid()}
    temporary = session_file.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload), encoding="utf-8")
    temporary.replace(session_file)


def _existing_session_url(root: Path, fallback_port: int) -> str:
    session_file = _session_file(root)
    try:
        payload = json.loads(session_file.read_text(encoding="utf-8"))
        port = int(payload.get("port", fallback_port))
        token = str(payload.get("token", ""))
        if token:
            return f"http://127.0.0.1:{port}/?token={urllib.parse.quote(token)}"
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    return f"http://127.0.0.1:{fallback_port}/"


def main() -> int:
    parser = argparse.ArgumentParser(description="XUnity Realtime Translator Configurator")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--game-root", type=Path, default=DEFAULT_GAME_ROOT)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--migrate", action="store_true")
    args = parser.parse_args()

    game_root = args.game_root.expanduser().resolve()
    profile_path = args.profile
    if profile_path is not None and not profile_path.is_absolute():
        profile_path = game_root / profile_path
    context = InstallContext.load(game_root, profile_path)
    if args.migrate:
        result = migrate_legacy_config(context)
        print(json.dumps(result, ensure_ascii=False))
        return 0

    token = secrets.token_urlsafe(24)
    try:
        server = ConfiguratorServer(("127.0.0.1", args.port), context, token)
    except OSError:
        url = _existing_session_url(context.root, args.port)
        if not args.no_browser:
            webbrowser.open(url)
        print(url)
        return 0

    host, port = server.server_address
    url = f"http://{host}:{port}/?token={urllib.parse.quote(token)}"
    _write_session(context.root, port, token)
    print(url, flush=True)
    if not args.no_browser:
        threading.Timer(0.35, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        session_file = _session_file(context.root)
        try:
            current = json.loads(session_file.read_text(encoding="utf-8"))
            if str(current.get("token", "")) == token:
                session_file.unlink(missing_ok=True)
        except (OSError, json.JSONDecodeError):
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
