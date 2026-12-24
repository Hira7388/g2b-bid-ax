from datetime import datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from g2b_ax.company import CompanyError, Team, compose, load_company, load_team, save_team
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
