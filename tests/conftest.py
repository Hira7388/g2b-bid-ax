import pytest

from g2b_ax import auth


@pytest.fixture(autouse=True)
def no_local_secrets(monkeypatch):
    """개발 PC에 실제 secrets.toml이 있어도 화면 테스트는 로그인 없는 모드로 돈다. 로그인 테스트는 다시 바꾼다."""
    monkeypatch.setattr(auth, "has_secrets_file", lambda: False)


@pytest.fixture(autouse=True)
def request_from_this_pc(monkeypatch, request):
    """AppTest에는 실제 접속이 없어 헤더가 비어 있다. 이 PC에서 연 것으로 본다."""
    if "test_auth" not in request.node.nodeid:
        monkeypatch.setattr(auth, "from_outside", lambda headers: False)
