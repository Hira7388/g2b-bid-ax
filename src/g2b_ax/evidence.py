"""근거 검증: LLM이 인용한 문구가 공고 필드에 실제로 있는지 코드가 대조한다.

- 문자열 필드: 공백을 없애고 대소문자를 무시한 뒤 부분 문자열로 찾는다(엄격 일치).
- 금액(estimated_price): 인용문 속 금액 표기(쉼표, 원, 만·천만·억)를 숫자로 풀어 값이 정확히 같아야 한다.
- 의역·반올림("약 1억")은 일치로 보지 않는다(unverified). 거르지 않고 사람에게 보인다.
"""
import re

from .llm import FIELD_KEYS, field_text
from .models import EvidenceCheck, LlmJudgement, Notice, QuoteCheck

_TOKEN = re.compile(r"(\d[\d,]*(?:\.\d+)?)|([억만천백])")
_BIG = {"억": 10**8, "만": 10**4}
_SMALL = {"천": 10**3, "백": 10**2}
# 근사 표현만 거른다("약정금액" 같은 단어 속 '약'은 허용)
_APPROX = re.compile(r"약\s*\d|대략|정도|가량|내외|쯤|이상|이하|초과|미만|넘")
MIN_QUOTE_CHARS = 4  # 이보다 짧은 인용은 필드 값 전체와 같을 때만 인정(한 글자 "스" 같은 무의미한 인용 방지)


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s).lower()


def parse_krw_all(text: str) -> list[int]:
    """인용문 속 금액 표기를 각각 정수로 푼다: "3천5백만원" -> 35,000,000, "1억 2천만원" -> 120,000,000.

    금액 사이에 다른 글자가 끼면 별개의 금액으로 센다("45,000,000원(부가세 포함 49,500,000원)" -> 두 개).
    """
    amounts: list[int] = []
    total, group, pending, last_end = 0.0, 0.0, None, None

    def flush():
        nonlocal total, group, pending
        if total or group or pending is not None:
            amounts.append(round(total + group + (pending or 0)))
        total, group, pending = 0.0, 0.0, None

    for m in _TOKEN.finditer(text):
        if last_end is not None and text[last_end:m.start()].strip() not in ("", "원"):
            flush()
        if m.group(1):
            if pending is not None:  # 단위 없이 숫자가 이어지면 새 금액
                flush()
            pending = float(m.group(1).replace(",", ""))
        elif m.group(2) in _SMALL:
            group += (1 if pending is None else pending) * _SMALL[m.group(2)]
            pending = None
        else:  # 만, 억
            g = group + (pending or 0) or 1
            total += g * _BIG[m.group(2)]
            group, pending = 0.0, None
        last_end = m.end()
    flush()
    return amounts


def parse_krw(text: str) -> int | None:
    """금액이 하나일 때의 값. 없으면 None, 둘 이상이면 첫 번째."""
    a = parse_krw_all(text)
    return a[0] if a else None


def _found(notice: Notice, field: str, quote: str) -> bool:
    if not quote.strip():
        return False
    if field == "estimated_price":
        if _APPROX.search(quote) or notice.estimated_price is None:  # "약 1억" 같은 근사 표현은 정확한 인용이 아니다
            return False
        amounts = parse_krw_all(quote)
        return bool(amounts) and all(a == notice.estimated_price for a in amounts)  # 금액이 둘 이상이면 전부 일치해야 한다
    if field in FIELD_KEYS:
        value = field_text(notice, field)
        if value is None:
            return False
        q, v = _norm(quote), _norm(value)
        return q in v and (len(q) >= MIN_QUOTE_CHARS or q == v)
    return False


def check_evidence(notice: Notice, judgement: LlmJudgement) -> EvidenceCheck:
    if not judgement.ok or not judgement.reasons:
        return EvidenceCheck(status="missing")
    details = [QuoteCheck(field=r.field, quote=r.quote, found=_found(notice, r.field, r.quote)) for r in judgement.reasons]
    return EvidenceCheck(status="verified" if all(d.found for d in details) else "unverified", details=details)
