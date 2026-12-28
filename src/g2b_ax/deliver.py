"""전달: "오늘의 결재함" Slack 문구, Slack 웹훅 전송, CSV 내보내기.

Slack은 알림(밀어 주기)용이다. 웹훅은 보내기만 되고 버튼 응답을 받지 못하므로 동의/수정은 화면에서 한다.
웹훅 주소는 비밀이라 로그·오류 메시지에 쓰지 않는다.
"""
import csv
import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from .eligibility import short_list
from .models import DailyDigest, Notice, ReviewItem
from .review_queue import final_label, suggested_label

MAX_CHARS = 3500       # Slack 문구 길이 상한(보수적으로 잡음, 공식 한도는 확인 필요)
MAX_AUTO, MAX_QUEUE = 10, 15
MAX_CANCELLED = 5
SUMMARY_CHARS = 110   # 요약 한 줄 길이 상한
AUTO_BUDGET = 1500    # 자동 지원 검토 목록이 쓸 수 있는 글자 수
CSV_COLUMNS = ["공고번호", "제목", "기관", "추정가격(원)", "입찰마감", "경로", "라벨", "규칙", "LLM", "근거", "근거 검증",
               "참가 가능 지역", "필요한 면허", "원문 링크", "사람 결정"]


class SlackError(Exception):
    pass


def _esc(t: str) -> str:
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def fmt_krw(n: int | None) -> str:
    if n is None:
        return "금액 미기재"
    if n >= 10**8:
        eok, man = divmod(n, 10**8)
        man //= 10**4
        return f"{eok}억 {man:,}만원" if man else f"{eok}억원"
    if n >= 10**4:
        return f"{n // 10**4:,}만원"
    return f"{n:,}원"


def fmt_deadline(d: datetime | None) -> str:
    return d.strftime("마감 %m/%d %H:%M") if d else "마감 미기재"


def _sort_key(n: Notice):
    return (n.deadline is None, n.deadline or datetime.max, n.notice_id)


def queue_priority(item: ReviewItem) -> int:
    """사람이 먼저 봐야 하는 순서: 지원 검토 제안(근거 불확실) → 애매 → 호출 실패 → LLM 제외."""
    l = item.llm
    if l is None or not l.ok:
        return 2
    return {"지원 검토": 0, "애매": 1, "제외": 3}[l.label]


def _head(n: Notice) -> str:
    link = f" · <{n.detail_url}|원문>" if n.detail_url else ""
    return f"• *{_esc(n.title)}* — {_esc(n.agency or '기관 미기재')} · {fmt_krw(n.estimated_price)} · {fmt_deadline(n.deadline)}{link}"


def _evidence_text(item: ReviewItem) -> str:
    if item.evidence is None:
        return ""
    return "근거 확인됨" if item.evidence.status == "verified" else "근거 확인 불가"


def _queue_lines(item: ReviewItem, n: Notice) -> list[str]:
    rule = "통과" if item.rule.decision == "pass" else "제외"
    if "check:region" in item.rule.reasons:
        rule = "지역 확인 필요"
    if item.llm is None:
        llm = "호출 안 함"
    elif not item.llm.ok:
        llm = f"호출 실패({item.llm.error})"
    else:
        llm = item.llm.label
    lines = [_head(n), f"   규칙 {rule} / LLM {llm} / {_evidence_text(item)}".rstrip(" /")]
    if item.llm and item.llm.ok and item.llm.label != "제외":  # LLM 제외 건은 설명 줄을 생략해 짧게
        # 인용 문구는 제목의 반복인 경우가 많아 정보가 적다. LLM의 짧은 요약을 보여 주고, 없으면 인용으로 대체한다
        text = item.llm.summary.strip() or (item.llm.reasons[0].quote if item.llm.reasons else "")
        if text:
            lines.append(f"   {_esc(text[:SUMMARY_CHARS])}{'…' if len(text) > SUMMARY_CHARS else ''}")
    return lines


