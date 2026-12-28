"""결재함 읽기와 동의/수정 저장. API(api.py)와 화면(app/streamlit_app.py)이 같이 쓴다.

여러 번의 실행 결과를 합쳐 공고마다 가장 최근 항목 하나를 보여 주고, 사람의 결정은 human_log의 마지막 것을 적용한다.
나라장터는 변경·취소 때 같은 공고번호에 차수를 올린다. 최신 차수만 보여 주되, '지원 검토'였던 공고가 취소되면 따로 알린다.
"""
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .deliver import queue_priority
from .models import HumanDecision, Notice, ReviewItem
from .review_queue import apply_human, suggested_label
LABEL_VALUES = ("지원 검토", "제외", "애매")
from .store import connect, get_notices


class AlreadyDecided(Exception):
    """화면을 본 뒤 다른 사람이 먼저 정했다."""

    def __init__(self, label: str, user: str | None):
        super().__init__(f"이미 {label}(으)로 정해졌습니다")
        self.label, self.user = label, user


@dataclass
class Decided:
    label: str
    user: str | None
    note: str | None
    at: datetime


@dataclass
class Entry:
    notice: Notice
    item: ReviewItem
    cancelled_by: str | None = None  # '지원 검토'였던 이 공고를 취소한 새 차수의 id
    decided_by: str | None = None  # 마지막 결정을 한 사람(로그인 이메일 또는 "api"). 로컬 모드면 None
    decision_id: int | None = None  # 마지막 결정의 human_log.id. 화면이 낡았는지 비교하는 데 쓴다

    @property
    def held(self) -> bool:
        """'보류'는 아직 정하지 않은 것이다: 결재 대기에 남긴다."""
        return self.item.human is not None and self.item.human.label == "애매"

    @property
    def expired(self) -> bool:
        return self.notice.deadline is not None and self.notice.deadline < datetime.now()


def _decisions(conn: sqlite3.Connection) -> dict[str, HumanDecision]:
    rows = conn.execute("SELECT notice_id, action, label, at FROM human_log ORDER BY id")
    return {r[0]: HumanDecision(action=r[1], label=r[2], at=datetime.fromisoformat(r[3])) for r in rows}


# 결정한 사람과 이유. 평가 동결 대상인 store.py의 human_log는 그대로 두고 옆 표에 적는다
_DECIDERS = "CREATE TABLE IF NOT EXISTS decision_users (log_id INTEGER PRIMARY KEY, user TEXT NOT NULL)"
_NOTES = "CREATE TABLE IF NOT EXISTS decision_notes (log_id INTEGER PRIMARY KEY, note TEXT NOT NULL)"


def _deciders(conn: sqlite3.Connection) -> dict[str, tuple[int, str | None]]:
    """공고마다 마지막 결정의 (id, 사람)."""
    conn.execute(_DECIDERS)
    rows = conn.execute("SELECT h.notice_id, h.id, d.user FROM human_log h LEFT JOIN decision_users d ON d.log_id = h.id ORDER BY h.id")
    return {r[0]: (r[1], r[2]) for r in rows}


def history(db: Path, notice_id: str) -> list[Decided]:
    """한 공고의 결정 기록을 오래된 순으로."""
    conn = connect(db)
    try:
        conn.execute(_DECIDERS)
        conn.execute(_NOTES)
        rows = conn.execute("SELECT h.label, u.user, n.note, h.at FROM human_log h LEFT JOIN decision_users u ON u.log_id = h.id "
                            "LEFT JOIN decision_notes n ON n.log_id = h.id WHERE h.notice_id = ? ORDER BY h.id", (notice_id,)).fetchall()
    finally:
        conn.close()
    return [Decided(label, user, note, datetime.fromisoformat(at)) for label, user, note, at in rows]


def _number(notice_id: str) -> str:
    return notice_id.rsplit("-", 1)[0]


def newest_revisions(conn: sqlite3.Connection) -> dict[str, tuple[str, str | None]]:
    """공고번호 -> (가장 높은 차수의 id, 그 차수의 공고종류). 판정한 차수와 취소공고만 센다:
    판정하지 못한 변경공고(마감 지남, 실행 중 예외)가 이전 판정을 밀어내면 공고가 통째로 사라진다."""
    rows = conn.execute("SELECT notice_id, notice_kind FROM notices WHERE notice_kind = '취소공고' "
                        "OR notice_id IN (SELECT notice_id FROM review_items) ORDER BY notice_id")
    return {_number(nid): (nid, kind) for nid, kind in rows}


def is_superseded(notice_id: str, newest: dict[str, tuple[str, str | None]]) -> bool:
    return newest.get(_number(notice_id), (notice_id, None))[0] != notice_id


def _was_support(item: ReviewItem) -> bool:
    if item.human is not None:
        return item.human.label == "지원 검토"
    return item.route == "auto" and item.rule.decision == "pass"


