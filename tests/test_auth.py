"""팀 로그인 판단과 결정자 기록. Google에 접속하지 않는다."""
import pytest

from g2b_ax import auth, inbox
from g2b_ax.store import connect

AUTH = {k: "x" for k in ("redirect_uri", "cookie_secret", "client_id", "client_secret", "server_metadata_url")}
SECRETS = {"auth": AUTH, "team": {"emails": ["Han@Example.com "]}}
OK_USER = {"is_logged_in": True, "email": "han@example.com", "email_verified": True}


def test_without_secrets_file_screen_is_local_and_open():
    assert auth.gate(False, {}, {}) == auth.Gate("local")


def test_allowed_verified_email_passes():
    assert auth.gate(True, SECRETS, OK_USER) == auth.Gate("ok", "han@example.com")


def test_not_logged_in_is_asked_to_log_in():
    assert auth.gate(True, SECRETS, {"is_logged_in": False}).state == "login"


@pytest.mark.parametrize("user", [
    {**OK_USER, "email": "other@example.com"}, {**OK_USER, "email_verified": False},
    {**OK_USER, "email": None}, {"is_logged_in": True, "email": "han@example.com"}])
def test_other_accounts_are_denied(user):
    assert auth.gate(True, SECRETS, user).state == "denied"


@pytest.mark.parametrize("secrets", [{}, {"Auth": {}}, {"auth": {}}, {"auth": AUTH},
                                     {"auth": AUTH, "team": {"emails": []}},
                                     {"auth": AUTH, "team": {"emails": "han@example.com"}},
                                     {"auth": AUTH, "team": "han@example.com"}, {"auth": "x", "team": SECRETS["team"]},
                                     {"auth": {**AUTH, "client_secret": ""}, "team": SECRETS["team"]},
                                     {"auth": {"client_id": "x"}, "team": SECRETS["team"]}])
def test_broken_settings_never_open_the_screen(secrets):
    assert auth.gate(True, secrets, OK_USER).state in ("broken", "denied")


@pytest.mark.parametrize("where", ["", "app"])
def test_secrets_next_to_the_script_also_turn_login_on(tmp_path, monkeypatch, where):
    """Streamlit은 화면 스크립트 옆(app/.streamlit)의 secrets도 읽는다. 놓치면 로그인 없이 열린다."""
    monkeypatch.undo()  # conftest가 바꿔 둔 has_secrets_file을 되돌린다
    monkeypatch.setattr(auth, "ROOT", tmp_path)
    monkeypatch.setattr(auth.Path, "cwd", lambda: tmp_path / "elsewhere")
    monkeypatch.setattr(auth.Path, "home", lambda: tmp_path / "home")
    assert auth.has_secrets_file() is False
    (tmp_path / where / ".streamlit").mkdir(parents=True)
    (tmp_path / where / ".streamlit" / "secrets.toml").write_text("")
    assert auth.has_secrets_file() is True


@pytest.mark.parametrize("headers,outside", [
    ({"Host": "localhost:8501"}, False), ({"host": "127.0.0.1:8501"}, False), ({"Host": "[::1]:8501"}, False),
    ({"Host": "bid.example.com"}, True), ({"Host": "192.168.0.5:8501"}, True), ({"Host": "localhost.example.com"}, True),
    ({"Host": ""}, True), ({"X-Other": "1"}, True),
    ({"Host": "localhost:8501", "Cf-Ray": "1"}, True), ({"Host": "localhost:8501", "x-forwarded-for": "1.2.3.4"}, True),
    ({"Host": "localhost:8501", "X-Forwarded-Proto": "https"}, True), ({"Host": "localhost:8501", "X-Real-IP": "1.2.3.4"}, True),
    ({"Host": "localhost:8501", "Via": "1.1 proxy"}, True)])
def test_request_from_outside_is_recognised(headers, outside):
    assert auth.from_outside(headers) is outside


def test_without_login_settings_outside_requests_are_closed():
    assert auth.gate(False, {}, {}, outside=True) == auth.Gate("closed")
    assert auth.gate(True, SECRETS, OK_USER, outside=True).state == "ok"  # 로그인 설정이 있으면 밖에서도 쓴다
