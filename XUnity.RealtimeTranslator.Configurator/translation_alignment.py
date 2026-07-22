from __future__ import annotations

import codecs
import json
import math
import os
import re
import shutil
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from translator_config import find_unescaped_equals
from terminology_ai import _deepseek_chat_json


UNITY_TAG_PATTERN = r"</?[A-Za-z][A-Za-z0-9-]*(?:(?:\s+|\\?=)[^<>]*)?>"
UNITY_TAG_RE = re.compile(UNITY_TAG_PATTERN)
MASKED_UNITY_TAG_RE = re.compile(r"\[\[\[XUAT_TAG_(\d{4})\]\]\]")
PROTECTED_TOKEN_RE = re.compile(
    rf"{UNITY_TAG_PATTERN}|\\[nrt]|\{{[^{{}}]+\}}|%(?:\d+\$)?[a-zA-Z]|\\u[0-9a-fA-F]{{4}}"
)
PARTICLE_EXPLANATION_RE = re.compile(
    r"[（(][^（）()]{0,60}(?:助词|助動詞|助动词)[^（）()]{0,60}[）)]"
)
TAGGED_PARTICLE_RE = re.compile(r"</[^<>]+>(?:にして|は|が|を|に|へ|で|と|の|も)(?=(?:[（(]|<))")
RICH_TEXT_TARGET_ARTIFACT_RE = re.compile(
    r"</[A-Za-z][A-Za-z0-9-]*>"
    r"(?:对象|哈(?=<)|也(?=<)|进去了|获得！|出现了损失|夺回来了|是袭击|す成功させる|入手点数)"
)
RICH_TEXT_TARGET_FRAGMENT_RE = re.compile(r"(?:す成功させる|クリア|入手点数|每次试验执行)")
RICH_TEXT_CLOSING_TAG_PATTERN = r"</[A-Za-z][A-Za-z0-9-]*>"
RICH_TEXT_SPAWN_TARGET_RE = re.compile(rf"{RICH_TEXT_CLOSING_TAG_PATTERN}的(?=<)")


@dataclass(frozen=True)
class GlossaryTerm:
    source: str
    target: str

    def as_payload(self) -> dict[str, str]:
        return {"source": self.source, "target": self.target}


@dataclass(frozen=True)
class AlignmentCandidate:
    line_number: int
    source: str
    current_translation: str
    required_terms: tuple[GlossaryTerm, ...]
    issue_types: tuple[str, ...] = ()

    def as_payload(self, identifier: int) -> dict[str, Any]:
        return {
            "id": identifier,
            "line_number": self.line_number,
            "source": self.source,
            "current_translation": self.current_translation,
            "required_terms": [term.as_payload() for term in self.required_terms],
            "issues": list(self.issue_types),
        }


def collect_alignment_candidates(
    path: Path,
    terms: list[dict[str, Any]],
    *,
    limit: int = 120,
) -> tuple[list[AlignmentCandidate], int]:
    matcher = _build_term_matcher(terms)
    candidates: list[AlignmentCandidate] = []
    with path.open("r", encoding="utf-8-sig", errors="strict") as handle:
        for line_number, raw in enumerate(handle, 1):
            line = raw.rstrip("\r\n")
            separator = find_unescaped_equals(line)
            if separator <= 0:
                continue
            source = line[:separator]
            current_translation = line[separator + 1 :]
            if not source or not current_translation:
                continue
            matched = _find_longest_matches(source, matcher)
            missing = tuple(term for term in matched if term.target not in current_translation)
            issues = list(_translation_artifacts(source, current_translation))
            if missing:
                issues.insert(0, "glossary-mismatch")
            if issues:
                candidates.append(
                    AlignmentCandidate(
                        line_number=line_number,
                        source=source,
                        current_translation=current_translation,
                        required_terms=missing,
                        issue_types=tuple(dict.fromkeys(issues)),
                    )
                )

    total = len(candidates)
    candidates.sort(key=lambda item: (-len(item.required_terms), item.line_number))
    return candidates[: max(1, min(int(limit), 1000))], total


