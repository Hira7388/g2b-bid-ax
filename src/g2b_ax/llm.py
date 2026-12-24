"""LLM 호출부(한 곳). 모델 이름·온도는 config에서, 프롬프트는 config/prompts/judge.vN.md에서 읽는다.

스키마 위반·503·429·타임아웃은 제한 횟수 재시도(백오프)하고, 끝내 실패하면 label="애매", ok=False로 돌려
사람에게 넘긴다. 같은 입력은 캐시한다(성공한 결과만). 호출 수·지연·재시도·위반·실패를 stats에 기록한다.
"""
import hashlib
import http.client
import json
import sqlite3
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .config import ROOT
from .models import LlmJudgement, Notice, Profile, Reason

BASE = "https://generativelanguage.googleapis.com/v1beta"
TRANSIENT = {429, 500, 502, 503, 504}
LABELS = ["지원 검토", "제외", "애매"]
# 근거로 인용할 수 있는 공고 필드(키 이름). evidence.py가 같은 키로 값을 대조한다.
FIELD_KEYS = ["title", "agency", "class_name", "estimated_price", "contract_method", "award_method",
              "notice_kind", "region_limit", "allowed_regions"]
FIELD_LABELS = {"title": "제목", "agency": "기관", "class_name": "분류", "estimated_price": "추정가격(원)",
                "contract_method": "계약방법", "award_method": "낙찰방법", "notice_kind": "공고종류",
                "region_limit": "지역제한", "allowed_regions": "참가가능지역"}

SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "label": {"type": "STRING", "enum": LABELS},
        "reasons": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
            "field": {"type": "STRING", "enum": FIELD_KEYS}, "quote": {"type": "STRING"}},
            "required": ["field", "quote"]}},
        "summary": {"type": "STRING"},
    },
    "required": ["label", "reasons", "summary"],
}

Transport = Callable[[str, dict, float], tuple[int, str]]  # (model, 요청 본문, timeout) -> (HTTP 상태, 본문)


class SchemaViolation(Exception):
    pass


@dataclass
class LlmStats:
    calls: int = 0          # 실제 API 호출(재시도 포함)
    cache_hits: int = 0
    retries: int = 0
    schema_violations: int = 0
    failures: int = 0       # 끝내 실패해 "애매"로 넘긴 건수
    latency_total: float = 0.0


