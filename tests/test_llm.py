import json

import pytest

from g2b_ax.llm import Judge, LlmCache, parse_judgement, render_prompt
from g2b_ax.models import Notice, Profile

NOTICE = Notice(notice_id="N1-000", title="가상시 포털 시스템 구축 용역", agency="가상기관",
                class_name="ICT 서비스", estimated_price=100_000_000, contract_method="제한경쟁")
PROFILE = Profile(name="P1", price_min=30_000_000, price_max=500_000_000, strengths="웹 개발 경험")


def ok_body(label="지원 검토", reasons=None, summary="SW 구축"):
    reasons = [{"field": "title", "quote": "포털 시스템 구축"}] if reasons is None else reasons
    inner = json.dumps({"label": label, "reasons": reasons, "summary": summary}, ensure_ascii=False)
    return json.dumps({"candidates": [{"content": {"parts": [{"text": inner}]}}]})


class Fake:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), 0

    def __call__(self, model, body, timeout):
        self.calls += 1
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def judge(transport, **kw):
    return Judge("m", 0.0, transport, sleep=lambda s: None, **kw)


def test_success_records_model_and_version():
    j = judge(Fake((200, ok_body()))).judge(NOTICE, PROFILE)
    assert (j.label, j.ok, j.model, j.prompt_version) == ("지원 검토", True, "m", "v1")
    assert j.reasons[0].field == "title"


def test_prompt_contains_fields_and_profile_but_not_placeholders():
    from g2b_ax.config import ROOT
    t = (ROOT / "config" / "prompts" / "judge.v1.md").read_text(encoding="utf-8")
    p = render_prompt(t, NOTICE, PROFILE)
    assert "가상시 포털 시스템 구축 용역" in p and "웹 개발 경험" in p and "{notice}" not in p and "{profile}" not in p
    assert "region_limit(지역제한): (없음)" in p


@pytest.mark.parametrize("status", [503, 429, 500])
def test_transient_status_is_retried(status):
    t = Fake((status, ""), (200, ok_body()))
    jd = judge(t)
    assert jd.judge(NOTICE, PROFILE).ok and t.calls == 2 and jd.stats.retries == 1


def test_timeout_is_retried():
    t = Fake(TimeoutError(), (200, ok_body()))
    assert judge(t).judge(NOTICE, PROFILE).ok


@pytest.mark.parametrize("bad", [
    "not json", json.dumps({"candidates": []}), ok_body(label="좋음"),
    ok_body(reasons=[{"field": "unknown", "quote": "x"}]), ok_body(reasons=[{"field": "title", "quote": ""}]),
    ok_body(reasons=[{"field": "title", "quote": "a"}] * 3)])
def test_schema_violation_is_retried_then_recovers(bad):
    jd = judge(Fake((200, bad), (200, ok_body())))
    assert jd.judge(NOTICE, PROFILE).ok and jd.stats.schema_violations == 1


def test_gives_up_as_ambiguous_with_error():
    jd = judge(Fake(*[(503, "")] * 4), retries=3)
    j = jd.judge(NOTICE, PROFILE)
    assert (j.label, j.ok, j.error) == ("애매", False, "HTTP 503") and jd.stats.failures == 1


def test_non_transient_status_not_retried():
    t = Fake((402, "credits"))
    j = judge(t).judge(NOTICE, PROFILE)
    assert t.calls == 1 and not j.ok and j.error == "HTTP 402"


def test_cache_avoids_second_call_and_failures_are_not_cached():
    t, cache = Fake((200, ok_body())), LlmCache()
    jd = judge(t, cache=cache)
    first = jd.judge(NOTICE, PROFILE)
    assert jd.judge(NOTICE, PROFILE) == first and t.calls == 1 and jd.stats.cache_hits == 1
    t2, cache2 = Fake(*[(503, "")] * 8), LlmCache()
    jd2 = judge(t2, cache=cache2, retries=1)
    jd2.judge(NOTICE, PROFILE); jd2.judge(NOTICE, PROFILE)
    assert t2.calls == 4  # 실패는 캐시하지 않으므로 두 번 다 호출


def test_cache_key_changes_with_input_model_and_version():
    t = Fake((200, ok_body()), (200, ok_body()))
    cache = LlmCache()
    judge(t, cache=cache).judge(NOTICE, PROFILE)
    judge(t, cache=cache).judge(NOTICE.model_copy(update={"title": "다른 제목"}), PROFILE)
    assert t.calls == 2
    other = Judge("m2", 0.0, t, sleep=lambda s: None, cache=cache)
    t.responses.append((200, ok_body()))
    other.judge(NOTICE, PROFILE)
    assert t.calls == 3


def test_parse_judgement_direct():
    assert parse_judgement(ok_body("제외", []), "m", "v1").label == "제외"


def test_response_cut_off_midway_is_retried_then_queued():
    import http.client

    from g2b_ax.llm import Judge
    from g2b_ax.models import Notice
    from g2b_ax.rules import load_profile

    def cut(*_):
        raise http.client.IncompleteRead(b"")

    j = Judge("m", 0.0, cut, retries=2, sleep=lambda _: None).judge(
        Notice(notice_id="R1-000", title="t", category="용역", source="ops"), load_profile())
    assert (j.label, j.ok, j.error) == ("애매", False, "IncompleteRead")
