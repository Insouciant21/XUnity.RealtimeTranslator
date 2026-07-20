from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Pattern


BRACKET_PATTERNS = (
    re.compile(r"【([^】]{2,48})】"),
    re.compile(r"『([^』]{2,48})』"),
    re.compile(r"《([^》]{2,48})》"),
    re.compile(r"〈([^〉]{2,48})〉"),
    re.compile(r"〔([^〕]{2,48})〕"),
    re.compile(r"「([^」]{2,48})」"),
    re.compile(r"［([^］]{2,48})］"),
    re.compile(r"（([^）]{2,48})）"),
    re.compile(r"\[([^\]]{2,48})\]"),
)
EXCLUDED_TEXT_RE = re.compile(r"[\n\r<>]|\\[nrt]|[%{}]|^\d+$")
SENTENCE_PUNCTUATION_RE = re.compile(r"[。！？!?、，,：:；;]")
JAPANESE_SCRIPT_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
JAPANESE_PHONETIC_RE = re.compile(r"[\u3040-\u30ff]")
KATAKANA_RE = re.compile(r"[\u30a1-\u30fa\u30fc]{2,48}")
ALL_HIRAGANA_RE = re.compile(r"[\u3040-\u309f]+")
JAPANESE_TOKEN_RE = re.compile(
    r"[\u3400-\u9fff々〆ヵヶ\u30a1-\u30fa\u30fc・]{2,48}"
    r"(?:の[\u3400-\u9fff々〆ヵヶ\u30a1-\u30fa\u30fc・]{2,48}){0,2}"
)
GENERIC_TOKEN_RE = re.compile(
    r"[^\W\d_][\w'’.-]{1,47}(?:\s+[^\W\d_][\w'’.-]{1,47}){0,4}",
    re.UNICODE,
)


@dataclass(frozen=True)
class TerminologyLanguagePolicy:
    name: str
    token_pattern: Pattern[str]
    lexical_pattern: Pattern[str]
    stopwords: frozenset[str]
    suffix_hints: dict[str, tuple[str, ...]]
    reject_pattern: Pattern[str] | None = None
    script_bonus_pattern: Pattern[str] | None = None

    def accepts(self, source: str) -> bool:
        if not (2 <= len(source) <= 48):
            return False
        if not self.lexical_pattern.search(source) or EXCLUDED_TEXT_RE.search(source):
            return False
        if SENTENCE_PUNCTUATION_RE.search(source) or source.startswith(('r:"', 'sr:"')):
            return False
        if _has_outer_wrapper(source) or (self.reject_pattern and self.reject_pattern.fullmatch(source)):
            return False
        return source.casefold() not in self.stopwords

    def category_hints(self, source: str, origin: str) -> set[str]:
        hints: set[str] = set()
        if origin == "bracketed":
            hints.update({"title", "skill", "item", "concept"})
        if self.script_bonus_pattern and self.script_bonus_pattern.search(source):
            hints.update({"character", "place", "item", "skill"})
        folded = source.casefold()
        for category, suffixes in self.suffix_hints.items():
            if any(folded.endswith(suffix.casefold()) for suffix in suffixes):
                hints.add(category)
        if not hints:
            hints.add("other")
        return hints

    def score_bonus(self, source: str) -> float:
        if self.script_bonus_pattern and self.script_bonus_pattern.search(source):
            return 4.0
        words = source.split()
        if self.name == "generic" and words and all(word[:1].isupper() for word in words):
            return 2.0
        return 0.0


JAPANESE_POLICY = TerminologyLanguagePolicy(
    name="ja",
    token_pattern=JAPANESE_TOKEN_RE,
    lexical_pattern=JAPANESE_SCRIPT_RE,
    stopwords=frozenset({"する", "した", "して", "です", "これ", "それ", "ここ"}),
    reject_pattern=ALL_HIRAGANA_RE,
    script_bonus_pattern=KATAKANA_RE,
    suffix_hints={
        "character": ("姫", "王", "騎士", "勇者", "魔女", "射手", "店員"),
        "place": ("国", "都", "村", "里", "森", "島", "城", "館", "教会", "部屋", "ルーム"),
        "item": ("剣", "刀", "槍", "薬", "石", "鍵", "素材", "装備", "ポーション"),
        "organization": ("団", "軍", "会", "組", "商会", "教団", "族"),
        "title": ("任務", "依頼", "職", "称号", "ミッション"),
        "skill": ("技", "術", "魔法", "能力", "攻撃", "スキル", "チャージ"),
        "concept": ("属性", "ポイント", "EXP", "好感度", "戦力", "資源"),
    },
)

GENERIC_POLICY = TerminologyLanguagePolicy(
    name="generic",
    token_pattern=GENERIC_TOKEN_RE,
    lexical_pattern=re.compile(r"[^\W\d_]", re.UNICODE),
    stopwords=frozenset(
        {
            "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in",
            "is", "it", "of", "on", "or", "that", "the", "this", "to", "was", "with",
        }
    ),
    suffix_hints={
        "place": (" kingdom", " city", " village", " forest", " island", " castle", " inn", " church", " dungeon"),
        "item": (" sword", " blade", " spear", " potion", " key", " armor", " material"),
        "organization": (" guild", " army", " order", " clan", " company", " tribe"),
        "title": (" quest", " mission", " class", " rank", " title"),
        "skill": (" spell", " magic", " attack", " skill", " charge"),
        "concept": (" affinity", " power", " resource", " experience"),
    },
)


def resolve_language_policy(
    source_language: str = "auto",
    requested_policy: str = "auto",
    sample: str = "",
) -> TerminologyLanguagePolicy:
    requested = str(requested_policy or "auto").strip().casefold().replace("_", "-")
    if requested in {"ja", "jp", "japanese"}:
        return JAPANESE_POLICY
    if requested in {"generic", "universal"}:
        return GENERIC_POLICY
    if requested != "auto":
        raise ValueError(f"不支持的术语语言策略：{requested_policy}")

    language = str(source_language or "auto").strip().casefold().replace("_", "-")
    if language in {"ja", "jp", "japanese"}:
        return JAPANESE_POLICY
    if language not in {"", "auto"}:
        return GENERIC_POLICY
    return JAPANESE_POLICY if JAPANESE_PHONETIC_RE.search(sample) else GENERIC_POLICY


def _has_outer_wrapper(value: str) -> bool:
    return any(
        value.startswith(left) and value.endswith(right)
        for left, right in (
            ("【", "】"),
            ("『", "』"),
            ("《", "》"),
            ("〈", "〉"),
            ("〔", "〕"),
            ("「", "」"),
            ("［", "］"),
            ("（", "）"),
            ("[", "]"),
            ('"', '"'),
            ("'", "'"),
        )
    )
