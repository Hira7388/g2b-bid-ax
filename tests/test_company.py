from datetime import datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from g2b_ax.company import (CompanyChanged, CompanyError, Team, changes, compose, load_company, load_team,
                            save_team)
from g2b_ax.config import Settings
from g2b_ax.rules import load_profile, load_rules
from g2b_ax.run_daily import run_daily

ROOT = Path(__file__).resolve().parent.parent


def team(**kw) -> Team:
    return Team(**{"name": "가상 팀", "makes": ["모바일 앱"], "price_min": 10_000_000, "price_max": 90_000_000} | kw)


def test_defaults_without_file(tmp_path):
    assert load_company(tmp_path) == (load_profile(), load_rules())


def test_saved_values_reach_profile_and_rules(tmp_path):
    save_team(tmp_path, team(good_at="지도 화면"))
    profile, rules = load_company(tmp_path)
    assert load_team(tmp_path).good_at == "지도 화면"
    assert (profile.name, profile.price_min, rules.price_min, rules.price_max) == ("가상 팀", 10_000_000, 10_000_000, 90_000_000)
    assert profile.keywords_include == load_profile().keywords_include  # 비우면 기본 키워드


def test_compose_adds_no_sentence_of_its_own():
    assert compose(["AI"], "  ", "장비 납품") == "주로 만드는 것: AI / 하지 않는 일: 장비 납품"


@pytest.mark.parametrize("kw", [{"price_min": 100_000_000}, {"makes": []}, {"name": ""}])
def test_rejects_bad_input(kw):
    with pytest.raises(ValidationError):
        team(**kw)


def test_screen_saves_company_without_ops_db(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("G2B_DATA_DIR", str(tmp_path))
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=30).run()
    at.multiselect(key="c-makes").select("AI").run()
    at.button(key="c-save").click().run()
    assert load_team(tmp_path).makes == ["AI"]


@pytest.mark.parametrize("content", ["", "teams: []", "teams: [", "x: 1", "teams:\n- {name: a, makes: [zz], price_min: 0, price_max: 90000000}"])
def test_broken_file_stops_daily_run_before_saving_notices(tmp_path, content):
    s = Settings(g2b_key="K", base_url="http://x", data_dir=tmp_path, gemini_model="m", temperature=0.0, slack_webhook="")
    (tmp_path / "company.yaml").write_text(content, encoding="utf-8")
    with pytest.raises(CompanyError):
        run_daily(s, collect=lambda b, e: pytest.fail("수집하면 안 된다"), judge=None, post=None, now=datetime(2026, 12, 23, 8, 30))


@pytest.mark.parametrize("content", [b"teams: []", "teams: 한글".encode("cp949")])
def test_screen_reports_broken_file_and_hides_save(tmp_path, monkeypatch, content):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    (tmp_path / "company.yaml").write_bytes(content)
    monkeypatch.setenv("G2B_DATA_DIR", str(tmp_path))
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=30).run()
    assert not at.exception and "company.yaml" in at.error[0].value
    assert not [b for b in at.button if b.key == "c-save"]


def test_changes_record_who_and_which_fields(tmp_path):
    save_team(tmp_path, team(), user="han@example.com")
    save_team(tmp_path, team(price_max=95_000_000, good_at="지도"), user="kim@example.com")
    save_team(tmp_path, team(price_max=95_000_000, good_at="지도"), user="kim@example.com")  # 바뀐 것이 없으면 적지 않는다
    got = changes(tmp_path)
    assert [(c.user, c.fields) for c in got] == [("han@example.com", ["처음 저장"]), ("kim@example.com", ["잘하는 것", "최대 금액"])]


def test_someone_elses_change_is_not_overwritten(tmp_path):
    save_team(tmp_path, team(), user="han@example.com", seen=None)
    with pytest.raises(CompanyChanged) as e:
        save_team(tmp_path, team(name="내 것"), user="kim@example.com", seen=None)  # 화면을 열 때는 파일이 없었다
    assert e.value.user == "han@example.com" and load_team(tmp_path).name == "가상 팀"
    save_team(tmp_path, team(name="내 것"), user="kim@example.com", seen=team())
    assert load_team(tmp_path).name == "내 것"


def test_company_screen_shows_history_and_refuses_a_stale_save(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    save_team(tmp_path, team(), user="han@example.com")
    monkeypatch.setenv("G2B_DATA_DIR", str(tmp_path))
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=30).run()
    assert any("han" in c.value and "처음 저장" in c.value for c in at.caption)
    save_team(tmp_path, team(name="다른 사람이 바꿈"), user="kim@example.com")
    at.text_input(key="c-name").set_value("내가 바꿈").run()
    at.button(key="c-save").click().run()
    assert not at.exception and load_team(tmp_path).name == "다른 사람이 바꿈"
    assert any("kim" in e.value for e in at.error)


def test_broken_history_line_is_skipped(tmp_path):
    save_team(tmp_path, team(), user="han@example.com")
    path = tmp_path / "company_history.jsonl"
    path.write_text('{"at": "2026-12\n[]\n{"at": "x", "user": null, "fields": []}\n' + path.read_text(encoding="utf-8"), encoding="utf-8")
    assert [c.user for c in changes(tmp_path)] == ["han@example.com"]


def test_failed_history_write_leaves_company_unchanged(tmp_path):
    save_team(tmp_path, team())
    (tmp_path / "company_history.jsonl").unlink()
    (tmp_path / "company_history.jsonl").mkdir()  # 쓸 수 없는 상태
    with pytest.raises(OSError):
        save_team(tmp_path, team(name="새 이름"))
    assert load_team(tmp_path).name == "가상 팀"
