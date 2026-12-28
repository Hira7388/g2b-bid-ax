"""규칙·LLM 판정을 비교해 전결(auto)과 결재함(queue)으로 나눈다. 라우팅 표는 docs/design/architecture.md 4절.

규칙이 exclude한 공고는 LLM을 호출하지 않는다. 사람의 동의/수정은 human에 기록한다.
"""
from datetime import datetime
from typing import Protocol

from .evidence import check_evidence
from .models import (EvidenceCheck, HumanDecision, Label, LlmJudgement, Notice, Profile, ReviewItem, RuleResult)
from .rules import Rules, apply_rules


class Judger(Protocol):
    def judge(self, notice: Notice, profile: Profile) -> LlmJudgement: ...


def route(rule: RuleResult, llm: LlmJudgement | None, evidence: EvidenceCheck | None) -> str:
    if rule.decision == "exclude":
        return "auto"
    if "check:region" in rule.reasons:  # 참가할 수 있는지 사람이 확인해야 하면 전결하지 않는다
        return "queue"
    if llm is not None and llm.ok and llm.label == "지원 검토" and evidence is not None and evidence.status == "verified":
        return "auto"
    return "queue"


def process_notice(notice: Notice, profile: Profile, rules: Rules, judge: Judger) -> ReviewItem:
    rule = apply_rules(notice, rules)
    if rule.decision == "exclude":
        return ReviewItem(notice_id=notice.notice_id, rule=rule, route="auto")
    llm = judge.judge(notice, profile)
    evidence = check_evidence(notice, llm)
    return ReviewItem(notice_id=notice.notice_id, rule=rule, llm=llm, evidence=evidence,
                      route=route(rule, llm, evidence))


def process_all(notices: list[Notice], profile: Profile, rules: Rules, judge: Judger) -> list[ReviewItem]:
    return [process_notice(n, profile, rules, judge) for n in notices]


def final_label(item: ReviewItem) -> Label:
    """평가·집계용 최종 라벨. 결재함은 사람이 정하기 전까지 "애매"(사람 결정 대상)로 센다."""
    if item.human is not None:
        return item.human.label
    if item.route == "auto":
        return "제외" if item.rule.decision == "exclude" else "지원 검토"
    return "애매"


def apply_human(item: ReviewItem, action: str, label: Label, at: datetime | None = None) -> ReviewItem:
    """동의(agree)는 LLM·규칙이 제안한 라벨 그대로, 수정(edit)은 사람이 고른 라벨. 원본 항목은 바꾸지 않는다."""
    return item.model_copy(update={"human": HumanDecision(action=action, label=label, at=at or datetime.now())})


def suggested_label(item: ReviewItem) -> Label:
    """결재함에서 사람에게 보여 줄 제안 라벨: LLM 판정(없으면 규칙 결과)."""
    if item.llm is not None:
        return item.llm.label
    return "제외" if item.rule.decision == "exclude" else "애매"
