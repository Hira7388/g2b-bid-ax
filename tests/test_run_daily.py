from datetime import datetime, timedelta
from pathlib import Path

import pytest

from g2b_ax import inbox
from g2b_ax.collector import CollectError
from g2b_ax.config import Settings
from g2b_ax.deliver import SlackError
from g2b_ax.models import LlmJudgement, Reason, ReviewItem, RuleResult
from g2b_ax.run_daily import CappedJudge, run_daily
from g2b_ax.store import connect, count, save_review_items

NOW = datetime(2026, 12, 23, 8, 30)


def raw(i, title="가상시 포털 시스템 구축 용역", price="100000000", cls="ICT 서비스", kind="등록공고"):
    return {"bidNtceNo": f"R{i:03d}", "bidNtceOrd": "000", "bidNtceNm": title, "ntceInsttNm": "가상기관", "presmptPrce": price,
            "bidClseDt": "2026-12-30 10:00:00", "bidNtceDt": "2026-12-23 00:10:00", "ntceKindNm": kind,
            "pubPrcrmntLrgClsfcNm": cls, "bidNtceDtlUrl": f"https://example.test/{i}"}


class FakeJudge:
    def __init__(self):
        self.calls = []

    def judge(self, notice, profile):
        self.calls.append(notice.notice_id)
        return LlmJudgement(label="지원 검토", reasons=[Reason(field="title", quote=notice.title)])


class Collect:
    def __init__(self, *batches):
        self.batches, self.windows = list(batches), []

    def __call__(self, begin, end):
        self.windows.append((begin, end))
        b = self.batches.pop(0)
        if isinstance(b, Exception):
            raise b
        return b


@pytest.fixture
def s(tmp_path):
    return Settings(g2b_key="K", base_url="http://x", data_dir=tmp_path, gemini_model="m", temperature=0.0,
                    slack_webhook="https://hooks.test/SECRET")


def go(s, collect, judge=None, post="default", now=NOW, **kw):
    sent = []
    p = (lambda url, text: sent.append((url, text))) if post == "default" else post
    res = run_daily(s, collect=collect, judge=judge or FakeJudge(), post=p, now=now, export_dir=s.data_dir / "exports", **kw)
    return res, sent


def test_first_run_collects_last_24h_judges_new_notices_and_posts(s):
    c = Collect([raw(1), raw(2, title="가상시 청소 용역", cls="시설물관리 및 청소서비스")])
    res, sent = go(s, c)
    assert c.windows[0] == (NOW - timedelta(hours=24), NOW)
    assert res["fetched"] == 2 and res["new"] == 2 and res["slack"] == "전송함"
    assert "규칙 제외 1 · 자동 지원 검토 1 · 결재함 0" in sent[0][1]
    assert sent[0][0] == "https://hooks.test/SECRET"
    assert res["csv_rows"] == 1 and Path(res["csv"]).exists()
    assert count(connect(s.data_dir / "ops.db")) == 2


def test_second_run_starts_after_previous_end_and_skips_already_processed(s):
    j1 = FakeJudge()
    go(s, Collect([raw(1), raw(2)]), j1)
    c2, j2 = Collect([raw(2), raw(3)]), FakeJudge()  # 2는 겹쳐서 다시 받아온 공고
    later = NOW + timedelta(days=1)
    res, _ = go(s, c2, j2, now=later)
    assert c2.windows[0][0] == NOW - timedelta(minutes=30)
    assert j2.calls == ["R003-000"] and res["fetched"] == 2 and res["new"] == 1


def test_collect_failure_falls_back_to_previous_results_and_does_not_advance(s):
    go(s, Collect([raw(1)]))
    later = NOW + timedelta(days=1)
    res, sent = go(s, Collect(CollectError("HTTP 503")), now=later)
    assert "수집 실패: HTTP 503" in res["errors"][0] and "실시간 아님" in sent[0][1] and "자동 지원 검토 1" in sent[0][1]
    c3 = Collect([])
    go(s, c3, now=later + timedelta(hours=1))
    assert c3.windows[0][0] == NOW - timedelta(minutes=30)  # 실패한 실행은 시작 시각을 앞당기지 않는다


def test_collect_failure_without_previous_run_reports_error(s):
    res, sent = go(s, Collect(CollectError("HTTP 503")))
    assert res["new"] == 0 and "수집 실패" in sent[0][1] and "새로 처리할 공고가 없습니다" in sent[0][1]
    assert count(connect(s.data_dir / "ops.db")) == 0