def gemini_transport(api_key: str) -> Transport:
    def send(model: str, body: dict, timeout: float) -> tuple[int, str]:
        req = urllib.request.Request(
            f"{BASE}/models/{model}:generateContent", data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", errors="replace")
    return send


class LlmCache:
    """입력 해시 -> 판정 JSON. 경로가 ':memory:'면 프로세스 안에서만 유지."""

    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.execute("CREATE TABLE IF NOT EXISTS llm_cache (key TEXT PRIMARY KEY, json TEXT NOT NULL)")

    def get(self, key: str) -> LlmJudgement | None:
        row = self.conn.execute("SELECT json FROM llm_cache WHERE key=?", (key,)).fetchone()
        return LlmJudgement.model_validate_json(row[0]) if row else None

    def put(self, key: str, j: LlmJudgement) -> None:
        self.conn.execute("INSERT OR REPLACE INTO llm_cache VALUES (?,?)", (key, j.model_dump_json()))
        self.conn.commit()


def field_text(n: Notice, key: str) -> str | None:
    """프롬프트에 보내고 근거를 대조하는 값. 목록은 쉼표로 잇고, 비었으면 None."""
    v = getattr(n, key)
    if isinstance(v, list):
        v = ", ".join(v)
    return None if v in (None, "") else str(v)


def render_prompt(template: str, notice: Notice, profile: Profile) -> str:
    prof = [f"- 이름: {profile.name}", f"- 업무구분: {', '.join(profile.categories)}"]
    if profile.price_min is not None or profile.price_max is not None:
        prof.append(f"- 금액 범위: {profile.price_min or 0:,}원 ~ {profile.price_max or 0:,}원")
    if profile.regions:
        prof.append(f"- 소재지: {', '.join(profile.regions)}")
    if profile.keywords_include:
        prof.append(f"- 관심 키워드: {', '.join(profile.keywords_include)}")
    if profile.strengths:
        prof.append(f"- 강점: {profile.strengths}")
    lines = []
    for key in FIELD_KEYS:
        text = field_text(notice, key)
        if key == "allowed_regions" and notice.region_unknown:
            text = "(확인하지 못함)"
        lines.append(f"- {key}({FIELD_LABELS[key]}): {text if text is not None else '(없음)'}")
    return template.replace("{profile}", "\n".join(prof)).replace("{notice}", "\n".join(lines))


def parse_judgement(text: str, model: str, prompt_version: str) -> LlmJudgement:
    try:
        resp = json.loads(text)
        raw = resp["candidates"][0]["content"]["parts"][0]["text"]
        d = json.loads(raw)
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as e:
        raise SchemaViolation(f"응답 해석 실패: {type(e).__name__}") from None
    if not isinstance(d, dict) or d.get("label") not in LABELS:
        raise SchemaViolation("label 값이 열거형이 아님")
    reasons = d.get("reasons")
    if not isinstance(reasons, list) or len(reasons) > 2:
        raise SchemaViolation("reasons가 목록이 아니거나 3개 이상")
    out = []
    for r in reasons:
        if not isinstance(r, dict) or r.get("field") not in FIELD_KEYS or not isinstance(r.get("quote"), str) or not r["quote"].strip():
            raise SchemaViolation("reasons 항목 형식 위반")
        out.append(Reason(field=r["field"], quote=r["quote"]))
    if not isinstance(d.get("summary"), str):
        raise SchemaViolation("summary 누락")
    return LlmJudgement(label=d["label"], reasons=out, summary=d["summary"], model=model,
                        prompt_version=prompt_version, ok=True)


class Judge:
    def __init__(self, model: str, temperature: float, transport: Transport, *,
                 prompt_path: Path = ROOT / "config" / "prompts" / "judge.v1.md", cache: LlmCache | None = None,
                 retries: int = 3, backoff: float = 2.0, timeout: float = 60,
                 sleep: Callable[[float], None] = time.sleep):
        self.model, self.temperature, self.transport = model, temperature, transport
        self.template = Path(prompt_path).read_text(encoding="utf-8")
        self.prompt_version = Path(prompt_path).stem.split(".")[-1]  # judge.v1 -> v1
        self.cache, self.retries, self.backoff, self.timeout, self.sleep = cache, retries, backoff, timeout, sleep
        self.stats = LlmStats()

    def _key(self, prompt: str) -> str:
        blob = json.dumps({"m": self.model, "v": self.prompt_version, "t": self.temperature, "p": prompt}, ensure_ascii=False)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def judge(self, notice: Notice, profile: Profile) -> LlmJudgement:
        prompt = render_prompt(self.template, notice, profile)
        key = self._key(prompt)
        if self.cache and (hit := self.cache.get(key)):
            self.stats.cache_hits += 1
            return hit
        body = {"contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": self.temperature, "responseMimeType": "application/json",
                                     "responseSchema": SCHEMA}}
        error = "알 수 없는 오류"
        for attempt in range(self.retries + 1):
            if attempt:
                self.stats.retries += 1
                self.sleep(self.backoff * (2 ** (attempt - 1)))
            t0 = time.time()
            try:
                self.stats.calls += 1
                status, text = self.transport(self.model, body, self.timeout)
                self.stats.latency_total += time.time() - t0
            except (OSError, http.client.HTTPException) as e:  # 타임아웃·네트워크·응답이 중간에 끊김
                self.stats.latency_total += time.time() - t0
                error = f"{type(e).__name__}"
                continue
            if status in TRANSIENT:
                error = f"HTTP {status}"
                continue
            if status != 200:
                error = f"HTTP {status}"  # 400·401·402·403 등은 재시도해도 같다
                break
            try:
                result = parse_judgement(text, self.model, self.prompt_version)
            except SchemaViolation as e:
                self.stats.schema_violations += 1
                error = str(e)
                continue
            if self.cache:
                self.cache.put(key, result)
            return result
        self.stats.failures += 1
        return LlmJudgement(label="애매", ok=False, error=error, model=self.model, prompt_version=self.prompt_version)