def build_digest(run_id: str, ran_at: datetime, fetched: int, items: list[ReviewItem], notices: dict[str, Notice],
                 errors: list[str] | None = None, stale_from: datetime | None = None, expired: int = 0, cancelled: list[Notice] | None = None, more_cancelled: int = 0,
                 screen_url: str = "") -> DailyDigest:
    errors = list(errors or [])
    excluded = sum(1 for i in items if i.route == "auto" and i.rule.decision == "exclude")
    auto_ok = sorted((i for i in items if i.route == "auto" and i.rule.decision == "pass"), key=lambda i: _sort_key(notices[i.notice_id]))
    queue = sorted((i for i in items if i.route == "queue"),
                   key=lambda i: (queue_priority(i), _sort_key(notices[i.notice_id])))
    lines = [f"*오늘의 결재함* — {ran_at:%Y-%m-%d %H:%M}",
             f"수집 {fetched}건 · 규칙 제외 {excluded} · 자동 지원 검토 {len(auto_ok)} · 결재함 {len(queue)}"
             + (f" · 마감 지남 {expired}" if expired else "")
             + (f" · <{screen_url}|결재함 열기>" if screen_url else "")]
    if stale_from:
        lines.append(f"_실시간 아님: 이번 수집이 실패해 {stale_from:%m/%d %H:%M} 실행 결과를 보여 줍니다._")
    for e in errors:
        lines.append(f":warning: {_esc(e)}")
    if not items:
        lines.append("새로 처리할 공고가 없습니다.")
    before_cancelled = len("\n".join(lines))
    if cancelled:
        lines += ["", f"*:no_entry: 취소됨: 지원 검토였던 공고 {len(cancelled) + more_cancelled}건*"]
        lines += [_head(n) for n in cancelled]
        if more_cancelled:
            lines.append(f"…외 {more_cancelled}건")
    # 글자 예산: 자동 지원 검토는 AUTO_BUDGET까지만 쓰고, 나머지는 결재함이 쓴다(링크가 길어서 한 섹션이 다 쓰지 않게)
    used = len("\n".join(lines))
    cancelled_size = used - before_cancelled
    for title, group, cap, budget, is_queue in [
            ("자동 지원 검토", auto_ok, MAX_AUTO, AUTO_BUDGET, False),
            ("결재함 (사람 확인 필요)", queue, MAX_QUEUE, MAX_CHARS - AUTO_BUDGET, True)]:
        if not group:
            continue
        budget = min(budget, MAX_CHARS - used) if is_queue else budget - cancelled_size
        section = ["", f"*{title} {len(group)}건*"]
        size, shown = len("\n".join(section)) + 60, 0  # 60: 아래 "외 N건" 안내 줄 여유
        for item in group[:cap]:
            n = notices[item.notice_id]
            entry = _queue_lines(item, n) if is_queue else [_head(n)]
            if size + len("\n".join(entry)) + 1 > budget and shown > 0:
                break
            section += entry
            size += len("\n".join(entry)) + 1
            shown += 1
        if len(group) > shown:
            section.append(f"…외 {len(group) - shown}건")
        lines += section
        used = len("\n".join(lines))
    text = "\n".join(lines)
    if len(text) > MAX_CHARS:  # 그래도 넘으면(첫 항목이 너무 긴 경우) 뒤에서부터 줄을 잘라 낸다
        text = text[:MAX_CHARS].rsplit("\n", 1)[0] + "\n…길이 제한으로 일부 생략했습니다."
    return DailyDigest(run_id=run_id, ran_at=ran_at, fetched=fetched, auto_count=len(auto_ok), queue_items=queue,
                       errors=errors, slack_text=text)


def export_csv(items: list[ReviewItem], notices: dict[str, Notice], path: Path, only: str = "support") -> int:
    """CSV로 저장한다. only="support": '지원 검토'(자동, 또는 결재함에서 사람이 정했거나 LLM이 제안한 것),
    only="queue": 결재함 전체(사람이 확인할 공고, 라벨 칸은 LLM이 제안한 라벨)."""
    rows = []
    for i in items:
        label = final_label(i) if i.route == "auto" or i.human else suggested_label(i)
        if only == "queue":
            if i.route != "queue":
                continue
        elif label != "지원 검토":
            continue
        n = notices[i.notice_id]
        ev = i.evidence.status if i.evidence else ""
        reason = i.llm.reasons[0].quote if i.llm and i.llm.reasons else ""
        rows.append([n.notice_id, n.title, n.agency, n.estimated_price,
                     n.deadline.isoformat(sep=" ") if n.deadline else "", "자동" if i.route == "auto" else "결재함", label,
                     "지역 확인 필요" if "check:region" in i.rule.reasons else i.rule.decision, i.llm.label if i.llm else "", reason, ev,
                     short_list(n.allowed_regions), ", ".join(n.license_names), n.detail_url,
                     f"{i.human.action}:{i.human.label}" if i.human else ""])
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("w", encoding="utf-8-sig", newline="") as f:  # BOM: 엑셀에서 한글이 깨지지 않게
        w = csv.writer(f)
        w.writerow(CSV_COLUMNS)
        w.writerows(rows)
    return len(rows)


def post_slack(webhook_url: str, text: str, *, retries: int = 3, backoff: float = 2.0, timeout: float = 30,
               opener: Callable | None = None, sleep: Callable[[float], None] = time.sleep) -> None:
    """Slack 수신 웹훅으로 보낸다. 429·5xx·네트워크 오류는 백오프로 다시 시도하고, 끝내 실패하면 SlackError."""
    opener = opener or (lambda req, t: urllib.request.urlopen(req, timeout=t))
    req = urllib.request.Request(webhook_url, data=json.dumps({"text": text}).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    error = "알 수 없는 오류"
    for attempt in range(retries + 1):
        if attempt:
            sleep(backoff * 2 ** (attempt - 1))
        try:
            with opener(req, timeout) as resp:
                if resp.status == 200:
                    return
                error = f"HTTP {resp.status}"
        except urllib.error.HTTPError as e:
            error = f"HTTP {e.code}"
            if e.code not in (429, 500, 502, 503, 504):
                break
        except OSError as e:
            error = type(e).__name__
    raise SlackError(f"Slack 전송 실패: {error}")  # 웹훅 주소는 메시지에 넣지 않는다
