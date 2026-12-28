import re
from datetime import datetime, timedelta

import pytest

from g2b_ax import inbox
from g2b_ax.config import Settings
from g2b_ax.models import EvidenceCheck, LlmJudgement, Notice, ReviewItem, RuleResult
from g2b_ax.store import connect, log_human_decision, save_review_items, upsert

FUTURE = datetime.now() + timedelta(days=5)
PAST = datetime.now() - timedelta(days=1)


def notice(i, deadline=FUTURE):
    return Notice(notice_id=f"N{i}-000", title=f"가상 공고 {i} [테스트] *별표*", agency="가상기관", deadline=deadline,
                  estimated_price=100_000_000, detail_url=f"https://example.test/{i}")


def item(i, route="queue", label="애매"):
    return ReviewItem(notice_id=f"N{i}-000", rule=RuleResult(decision="pass"),
                      llm=LlmJudgement(label=label, summary="요약"), route=route)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "ops.db"
    c = connect(path)
    upsert(c, [notice(1), notice(2), notice(3, PAST), notice(4)])
    save_review_items(c, "20261222-000000-a", [item(1), item(2), item(3), item(4, "auto", "지원 검토")])
    save_review_items(c, "20261223-000000-b", [item(2, label="지원 검토")])  # 나중 실행이 덮는다
    c.close()
    return path


def ids(entries):
    return [e.notice.notice_id for e in entries]


def test_pending_uses_latest_item_and_hides_expired_and_auto(db):
    p = inbox.pending(inbox.load_entries(db))
    assert ids(p) == ["N2-000", "N1-000"]  # 지원 검토 제안이 애매보다 먼저
    assert p[0].item.llm.label == "지원 검토"
    assert "N3-000" in ids(inbox.pending(inbox.load_entries(db), include_expired=True))


def test_agree_takes_suggested_label_and_removes_from_pending(db):
    assert inbox.decide(db, "N2-000", "agree").human.label == "지원 검토"
    assert ids(inbox.pending(inbox.load_entries(db))) == ["N1-000"]


def test_edit_keeps_history_and_last_one_wins(db):
    inbox.decide(db, "N1-000", "edit", "지원 검토")
    inbox.decide(db, "N1-000", "edit", "제외")
    e = next(e for e in inbox.load_entries(db) if e.notice.notice_id == "N1-000")
    assert e.item.human.label == "제외"
    rows = connect(db).execute("SELECT label, previous_label FROM human_log ORDER BY id").fetchall()
    assert rows == [("지원 검토", "애매"), ("제외", "지원 검토")]


@pytest.mark.parametrize("args,error", [(("없음", "agree"), KeyError), (("N1-000", "delete"), ValueError),
                                         (("N1-000", "edit", "좋음"), ValueError), (("N1-000", "edit"), ValueError)])
def test_bad_decisions_are_rejected(db, args, error):
    with pytest.raises(error):
        inbox.decide(db, *args)


@pytest.fixture
def settings(db):
    return Settings(g2b_key="SECRETKEY", base_url="http://x", data_dir=db.parent, gemini_model="m", temperature=0.0,
                    slack_webhook="https://hooks.test/SECRET")


