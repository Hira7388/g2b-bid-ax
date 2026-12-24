import asyncio
import json

import pytest

pytest.importorskip("mcp")

from g2b_ax import mcp_server  # noqa: E402
from g2b_ax.models import LlmJudgement, Notice, ReviewItem, RuleResult  # noqa: E402
from g2b_ax.store import connect, save_review_items, upsert  # noqa: E402


def call(name, **args):
    return asyncio.run(mcp_server.server.call_tool(name, args))


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("G2B_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    n = Notice(notice_id="R1-000", title="가상시 청소 용역", agency="가상시", category="용역", source="ops",
               estimated_price=100_000_000, class_name="시설물관리 및 청소서비스", raw={"x": "y"})
    conn = connect(tmp_path / "ops.db")
    upsert(conn, [n])
    save_review_items(conn, "run1", [ReviewItem(notice_id="R1-000", rule=RuleResult(decision="pass"), route="queue",
                                                 llm=LlmJudgement(label="애매", summary="모호함", model="m", prompt_version="v1"))])
    conn.close()
    return tmp_path


def test_exposes_exactly_four_tools():
    assert sorted(t.name for t in asyncio.run(mcp_server.server.list_tools())) == [
        "draft_proposal", "get_notice", "judge_notice", "list_review_queue"]


def test_draft_proposal_returns_a_skeleton(data):
    got = json.loads(call("draft_proposal", notice_id="R1-000").content[0].text)
    assert "가상시 청소 용역" in got["text"] and "[작성 필요" in got["text"]


def test_reads_queue_and_notice(data):
    queue = json.loads(call("list_review_queue").content[0].text)
    assert queue["total"] == 1 and queue["items"][0]["notice_id"] == "R1-000"
    got = json.loads(call("get_notice", notice_id="R1-000").content[0].text)
    assert got["title"] == "가상시 청소 용역" and "raw" not in got


def test_judge_rule_excluded_notice_without_llm_call(data, monkeypatch):
    monkeypatch.setattr(mcp_server, "gemini_transport", lambda key: lambda *a: pytest.fail("LLM을 부르면 안 된다"))
    got = json.loads(call("judge_notice", notice_id="R1-000").content[0].text)
    assert got["rule"]["decision"] == "exclude" and got["llm"] is None


def test_unknown_notice_and_missing_db(data, tmp_path, monkeypatch):
    with pytest.raises(Exception, match="저장된 공고가 아닙니다"):
        call("get_notice", notice_id="none")
    monkeypatch.setenv("G2B_DATA_DIR", str(tmp_path / "empty"))
    with pytest.raises(Exception, match="운영 데이터가 없습니다"):
        call("list_review_queue")
    assert not (tmp_path / "empty" / "ops.db").exists()


def test_judge_calls_llm_without_touching_queue(data, monkeypatch):
    conn = connect(data / "ops.db")
    upsert(conn, [Notice(notice_id="R2-000", title="가상시 포털 구축", agency="가상시", category="용역", source="ops",
                         estimated_price=100_000_000, class_name="ICT 서비스")])
    before = conn.execute("SELECT * FROM review_items").fetchall()
    answer = json.dumps({"label": "지원 검토", "reasons": [{"field": "title", "quote": "포털 구축"}], "summary": "SW"})
    body = json.dumps({"candidates": [{"content": {"parts": [{"text": answer}]}}]})
    monkeypatch.setattr(mcp_server, "gemini_transport", lambda key: lambda *a: (200, body))
    got = json.loads(call("judge_notice", notice_id="R2-000").content[0].text)
    assert got["llm"]["label"] == "지원 검토" and got["route"] == "auto"
    assert conn.execute("SELECT * FROM review_items").fetchall() == before
    conn.close()


def test_judge_reports_broken_company_file(data):
    (data / "company.yaml").write_text("teams: []", encoding="utf-8")
    with pytest.raises(Exception, match="company.yaml"):
        call("judge_notice", notice_id="R1-000")
