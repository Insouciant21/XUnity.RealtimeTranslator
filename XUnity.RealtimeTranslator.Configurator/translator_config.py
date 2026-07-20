from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from term_consistency import find_term_consistency_issues


DEFAULT_DOMAIN_PROMPT = (
    "Translate game text faithfully and naturally into the configured target language. "
    "Preserve speaker intent, tone, register, jokes, and recurring terminology without adding "
    "details absent from the source. Use concise wording for menus, commands, statistics, "
    "skills, items, and system messages. Treat glossary targets as canonical. Preserve Unity "
    "rich-text tags, placeholders, escaped line breaks, numbers, and surrounding quotation or "
    "bracket symbols exactly."
)
PROFILE_FILENAME = "ConfiguratorProfile.json"
OPENAI_COMPATIBLE_SECTION = "OpenAICompatible"
LEGACY_DEEPSEEK_SECTION = "DeepSeekV4"


@dataclass(frozen=True)
class GameProfile:
    display_name: str = "XUnity Game"
    executable_name: str = ""
    patch_shortcut_pattern: str = "*Patch and Run*.lnk"
    terminology_file: str = "QwenMTTerminology.json"
    plugin_file: str = "XUnity.RealtimeTranslator.dll"
    legacy_plugin_file: str = "XUnity.AutoLLMTranslator.dll"
    domain_prompt: str = DEFAULT_DOMAIN_PROMPT
    terminology_extraction_instructions: str = ""
    terminology_translation_instructions: str = ""
    alignment_instructions: str = ""
    terminology_language_policy: str = "auto"

    @classmethod
    def load(cls, path: Path) -> "GameProfile":
        if not path.exists():
            return cls()
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"无法读取游戏配置档：{path}") from exc
        if not isinstance(payload, dict):
            raise ValueError("游戏配置档必须是 JSON 对象。")

        def value(key: str, fallback: str) -> str:
            candidate = str(payload.get(key, fallback)).strip()
            return candidate or fallback

        return cls(
            display_name=value("displayName", cls.display_name),
            executable_name=Path(str(payload.get("executableName", "")).strip()).name,
            patch_shortcut_pattern=value("patchShortcutPattern", cls.patch_shortcut_pattern),
            terminology_file=Path(value("terminologyFile", cls.terminology_file)).name,
            plugin_file=Path(value("pluginFile", cls.plugin_file)).name,
            legacy_plugin_file=Path(value("legacyPluginFile", cls.legacy_plugin_file)).name,
            domain_prompt=value("domainPrompt", cls.domain_prompt),
            terminology_extraction_instructions=str(
                payload.get("terminologyExtractionInstructions", "")
            ).strip(),
            terminology_translation_instructions=str(
                payload.get("terminologyTranslationInstructions", "")
            ).strip(),
            alignment_instructions=str(payload.get("alignmentInstructions", "")).strip(),
            terminology_language_policy=str(
                payload.get("terminologyLanguagePolicy", "auto")
            ).strip().casefold()
            or "auto",
        )


