import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import pytest  # noqa: E402
from make_evidence_check import COLUMNS, _no_call, cached, pick, safe  # noqa: E402

from g2b_ax.llm import Judge, LlmCache  # noqa: E402
from g2b_ax.models import LlmJudgement, Notice, Reason  # noqa: E402
from g2b_ax.rules import load_profile  # noqa: E402


def test_pick_prefers_pipeline_reasons_and_leaves_answer_blank():
    notices = [Notice.model_validate(x["notice"]) for x in json.loads((ROOT / "tests/fixtures/notices.json").read_text(encoding="utf-8"))]
    judgements = {n.notice_id: LlmJudgement(label="애매", reasons=[Reason(field="title", quote=n.title)]) for n in notices}
    passed = {n.notice_id for n in notices[:3]}
    rows = pick(notices, judgements, passed, n=5)
    assert [r["번호"] for r in rows] == [1, 2, 3, 4, 5]
    assert {r["notice_id"] for r in rows[:3]} == passed and all(r["조건"] == "LLM만" for r in rows[3:])
    assert all(set(r) == set(COLUMNS) and r["지어낸 근거(예/아니오)"] == "" for r in rows)
    assert all(r["공고의 그 필드 값"] == r["인용 문구"] for r in rows)
    assert pick(notices, judgements, passed, n=5) == rows  # 같은 시드면 같은 표본


def test_missing_responses_are_skipped_without_calling(tmp_path):
    notices = [Notice.model_validate(x["notice"]) for x in json.loads((ROOT / "tests/fixtures/notices.json").read_text(encoding="utf-8"))][:2]
    answer = json.dumps({"label": "애매", "reasons": [], "summary": "s"})
    body = json.dumps({"candidates": [{"content": {"parts": [{"text": answer}]}}]})
    cache = LlmCache(tmp_path / "c.db")
    Judge("m", 0.0, lambda *a: (200, body), cache=cache).judge(notices[0], load_profile())  # 1건만 저장

    got, missing = cached(Judge("m", 0.0, _no_call, cache=cache), notices, load_profile())
    assert missing == 1 and got[notices[1].notice_id].reasons == []
    with pytest.raises(SystemExit):
        cached(Judge("other-model", 0.0, _no_call, cache=cache), notices, load_profile())


def test_formula_like_text_is_escaped():
    assert safe('=HYPERLINK("x")') == '\'=HYPERLINK("x")' and safe("용역") == "용역" and safe(1) == 1


def test_eval_calls_each_notice_once_even_when_it_fails(tmp_path):
    from run_eval import judge_once

    from g2b_ax.rules import load_rules

    notices = [Notice.model_validate(x["notice"]) for x in json.loads((ROOT / "tests/fixtures/notices.json").read_text(encoding="utf-8"))]
    calls = []
    judge = Judge("m", 0.0, lambda *a: calls.append(1) or (400, ""), cache=LlmCache(tmp_path / "c.db"))
    llm_only, items = judge_once(notices, load_profile(), load_rules(), judge)
    assert len(calls) == len(notices) == len(llm_only) == len(items)
    assert any(i.llm is not None and not i.llm.ok for i in items)