@pytest.fixture
def client(settings, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from g2b_ax import api
    monkeypatch.setattr(api, "load_env", lambda: None)  # 진짜 .env를 읽지 않는다
    monkeypatch.delenv("API_TOKEN", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "GSECRET")
    api.app.dependency_overrides[api.get_settings] = lambda: settings
    yield TestClient(api.app)
    api.app.dependency_overrides.clear()


def test_health_reports_presence_without_secrets(client):
    r = client.get("/health")
    assert r.json()["ok"] and r.json()["slack_webhook"] is True
    assert re.fullmatch(r"[0-9a-f]{7}|unknown", r.json()["version"])
    assert "SECRET" not in r.text


def test_queue_and_decision_endpoints(client):
    assert [q["notice_id"] for q in client.get("/queue").json()] == ["N2-000", "N1-000"]
    assert client.post("/queue/N1-000/decision", json={"action": "edit", "label": "제외"}).json()["human"]["label"] == "제외"
    assert [q["notice_id"] for q in client.get("/queue").json()] == ["N2-000"]
    assert client.post("/queue/none/decision", json={"action": "agree"}).status_code == 404
    assert client.post("/queue/N2-000/decision", json={"action": "edit"}).status_code == 422


def test_token_is_required_when_configured(client, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "t0ken")
    body = {"action": "agree"}
    assert client.post("/queue/N1-000/decision", json=body).status_code == 401
    assert client.post("/queue/N1-000/decision", json=body, headers={"X-Token": "wrong"}).status_code == 401
    assert client.post("/run-daily").status_code == 401
    assert client.post("/queue/N1-000/decision", json=body, headers={"X-Token": "t0ken"}).status_code == 200


def test_run_daily_does_not_send_slack_by_default_and_rejects_overlap(client, monkeypatch):
    from g2b_ax import api
    from g2b_ax.models import DailyDigest
    seen = []

    def fake(s, **kw):
        seen.append(kw)
        return {"digest": DailyDigest(run_id="r", ran_at=kw["now"], fetched=0, auto_count=0, slack_text="결재함")}

    monkeypatch.setattr(api, "run_from_settings", fake)
    assert client.post("/run-daily").json()["slack_text"] == "결재함"
    assert seen[0]["send_slack"] is False
    with api._running:
        assert client.post("/run-daily").status_code == 409


def test_streamlit_screen_shows_queue_and_saves_decision(db, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    from g2b_ax.config import ROOT
    monkeypatch.setenv("G2B_DATA_DIR", str(db.parent))
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=30)
    at.session_state["sel-wait"] = "N1-000"
    at.run()
    assert not at.exception
    assert at.tabs[0].label == "결재 대기 2"
    at.button(key="pick-제외-N1-000").click().run()
    assert not at.exception and at.tabs[0].label == "결재 대기 1"
    assert at.button(key="change-last") and any("가상 공고 1" in m.value and "**제외**" in m.value for m in at.markdown)
    assert connect(db).execute("SELECT notice_id, action, label FROM human_log").fetchall() == [("N1-000", "edit", "제외")]


def rev(no, ord_, kind="등록공고"):
    return Notice(notice_id=f"{no}-{ord_}", title=f"가상 공고 {no} {ord_}", notice_kind=kind, deadline=FUTURE)


def judged(no, ord_, route="queue", label="애매", rule="pass"):
    return ReviewItem(notice_id=f"{no}-{ord_}", rule=RuleResult(decision=rule),
                      llm=LlmJudgement(label=label, summary="요약"), route=route)


@pytest.fixture
def revdb(tmp_path):
    path = tmp_path / "ops.db"
    c = connect(path)
    upsert(c, [rev("CHG", "000"), rev("CHG", "001", "변경공고"),           # 변경: 새 차수만
               rev("AUTO", "000"), rev("AUTO", "001", "취소공고"),          # 자동 지원 검토 뒤 취소
               rev("MAN", "000"), rev("MAN", "001", "취소공고"),            # 사람이 지원 검토로 정한 뒤 취소
               rev("WAIT", "000"), rev("WAIT", "001", "취소공고"),          # 결정 전 결재함 항목의 취소
               rev("NO", "000"), rev("NO", "001", "취소공고")])             # 사람이 제외로 정한 뒤 취소
    save_review_items(c, "20261222-000000-a", [
        judged("CHG", "000"), judged("AUTO", "000", "auto", "지원 검토"), judged("MAN", "000"),
        judged("WAIT", "000", label="지원 검토"), judged("NO", "000", "auto", "지원 검토")])
    save_review_items(c, "20261223-000000-b", [judged("CHG", "001"), judged("AUTO", "001", "auto", rule="exclude")])
    log_human_decision(c, "MAN-000", "edit", "지원 검토", "애매", "2026-12-22T10:00:00")
    log_human_decision(c, "NO-000", "edit", "제외", "지원 검토", "2026-12-22T10:00:00")
    c.close()
    return path


def test_only_newest_revision_is_listed_and_cancelled_support_is_flagged(revdb):
    entries = inbox.load_entries(revdb)
    assert ids(inbox.pending(entries)) == ["CHG-001"]
    assert sorted(ids(inbox.cancelled(entries))) == ["AUTO-000", "MAN-000"]
    assert {e.cancelled_by for e in inbox.cancelled(entries)} == {"AUTO-001", "MAN-001"}
    assert not {"CHG-000", "WAIT-000", "NO-000"} & set(ids(entries))


@pytest.mark.parametrize("notice_id,error", [("CHG-000", KeyError), ("MAN-000", ValueError)])
def test_superseded_or_cancelled_notice_cannot_be_decided(revdb, notice_id, error):
    with pytest.raises(error):
        inbox.decide(revdb, notice_id, "agree")


def test_screen_warns_about_cancelled_support(revdb, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    from g2b_ax.config import ROOT
    monkeypatch.setenv("G2B_DATA_DIR", str(revdb.parent))
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=30).run()
    assert not at.exception
    assert "취소됨" in at.warning[0].value and "MAN 000" in at.warning[0].value
    assert [t.label for t in at.tabs[:3]] == ["결재 대기 1", "자동 지원 검토 0", "결정함 0"]


def test_unjudged_change_does_not_hide_the_judged_revision(revdb):
    c = connect(revdb)
    upsert(c, [rev("CHG", "002", "변경공고")])  # 마감이 지나 판정하지 않은 차수
    c.close()
    assert "CHG-001" in ids(inbox.load_entries(revdb))


def test_later_non_support_decision_clears_the_cancel_warning(revdb):
    c = connect(revdb)
    upsert(c, [rev("MAN", "002", "취소공고")])
    save_review_items(c, "20261224-000000-c", [judged("MAN", "001")])
    log_human_decision(c, "MAN-001", "edit", "제외", "애매", "2026-12-23T10:00:00")
    c.close()
    assert "MAN-000" not in ids(inbox.load_entries(revdb))


def test_cancelled_entry_links_to_the_cancel_notice(revdb):
    c = connect(revdb)
    upsert(c, [rev("AUTO", "001", "취소공고").model_copy(update={"detail_url": "https://example.test/cancel"})])
    c.close()
    e = next(e for e in inbox.cancelled(inbox.load_entries(revdb)) if e.notice.notice_id == "AUTO-000")
    assert e.notice.detail_url == "https://example.test/cancel"


def test_screen_uses_plain_words_dday_and_lets_a_held_notice_be_decided(db, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    from g2b_ax.config import ROOT
    monkeypatch.setenv("G2B_DATA_DIR", str(db.parent))
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=30)
    at.session_state["sel-wait"] = "N1-000"
    at.run()
    assert [t.label.split()[0] for t in at.tabs] == ["결재", "자동", "결정함", "금액", "참가", "회사", "평가"]
    assert [(m.label, m.value) for m in at.metric] == [("먼저 볼 것", "2건"), ("마감 3일 이내", "0건"), ("AI가 제외로 본 것", "0건"), ("보류 중", "0건")]
    table = at.dataframe[0].value
    assert list(table.columns) == ["마감", "제목", "금액", "AI 의견"] and len(table) == 2
    assert shown(at.dataframe[0])["마감"][0].startswith("D-") and table["AI 의견"].tolist() == ["지원 검토", "보류"]
    assert [x.label for x in at.expander] == ["자세한 평가 결과 (개발자용)"]
    text = " ".join([m.value for m in at.markdown if not m.value.startswith("# 평가 결과")] + boxes(at))
    assert "AI 의견" in text and "LLM" not in text
    at.button(key="pick-애매-N1-000").click().run()
    at.run()  # st.rerun 뒤의 화면을 새로 그린다
    at.button(key="pick-제외-N1-000").click().run()  # 보류한 것은 결재 대기에서 정한다
    assert not at.exception
    rows = connect(db).execute("SELECT action, label FROM human_log ORDER BY id").fetchall()
    assert rows == [("agree", "애매"), ("edit", "제외")]


def test_screen_never_records_agreement_with_a_failed_ai_and_skips_repeats(db, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    from g2b_ax.config import ROOT
    failed = item(1).model_copy(update={"llm": LlmJudgement(label="애매", ok=False, error="시간 초과")})
    c = connect(db)
    save_review_items(c, "20261224-000000-c", [failed])
    c.close()
    monkeypatch.setenv("G2B_DATA_DIR", str(db.parent))
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=30)
    at.session_state["sel-wait"] = "N1-000"
    at.run()
    assert at.button(key="pick-애매-N1-000").proto.type == "secondary"
    at.button(key="pick-애매-N1-000").click().run()
    at.run()
    at.button(key="pick-애매-N1-000").click().run()  # 같은 값을 다시 눌러도 기록이 늘지 않는다
    assert not at.exception
    rows = connect(db).execute("SELECT action, label FROM human_log WHERE notice_id='N1-000'").fetchall()
    assert rows == [("edit", "애매")]


def test_screen_keeps_decided_notices_after_the_deadline(db, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    from g2b_ax.config import ROOT
    c = connect(db)
    upsert(c, [notice(2, PAST)])
    log_human_decision(c, "N2-000", "agree", "지원 검토", "지원 검토", "2026-12-22T10:00:00")
    c.close()
    monkeypatch.setenv("G2B_DATA_DIR", str(db.parent))
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=30).run()
    assert not at.exception and at.tabs[2].label == "결정함 1"


def test_agreeing_with_a_failed_ai_is_rejected(db):
    c = connect(db)
    save_review_items(c, "20261224-000000-c",
                      [item(1).model_copy(update={"llm": LlmJudgement(label="애매", ok=False, error="시간 초과")})])
    c.close()
    with pytest.raises(ValueError):
        inbox.decide(db, "N1-000", "agree")
    assert inbox.decide(db, "N1-000", "edit", "제외").human.label == "제외"


def test_screen_offers_a_proposal_skeleton_only_for_support(db, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    from g2b_ax.config import ROOT
    monkeypatch.setenv("G2B_DATA_DIR", str(db.parent))
    path = str(ROOT / "app" / "streamlit_app.py")

    def offered(notice_id):
        at = AppTest.from_file(path, default_timeout=30)
        at.session_state["sel-wait"] = notice_id
        at.session_state["sel-auto"] = "N4-000"
        at.run()
        assert not at.exception
        return [b.proto.label for b in at.get("download_button")].count("제안서 골격 내려받기")

    assert offered("N1-000") == 1  # 대기(보류)에는 없고 자동 지원 검토에만 있다
    assert offered("N2-000") == 2  # 대기(AI 지원 검토)와 자동 지원 검토


def test_screen_lists_near_misses_and_lets_one_be_picked_up(db, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    from g2b_ax.config import ROOT
    near = {"field": "estimated_price", "side": "above", "ratio": 0.0873, "limit": 500_000_000}
    c = connect(db)
    upsert(c, [notice(5), notice(6)])
    save_review_items(c, "20261224-000000-c", [
        ReviewItem(notice_id="N5-000", route="auto",
                   rule=RuleResult(decision="exclude", reasons=["price_above_max"], near_miss=near)),
        ReviewItem(notice_id="N6-000", route="auto", rule=RuleResult(decision="exclude", reasons=["class_name:청소"]))])
    c.close()
    monkeypatch.setenv("G2B_DATA_DIR", str(db.parent))
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=30).run()
    assert not at.exception and at.tabs[3].label == "금액 기준 근접 1"
    text = " ".join(m.value for m in at.markdown if not m.value.startswith("# 평가 결과"))
    assert "상한 5억원" in text and "8.7% 높음" in text and "price_above_max" not in text
    assert at.button(key="pick-제외-N5-000").proto.type == "secondary"
    at.button(key="pick-지원 검토-N5-000").click().run()
    at.run()
    assert not at.exception and at.tabs[3].label == "금액 기준 근접 0" and at.tabs[2].label == "결정함 1"
    assert connect(db).execute("SELECT action, label, previous_label FROM human_log").fetchall() == [("edit", "지원 검토", "제외")]


def test_screen_shows_region_limits_licenses_and_the_excluded_list(db, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    from g2b_ax.config import ROOT
    c = connect(db)
    upsert(c, [notice(5).model_copy(update={"allowed_regions": ["부산광역시"]}),
               notice(6).model_copy(update={"allowed_regions": ["부산광역시"]}),
               notice(7).model_copy(update={"allowed_regions": ["서울특별시 강남구"], "license_names": ["소프트웨어사업자/1468"]})])
    save_review_items(c, "20261224-000000-c", [
        ReviewItem(notice_id="N5-000", route="auto", rule=RuleResult(decision="exclude", reasons=["region"])),
        ReviewItem(notice_id="N6-000", route="auto", rule=RuleResult(decision="exclude", reasons=["class_name:청소", "region"])),
        ReviewItem(notice_id="N7-000", route="queue", rule=RuleResult(decision="pass", reasons=["check:region"]),
                   llm=LlmJudgement(label="지원 검토", summary="요약"))])
    c.close()
    monkeypatch.setenv("G2B_DATA_DIR", str(db.parent))
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=30)
    at.session_state["sel-wait"] = "N7-000"
    at.run()
    assert not at.exception and at.tabs[4].label == "참가 불가 1"  # 지역 때문에만 빠진 공고
    assert "[지역 확인]" in " ".join(at.dataframe[0].value["제목"])
    assert any("지역 확인 필요" in w.value and "서울특별시 강남구" in w.value for w in at.warning)
    text = " ".join(m.value for m in at.markdown if not m.value.startswith("# 평가 결과"))
    assert "소프트웨어사업자/1468" in text and "부산광역시" in text


def test_screen_keeps_the_saved_region_when_saving_the_company(db, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    from g2b_ax import company
    from g2b_ax.config import ROOT
    company.save_team(db.parent, company.Team(name="가상팀", good_at="웹", price_min=10_000, price_max=20_000,
                                              region="부산광역시"))
    monkeypatch.setenv("G2B_DATA_DIR", str(db.parent))
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=30).run()
    assert at.selectbox(key="c-region").value == "부산광역시"
    at.button(key="c-save").click().run()
    assert not at.exception and company.load_team(db.parent).region == "부산광역시"


def test_api_logs_decision_and_rejected_run(client, settings, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    nid = client.get("/queue", params={"include_expired": True}).json()[0]["notice_id"]
    assert client.post(f"/queue/{nid}/decision", json={"action": "edit", "label": "제외"}).status_code == 200
    assert client.post("/run-daily").status_code == 503
    text = (settings.data_dir / "logs" / "g2b_ax.log").read_text(encoding="utf-8")
    assert f"결정 {nid}" in text and "실행 거부" in text


def test_screen_reads_attachment_only_when_button_pressed(db, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    from g2b_ax import attachments
    from g2b_ax.config import ROOT
    c = connect(db)
    n = Notice.model_validate_json(c.execute("SELECT json FROM notices WHERE notice_id='N1-000'").fetchone()[0])
    upsert(c, [n.model_copy(update={"raw": {"ntceSpecFileNm1": "공고서.hwpx", "ntceSpecDocUrl1": "https://www.g2b.go.kr/f"}})])
    c.close()
    asked = []
    monkeypatch.setattr(attachments, "read_lines", lambda url: asked.append(url) or ["표지", "1. 과업내용", "가상 업무"])
    monkeypatch.setenv("G2B_DATA_DIR", str(db.parent))
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=30)
    at.session_state["sel-wait"] = "N1-000"
    at.run()
    assert not at.exception and asked == []
    at.button(key="att-wait-N1-000-0").click().run()
    assert not at.exception and asked == ["https://www.g2b.go.kr/f"]
    frame = at.get("iframe")[0].proto.srcdoc
    assert "표지" in frame and "가상 업무" in frame and 'jump("line-1")' in frame
    assert any("참가 자격" in c.value and "찾지 못했습니다" in c.value for c in at.caption)
    at.button(key="att-wait-N1-000-0").click().run()
    assert len(asked) == 1  # 이미 읽은 파일은 다시 받지 않는다


def test_screen_shows_registration_deadline_and_notice_fields(db, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    from g2b_ax.config import ROOT
    c = connect(db)
    n = Notice.model_validate_json(c.execute("SELECT json FROM notices WHERE notice_id='N1-000'").fetchone()[0])
    early = (datetime.now() + timedelta(hours=5)).strftime("%Y-%m-%d %H:%M")
    upsert(c, [n.model_copy(update={"raw": {"bidQlfctRgstDt": early, "pubPrcrmntClsfcNm": "정보시스템유지관리서비스",
                                            "indstrytyLmtYn": "Y", "cmmnSpldmdMethdNm": "(없음)공동수급불허"}})])
    c.close()
    monkeypatch.setenv("G2B_DATA_DIR", str(db.parent))
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=30)
    at.session_state["sel-wait"] = "N1-000"
    at.run()
    text = " ".join(m.value for m in at.markdown)
    assert not at.exception
    assert "입찰자격 등록" in text and "하루 안에 마감" in text
    assert "정보시스템유지관리서비스" in text and "공동수급불허" in text and "업종 제한" in text


def test_decider_is_recorded_and_latest_wins(db):
    inbox.decide(db, "N1-000", "edit", "제외", user="han@example.com")
    inbox.decide(db, "N1-000", "edit", "지원 검토", user="kim@example.com")
    e = next(e for e in inbox.load_entries(db) if e.notice.notice_id == "N1-000")
    assert (e.item.human.label, e.decided_by) == ("지원 검토", "kim@example.com")
    inbox.decide(db, "N1-000", "edit", "애매")  # 로그인 없는 로컬 모드
    e = next(e for e in inbox.load_entries(db) if e.notice.notice_id == "N1-000")
    assert e.decided_by is None


def test_api_decision_is_recorded_as_api(client, settings):
    client.post("/queue/N1-000/decision", json={"action": "edit", "label": "제외"})
    e = next(e for e in inbox.load_entries(settings.data_dir / "ops.db") if e.notice.notice_id == "N1-000")
    assert e.decided_by == "api"


def test_screen_blocks_until_login_when_secrets_exist(db, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    from g2b_ax import auth
    from g2b_ax.config import ROOT
    monkeypatch.setattr(auth, "has_secrets_file", lambda: True)
    monkeypatch.setenv("G2B_DATA_DIR", str(db.parent))
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=30)
    at.secrets["auth"] = {k: "x" for k in ("redirect_uri", "cookie_secret", "client_id", "client_secret", "server_metadata_url")}
    at.secrets["team"] = {"emails": ["han@example.com"]}
    at.run()
    assert not at.exception and not at.tabs and not at.dataframe
    assert [b.label for b in at.button] == ["Google 계정으로 로그인"]


def entry(db, nid="N1-000"):
    return next(e for e in inbox.load_entries(db) if e.notice.notice_id == nid)


def test_held_notice_stays_pending_wherever_it_was_held(db):
    inbox.decide(db, "N1-000", "agree")  # AI 의견이 보류
    inbox.decide(db, "N4-000", "edit", "애매")  # 자동 지원 검토에서 보류
    assert set(ids(inbox.pending(inbox.load_entries(db)))) == {"N1-000", "N2-000", "N4-000"}
    assert entry(db).held and not entry(db, "N2-000").held
    inbox.decide(db, "N4-000", "edit", "제외")
    assert "N4-000" not in ids(inbox.pending(inbox.load_entries(db)))


def test_stale_screen_cannot_overwrite_someone_elses_decision(db):
    seen = entry(db).decision_id
    inbox.decide(db, "N1-000", "edit", "제외", user="han@example.com", seen_id=seen)
    with pytest.raises(inbox.AlreadyDecided) as e:
        inbox.decide(db, "N1-000", "edit", "지원 검토", user="kim@example.com", seen_id=seen)
    assert (e.value.label, e.value.user) == ("제외", "han@example.com")
    assert entry(db).item.human.label == "제외" and len(inbox.history(db, "N1-000")) == 1
    inbox.decide(db, "N1-000", "edit", "지원 검토", seen_id=entry(db).decision_id)
    assert entry(db).item.human.label == "지원 검토"


def test_history_keeps_who_when_and_why(db):
    inbox.decide(db, "N1-000", "edit", "제외", user="han@example.com")
    inbox.decide(db, "N1-000", "edit", "지원 검토", user="kim@example.com", note=" 과업지시서 확인 ")
    inbox.decide(db, "N1-000", "edit", "제외", note="  ")
    assert [(h.label, h.user, h.note) for h in inbox.history(db, "N1-000")] == [
        ("제외", "han@example.com", None), ("지원 검토", "kim@example.com", "과업지시서 확인"), ("제외", None, None)]


def screen(db, monkeypatch, **state):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    from g2b_ax.config import ROOT
    monkeypatch.setenv("G2B_DATA_DIR", str(db.parent))
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=30)
    for k, v in state.items():
        at.session_state[k] = v
    return at.run()


def test_decided_notice_is_locked_until_change_is_asked_for(db, monkeypatch):
    inbox.decide(db, "N1-000", "edit", "제외", user="han@example.com")
    at = screen(db, monkeypatch)
    assert not at.exception and at.tabs[2].label == "결정함 1"
    assert not [b for b in at.button if (b.key or "").startswith("pick-") and "N1-000" in b.key]
    at.button(key="change-N1-000").click().run()
    assert at.radio(key="new-N1-000").options == ["지원 검토", "보류"]
    at.radio(key="new-N1-000").set_value("지원 검토")
    at.text_input(key="why-N1-000").set_value("과업지시서 확인")
    at.button(key="save-N1-000").click().run()
    assert not at.exception
    assert [(h.label, h.note) for h in inbox.history(db, "N1-000")] == [("제외", None), ("지원 검토", "과업지시서 확인")]
    at = screen(db, monkeypatch)
    assert "과업지시서 확인" in " ".join(m.value for m in at.markdown)


def test_held_notice_is_marked_in_the_waiting_list(db, monkeypatch):
    inbox.decide(db, "N1-000", "agree", user="han@example.com")
    at = screen(db, monkeypatch, **{"sel-wait": "N1-000"})
    assert at.tabs[0].label == "결재 대기 1" and at.tabs[2].label == "결정함 0"  # 보류는 따로 센다
    assert ("보류 중", "1건") in [(m.label, m.value) for m in at.metric]
    assert at.dataframe[0].value["제목"].iloc[-1].startswith("[보류 중] ")  # 목록 끝
    assert any(t.startswith("[보류 중] ") for t in at.dataframe[0].value["제목"])
    assert any("보류 중" in c.value and "han" in c.value for c in at.caption)


def test_screen_tells_when_someone_else_decided_first(db, monkeypatch):
    at = screen(db, monkeypatch, **{"sel-wait": "N1-000"})
    real = inbox.decide

    def late(*a, **kw):  # 화면을 그린 뒤 저장하기 직전에 다른 사람이 먼저 정한다
        monkeypatch.setattr(inbox, "decide", real)
        real(db, "N1-000", "edit", "제외", user="han@example.com")
        return real(*a, **kw)

    monkeypatch.setattr(inbox, "decide", late)
    at.button(key="pick-지원 검토-N1-000").click().run()
    assert not at.exception and entry(db).item.human.label == "제외"
    assert any("han" in w.value and "제외" in w.value for w in at.warning)


def test_expired_held_notice_is_found_with_the_expired_option(db):
    inbox.decide(db, "N3-000", "edit", "애매")
    entries = inbox.load_entries(db)
    assert "N3-000" not in ids(inbox.pending(entries))
    assert "N3-000" in ids(inbox.pending(entries, include_expired=True))


def test_screen_survives_a_notice_cancelled_before_saving(db, monkeypatch):
    at = screen(db, monkeypatch, **{"sel-wait": "N1-000"})

    def cancelled(*a, **kw):
        raise ValueError("취소된 공고입니다")

    monkeypatch.setattr(inbox, "decide", cancelled)
    at.button(key="pick-제외-N1-000").click().run()
    assert not at.exception and any("취소된 공고입니다" in w.value for w in at.warning)


def boxes(at) -> list[str]:
    """st.html로 그린 칸의 내용."""
    return [h.proto.body for h in at.get("html")]


def test_box_shows_what_is_needed_and_flags_unverified_quotes(db, monkeypatch):
    c = connect(db)
    upsert(c, [notice(1).model_copy(update={"agency": "<b>기관</b>"})])
    checked = item(1).model_copy(update={"evidence": EvidenceCheck(status="verified")})
    failed = item(5).model_copy(update={"llm": LlmJudgement(label="애매", ok=False, error="시간 초과")})
    excluded = ReviewItem(notice_id="N6-000", route="auto", rule=RuleResult(
        decision="exclude", reasons=["price_above_max"], near_miss={"side": "above", "ratio": 0.08, "limit": 500_000_000}))
    upsert(c, [notice(5), notice(6).model_copy(update={"agency": "<b>기관</b>"})])
    save_review_items(c, "20261224-000000-c", [checked, failed, excluded])
    c.close()

    def box(notice_id):
        return next(b for b in boxes(screen(db, monkeypatch, **{"sel-wait": notice_id})) if 'class="facts"' in b)

    assert "공고와 일치" in box("N1-000") and "check" not in box("N1-000") and "1억원" in box("N1-000")
    assert "인용 없음" in box("N2-000") and 'class="check"' in box("N2-000")
    assert "판정 실패" in box("N5-000") and "보류" not in box("N5-000")
    at = screen(db, monkeypatch)
    assert any("&lt;b&gt;기관" in b for b in boxes(at)) and not any("<b>기관" in b for b in boxes(at))  # 외부 글자는 이스케이프
    marked = [t for t in at.dataframe[0].value["제목"] if t.startswith("[인용 확인]")]
    assert len(marked) == 1  # 확인된 것과 판정 실패는 표시하지 않는다


def test_last_decision_can_be_changed_right_away(db, monkeypatch):
    at = screen(db, monkeypatch, **{"sel-wait": "N1-000"})
    assert not [b for b in at.button if b.key == "change-last"]
    at.button(key="pick-제외-N1-000").click().run()
    at.button(key="change-last").click().run()
    at.radio(key="new-N1-000").set_value("지원 검토")
    at.button(key="save-N1-000").click().run()
    assert not at.exception and [h.label for h in inbox.history(db, "N1-000")] == ["제외", "지원 검토"]


@pytest.mark.parametrize("tab,visible", [("결재 대기 1", True), ("결정함 1", True), ("회사 소개", False), ("평가 결과", False)])
def test_last_decision_does_not_cover_forms_and_reports(db, monkeypatch, tab, visible):
    inbox.decide(db, "N1-000", "edit", "제외")
    at = screen(db, monkeypatch, last="N1-000", tabs=tab)
    assert not at.exception and any(b.key == "change-last" for b in at.button) == visible


def test_urgent_held_notice_stays_above_later_ones(db, monkeypatch):
    now = datetime.now()
    c = connect(db)
    upsert(c, [notice(1, now + timedelta(days=1)), notice(2, now + timedelta(days=9))])
    c.close()
    inbox.decide(db, "N1-000", "edit", "애매")
    at = screen(db, monkeypatch)
    titles = list(at.dataframe[0].value["제목"])
    assert titles[0].startswith("[보류 중] ") and len(titles) == 2  # 마감이 급하면 보류해도 뒤로 밀지 않는다


def shown(frame):
    """표에 실제로 보이는 글자(정렬에 쓰는 값과 다르다)."""
    import pyarrow as pa
    return pa.ipc.open_stream(frame.proto.arrow_data.styler.display_values).read_all().to_pandas()


def test_table_sorts_by_time_and_amount_not_by_text(db, monkeypatch):
    c = connect(db)
    now = datetime.now()
    rows = [(1, 4, 54_710_000), (2, 11, 113_310_000), (5, 5, 9_000_000), (6, None, None)]
    upsert(c, [notice(i, now + timedelta(days=d, hours=1) if d else None).model_copy(update={"estimated_price": price})
               for i, d, price in rows])
    save_review_items(c, "20261224-000000-c", [item(5), item(6)])
    c.close()
    frame = screen(db, monkeypatch).dataframe[0]
    table, text = frame.value, shown(frame)
    by_deadline = [text["마감"][i] for i in table["마감"].sort_values().index]
    assert by_deadline == ["D-4", "D-5", "D-11", "미기재"]
    assert frame.proto.placeholder == "미기재"
    assert str(table["마감"].dtype).startswith("datetime")  # 내려받은 CSV와 화면 낭독기에도 날짜로 나온다
    by_amount = [text["금액"][i] for i in table["금액"].sort_values().index]
    assert by_amount == ["900만원", "5,471만원", "1억 1,331만원", "금액 미기재"]


@pytest.mark.parametrize("hours,expected", [(48, None), (5, "하루 안에 마감"), (-1, "등록 마감 지남")])
def test_registration_warning_only_when_it_matters(db, monkeypatch, hours, expected):
    c = connect(db)
    when = (datetime.now() + timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M")
    upsert(c, [notice(1).model_copy(update={"raw": {"bidQlfctRgstDt": when}})])
    c.close()
    text = " ".join(m.value for m in screen(db, monkeypatch, **{"sel-wait": "N1-000"}).markdown)
    warnings = [w for w in ("하루 안에 마감", "등록 마감 지남") if w in text]
    assert "입찰자격 등록" in text and warnings == ([expected] if expected else [])


def test_urgent_notices_come_first_and_chosen_order_survives_a_decision(db, monkeypatch):
    now = datetime.now()
    c = connect(db)
    upsert(c, [notice(i, now + timedelta(days=d, hours=1)).model_copy(update={"estimated_price": p})
               for i, d, p in ((1, 9, 30), (2, 8, 10), (5, 1, 20), (6, 7, 40))])
    save_review_items(c, "20261224-000000-c", [item(5, label="제외"), item(6, label="제외")])
    c.close()
    at = screen(db, monkeypatch)

    def titles():
        return [t.removeprefix("[인용 확인] ").split()[2] for t in at.dataframe[0].value["제목"]]

    assert titles() == ["5", "2", "1", "6"]  # 3일 이내 먼저, 그다음 AI 의견 순
    at.segmented_control(key="order-wait").set_value("금액 큰 순").run()
    assert titles() == ["6", "1", "5", "2"]
    at.session_state["sel-wait"] = "N6-000"
    at.run()
    at.button(key="pick-제외-N6-000").click().run()
    assert not at.exception and titles() == ["1", "5", "2"]
    assert at.session_state["sel-wait"] == "N1-000"  # 고른 순서의 다음 공고
    at.segmented_control(key="order-wait").set_value("마감 순").run()
    assert titles() == ["5", "2", "1"]


def test_attachments_can_be_read_from_every_list(db, monkeypatch):
    c = connect(db)
    raw = {"ntceSpecFileNm1": "공고서.hwpx", "ntceSpecDocUrl1": "https://www.g2b.go.kr/f"}
    near = {"field": "estimated_price", "side": "above", "ratio": 0.05, "limit": 500_000_000}
    upsert(c, [notice(i).model_copy(update={"raw": raw}) for i in (1, 5, 6)])
    save_review_items(c, "20261224-000000-c", [
        ReviewItem(notice_id="N5-000", route="auto", rule=RuleResult(decision="exclude", reasons=["price_above_max"], near_miss=near)),
        ReviewItem(notice_id="N6-000", route="auto", rule=RuleResult(decision="exclude", reasons=["region"]))])
    c.close()
    inbox.decide(db, "N1-000", "edit", "제외")
    keys = {b.key for b in screen(db, monkeypatch).button}
    assert {"att-done-N1-000-0", "att-near-N5-000-0", "att-region-N6-000-0"} <= keys


def test_screen_without_login_settings_is_closed_to_the_outside(db, monkeypatch):
    from g2b_ax import auth
    monkeypatch.setattr(auth, "from_outside", lambda headers: True)
    at = screen(db, monkeypatch)
    assert not at.exception and not at.tabs and not at.dataframe and not at.button
    assert "로그인 설정이 없어" in at.error[0].value


def test_budget_bar_aligns_dot_with_dynamic_range():
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    if str(root / "app") not in sys.path:
        sys.path.insert(0, str(root / "app"))
    import brand

    def dot_pct(html):
        m = re.search(r'class="budget-dot([^"]*)" style="left:([0-9.]+)%"', html)
        assert m
        return float(m.group(2)), "out" in m.group(1)

    h_mid = brand.budget_bar(200_000_000, 30_000_000, 500_000_000, "2억원", "3,000만원", "5억원")
    pct, out = dot_pct(h_mid)
    assert pct == 41.1 and not out
    assert 'budget-tick" style="left:18.0%"' in h_mid
    assert 'budget-tick" style="left:82.0%"' in h_mid

    assert dot_pct(brand.budget_bar(30_000_000, 30_000_000, 500_000_000, "3,000만원", "3,000만원", "5억원")) == (18.0, False)
    assert dot_pct(brand.budget_bar(500_000_000, 30_000_000, 500_000_000, "5억원", "3,000만원", "5억원")) == (82.0, False)

    pct_hi, out_hi = dot_pct(brand.budget_bar(550_000_000, 30_000_000, 500_000_000, "5억 5,000만원", "3,000만원", "5억원"))
    assert pct_hi > 82.0 and out_hi

    h_dyn = brand.budget_bar(550_000_000, 100_000_000, 1_000_000_000, "5억 5,000만원", "1억원", "10억원")
    assert dot_pct(h_dyn) == (50.0, False)
    assert ">1억원</span>" in h_dyn and ">10억원</span>" in h_dyn
    assert 'budget-tick" style="left:18.0%"' in h_dyn and 'budget-tick" style="left:82.0%"' in h_dyn
