"""按稿件中的同一句归并两端意见。作者裁决仅在原文、依据和适用章都满足时折叠。"""
from dataclasses import dataclass
from hashlib import sha256
import json
import re

STATES = ("待改", "已改", "有意安排")
MAX_QUOTE = 200
_PREFIX = re.compile(r"^(?:[-*•]\s+|\d+[、.．)）]\s*|[（(]\d+[）)]\s*)?(?:原句[：:]\s*)?")
_PAIRS = {"「": "」", "“": "”", '"': '"', "『": "』"}
_STOPS = "。！？!?；;\n"


def digest(*items) -> str:
    data = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
    return sha256(data.encode("utf-8")).hexdigest()


def _sentence(text, line):
    """只取行首短引，避免把意见中提到的其他台词当作定位。"""
    stripped = _PREFIX.sub("", line, count=1).lstrip()
    close = _PAIRS.get(stripped[:1])
    if not close:
        return ""
    quote, end, _ = stripped[1:].partition(close)
    if not end or not quote.strip() or len(quote) > MAX_QUOTE:
        return ""
    start = text.find(quote)
    if start < 0 or start != text.rfind(quote):
        return ""
    left, right = start, start + len(quote)
    while left and text[left - 1] not in _STOPS and right - left < MAX_QUOTE:
        left -= 1
    while right < len(text) and text[right - 1] not in _STOPS and right - left < MAX_QUOTE:
        right += 1
    # 长段无标点时保留唯一短引，不把相邻两个问题误合并。
    if right - left >= MAX_QUOTE:
        return quote
    return text[left:right].strip()


@dataclass(frozen=True)
class Issue:
    quote: str
    claude: tuple[str, ...]
    codex: tuple[str, ...]

    def evidence(self, basis):
        return digest(basis, sorted(self.claude), sorted(self.codex))


def group(text: str, claude: str, codex: str, *, chapter_text=None) -> list[Issue]:
    """同端完全重复的意见只保留一次。无法定位的行各自显示，不自动裁决。"""
    groups = {}
    for n, source in enumerate((claude, codex)):
        for line in source.splitlines():
            line = line.strip()
            if not line:
                continue
            quote = _sentence(text, line)
            if quote and chapter_text is not None:
                # 两处相同台词分别被单选时，不能把一处的裁决套到另一处。
                pos = chapter_text.find(quote)
                if pos < 0 or pos != chapter_text.rfind(quote):
                    quote = ""
            key = quote or len(groups)
            comments = groups.setdefault(key, [[], []])[n]
            if line not in comments:
                comments.append(line)
    return [Issue(key if isinstance(key, str) else "", tuple(a), tuple(b))
            for key, (a, b) in groups.items()]


@dataclass(frozen=True)
class Decision:
    chapter_id: str
    chapter: int
    through: int
    quote: str
    original: str
    evidence: str
    state: str

    def __post_init__(self):
        if (type(self.chapter) is not int or type(self.through) is not int
                or not 1 <= self.chapter <= self.through <= 999999
                or self.state not in STATES or not isinstance(self.quote, str)
                or not self.quote.strip() or len(self.quote) > MAX_QUOTE
                or not all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v)
                           for v in (self.chapter_id, self.original, self.evidence))):
            raise ValueError("裁决内容或适用章无效。")

    def check(self, chapter, as_of, original, evidence):
        if self.chapter != chapter:
            return "章号变化"
        if self.original != original:
            return "原文或选段变化"
        if self.evidence != evidence:
            return "意见或依据变化"
        if not self.chapter <= as_of <= self.through:
            return "超出适用章"
        return self.state