def load_entries(db: Path) -> list[Entry]:
    """운영 DB의 판정 항목(공고번호마다 최신 차수 1개, 취소된 '지원 검토'는 cancelled_by를 달아)을 마감이 빠른 순으로."""
    conn = connect(db)
    try:
        latest: dict[str, str] = {}
        for nid, js in conn.execute("SELECT notice_id, json FROM review_items ORDER BY run_id"):
            latest[nid] = js
        decided = _decisions(conn)
        by = _deciders(conn)
        newest = newest_revisions(conn)
        notices = get_notices(conn, list(latest) + [nid for nid, _ in newest.values()])
    finally:
        conn.close()
    out = []
    cancelled_support: dict[str, Entry] = {}  # 공고번호마다 '지원 검토'였던 가장 높은 차수 하나
    for nid, js in sorted(latest.items()):
        if nid not in notices:
            continue
        item = ReviewItem.model_validate_json(js)
        if nid in decided:
            d = decided[nid]
            item = apply_human(item, d.action, d.label, d.at)
        if not is_superseded(nid, newest):
            decision_id, user = by.get(nid, (None, None))
            out.append(Entry(notices[nid], item, decided_by=user, decision_id=decision_id))
            continue
        new_id, kind = newest[_number(nid)]
        if kind != "취소공고":
            continue
        if _was_support(item):
            url = notices[new_id].detail_url or notices[nid].detail_url  # 알림의 원문은 취소공고를 가리킨다
            old = notices[nid].model_copy(update={"detail_url": url})
            cancelled_support[_number(nid)] = Entry(old, item, cancelled_by=new_id)
        elif item.human is not None:  # 뒤 차수에서 사람이 지원 검토가 아니라고 정했으면 알리지 않는다
            cancelled_support.pop(_number(nid), None)
    out += cancelled_support.values()
    return sorted(out, key=lambda e: (e.notice.deadline is None, e.notice.deadline or datetime.max, e.notice.notice_id))


def pending(entries: list[Entry], *, include_expired: bool = False) -> list[Entry]:
    """사람이 아직 정하지 않은 항목: 결정 전의 결재함 항목과, 어느 화면에서든 보류한 것. Slack 문구와 같은 순서(지원 검토 제안 → 애매 → 호출 실패 → 제외), 그 안에서는 마감순."""
    waiting = [e for e in entries if (e.held or (e.item.route == "queue" and e.item.human is None)) and not e.cancelled_by
               and (include_expired or not e.expired)]
    return sorted(waiting, key=lambda e: queue_priority(e.item))  # entries가 마감순이라 안정 정렬로 유지된다


def cancelled(entries: list[Entry]) -> list[Entry]:
    return [e for e in entries if e.cancelled_by]


_ANNOUNCED = "CREATE TABLE IF NOT EXISTS announced_cancellations (notice_id TEXT PRIMARY KEY)"


def announced(conn: sqlite3.Connection) -> set[str]:
    """Slack 문구에 이미 실은 취소공고 id."""
    conn.execute(_ANNOUNCED)
    return {r[0] for r in conn.execute("SELECT notice_id FROM announced_cancellations")}


def mark_announced(conn: sqlite3.Connection, ids: list[str]) -> None:
    conn.execute(_ANNOUNCED)
    conn.executemany("INSERT OR IGNORE INTO announced_cancellations VALUES (?)", [(i,) for i in ids])
    conn.commit()


ANY: Any = object()  # seen_id를 주지 않음: 비교하지 않고 저장한다(API)


def decide(db: Path, notice_id: str, action: str, label: str | None = None, user: str | None = None,
           note: str | None = None, seen_id: int | None = ANY) -> ReviewItem:
    """동의(agree)는 제안 라벨 그대로, 수정(edit)은 label 필수. 기록은 추가만 한다. 없는 공고는 KeyError.

    seen_id는 화면이 본 마지막 결정(Entry.decision_id)이다. 그 뒤에 다른 결정이 있으면 저장하지 않고 AlreadyDecided."""
    if action not in ("agree", "edit"):
        raise ValueError("action은 agree 또는 edit")
    entry = next((e for e in load_entries(db) if e.notice.notice_id == notice_id), None)
    if entry is None:
        raise KeyError(notice_id)
    if entry.cancelled_by:
        raise ValueError("취소된 공고입니다")
    if action == "agree" and entry.item.llm is not None and not entry.item.llm.ok:
        raise ValueError("AI 판정에 실패한 공고라 동의할 의견이 없습니다. edit으로 라벨을 정하세요")
    if action == "agree":
        label = suggested_label(entry.item)
    elif label not in LABEL_VALUES:
        raise ValueError(f"label은 {', '.join(LABEL_VALUES)} 중 하나")
    at = datetime.now().replace(microsecond=0)
    conn = connect(db)
    try:
        conn.execute(_DECIDERS)
        conn.execute(_NOTES)
        with conn:  # 결정, 결정한 사람, 이유를 함께 남기거나 함께 버린다
            conn.execute("BEGIN IMMEDIATE")  # 비교와 저장 사이에 다른 결정이 끼어들지 못하게
            last = conn.execute("SELECT h.id, h.label, u.user FROM human_log h LEFT JOIN decision_users u ON u.log_id = h.id "
                                "WHERE h.notice_id = ? ORDER BY h.id DESC LIMIT 1", (notice_id,)).fetchone()
            if seen_id is not ANY and (last[0] if last else None) != seen_id:
                raise AlreadyDecided(last[1], last[2]) if last else KeyError(notice_id)
            previous = last[1] if last else suggested_label(entry.item)
            row = conn.execute("INSERT INTO human_log (notice_id, action, label, previous_label, at) VALUES (?,?,?,?,?)",
                               (notice_id, action, label, previous, at.isoformat()))
            if user:
                conn.execute("INSERT INTO decision_users VALUES (?, ?)", (row.lastrowid, user))
            if note and note.strip():
                conn.execute("INSERT INTO decision_notes VALUES (?, ?)", (row.lastrowid, note.strip()))
    finally:
        conn.close()
    return apply_human(entry.item, action, label, at)