class IniDocument:
    def __init__(self, lines: list[str] | None = None) -> None:
        self.lines = lines or []

    @classmethod
    def load(cls, path: Path) -> "IniDocument":
        if not path.exists():
            return cls()
        return cls(path.read_text(encoding="utf-8-sig").splitlines())

    def get(self, section: str, key: str, fallback: str = "") -> str:
        current = ""
        found = fallback
        for raw in self.lines:
            stripped = raw.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                current = stripped[1:-1].strip()
                continue
            if current.casefold() != section.casefold() or not stripped or stripped[0] in ";#":
                continue
            if "=" not in raw:
                continue
            candidate, value = raw.split("=", 1)
            if candidate.strip().casefold() == key.casefold():
                found = value.strip()
        return found

    def get_bool(self, section: str, key: str, fallback: bool = False) -> bool:
        value = self.get(section, key, "")
        if not value:
            return fallback
        return value.casefold() in {"true", "1", "yes", "on"}

    def get_int(self, section: str, key: str, fallback: int) -> int:
        try:
            return int(self.get(section, key, str(fallback)))
        except ValueError:
            return fallback

    def get_float(self, section: str, key: str, fallback: float) -> float:
        try:
            return float(self.get(section, key, str(fallback)))
        except ValueError:
            return fallback

    def set(self, section: str, key: str, value: Any) -> None:
        rendered = _render_ini_value(value)
        current = ""
        section_index = -1
        next_section_index = len(self.lines)
        key_index = -1

        for index, raw in enumerate(self.lines):
            stripped = raw.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                new_section = stripped[1:-1].strip()
                if current.casefold() == section.casefold() and next_section_index == len(self.lines):
                    next_section_index = index
                current = new_section
                if current.casefold() == section.casefold():
                    section_index = index
                continue
            if current.casefold() != section.casefold() or not stripped or stripped[0] in ";#":
                continue
            if "=" in raw and raw.split("=", 1)[0].strip().casefold() == key.casefold():
                key_index = index

        if key_index >= 0:
            self.lines[key_index] = f"{key}={rendered}"
            return

        if section_index < 0:
            if self.lines and self.lines[-1].strip():
                self.lines.append("")
            self.lines.extend((f"[{section}]", f"{key}={rendered}"))
            return

        if next_section_index == len(self.lines):
            for index in range(section_index + 1, len(self.lines)):
                stripped = self.lines[index].strip()
                if stripped.startswith("[") and stripped.endswith("]"):
                    next_section_index = index
                    break
        self.lines.insert(next_section_index, f"{key}={rendered}")

    def remove(self, section: str, key: str) -> None:
        current = ""
        kept: list[str] = []
        for raw in self.lines:
            stripped = raw.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                current = stripped[1:-1].strip()
            if (
                current.casefold() == section.casefold()
                and "=" in raw
                and raw.split("=", 1)[0].strip().casefold() == key.casefold()
            ):
                continue
            kept.append(raw)
        self.lines = kept

    def remove_section(self, section: str) -> None:
        current = ""
        kept: list[str] = []
        for raw in self.lines:
            stripped = raw.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                current = stripped[1:-1].strip()
            if current.casefold() == section.casefold():
                continue
            kept.append(raw)
        self.lines = kept

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        content = "\n".join(self.lines).rstrip() + "\n"
        atomic_write_text(path, content)


@dataclass(frozen=True)
class InstallContext:
    root: Path
    profile: GameProfile = GameProfile()
    profile_path: Path | None = None

    @classmethod
    def load(cls, root: Path, profile_path: Path | None = None) -> "InstallContext":
        resolved = profile_path or root / "AutoTranslator" / PROFILE_FILENAME
        return cls(root=root, profile=GameProfile.load(resolved), profile_path=resolved)

    @property
    def auto_translator(self) -> Path:
        return self.root / "AutoTranslator"

    @property
    def config_path(self) -> Path:
        return self.auto_translator / "Config.ini"

    @property
    def terminology_path(self) -> Path:
        return self.auto_translator / self.profile.terminology_file

    @property
    def translation_path(self) -> Path:
        ini = IniDocument.load(self.config_path)
        language = ini.get("General", "Language", "zh_cn")
        return self.auto_translator / "Translation" / language / "Text" / "_AutoGeneratedTranslations.txt"

    @property
    def managed_dir(self) -> Path | None:
        for data_dir in sorted(self.root.glob("*_Data")):
            managed = data_dir / "Managed"
            if managed.is_dir():
                return managed
        return None

    @property
    def translator_dir(self) -> Path | None:
        managed = self.managed_dir
        return managed / "Translators" if managed else None

    @property
    def plugin_path(self) -> Path | None:
        directory = self.translator_dir
        return directory / self.profile.plugin_file if directory else None

    @property
    def old_plugin_path(self) -> Path | None:
        directory = self.translator_dir
        return directory / self.profile.legacy_plugin_file if directory else None

    @property
    def game_exe(self) -> Path | None:
        if self.profile.executable_name:
            configured = self.root / self.profile.executable_name
            return configured if configured.is_file() else None
        excluded = {
            "UnityCrashHandler64.exe",
            "UnityCrashHandler32.exe",
            "SetupReiPatcherAndAutoTranslator.exe",
        }
        candidates = [path for path in self.root.glob("*.exe") if path.name not in excluded]
        candidates.sort(
            key=lambda path: (not (self.root / f"{path.stem}_Data").is_dir(), path.name.casefold())
        )
        return candidates[0] if candidates else None

    @property
    def patch_shortcut(self) -> Path | None:
        return next(iter(self.root.glob(self.profile.patch_shortcut_pattern)), None)


def _render_ini_value(value: Any) -> str:
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, float):
        return format(value, "g")
    return "" if value is None else str(value)


def atomic_write_text(path: Path, content: str) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def backup_config(context: InstallContext, label: str = "manual") -> Path | None:
    if not context.config_path.exists():
        return None
    backup_dir = context.auto_translator / "ConfigBackups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    destination = backup_dir / f"Config.{stamp}.{label}.ini"
    shutil.copy2(context.config_path, destination)
    backups = sorted(backup_dir.glob("Config.*.configurator.ini"), key=lambda item: item.stat().st_mtime)
    for stale in backups[:-25]:
        stale.unlink(missing_ok=True)
    return destination


