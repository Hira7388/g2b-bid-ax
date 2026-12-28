"""결재함 화면의 팀 로그인 판단(ADR-0012). 로그인 자체는 Streamlit의 st.login(OIDC)이 하고, 여기는 들일지만 정한다.

secrets 파일이 없으면 로그인 없는 로컬 모드다. 이때 이 PC가 아닌 곳에서 온 접속은 막는다. 파일이 있는데 설정이 잘못됐으면 열지 않는다.
"""
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .config import ROOT

AUTH_KEYS = ("redirect_uri", "cookie_secret", "client_id", "client_secret", "server_metadata_url")


@dataclass(frozen=True)
class Gate:
    state: str  # local | ok | login | denied | broken | closed
    email: str | None = None


def has_secrets_file() -> bool:
    return any((base / ".streamlit" / "secrets.toml").exists() for base in (ROOT, ROOT / "app", Path.cwd(), Path.home()))


def from_outside(headers: Mapping) -> bool:
    """이 PC의 브라우저가 아닌 접속인가. 터널은 바깥 주소를 Host로 보내거나 프록시 헤더를 붙인다.

    서버에서 secrets.toml이 빠져도 결재함이 그대로 열리지 않게 하는 안전장치다. 모르면 밖으로 본다.
    """
    names = {str(k).lower(): str(v) for k, v in headers.items()}
    if any(k in ("forwarded", "via", "x-real-ip", "true-client-ip") or k.startswith(("cf-", "x-forwarded-")) for k in names):
        return True
    return urlsplit(f"//{names.get('host', '')}").hostname not in ("localhost", "127.0.0.1", "::1")


def gate(configured: bool, secrets: Mapping, user: Mapping, outside: bool = False) -> Gate:
    if not configured:
        return Gate("closed" if outside else "local")
    login, team = secrets.get("auth"), secrets.get("team")
    emails = team.get("emails") if isinstance(team, Mapping) else None
    if not isinstance(login, Mapping) or not all(login.get(k) for k in AUTH_KEYS) or not isinstance(emails, (list, tuple)):
        return Gate("broken")
    if not user.get("is_logged_in"):
        return Gate("login")
    email = str(user.get("email") or "").strip().lower()
    allowed = {str(x).strip().lower() for x in emails}
    if user.get("email_verified") is not True or not email or email not in allowed:
        return Gate("denied", email or None)
    return Gate("ok", email)
