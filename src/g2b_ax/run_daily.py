"""하루치 실행: 수집 → 규칙 → LLM → 근거 검증 → 분류 → "오늘의 결재함" 문구·CSV → (선택) Slack 전송.

  python -m g2b_ax.run_daily [--no-slack] [--max-llm 300] [--since-hours N]

이전 실행 시각 이후의 공고만 받는다(처음에는 최근 24시간). 이미 처리한 공고는 다시 판정하지 않는다.
n8n은 이 명령(또는 /run-daily API)을 08:30에 호출하기만 한다. 판단 로직은 모두 여기 Python에 있다.
"""
import argparse
import os
import re
import sqlite3
import sys
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from . import inbox, ops_log
from .backup import backup_db
from .collector import CollectError, fetch_all
from .config import SERVC_OPERATION, Settings
from . import eligibility
from .deliver import MAX_CANCELLED, SlackError, build_digest, export_csv, post_slack
from .llm import Judge, LlmCache, gemini_transport
from .models import LlmJudgement, Notice, ReviewItem, RuleResult
from .normalize import normalize
from .review_queue import process_notice
from .company import load_company
from .store import (connect, existing_ids, get_notices, last_run, load_review_items, save_review_items, save_run,
                    upsert)

OVERLAP = timedelta(minutes=30)   # 이전 실행과 겹치게 받아 놓치지 않는다(중복은 id로 거른다)
MAX_RANGE = timedelta(days=6, hours=23)  # 나라장터는 7일 미만 범위만 허용(07 입력범위값 초과)


class CappedJudge:
    """호출 상한을 넘으면 LLM을 부르지 않고 "애매(호출 상한)"으로 사람에게 넘긴다(비용 보호)."""

    def __init__(self, judge: Judge, cap: int):
        self.judge_, self.cap, self.used = judge, cap, 0

    def judge(self, notice, profile):  # Judger 프로토콜
        if self.used >= self.cap:
            return LlmJudgement(label="애매", ok=False, error="호출 상한 도달", model=getattr(self.judge_, "model", ""),
                                prompt_version=getattr(self.judge_, "prompt_version", ""))
        self.used += 1
        return self.judge_.judge(notice, profile)


def _screen_url() -> str:
    """Slack 문구에 넣을 결재함 주소(.env의 SCREEN_URL). https 주소가 아니거나 링크를 깨뜨릴 글자가 있으면 넣지 않는다."""
    url = os.environ.get("SCREEN_URL", "").strip()
    return url if re.fullmatch(r"https://[^\s<>|]+", url) else ""


def run_daily(s: Settings, *, collect: Callable[[datetime, datetime], list[dict]], judge, post: Callable[[str, str], None] | None,
              now: datetime, since: datetime | None = None, export_dir: Path | None = None,
              limits: eligibility.Limits | None = None) -> dict:
    """수집과 판정을 한 번 돌리고 결과 요약을 돌려준다. collect/judge/post는 주입(테스트에서 가짜로 바꾼다)."""
    log = ops_log.setup(s.data_dir, [s.g2b_key, s.slack_webhook, os.environ.get("GEMINI_API_KEY", ""),
                                     os.environ.get("API_TOKEN", "")])
    started = time.monotonic()
    log.info("실행 시작")
    try:
        res = _run(s, collect=collect, judge=judge, post=post, now=now, since=since, export_dir=export_dir, limits=limits)
    except Exception:
        log.exception("실행 중단")
        raise
    for e in res["errors"]:
        log.warning(e)
    log.info("실행 끝 run_id=%s 수집=%d 처리=%d 마감지남=%d slack=%s 오류=%d %.1f초", res["run_id"], res["fetched"], res["new"],
             res["expired"], res["slack"].split(":")[0], len(res["errors"]), time.monotonic() - started)
    return res