def read_terms(context: InstallContext) -> list[dict[str, Any]]:
    path = context.terminology_path
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return []
    entries = raw if isinstance(raw, list) else raw.get("terms", [])
    result: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        source = str(entry.get("source", "")).strip()
        target = str(entry.get("target", "")).strip()
        if not source or not target:
            continue
        result.append(
            {
                "source": source,
                "target": target,
                "category": str(entry.get("category", "other")),
                "enabled": bool(entry.get("enabled", True)),
                "confidence": float(entry.get("confidence", 1.0)),
                "origin": str(entry.get("origin", "manual")),
                "reason": str(entry.get("reason", "")),
            }
        )
    return result


def write_terms(context: InstallContext, terms: list[dict[str, Any]]) -> None:
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in terms:
        source = str(item.get("source", "")).strip()
        target = str(item.get("target", "")).strip()
        if not source or not target:
            continue
        if source in seen:
            raise ValueError(f"术语原文重复：{source}")
        seen.add(source)
        normalized.append(
            {
                "source": source,
                "target": target,
                "category": str(item.get("category", "other")),
                "enabled": bool(item.get("enabled", True)),
                "confidence": round(float(item.get("confidence", 1.0)), 4),
                "origin": str(item.get("origin", "manual")),
                "reason": str(item.get("reason", ""))[:240],
            }
        )
    issues = find_term_consistency_issues(normalized)
    if issues:
        issue = issues[0]
        raise ValueError(
            "术语译名不一致："
            f"{issue['containerSource']}={issue['containerTarget']} 必须包含 "
            f"{issue['embeddedSource']} 的统一译名 {issue['embeddedTarget']}"
        )
    payload = {
        "version": 1,
        "updatedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
        "terms": normalized,
    }
    atomic_write_text(context.terminology_path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def merge_terms(context: InstallContext, additions: list[dict[str, Any]]) -> int:
    current = read_terms(context)
    by_source = {entry["source"]: entry for entry in current}
    changed = 0
    for item in additions:
        source = str(item.get("source", "")).strip()
        target = str(item.get("target", "")).strip()
        if not source or not target:
            continue
        normalized = {
            "source": source,
            "target": target,
            "category": str(item.get("category", "other")),
            "enabled": bool(item.get("enabled", True)),
            "confidence": float(item.get("confidence", 1.0)),
            "origin": str(item.get("origin", "ai")),
            "reason": str(item.get("reason", "")),
        }
        if by_source.get(source) != normalized:
            by_source[source] = normalized
            changed += 1
    write_terms(context, sorted(by_source.values(), key=lambda entry: entry["source"]))
    return changed


def bulk_update_terms(context: InstallContext, sources: list[str], action: str) -> int:
    """Apply a batch operation to existing glossary entries by source."""
    normalized_action = str(action or "").strip().lower()
    if normalized_action not in {"delete", "enable", "disable"}:
        raise ValueError("不支持的术语批量操作。")
    selected = {str(source).strip() for source in sources if str(source).strip()}
    if not selected:
        return 0

    current = read_terms(context)
    changed = 0
    updated: list[dict[str, Any]] = []
    for entry in current:
        if entry["source"] not in selected:
            updated.append(entry)
            continue
        if normalized_action == "delete":
            changed += 1
            continue
        enabled = normalized_action == "enable"
        if bool(entry.get("enabled", True)) != enabled:
            entry = {**entry, "enabled": enabled}
            changed += 1
        updated.append(entry)

    if changed:
        write_terms(context, updated)
    return changed


def cache_stats(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"exists": False, "lines": 0, "size": 0, "updatedAt": None}
    lines = 0
    malformed = 0
    repeated = 0
    with path.open("r", encoding="utf-8-sig", errors="replace") as handle:
        for line in handle:
            lines += 1
            if find_unescaped_equals(line.rstrip("\r\n")) < 0:
                malformed += 1
            if _has_repeated_run(line):
                repeated += 1
    stat = path.stat()
    return {
        "exists": True,
        "lines": lines,
        "size": stat.st_size,
        "malformed": malformed,
        "suspiciousRepeated": repeated,
        "updatedAt": datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds"),
    }


def find_unescaped_equals(value: str) -> int:
    for index, char in enumerate(value):
        if char == "=" and (index == 0 or value[index - 1] != "\\"):
            return index
    return -1


def _has_repeated_run(value: str, minimum: int = 8) -> bool:
    previous = ""
    count = 0
    for char in value:
        if char == previous:
            count += 1
            if count >= minimum:
                return True
        else:
            previous = char
            count = 1
    return False


def get_state(context: InstallContext) -> dict[str, Any]:
    ini = IniDocument.load(context.config_path)
    qwen_key = ini.get("QwenMT", "APIKey", "")
    openai_compatible_key = ini.get(OPENAI_COMPATIBLE_SECTION, "APIKey", "") or ini.get(
        LEGACY_DEEPSEEK_SECTION,
        "APIKey",
        "",
    )
    terminology_key = ini.get("TerminologyAI", "APIKey", "")
    provider = _normalize_provider(ini.get("RealtimeTranslator", "Provider", "QwenMT"))
    terms = read_terms(context)
    plugin_path = context.plugin_path
    return {
        "realtime": {
            "provider": provider,
            "domainPrompt": ini.get(
                "RealtimeTranslator",
                "DomainPrompt",
                ini.get("QwenMT", "DomainPrompt", context.profile.domain_prompt),
            ),
            "maxConcurrency": ini.get_int(
                "RealtimeTranslator", "MaxConcurrency", ini.get_int("QwenMT", "MaxConcurrency", 4)
            ),
            "maxRetries": ini.get_int("RealtimeTranslator", "MaxRetries", 10),
            "maxConsecutiveErrors": ini.get_int(
                "RealtimeTranslator", "MaxConsecutiveErrors", 1024
            ),
            "maxTermsPerRequest": ini.get_int(
                "RealtimeTranslator", "MaxTermsPerRequest", ini.get_int("QwenMT", "MaxTermsPerRequest", 64)
            ),
            "useTerminology": ini.get_bool(
                "RealtimeTranslator", "UseTerminology", ini.get_bool("QwenMT", "UseTerminology", True)
            ),
            "debugLogging": ini.get_bool("RealtimeTranslator", "DebugLogging", False),
        },
        "qwen": {
            "baseUrl": ini.get("QwenMT", "BaseUrl", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
            "model": ini.get("QwenMT", "Model", "qwen-mt-flash"),
            "apiKeyConfigured": bool(qwen_key),
            "apiKeyHint": _mask_key(qwen_key),
            "temperature": ini.get_float("QwenMT", "Temperature", 0.1),
            "maxTokens": ini.get_int("QwenMT", "MaxTokens", 2048),
            "seed": ini.get_int("QwenMT", "Seed", 42),
        },
        "openAiCompatible": {
            "baseUrl": ini.get(OPENAI_COMPATIBLE_SECTION, "BaseUrl", "")
            or ini.get(LEGACY_DEEPSEEK_SECTION, "BaseUrl", ""),
            "model": ini.get(OPENAI_COMPATIBLE_SECTION, "Model", "")
            or ini.get(LEGACY_DEEPSEEK_SECTION, "Model", ""),
            "apiKeyConfigured": bool(openai_compatible_key),
            "apiKeyHint": _mask_key(openai_compatible_key),
            "temperature": ini.get_float(
                OPENAI_COMPATIBLE_SECTION,
                "Temperature",
                ini.get_float(LEGACY_DEEPSEEK_SECTION, "Temperature", 0.2),
            ),
            "maxTokens": ini.get_int(
                OPENAI_COMPATIBLE_SECTION,
                "MaxTokens",
                ini.get_int(LEGACY_DEEPSEEK_SECTION, "MaxTokens", 2048),
            ),
            "useJsonMode": ini.get_bool(
                OPENAI_COMPATIBLE_SECTION,
                "UseJsonMode",
                ini.get_bool(LEGACY_DEEPSEEK_SECTION, "UseJsonMode", True),
            ),
        },
        "terminologyAi": {
            "provider": "OpenAICompatible",
            "baseUrl": ini.get("TerminologyAI", "BaseUrl", ""),
            "model": ini.get("TerminologyAI", "Model", ""),
            "apiKeyConfigured": bool(terminology_key),
            "apiKeyHint": _mask_key(terminology_key),
            "useJsonMode": ini.get_bool("TerminologyAI", "UseJsonMode", True),
        },
        "general": {
            "endpoint": ini.get("Service", "Endpoint", ""),
            "language": ini.get("General", "Language", "zh_cn"),
            "fromLanguage": ini.get("General", "FromLanguage", "ja"),
            "maxCharacters": ini.get_int("Behaviour", "MaxCharactersPerTranslation", 2500),
            "overrideFont": ini.get("Behaviour", "OverrideFont", "Source Han Sans SC"),
            "overrideFontTmp": ini.get("Behaviour", "OverrideFontTextMeshPro", "Source Han Sans SC"),
            "enableBatching": ini.get_bool("Behaviour", "EnableBatching", True),
            "useStaticTranslations": ini.get_bool("Behaviour", "UseStaticTranslations", True),
            "enableUiResizing": ini.get_bool("Behaviour", "EnableUIResizing", True),
            "forceUiResizing": ini.get_bool("Behaviour", "ForceUIResizing", False),
            "textGetterCompatibility": ini.get_bool("Behaviour", "TextGetterCompatibilityMode", True),
            "frameworks": {
                key: ini.get_bool("TextFrameworks", key, True)
                for key in (
                    "EnableIMGUI",
                    "EnableUGUI",
                    "EnableNGUI",
                    "EnableTextMeshPro",
                    "EnableTextMesh",
                    "EnableFairyGUI",
                    "EnableGUIText",
                    "EnableSuperTextMesh",
                    "EnableTextElement",
                    "EnableUIElements",
                )
            },
        },
        "terms": terms,
        "cache": cache_stats(context.translation_path),
        "profile": {
            "displayName": context.profile.display_name,
            "configured": bool(context.profile_path and context.profile_path.exists()),
            "path": str(context.profile_path) if context.profile_path else "",
            "terminologyLanguagePolicy": context.profile.terminology_language_policy,
        },
        "runtime": {
            "root": str(context.root),
            "configPath": str(context.config_path),
            "translationPath": str(context.translation_path),
            "pluginPath": str(plugin_path) if plugin_path else "",
            "pluginInstalled": bool(plugin_path and plugin_path.exists()),
            "oldPluginInstalled": bool(context.old_plugin_path and context.old_plugin_path.exists()),
            "gameExe": str(context.game_exe) if context.game_exe else "",
            "patchShortcut": str(context.patch_shortcut) if context.patch_shortcut else "",
            "termsCount": len(terms),
        },
    }


def save_settings(context: InstallContext, payload: dict[str, Any]) -> Path | None:
    realtime = payload.get("realtime", {})
    qwen = payload.get("qwen", {})
    openai_compatible = payload.get("openAiCompatible", payload.get("deepseek", {}))
    terminology_ai = payload.get("terminologyAi", {})
    general = payload.get("general", {})
    ini = IniDocument.load(context.config_path)
    backup = backup_config(context, "configurator")

    provider = _normalize_provider(str(realtime.get("provider", "QwenMT")))
    ini.set("Service", "Endpoint", "RealtimeTranslate")
    ini.set("General", "Language", general.get("language", "zh_cn"))
    ini.set("General", "FromLanguage", general.get("fromLanguage", "ja"))

    ini.set("RealtimeTranslator", "Provider", provider)
    ini.set(
        "RealtimeTranslator",
        "DomainPrompt",
        str(realtime.get("domainPrompt", context.profile.domain_prompt)).strip(),
    )
    ini.set(
        "RealtimeTranslator",
        "MaxConcurrency",
        min(1024, max(1, int(realtime.get("maxConcurrency", 4)))),
    )
    ini.set(
        "RealtimeTranslator",
        "MaxRetries",
        min(30, max(0, int(realtime.get("maxRetries", 10)))),
    )
    ini.set(
        "RealtimeTranslator",
        "MaxConsecutiveErrors",
        min(100000, max(5, int(realtime.get("maxConsecutiveErrors", 1024)))),
    )
    ini.set(
        "RealtimeTranslator",
        "MaxTermsPerRequest",
        min(256, max(0, int(realtime.get("maxTermsPerRequest", 64)))),
    )
    ini.set("RealtimeTranslator", "UseTerminology", bool(realtime.get("useTerminology", True)))
    ini.set("RealtimeTranslator", "DebugLogging", bool(realtime.get("debugLogging", False)))
    ini.set(
        "RealtimeTranslator",
        "TerminologyFile",
        "AutoTranslator\\" + context.profile.terminology_file,
    )
    ini.remove("RealtimeTranslator", "SourceLanguage")
    ini.remove("RealtimeTranslator", "TargetLanguage")
    ini.set("RealtimeTranslator", "TranslationDelaySeconds", 0.1)
    ini.set("RealtimeTranslator", "DisableSpamChecks", False)

    new_key = str(qwen.get("apiKey", "")).strip()
    if new_key:
        ini.set("QwenMT", "APIKey", new_key)
    elif bool(qwen.get("clearApiKey", False)):
        ini.set("QwenMT", "APIKey", "")
    ini.set("QwenMT", "BaseUrl", str(qwen.get("baseUrl", "")).strip())
    ini.set("QwenMT", "Model", str(qwen.get("model", "qwen-mt-flash")).strip())
    ini.remove("QwenMT", "TerminologyModel")
    ini.set(
        "QwenMT",
        "DomainPrompt",
        str(qwen.get("domainPrompt", context.profile.domain_prompt)).strip(),
    )
    ini.set("QwenMT", "Temperature", min(1.99, max(0.0, float(qwen.get("temperature", 0.1)))))
    ini.set("QwenMT", "MaxTokens", min(8192, max(64, int(qwen.get("maxTokens", 2048)))))
    ini.set("QwenMT", "Seed", max(0, int(qwen.get("seed", 42))))
    for key in (
        "DomainPrompt",
        "MaxConcurrency",
        "MaxRetries",
        "MaxConsecutiveErrors",
        "MaxTermsPerRequest",
        "UseTerminology",
        "TerminologyFile",
        "SourceLanguage",
        "TargetLanguage",
        "TranslationDelaySeconds",
        "DisableSpamChecks",
    ):
        ini.remove("QwenMT", key)

    openai_compatible_key = str(openai_compatible.get("apiKey", "")).strip()
    if openai_compatible_key:
        ini.set(OPENAI_COMPATIBLE_SECTION, "APIKey", openai_compatible_key)
    elif bool(openai_compatible.get("clearApiKey", False)):
        ini.set(OPENAI_COMPATIBLE_SECTION, "APIKey", "")
    elif not ini.get(OPENAI_COMPATIBLE_SECTION, "APIKey", ""):
        legacy_key = ini.get(LEGACY_DEEPSEEK_SECTION, "APIKey", "")
        if legacy_key:
            ini.set(OPENAI_COMPATIBLE_SECTION, "APIKey", legacy_key)
    ini.set(OPENAI_COMPATIBLE_SECTION, "BaseUrl", str(openai_compatible.get("baseUrl", "")).strip())
    ini.set(OPENAI_COMPATIBLE_SECTION, "Model", str(openai_compatible.get("model", "")).strip())
    ini.set(
        OPENAI_COMPATIBLE_SECTION,
        "Temperature",
        min(2.0, max(0.0, float(openai_compatible.get("temperature", 0.2)))),
    )
    ini.set(
        OPENAI_COMPATIBLE_SECTION,
        "MaxTokens",
        min(8192, max(64, int(openai_compatible.get("maxTokens", 2048)))),
    )
    ini.set(
        OPENAI_COMPATIBLE_SECTION,
        "UseJsonMode",
        bool(openai_compatible.get("useJsonMode", True)),
    )
    ini.remove_section(LEGACY_DEEPSEEK_SECTION)

    terminology_key = str(terminology_ai.get("apiKey", "")).strip()
    if terminology_key:
        ini.set("TerminologyAI", "APIKey", terminology_key)
    elif bool(terminology_ai.get("clearApiKey", False)):
        ini.set("TerminologyAI", "APIKey", "")
    ini.set(
        "TerminologyAI",
        "BaseUrl",
        str(terminology_ai.get("baseUrl", "")).strip(),
    )
    ini.set(
        "TerminologyAI",
        "Model",
        str(terminology_ai.get("model", "")).strip(),
    )
    ini.set("TerminologyAI", "UseJsonMode", bool(terminology_ai.get("useJsonMode", True)))
    ini.set("TerminologyAI", "Provider", "OpenAICompatible")

    ini.set("Behaviour", "MaxCharactersPerTranslation", min(5000, max(32, int(general.get("maxCharacters", 2500)))))
    ini.set("Behaviour", "OverrideFont", general.get("overrideFont", ""))
    ini.set("Behaviour", "OverrideFontTextMeshPro", general.get("overrideFontTmp", ""))
    ini.set("Behaviour", "EnableBatching", bool(general.get("enableBatching", True)))
    ini.set("Behaviour", "UseStaticTranslations", bool(general.get("useStaticTranslations", True)))
    ini.set("Behaviour", "EnableUIResizing", bool(general.get("enableUiResizing", True)))
    ini.set("Behaviour", "ForceUIResizing", bool(general.get("forceUiResizing", False)))
    ini.set("Behaviour", "TextGetterCompatibilityMode", bool(general.get("textGetterCompatibility", True)))
    for key, value in general.get("frameworks", {}).items():
        ini.set("TextFrameworks", key, bool(value))
    ini.save(context.config_path)
    return backup


def migrate_legacy_config(context: InstallContext) -> dict[str, Any]:
    ini = IniDocument.load(context.config_path)
    profile_path = context.auto_translator / "AutoLLMProfiles.json"
    qwen_profile: dict[str, Any] = {}
    openai_compatible_profile: dict[str, Any] = {}
    if profile_path.exists():
        try:
            profiles = json.loads(profile_path.read_text(encoding="utf-8-sig"))
            qwen_profile = next(
                (
                    item
                    for item in profiles
                    if "qwen" in str(item.get("Name", "")).casefold()
                    or "qwen" in str(item.get("Model", "")).casefold()
                    or "maas.aliyuncs.com" in str(item.get("URL", "")).casefold()
                ),
                {},
            )
            openai_compatible_profile = next(
                (
                    item
                    for item in profiles
                    if "deepseek" in str(item.get("Name", "")).casefold()
                    or "deepseek" in str(item.get("Model", "")).casefold()
                    or "api.deepseek.com" in str(item.get("URL", "")).casefold()
                ),
                {},
            )
        except (OSError, json.JSONDecodeError, TypeError):
            qwen_profile = {}
            openai_compatible_profile = {}

    backup = backup_config(context, "migration")
    if not ini.get("QwenMT", "APIKey", ""):
        key = str(qwen_profile.get("APIKey", "")).strip()
        if key:
            ini.set("QwenMT", "APIKey", key)
    if not ini.get("QwenMT", "BaseUrl", ""):
        url = str(qwen_profile.get("URL", "")).strip() or "https://dashscope.aliyuncs.com/compatible-mode/v1"
        ini.set("QwenMT", "BaseUrl", url)

    if not ini.get("TerminologyAI", "APIKey", ""):
        key = str(openai_compatible_profile.get("APIKey", "")).strip()
        if key:
            ini.set("TerminologyAI", "APIKey", key)
    if not ini.get("TerminologyAI", "BaseUrl", ""):
        url = str(openai_compatible_profile.get("URL", "")).strip()
        if url:
            ini.set("TerminologyAI", "BaseUrl", url)
    if not ini.get("TerminologyAI", "Model", ""):
        model = str(openai_compatible_profile.get("Model", "")).strip()
        if model:
            ini.set("TerminologyAI", "Model", model)
    if not ini.get("TerminologyAI", "UseJsonMode", ""):
        ini.set("TerminologyAI", "UseJsonMode", True)
    ini.set("TerminologyAI", "Provider", "OpenAICompatible")

    legacy_values = {
        key: ini.get(LEGACY_DEEPSEEK_SECTION, key, "")
        for key in ("APIKey", "BaseUrl", "Model", "Temperature", "MaxTokens", "UseJsonMode")
    }
    if not ini.get(OPENAI_COMPATIBLE_SECTION, "APIKey", ""):
        key = (
            legacy_values["APIKey"]
            or ini.get("TerminologyAI", "APIKey", "")
            or str(openai_compatible_profile.get("APIKey", "")).strip()
        )
        if key:
            ini.set(OPENAI_COMPATIBLE_SECTION, "APIKey", key)
    if not ini.get(OPENAI_COMPATIBLE_SECTION, "BaseUrl", ""):
        url = (
            legacy_values["BaseUrl"]
            or ini.get("TerminologyAI", "BaseUrl", "")
            or str(openai_compatible_profile.get("URL", "")).strip()
        )
        if url:
            ini.set(OPENAI_COMPATIBLE_SECTION, "BaseUrl", url)
    if not ini.get(OPENAI_COMPATIBLE_SECTION, "Model", ""):
        model = (
            legacy_values["Model"]
            or ini.get("TerminologyAI", "Model", "")
            or str(openai_compatible_profile.get("Model", "")).strip()
        )
        if model:
            ini.set(OPENAI_COMPATIBLE_SECTION, "Model", model)
    for key, default in (("Temperature", 0.2), ("MaxTokens", 2048)):
        if not ini.get(OPENAI_COMPATIBLE_SECTION, key, ""):
            ini.set(OPENAI_COMPATIBLE_SECTION, key, legacy_values[key] or default)
    if not ini.get(OPENAI_COMPATIBLE_SECTION, "UseJsonMode", ""):
        ini.set(OPENAI_COMPATIBLE_SECTION, "UseJsonMode", legacy_values["UseJsonMode"] or True)

    qwen_defaults = {
        "Model": "qwen-mt-flash",
        "Temperature": 0.1,
        "MaxTokens": 2048,
        "Seed": 42,
    }
    for key, value in qwen_defaults.items():
        if not ini.get("QwenMT", key, ""):
            ini.set("QwenMT", key, value)

    shared_defaults = {
        "DomainPrompt": context.profile.domain_prompt,
        "MaxConcurrency": 4,
        "MaxRetries": 10,
        "MaxConsecutiveErrors": 1024,
        "MaxTermsPerRequest": 64,
        "UseTerminology": True,
        "DebugLogging": False,
        "TerminologyFile": "AutoTranslator\\" + context.profile.terminology_file,
        "TranslationDelaySeconds": 0.1,
        "DisableSpamChecks": False,
    }
    for key, default in shared_defaults.items():
        if not ini.get("RealtimeTranslator", key, ""):
            ini.set("RealtimeTranslator", key, ini.get("QwenMT", key, "") or default)

    existing_endpoint = ini.get("Service", "Endpoint", "")
    existing_provider = ini.get("RealtimeTranslator", "Provider", "")
    if existing_provider.casefold() not in {"qwenmt", "openaicompatible", "deepseekv4"}:
        existing_provider = (
            "OpenAICompatible"
            if existing_endpoint.casefold() == "deepseekv4translate"
            else "QwenMT"
        )
    ini.set("RealtimeTranslator", "Provider", _normalize_provider(existing_provider))
    ini.remove_section(LEGACY_DEEPSEEK_SECTION)
    ini.remove("QwenMT", "TerminologyModel")
    for key in shared_defaults:
        ini.remove("QwenMT", key)
    ini.set("Service", "Endpoint", "RealtimeTranslate")
    ini.save(context.config_path)

    if not context.terminology_path.exists():
        legacy = str(qwen_profile.get("Terminology", "")) or ini.get("AutoLLM", "Terminology", "")
        terms: list[dict[str, Any]] = []
        for item in legacy.split("|"):
            if "==" not in item:
                continue
            source, target = (part.strip() for part in item.split("==", 1))
            if source and target:
                terms.append(
                    {
                        "source": source,
                        "target": target,
                        "category": "character",
                        "enabled": True,
                        "confidence": 1.0,
                        "origin": "legacy",
                        "reason": "Imported from AutoLLM terminology.",
                    }
                )
        write_terms(context, terms)

    return {
        "backup": str(backup) if backup else "",
        "qwenProfileMigrated": bool(qwen_profile),
        "openAiCompatibleProfileMigrated": bool(openai_compatible_profile),
        "provider": ini.get("RealtimeTranslator", "Provider", "QwenMT"),
    }


def run_action(context: InstallContext, action: str) -> str:
    targets = {
        "launch-game": context.game_exe,
        "patch-run": context.patch_shortcut,
        "open-auto-translator": context.auto_translator,
        "open-translation": context.translation_path,
        "open-terms": context.terminology_path,
    }
    if action == "backup":
        backup = backup_config(context, "manual")
        if not backup:
            raise FileNotFoundError("Config.ini 不存在。")
        return str(backup)
    target = targets.get(action)
    if not target or not target.exists():
        raise FileNotFoundError(f"目标不存在：{target or action}")
    os.startfile(str(target))
    return str(target)


def deploy_plugin(context: InstallContext, built_dll: Path) -> Path:
    directory = context.translator_dir
    if not directory:
        raise FileNotFoundError("没有找到游戏 Managed/Translators 目录。")
    if not built_dll.exists():
        raise FileNotFoundError(f"插件构建产物不存在：{built_dll}")
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / built_dll.name
    shutil.copy2(built_dll, destination)
    # Keep plugin-side NuGet dependencies beside the endpoint assembly so
    # Mono/Unity can resolve them from the Translators directory.
    for dependency in built_dll.parent.glob("FuzzySharp.dll"):
        shutil.copy2(dependency, directory / dependency.name)
    return destination


def _normalize_provider(value: str) -> str:
    normalized = value.strip().casefold()
    if normalized in {"openaicompatible", "openai-compatible", "openai", "deepseekv4"}:
        return "OpenAICompatible"
    return "QwenMT"


def _mask_key(value: str) -> str:
    keys = [item.strip() for item in value.split(";") if item.strip()]
    if not keys:
        return ""
    key = keys[0]
    if len(key) <= 8:
        masked = "*" * len(key)
    else:
        masked = f"{key[:3]}{'*' * min(10, len(key) - 6)}{key[-3:]}"
    return masked + (f" +{len(keys) - 1}" if len(keys) > 1 else "")