def test_slack_failure_is_reported_but_results_are_saved(s):
    def boom(url, text):
        raise SlackError("Slack 전송 실패: HTTP 500")
    res, _ = go(s, Collect([raw(1)]), post=boom)
    assert res["slack"].startswith("실패") and any("Slack" in e for e in res["errors"]) and res["csv_rows"] == 1
    assert "SECRET" not in str(res["errors"])


def test_no_webhook_skips_slack(s):
    s2 = Settings(**{**s.__dict__, "slack_webhook": ""})
    res, sent = go(s2, Collect([raw(1)]))
    assert res["slack"] == "건너뜀" and sent == []


def test_llm_cap_sends_the_rest_to_the_queue(s):
    judge = CappedJudge(FakeJudge(), cap=2)
    res, _ = go(s, Collect([raw(i) for i in range(1, 5)]), judge)
    d = res["digest"]
    assert judge.used == 2 and len(d.queue_items) == 2 and d.auto_count == 2
    assert all(i.llm.error == "호출 상한 도달" for i in d.queue_items)
    assert any("LLM 호출 실패 2건" in e for e in res["errors"])


def test_range_is_clamped_below_seven_days(s):
    c = Collect([])
    go(s, c, since=NOW - timedelta(days=30))
    assert c.windows[0][1] - c.windows[0][0] < timedelta(days=7)


def test_expired_notices_are_not_judged_but_remembered(s):
    old = dict(raw(1), bidClseDt="2026-12-22 12:00:00")   # 이미 마감
    j = FakeJudge()
    res, sent = go(s, Collect([old, raw(2)]), j)
    assert j.calls == ["R002-000"] and res["new"] == 1 and "마감 지남 1" in sent[0][1]
    j2 = FakeJudge()
    go(s, Collect([old, raw(2)]), j2, now=NOW + timedelta(hours=1))
    assert j2.calls == []  # 마감 지난 공고도 본 것으로 기록돼 다시 처리되지 않는다


def revised(i, kind):
    return raw(i, kind=kind) | {"bidNtceOrd": "001"}


def test_cancellation_of_supported_notice_is_announced_once(s):
    go(s, Collect([raw(1)]))
    _, sent = go(s, Collect([revised(1, "취소공고")]), now=NOW + timedelta(days=1))
    assert "취소됨" in sent[0][1] and "가상시 포털 시스템 구축 용역" in sent[0][1]
    _, again = go(s, Collect([revised(1, "취소공고")]), now=NOW + timedelta(days=2))
    assert "취소됨" not in again[0][1]


@pytest.mark.parametrize("kind", ["취소공고", "변경공고"])
def test_superseded_revision_is_left_out_of_the_same_digest(s, kind):
    res, sent = go(s, Collect([raw(1), revised(1, kind)]))
    assert f"자동 지원 검토 {0 if kind == '취소공고' else 1}" in sent[0][1]
    assert ("취소됨" in sent[0][1]) == (kind == "취소공고")
    assert res["csv_rows"] == (0 if kind == "취소공고" else 1)


def test_cancellation_is_repeated_until_slack_accepts_it(s):
    go(s, Collect([raw(1)]))

    def down(url, text):
        raise SlackError("막힘")

    go(s, Collect([revised(1, "취소공고")]), post=down, now=NOW + timedelta(days=1))
    _, sent = go(s, Collect([]), now=NOW + timedelta(days=2))
    assert "취소됨" in sent[0][1]
    _, again = go(s, Collect([]), now=NOW + timedelta(days=3))
    assert "취소됨" not in again[0][1]


def test_cancellations_beyond_the_shown_limit_come_next_time(s):
    go(s, Collect([raw(i) for i in range(1, 8)]))
    _, first = go(s, Collect([revised(i, "취소공고") for i in range(1, 8)]), now=NOW + timedelta(days=1))
    assert "…외 2건" in first[0][1]
    _, second = go(s, Collect([]), now=NOW + timedelta(days=2))
    assert "지원 검토였던 공고 2건" in second[0][1]


