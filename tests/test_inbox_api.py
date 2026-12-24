from datetime import datetime, timedelta

import pytest

from g2b_ax import inbox
from g2b_ax.config import Settings
from g2b_ax.models import LlmJudgement, Notice, ReviewItem, RuleResult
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
    at.button(key="pick-애매-N1-000").click().run()
    assert not at.exception and at.tabs[0].label == "결재 대기 1"
    assert connect(db).execute("SELECT notice_id, action, label FROM human_log").fetchall() == [("N1-000", "agree", "애매")]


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


def test_screen_uses_plain_words_dday_and_lets_a_decision_be_changed(db, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    from g2b_ax.config import ROOT
    monkeypatch.setenv("G2B_DATA_DIR", str(db.parent))
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=30)
    at.session_state["sel-wait"] = "N1-000"
    at.run()
    assert [t.label.split()[0] for t in at.tabs] == ["결재", "자동", "결정함", "금액", "참가", "회사", "평가"]
    assert [(m.label, m.value) for m in at.metric] == [("먼저 볼 것", "2건"), ("마감 3일 이내", "0건"), ("AI가 제외로 본 것", "0건")]
    table = at.dataframe[0].value
    assert list(table.columns) == ["마감", "제목", "금액", "AI 의견"] and len(table) == 2
    assert table["마감"][0].startswith("D-") and table["AI 의견"].tolist() == ["지원 검토", "보류"]
    assert not at.expander
    text = " ".join(m.value for m in at.markdown if not m.value.startswith("# 평가 결과"))
    assert "AI 의견" in text and "LLM" not in text
    at.button(key="pick-애매-N1-000").click().run()
    at.run()  # st.rerun 뒤의 화면을 새로 그린다
    at.button(key="pick-제외-N1-000").click().run()  # 결정함에서 다시 고친다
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
