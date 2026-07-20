from __future__ import annotations

from typing import Any


def is_semantic_embedding(container: str, embedded: str) -> bool:
    """Return whether embedded is a standalone semantic part of container."""
    if not container or not embedded or container == embedded:
        return False
    start = container.find(embedded)
    while start >= 0:
        end = start + len(embedded)
        left_boundary = start == 0 or _script_group(container[start - 1]) != _script_group(embedded[0])
        right_boundary = end == len(container) or _script_group(container[end]) != _script_group(embedded[-1])
        if left_boundary and right_boundary:
            return True
        start = container.find(embedded, start + 1)
    return False


def find_term_consistency_issues(terms: list[dict[str, Any]]) -> list[dict[str, str]]:
    enabled = [
        {
            "source": str(item.get("source", "")).strip(),
            "target": str(item.get("target", "")).strip(),
        }
        for item in terms
        if item.get("enabled", True)
        and str(item.get("source", "")).strip()
        and str(item.get("target", "")).strip()
    ]
    issues: list[dict[str, str]] = []
    for container in enabled:
        for embedded in enabled:
            if not is_semantic_embedding(container["source"], embedded["source"]):
                continue
            if embedded["target"] in container["target"]:
                continue
            issues.append(
                {
                    "containerSource": container["source"],
                    "containerTarget": container["target"],
                    "embeddedSource": embedded["source"],
                    "embeddedTarget": embedded["target"],
                }
            )
    return issues


def _script_group(char: str) -> str:
    code = ord(char)
    if 0x30A0 <= code <= 0x30FF:
        return "katakana"
    if 0x3040 <= code <= 0x309F:
        return "hiragana"
    if 0x3400 <= code <= 0x9FFF:
        return "kanji"
    if char.isalnum():
        return "latin"
    return "separator"
