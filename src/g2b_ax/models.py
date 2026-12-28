"""모듈 사이의 계약(pydantic). 필드 이름 근거는 docs/design/architecture.md 3절."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Label = Literal["지원 검토", "제외", "애매"]


class Notice(BaseModel):
    notice_id: str  # 공고번호-차수
    detail_url: str | None = None
    title: str
    agency: str | None = None
    category: str = "용역"
    estimated_price: int | None = None
    deadline: datetime | None = None
    published_at: datetime | None = None
    region_limit: str | None = None
    allowed_regions: list[str] = Field(default_factory=list)  # 참가가능지역(별도 조회). 비면 제한 없음
    license_names: list[str] = Field(default_factory=list)  # 면허(업종) 제한 이름. 표시만 한다
    region_unknown: bool = False  # 지역 제한이 있을 수 있는데 확인하지 못함
    service_div: str | None = None  # 일반용역 / 기술용역
    notice_kind: str | None = None  # 등록공고 / 재공고 / 변경공고 / 취소공고
    class_name: str | None = None  # 공공조달 대분류(예: ICT 서비스)
    contract_method: str | None = None  # 계약체결방법(수의계약, 제한경쟁, 일반경쟁 …)
    award_method: str | None = None  # 낙찰방법(예: 협상에 의한 낙찰자 결정(SW사업))
    attachment_urls: list[str] = Field(default_factory=list)
    raw: dict = Field(default_factory=dict)
    source: Literal["snapshot", "ops"] = "ops"


class Profile(BaseModel):
    name: str
    categories: list[str] = ["용역"]
    price_min: int | None = None
    price_max: int | None = None
    keywords_include: list[str] = Field(default_factory=list)
    keywords_exclude: list[str] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=list)
    strengths: str = ""


class RuleResult(BaseModel):
    decision: Literal["pass", "exclude"]
    reasons: list[str] = Field(default_factory=list)
    near_miss: dict | None = None


class Reason(BaseModel):
    field: str
    quote: str


class LlmJudgement(BaseModel):
    label: Label
    reasons: list[Reason] = Field(default_factory=list, max_length=2)
    summary: str = ""
    model: str = ""
    prompt_version: str = ""
    ok: bool = True
    error: str | None = None


class QuoteCheck(BaseModel):
    field: str
    quote: str
    found: bool


class EvidenceCheck(BaseModel):
    status: Literal["verified", "unverified", "missing"]
    details: list[QuoteCheck] = Field(default_factory=list)


class HumanDecision(BaseModel):
    action: Literal["agree", "edit"]
    label: Label
    at: datetime


class ReviewItem(BaseModel):
    notice_id: str
    rule: RuleResult
    llm: LlmJudgement | None = None  # 규칙이 exclude면 LLM을 호출하지 않아 None
    evidence: EvidenceCheck | None = None
    route: Literal["auto", "queue"]
    human: HumanDecision | None = None


class DailyDigest(BaseModel):
    run_id: str
    ran_at: datetime
    fetched: int
    auto_count: int
    queue_items: list[ReviewItem] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    slack_text: str = ""