def _build_term_matcher(terms: list[dict[str, Any]]) -> dict[str, list[GlossaryTerm]]:
    unique: dict[str, GlossaryTerm] = {}
    for item in terms:
        if not isinstance(item, dict) or not item.get("enabled", True):
            continue
        source = str(item.get("source", "")).strip()
        target = str(item.get("target", "")).strip()
        if source and target:
            unique[source] = GlossaryTerm(source, target)

    matcher: dict[str, list[GlossaryTerm]] = defaultdict(list)
    for term in unique.values():
        matcher[term.source[0]].append(term)
    for entries in matcher.values():
        entries.sort(key=lambda item: (-len(item.source), item.source))
    return dict(matcher)


def _find_longest_matches(source: str, matcher: dict[str, list[GlossaryTerm]]) -> tuple[GlossaryTerm, ...]:
    matches: list[GlossaryTerm] = []
    seen: set[str] = set()
    index = 0
    while index < len(source):
        selected = next(
            (term for term in matcher.get(source[index], ()) if source.startswith(term.source, index)),
            None,
        )
        if selected is None:
            index += 1
            continue
        if selected.source not in seen:
            matches.append(selected)
            seen.add(selected.source)
        index += len(selected.source)
    return tuple(matches)


ALIGNMENT_SYSTEM_PROMPT = r"""你是游戏本地化审校器。本任务只修订已有翻译缓存，不提取、创建或修改术语。

每个输入项目包含源语言原文、当前目标语言译文、问题类型 issues，以及必须使用的 required_terms。请在保留原意和语气的前提下重写当前译文，使每个术语严格采用给定 target，并清除 issues 指出的污染。

必须保持原有的 Unity 富文本标签、占位符、转义序列、数字、换行标记和外围引号/括号。输入中的每个真实 Unity 标签已临时替换为 `[[[XUAT_TAG_0000]]]` 形式的编号占位符；每个占位符都代表一个必须逐字恢复的原始标签。不得修改、遗漏、复制或调换这些占位符，它们在 translation 中必须各出现一次并保持编号顺序。
Unity 富文本标签只是其包裹内容的行内显示格式，不是语义边界或分词边界；必须跨越标签理解完整句子，并按自然目标语言语序重组。可以把由成对占位符包围的完整标签块连同内部文本作为整体移动，例如 `[[[XUAT_TAG_0000]]][[[XUAT_TAG_0001]]]4[[[XUAT_TAG_0002]]][[[XUAT_TAG_0003]]]得到！` 应改成 `获得了[[[XUAT_TAG_0000]]][[[XUAT_TAG_0001]]]4[[[XUAT_TAG_0002]]][[[XUAT_TAG_0003]]]！`。不得拆开标签块。尽量保留当前译文中已经正确的专名和用词，只修复 issues 指出的问题。不要缩写、总结、解释或添加原文没有的信息。translation 只包含修订后的完整译文。
源语言的助词、词尾和其他语法成分应按目标语言语法自然省略或改写，绝不能音译或输出语言学说明，也不能把孤立的源语言语法成分留在标签之间。单个词语或短标题结尾不要添加句号。

返回合法 JSON 对象：
{"items":[{"id":1,"translation":"完整修订译文","confidence":0.95,"reason":"简短说明"}]}
只返回需要修订且 confidence >= 0.70 的项目，不要返回 JSON 之外的文字。"""