def _run(s: Settings, *, collect, judge, post, now: datetime, since: datetime | None, export_dir: Path | None,
         limits: eligibility.Limits | None) -> dict:
    profile, rules = load_company(s.data_dir)  # 수집 전에 읽는다: 파일이 깨졌으면 아무것도 받지 않고 알린다
    errors: list[str] = []
    try:
        backup_db(s.data_dir / "ops.db", s.data_dir / "backups", now)  # 이번 실행이 바꾸기 전 상태
    except (OSError, sqlite3.Error) as e:  # 백업이 안 돼도 오늘 결재함은 보낸다
        errors.append(f"백업 실패: {type(e).__name__}: {e}")
    ops = connect(s.data_dir / "ops.db")
    prev = last_run(ops)
    begin = since or (datetime.fromisoformat(prev["range_end"]) - OVERLAP if prev else now - timedelta(hours=24))
    begin = max(begin, now - MAX_RANGE)
    run_id = now.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    stale_from = None
    notices: dict[str, Notice] = {}
    items: list[ReviewItem] = []
    fetched = 0
    collected = False
    expired = 0

    try:
        raws = collect(begin, now)
        fetched = len(raws)
        collected = True
        got = [normalize(r, "ops") for r in raws]
        if limits is not None:
            try:
                got = eligibility.attach(got, *limits(*eligibility.fetch_window(begin, now, MAX_RANGE)))
            except CollectError as e:  # 제한을 모르는 채 전결하지 않는다
                got = [n.model_copy(update={"region_unknown": True}) for n in got]
                errors.append(f"지역·면허 조회 실패(결재함에서 지역 확인 필요): {e}")
        known = existing_ids(ops)
        new_all = [n for n in got if n.notice_id not in known]
        # 운영 전용 사전 필터: 이미 마감된 공고는 지원할 수 없으므로 판정하지 않는다(평가용 규칙 v1은 마감을 보지 않는다)
        expired = sum(1 for n in new_all if n.deadline is not None and n.deadline < now)
        new = [n for n in new_all if not (n.deadline is not None and n.deadline < now)]
        notices = {n.notice_id: n for n in new}
        broken = 0
        for n in new:
            try:
                items.append(process_notice(n, profile, rules, judge))
            except Exception as e:  # 공고 하나의 오류로 실행 전체를 잃지 않는다: 그 공고는 사람에게 넘긴다
                broken += 1
                items.append(ReviewItem(notice_id=n.notice_id, rule=RuleResult(decision="pass", reasons=["error"]),
                                        llm=LlmJudgement(label="애매", ok=False, error=f"판정 오류 {type(e).__name__}"),
                                        route="queue"))
        if broken:
            errors.append(f"판정 오류 {broken}건(결재함으로 보냄)")
        save_review_items(ops, run_id, items)
        upsert(ops, got)  # 판정을 저장한 뒤에 '본 공고'로 적는다: 중간에 죽으면 다음 실행에서 다시 받아 판정한다
        failed = sum(1 for i in items if i.llm is not None and not i.llm.ok) - broken
        if failed:
            errors.append(f"LLM 호출 실패 {failed}건(결재함으로 보냄)")
    except CollectError as e:
        errors.append(f"수집 실패: {e}")
        if prev:  # 저장본으로 대체하고 "실시간 아님"을 표기한다
            # 직전 실행의 공고를, 공고마다 가장 최근 판정(지역 보정 포함)으로 보여 준다
            latest = {e.notice.notice_id: e.item for e in inbox.load_entries(s.data_dir / "ops.db")}
            items = [latest.get(i.notice_id, i) for i in load_review_items(ops, prev["run_id"])]
            notices = get_notices(ops, [i.notice_id for i in items])
            stale_from = datetime.fromisoformat(prev["ran_at"])

    # 새 차수가 나온 공고는 문구와 CSV에서 빼고, '지원 검토'를 취소한 공고는 전달될 때까지 알린다
    newest = inbox.newest_revisions(ops)
    shown = [i for i in items if not inbox.is_superseded(i.notice_id, newest)]
    told = inbox.announced(ops)
    pending_off = [e for e in inbox.cancelled(inbox.load_entries(s.data_dir / "ops.db")) if e.cancelled_by not in told]
    more_cancelled = max(len(pending_off) - MAX_CANCELLED, 0)
    pending_off = pending_off[:MAX_CANCELLED]  # 문구에 실은 것만 알림 완료로 적고 나머지는 다음 실행에서 알린다
    called_off = [e.notice for e in pending_off]
    digest = build_digest(run_id, now, fetched, shown, notices, errors, stale_from, expired, called_off, more_cancelled,
                          screen_url=_screen_url())
    csv_path, csv_rows = None, 0
    if export_dir is not None and shown:
        csv_path = Path(export_dir) / f"digest_{now:%Y%m%d_%H%M}.csv"
        csv_rows = export_csv(shown, notices, csv_path)
        export_csv(shown, notices, Path(export_dir) / f"queue_{now:%Y%m%d_%H%M}.csv", only="queue")
    slack = "건너뜀"
    if post is not None and s.slack_webhook:
        try:
            post(s.slack_webhook, digest.slack_text)
            slack = "전송함"
        except SlackError as e:
            slack = f"실패: {e}"
            errors.append(str(e))
    # API 경로(post 없음)는 n8n이 보내므로 전달 여부를 알 수 없어 실행이 끝나면 적는다
    if not slack.startswith("실패"):
        inbox.mark_announced(ops, [e.cancelled_by for e in pending_off])
    if collected:  # 수집에 성공한 실행만 기록한다: 실패한 실행이 다음 시작 시각이나 저장본 대체를 망치지 않게
        save_run(ops, run_id, now.isoformat(), begin.isoformat(), now.isoformat(), fetched, len(items), errors)
    ops.close()
    return {"run_id": run_id, "digest": digest, "fetched": fetched, "new": len(items), "expired": expired, "csv": csv_path, "csv_rows": csv_rows,
            "slack": slack, "errors": errors}