def test_one_failing_notice_goes_to_the_queue_and_the_rest_are_judged(s):
    class Fails(FakeJudge):
        def judge(self, notice, profile):
            if notice.notice_id == "R002-000":
                raise RuntimeError("판정 중 예외")
            return super().judge(notice, profile)

    res, sent = go(s, Collect([raw(1), raw(2), raw(3)]), Fails())
    assert "자동 지원 검토 2 · 결재함 1" in sent[0][1] and "판정 오류 1건" in sent[0][1]
    failed = next(e for e in inbox.load_entries(s.data_dir / "ops.db") if e.notice.notice_id == "R002-000")
    assert failed.item.route == "queue" and not failed.item.llm.ok
    judge = FakeJudge()
    go(s, Collect([raw(1), raw(2), raw(3)]), judge, now=NOW + timedelta(hours=1))
    assert judge.calls == []  # 결재함에 있으니 다시 부르지 않는다


def test_nothing_is_marked_seen_when_a_run_is_killed_while_judging(s):
    class Killed(FakeJudge):
        def judge(self, notice, profile):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        go(s, Collect([raw(1)]), Killed())
    judge = FakeJudge()
    go(s, Collect([raw(1)]), judge, now=NOW + timedelta(hours=1))
    assert judge.calls == ["R001-000"]


def limits(*regions):
    rows = [{"bidNtceNo": no, "bidNtceOrd": "000", "prtcptPsblRgnNm": name} for no, name in regions]
    return lambda begin, end: (rows, [])


def test_region_limits_exclude_before_judging_and_are_stored(s):
    judge = FakeJudge()
    _, sent = go(s, Collect([raw(1), raw(2)]), judge, limits=limits(("R001", "부산광역시"), ("R002", "서울특별시")))
    assert judge.calls == ["R002-000"] and "규칙 제외 1 · 자동 지원 검토 1" in sent[0][1]
    stored = {e.notice.notice_id: e.notice for e in inbox.load_entries(s.data_dir / "ops.db")}
    assert stored["R001-000"].allowed_regions == ["부산광역시"]


def test_failed_region_lookup_never_auto_passes(s):
    def down(begin, end):
        raise CollectError("HTTP 500")

    _, sent = go(s, Collect([raw(1)]), limits=down)
    assert "결재함 1" in sent[0][1] and "지역 확인 필요" in sent[0][1] and "지역·면허 조회 실패" in sent[0][1]


def test_stale_fallback_shows_the_latest_judgement_of_each_notice(s):
    go(s, Collect([raw(1)]))
    c = connect(s.data_dir / "ops.db")
    save_review_items(c, "20261223-090000-backfill", [ReviewItem(
        notice_id="R001-000", rule=RuleResult(decision="exclude", reasons=["region"]), route="auto")])
    c.close()
    _, sent = go(s, Collect(CollectError("끊김")), now=NOW + timedelta(days=1))
    assert "규칙 제외 1 · 자동 지원 검토 0" in sent[0][1]


def test_run_backs_up_previous_state_and_writes_log(s):
    go(s, Collect([raw(1)]))
    go(s, Collect([raw(2)]), now=NOW + timedelta(days=1))
    backup = s.data_dir / "backups" / "ops-20261224-083000.db"
    assert count(connect(backup)) == 1  # 두 번째 실행 전 상태
    text = (s.data_dir / "logs" / "g2b_ax.log").read_text(encoding="utf-8")
    assert "실행 시작" in text and "실행 끝" in text


def test_backup_failure_is_reported_and_run_continues(s, monkeypatch):
    def boom(*a, **kw):
        raise OSError("디스크 가득")

    monkeypatch.setattr("g2b_ax.run_daily.backup_db", boom)
    res, sent = go(s, Collect([raw(1)]))
    assert res["new"] == 1
    assert any(e.startswith("백업 실패") for e in res["errors"]) and "백업 실패" in sent[0][1]


def test_unexpected_crash_is_logged_without_secrets(s):
    with pytest.raises(RuntimeError):
        go(s, Collect(RuntimeError(f"터짐 {s.slack_webhook}")))
    text = (s.data_dir / "logs" / "g2b_ax.log").read_text(encoding="utf-8")
    assert "RuntimeError" in text and "SECRET" not in text


@pytest.mark.parametrize("url,linked", [("https://bid.example.com", True), ("http://bid.example.com", False), ("https://a|b> <x", False), ("", False)])
def test_screen_link_comes_from_env_and_must_be_plain_https(s, monkeypatch, url, linked):
    monkeypatch.setenv("SCREEN_URL", url)
    _, sent = go(s, Collect([raw(1)]))
    assert ("결재함 열기" in sent[0][1]) is linked
