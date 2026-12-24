"""나라장터 OpenAPI 수집. 공고 목록을 페이지 단위로 받아 원본 dict로 돌려준다.

정규화(Notice 변환)는 필드 이름이 확정된 뒤 `normalize`에서 한다.
"""
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from datetime import datetime

Fetcher = Callable[[str, float], tuple[int, str]]  # (url, timeout) -> (HTTP 상태, 본문)


class CollectError(Exception):
    pass


class TransientError(CollectError):
    """재시도할 만한 오류(429, 5xx)."""


# 담당자 이름·연락처는 저장하지 않는다(기획서 개인정보 원칙). 수집 단계에서 지운다.
PERSONAL_FIELDS = frozenset({
    "ntceInsttOfclNm", "ntceInsttOfclTelNo", "ntceInsttOfclEmailAdrs",
    "dminsttOfclEmailAdrs", "exctvNm", "crdtrNm",
})


def scrub(item: dict) -> dict:
    return {k: v for k, v in item.items() if k not in PERSONAL_FIELDS}


def _urlopen(url: str, timeout: float) -> tuple[int, str]:
    req = urllib.request.Request(url, headers={"User-Agent": "g2b-ax"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")


def decode_key(key: str) -> str:
    """Encoding 키(%포함)를 Decoding 키로 바꾼다. urlencode가 한 번만 인코딩하도록."""
    return urllib.parse.unquote(key) if "%" in key else key


def build_url(base_url: str, op: str, key: str, begin: datetime, end: datetime,
              page: int, rows: int) -> str:
    params = {
        "serviceKey": decode_key(key), "pageNo": page, "numOfRows": rows, "type": "json",
        "inqryDiv": 1, "inqryBgnDt": begin.strftime("%Y%m%d%H%M"), "inqryEndDt": end.strftime("%Y%m%d%H%M"),
    }
    return f"{base_url.rstrip('/')}/{op}?{urllib.parse.urlencode(params)}"


def parse_page(body: str) -> tuple[int, list[dict]]:
    """응답 본문에서 (전체 건수, 공고 목록)을 꺼낸다. 오류 응답이면 CollectError."""
    try:
        data = json.loads(body)
    except json.JSONDecodeError as e:
        raise CollectError("JSON이 아닌 응답") from e
    if isinstance(data, dict) and "nkoneps.com.response.ResponseError" in data:  # 예: 07 입력범위값 초과
        h = data["nkoneps.com.response.ResponseError"].get("header", {})
        raise CollectError(f"resultCode={h.get('resultCode')} {h.get('resultMsg')}")
    resp = data.get("response") if isinstance(data, dict) else None
    if not resp:
        raise CollectError("response 키 없음")
    header = resp.get("header", {})
    if str(header.get("resultCode")) != "00":
        raise CollectError(f"resultCode={header.get('resultCode')} {header.get('resultMsg')}")
    body_ = resp.get("body", {})
    items = body_.get("items") or []
    if isinstance(items, dict):  # 1건이면 dict로 오는 경우 대비
        items = items.get("item", items)
        items = [items] if isinstance(items, dict) else items
    items = [it.get("item", it) if isinstance(it, dict) and set(it) == {"item"} else it for it in items]
    try:
        total = int(body_.get("totalCount", 0))
    except (TypeError, ValueError) as e:
        raise CollectError("totalCount가 숫자가 아님") from e
    return total, items


def fetch_all(base_url: str, op: str, key: str, begin: datetime, end: datetime, *,
              rows: int = 100, retries: int = 3, backoff: float = 2.0, timeout: float = 60,
              fetcher: Fetcher = _urlopen, sleep: Callable[[float], None] = time.sleep) -> Iterator[dict]:
    """모든 페이지를 받아 공고를 하나씩 내준다. 일시적 오류(5xx, 429, 네트워크)는 재시도한다."""
    page, seen = 1, 0
    while True:
        url = build_url(base_url, op, key, begin, end, page, rows)
        for attempt in range(retries + 1):
            try:
                status, body = fetcher(url, timeout)
                if status in (429, 500, 502, 503, 504):
                    raise TransientError(f"HTTP {status}")
                if status != 200:
                    raise CollectError(f"HTTP {status}")  # 재시도하지 않는 오류
                total, items = parse_page(body)
                break
            except (CollectError, OSError) as e:
                transient = isinstance(e, (OSError, TransientError))
                if not transient or attempt == retries:
                    raise CollectError(str(e).replace(key, "***")) from None
                sleep(backoff * (2 ** attempt))
        if not items and seen < total:  # 빈 페이지를 끝으로 여기면 나머지를 조용히 잃는다
            raise CollectError(f"{total}건 중 {seen}건만 받음(덜 받음)")
        yield from (scrub(it) for it in items)
        seen += len(items)
        if not items or seen >= total:
            return
        page += 1
