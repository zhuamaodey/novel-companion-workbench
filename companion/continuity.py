"""作者确认的知情与伏笔事件。只按生效章回放，保存时间不决定章序。"""
from dataclasses import dataclass, field
from hashlib import sha256
import re

from .chapter_tools import work_id
from .history import Snapshot, read_snapshot, scan

MAX_CHAPTER = 999999
MAX_QUOTE = 120
ACTIONS = ("已推进", "延后三章", "确认回收")


@dataclass(frozen=True)
class Event:
    topic: str
    chapter: int
    kind: str
    who: str = ""
    due: int = 0
    version: str = ""
    stamp: str = ""
    quote: str = ""

    def __post_init__(self):
        if (not all(isinstance(v, str) for v in
                    (self.topic, self.who, self.version, self.stamp, self.quote))
                or not 1 <= len(self.topic.strip()) <= 80 or len(self.who) > 40
                or type(self.chapter) is not int or not 1 <= self.chapter <= MAX_CHAPTER
                or type(self.due) is not int):
            raise ValueError("请核对章号、情报名称（最多 80 字）和知情人（每位最多 40 字）。")
        if self.kind in ("知情", "埋设"):
            if (not self.quote.strip() or len(self.quote) > MAX_QUOTE
                    or not self.version or not self.stamp):
                raise ValueError("知情和埋设记录均需标注来源短引。")
            if self.kind == "知情" and self.who.strip() and not self.due:
                return
            if self.kind == "埋设" and not self.who and self.chapter <= self.due <= MAX_CHAPTER:
                return
        elif self.kind in ACTIONS and not any((self.who, self.due, self.version, self.stamp, self.quote)):
            return
        raise ValueError("记录无效，请核对知情人或预计回收章，回收不能早于埋设。")


@dataclass
class Topic:
    events: list[Event] = field(default_factory=list)
    known: dict[str, int] = field(default_factory=dict)
    planted: int = 0
    advanced: int = 0
    due: int = 0
    paid: int = 0

    def apply(self, event: Event):
        if event.kind == "知情":
            self.known.setdefault(event.who, event.chapter)
        elif event.kind == "埋设":
            if self.planted:
                raise ValueError("这条情报已有伏笔。补记知情时请留空预计回收章。")
            self.planted, self.due = event.chapter, event.due
        elif not self.planted or self.paid:
            raise ValueError("请核对埋设、推进和回收顺序。删除埋设前请先删除相关操作。")
        elif event.kind == "已推进":
            self.advanced = event.chapter
        elif event.kind == "延后三章":
            self.due += 3
            if self.due > MAX_CHAPTER:
                raise ValueError("延后超出可记录章号。")
        elif event.kind == "确认回收":
            self.paid = event.chapter
        self.events.append(event)

    def state(self, at: int) -> str:
        if self.paid:
            return "已回收"
        if not self.due:
            return "情报"
        if self.due < at:
            return f"逾期 {at - self.due} 章"
        return "本章到期" if self.due == at else "未到期"


def as_of(events: list[Event], at: int) -> dict[str, Topic]:
    topics = {}
    seen = set()
    for event in sorted((e for e in events if e.chapter <= at), key=lambda e: e.chapter):
        if event in seen:
            raise ValueError("这一章已记过相同内容。")
        seen.add(event)
        topics.setdefault(event.topic, Topic()).apply(event)
    return topics


def _version(snap: Snapshot) -> str:
    # 用版本标识回查，不把历史路径、章节名和完整稿件存入记录。
    key = (snap.chapter_id, snap.timestamp.isoformat(), snap.title, snap._state)
    return sha256(repr(key).encode("utf-8")).hexdigest()


def record(snap: Snapshot, chapter: int, topic: str, who: str, due: int, quote: str) -> list[Event]:
    names = [n.strip() for n in re.split(r"[,，、]", who) if n.strip()]
    if not names and not due:
        raise ValueError("请填写知情人或预计回收章。")
    quote = quote.strip()
    if not 1 <= len(quote) <= MAX_QUOTE:
        raise ValueError(f"请在原文中选取 1 至 {MAX_QUOTE} 字的短引。")
    text = read_snapshot(snap)
    if quote not in text or text.find(quote) != text.rfind(quote):
        raise ValueError("短引在该章未唯一匹配，请重新选取并带上前后文。")
    fields = dict(topic=topic.strip(), chapter=chapter, version=_version(snap),
                  stamp=f"{snap.timestamp:%Y-%m-%d %H:%M:%S}", quote=quote)
    events = [Event(**fields, kind="知情", who=n) for n in names]
    if due:
        events.append(Event(**fields, kind="埋设", due=due))
    return events


def recall(root, book: str, event: Event) -> str:
    for snap in scan(root):
        if work_id(snap) == book and _version(snap) == event.version:
            return read_snapshot(snap)
    raise ValueError("来源版本已变动或移除。请核对所存短引，不会改跳其他版本。")