def align_candidates_with_ai(
    candidates: list[AlignmentCandidate],
    *,
    base_url: str,
    api_key: str,
    model: str,
    batch_size: int = 12,
    minimum_confidence: float = 0.8,
    source_language: str = "source language",
    target_language: str = "target language",
    additional_instructions: str = "",
    use_json_mode: bool = True,
    progress: Callable[[int, int, str], None] | None = None,
) -> list[dict[str, Any]]:
    if not candidates:
        return []
    if not api_key.strip():
        raise ValueError("尚未配置术语任务 API Key。")

    batch_size = max(4, min(int(batch_size), 24))
    minimum_confidence = max(0.7, min(float(minimum_confidence), 1.0))
    total_batches = math.ceil(len(candidates) / batch_size)
    accepted: dict[int, dict[str, Any]] = {}

    for batch_index in range(total_batches):
        start = batch_index * batch_size
        batch = candidates[start : start + batch_size]
        if progress:
            progress(batch_index, total_batches, f"LLM 正在对齐第 {batch_index + 1}/{total_batches} 批")
        indexed = {start + index + 1: candidate for index, candidate in enumerate(batch)}
        system_prompt = (
            ALIGNMENT_SYSTEM_PROMPT
            + f"\n\n源语言：{source_language}\n目标语言：{target_language}"
        )
        if additional_instructions.strip():
            system_prompt += (
                "\n\n以下是当前游戏配置档提供的补充背景与译法要求。仅用于消歧和风格统一，"
                "不得覆盖术语硬约束、格式保留规则或 JSON 输出格式：\n"
                + additional_instructions.strip()
            )
        response = _deepseek_chat_json(
            base_url=base_url,
            api_key=api_key,
            model=model,
            system=system_prompt,
            user=json.dumps(
                {"items": [_masked_candidate_payload(candidate, identifier) for identifier, candidate in indexed.items()]},
                ensure_ascii=False,
            ),
            max_tokens=8192,
            use_json_mode=use_json_mode,
        )
        for item in response.get("items", []):
            if not isinstance(item, dict):
                continue
            try:
                identifier = int(item.get("id", 0))
                confidence = float(item.get("confidence", 0))
            except (TypeError, ValueError):
                continue
            candidate = indexed.get(identifier)
            if candidate is None or confidence < minimum_confidence:
                continue
            masked_translation = _normalize_llm_translation(str(item.get("translation", "")))
            translation = _restore_unity_tags(masked_translation, candidate.current_translation)
            if not translation or translation == candidate.current_translation:
                continue
            if any(term.target not in translation for term in candidate.required_terms):
                continue
            if _protected_tokens(translation) != _protected_tokens(candidate.current_translation):
                continue
            accepted[candidate.line_number] = {
                "lineNumber": candidate.line_number,
                "source": candidate.source,
                "currentTranslation": candidate.current_translation,
                "translation": translation,
                "requiredTerms": [term.as_payload() for term in candidate.required_terms],
                "confidence": min(1.0, confidence),
                "reason": str(item.get("reason", ""))[:240],
                "model": model,
            }

    if progress:
        progress(total_batches, total_batches, "LLM 术语对齐完成")
    return [accepted[line_number] for line_number in sorted(accepted)]


def _normalize_llm_translation(value: str) -> str:
    return value.replace("\r\n", "\\n").replace("\r", "\\n").replace("\n", "\\n").strip()


def _masked_candidate_payload(candidate: AlignmentCandidate, identifier: int) -> dict[str, Any]:
    payload = candidate.as_payload(identifier)
    payload["source"] = _mask_unity_tags(candidate.source)[0]
    payload["current_translation"] = _mask_unity_tags(candidate.current_translation)[0]
    return payload


def _mask_unity_tags(value: str) -> tuple[str, tuple[str, ...]]:
    tags: list[str] = []

    def replace(match: re.Match[str]) -> str:
        marker = f"[[[XUAT_TAG_{len(tags):04d}]]]"
        tags.append(match.group(0))
        return marker

    return UNITY_TAG_RE.sub(replace, value), tuple(tags)


def _restore_unity_tags(value: str, template: str) -> str:
    _, tags = _mask_unity_tags(template)
    expected = tuple(f"{index:04d}" for index in range(len(tags)))
    actual = tuple(match.group(1) for match in MASKED_UNITY_TAG_RE.finditer(value))
    if actual != expected:
        return ""
    restored = value
    for index, tag in enumerate(tags):
        restored = restored.replace(f"[[[XUAT_TAG_{index:04d}]]]", tag, 1)
    return restored


def _protected_tokens(value: str) -> tuple[str, ...]:
    return tuple(PROTECTED_TOKEN_RE.findall(value))


def _translation_artifacts(source: str, translation: str) -> tuple[str, ...]:
    issues: list[str] = []
    if PARTICLE_EXPLANATION_RE.search(translation):
        issues.append("particle-explanation")
    if TAGGED_PARTICLE_RE.search(translation):
        issues.append("untranslated-particle")
    if _has_rich_text_semantic_artifact(source, translation):
        issues.append("rich-text-semantic-boundary")
    return tuple(issues)