def run_from_settings(s: Settings, *, now: datetime, since: datetime | None, max_llm: int, send_slack: bool) -> dict:
    """실제 수집기·Gemini·Slack을 연결해 run_daily를 돌린다(명령줄과 API가 같이 쓴다)."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    judge = CappedJudge(Judge(s.gemini_model, s.temperature, gemini_transport(key),
                              cache=LlmCache(s.data_dir / "llm_cache_ops.db")), max_llm)
    def limits(b, e):
        return tuple(list(fetch_all(s.base_url, op, s.g2b_key, b, e))
                     for op in (eligibility.REGION_OP, eligibility.LICENSE_OP))

    res = run_daily(
        s, collect=lambda b, e: list(fetch_all(s.base_url, SERVC_OPERATION, s.g2b_key, b, e)),
        judge=judge, post=post_slack if send_slack else None, now=now, since=since, export_dir=s.data_dir / "exports", limits=limits)
    res["llm_calls"] = judge.used
    return res


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-slack", action="store_true", help="Slack으로 보내지 않고 문구만 출력")
    ap.add_argument("--max-llm", type=int, default=300, help="한 번에 부르는 LLM 호출 상한(비용 보호)")
    ap.add_argument("--since-hours", type=float, help="이전 실행 대신 최근 N시간을 받는다")
    a = ap.parse_args()
    s = Settings.load()
    if not s.g2b_key:
        print("G2B_SERVICE_KEY 없음", file=sys.stderr)
        return 1
    if not os.environ.get("GEMINI_API_KEY", "").strip():
        print("GEMINI_API_KEY 없음", file=sys.stderr)
        return 1
    now = datetime.now().replace(microsecond=0)
    res = run_from_settings(s, now=now, since=now - timedelta(hours=a.since_hours) if a.since_hours else None,
                            max_llm=a.max_llm, send_slack=not a.no_slack)
    print(res["digest"].slack_text)
    print(f"\n[실행 {res['run_id']}] 수집 {res['fetched']}건, 처리 {res['new']}건, LLM 호출 {res['llm_calls']}건, "
          f"CSV {res['csv_rows']}건({res['csv']}), Slack {res['slack']}")
    return 1 if any(e.startswith("Slack") or e.startswith("수집") for e in res["errors"]) else 0


if __name__ == "__main__":
    sys.exit(main())
