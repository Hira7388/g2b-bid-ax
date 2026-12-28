"""로컬 API. n8n이 POST /run-daily를 부른다. 판단 로직은 여기 없고 run_daily와 inbox를 호출만 한다.

  PYTHONPATH=src python -m uvicorn g2b_ax.api:app --host 127.0.0.1 --port 8000

API_TOKEN 환경 변수(.env)를 넣으면 모든 POST에 `X-Token` 헤더가 필요하다. 127.0.0.1 밖으로 열 때는 반드시 넣는다.
"""
import os
import secrets
import subprocess
import threading
from datetime import datetime, timedelta

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from . import inbox, ops_log
from .config import ROOT, Settings, load_env
from .models import DailyDigest, Label
from .run_daily import run_from_settings

app = FastAPI(title="입찰 전결", version="0.1.0")
_running = threading.Lock()  # 수집·판정이 겹쳐 돌지 않게


def _commit() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return out.stdout.strip()[:7] if out.returncode == 0 else "unknown"


VERSION = _commit()  # 켤 때 한 번만 읽는다: 폴더의 코드가 아니라 지금 돌고 있는 코드의 버전이어야 한다


def get_settings() -> Settings:
    return Settings.load()


def check_token(x_token: str = Header(default="")) -> None:
    load_env()
    expected = os.environ.get("API_TOKEN", "")
    if expected and not secrets.compare_digest(x_token.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(401, "X-Token이 필요합니다")


def _log(s: Settings):
    return ops_log.setup(s.data_dir, [s.g2b_key, s.slack_webhook, os.environ.get("GEMINI_API_KEY", ""),
                                      os.environ.get("API_TOKEN", "")])


class Decision(BaseModel):
    action: str
    label: Label | None = None


@app.get("/health")
def health(s: Settings = Depends(get_settings)) -> dict:
    """키 값은 돌려주지 않고 설정됐는지만 알려 준다."""
    return {"ok": True, "g2b_key": bool(s.g2b_key), "gemini_key": bool(os.environ.get("GEMINI_API_KEY")),
            "slack_webhook": bool(s.slack_webhook), "model": s.gemini_model, "version": VERSION}


@app.post("/run-daily", response_model=DailyDigest, dependencies=[Depends(check_token)])
def run_daily_endpoint(send_slack: bool = False, max_llm: int = 300, since_hours: float | None = None,
                       s: Settings = Depends(get_settings)) -> DailyDigest:
    """기본은 Slack을 보내지 않는다: n8n이 응답의 slack_text를 보낸다(이중 전송 방지)."""
    if not s.g2b_key or not os.environ.get("GEMINI_API_KEY", "").strip():
        _log(s).warning("실행 거부: 키 없음")
        raise HTTPException(503, "G2B_SERVICE_KEY 또는 GEMINI_API_KEY가 없습니다")
    if not _running.acquire(blocking=False):
        _log(s).warning("실행 거부: 이미 실행 중")
        raise HTTPException(409, "이미 실행 중입니다")
    try:
        now = datetime.now().replace(microsecond=0)
        since = now - timedelta(hours=since_hours) if since_hours else None
        return run_from_settings(s, now=now, since=since, max_llm=max_llm, send_slack=send_slack)["digest"]
    finally:
        _running.release()


@app.get("/queue")
def queue(include_expired: bool = False, s: Settings = Depends(get_settings)) -> list[dict]:
    entries = inbox.pending(inbox.load_entries(s.data_dir / "ops.db"), include_expired=include_expired)
    return [{"notice_id": e.notice.notice_id, "title": e.notice.title, "agency": e.notice.agency,
             "estimated_price": e.notice.estimated_price, "deadline": e.notice.deadline,
             "detail_url": e.notice.detail_url, "held": e.held, "item": e.item.model_dump(mode="json")} for e in entries]


@app.post("/queue/{notice_id}/decision", dependencies=[Depends(check_token)])
def decision(notice_id: str, body: Decision, s: Settings = Depends(get_settings)) -> dict:
    try:
        item = inbox.decide(s.data_dir / "ops.db", notice_id, body.action, body.label, user="api")
    except KeyError:
        raise HTTPException(404, "그런 공고가 결재함에 없습니다") from None
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    _log(s).info("결정 %s action=%s label=%s", notice_id, body.action, item.human.label)
    return item.model_dump(mode="json")