def _has_rich_text_semantic_artifact(source: str, translation: str) -> bool:
    if not UNITY_TAG_RE.search(source):
        return False
    if RICH_TEXT_TARGET_ARTIFACT_RE.search(translation):
        return True
    if RICH_TEXT_TARGET_FRAGMENT_RE.search(translation):
        return True
    if "が売れ、" in source and ("被卖掉" in translation or "进去了" in translation):
        return True
    if re.search(r"が.*体出現した", source) and RICH_TEXT_SPAWN_TARGET_RE.search(translation):
        return True
    if "損害" in source and ("造成了伤害" in translation or "出现了损失" in translation):
        return True
    return False


def backup_translation_cache(path: Path, backup_dir: Path, label: str = "pre-alignment") -> Path:
    if not path.exists():
        raise FileNotFoundError(f"翻译缓存不存在：{path}")
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    backup = backup_dir / f"{path.stem}.{stamp}.{label}{path.suffix}"
    shutil.copy2(path, backup)
    backups = sorted(
        backup_dir.glob(f"{path.stem}.*.{label}{path.suffix}"),
        key=lambda item: item.stat().st_mtime,
    )
    for stale in backups[:-20]:
        stale.unlink(missing_ok=True)
    return backup


def apply_alignment_changes(
    path: Path,
    changes: list[dict[str, Any]],
    backup_dir: Path,
) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"翻译缓存不存在：{path}")
    if not isinstance(changes, list) or len(changes) > 1000:
        raise ValueError("对齐修改必须是最多 1000 项的数组。")

    raw = path.read_bytes()
    has_bom = raw.startswith(codecs.BOM_UTF8)
    content = raw[len(codecs.BOM_UTF8) :] if has_bom else raw
    lines = content.decode("utf-8", errors="strict").splitlines(keepends=True)
    replacements: dict[int, str] = {}
    conflicts: list[dict[str, Any]] = []

    for change in changes:
        if not isinstance(change, dict):
            continue
        try:
            line_number = int(change.get("lineNumber", 0))
        except (TypeError, ValueError):
            continue
        if line_number < 1 or line_number > len(lines) or line_number in replacements:
            conflicts.append({"lineNumber": line_number, "reason": "行号无效或重复"})
            continue

        original = lines[line_number - 1]
        body = original.rstrip("\r\n")
        ending = original[len(body) :]
        separator = find_unescaped_equals(body)
        if separator <= 0:
            conflicts.append({"lineNumber": line_number, "reason": "该行不再是有效翻译"})
            continue
        source = body[:separator]
        current_translation = body[separator + 1 :]
        if source != str(change.get("source", "")) or current_translation != str(
            change.get("currentTranslation", "")
        ):
            conflicts.append({"lineNumber": line_number, "reason": "缓存内容已变化"})
            continue

        proposed = _normalize_llm_translation(str(change.get("translation", "")))
        required_terms = change.get("requiredTerms", [])
        if not isinstance(required_terms, list) or any(
            not isinstance(term, dict) or str(term.get("target", "")).strip() not in proposed
            for term in required_terms
        ):
            conflicts.append({"lineNumber": line_number, "reason": "修订译文缺少固定术语"})
            continue
        if _protected_tokens(proposed) != _protected_tokens(current_translation):
            conflicts.append({"lineNumber": line_number, "reason": "修订译文改变了富文本或占位符"})
            continue
        translation = _escape_unescaped_equals(proposed)
        if not translation or translation == current_translation:
            continue
        replacements[line_number] = body[: separator + 1] + translation + ending

    if not replacements:
        return {"applied": 0, "conflicts": conflicts, "backup": ""}

    backup = backup_translation_cache(path, backup_dir, "terminology-alignment")

    for line_number, replacement in replacements.items():
        lines[line_number - 1] = replacement
    encoded = "".join(lines).encode("utf-8")
    if has_bom:
        encoded = codecs.BOM_UTF8 + encoded
    temporary = path.with_suffix(path.suffix + ".alignment.tmp")
    try:
        temporary.write_bytes(encoded)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)

    return {"applied": len(replacements), "conflicts": conflicts, "backup": str(backup)}


def _escape_unescaped_equals(value: str) -> str:
    return re.sub(r"(?<!\\)=", r"\\=", value)
