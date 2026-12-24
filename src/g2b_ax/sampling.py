"""라벨링용 표본 추출: 층화 60건을 뽑아 개발용 20 / 평가용 40으로 나눈다(시드 고정).

층은 라벨러에게 보이지 않는다(편향 방지). 모집단 비율을 대표하지 않는다: 지원 검토 후보가
드물어서 일부러 많이 섞었다. 표본의 기저 비율은 모집단 비율이 아니라 표본 구성에 달려 있다.
"""
import hashlib
import random
import re

from .models import Notice
from .rules import Rules, apply_rules

SW_KEYWORDS = re.compile(
    r"(소프트웨어|SW|개발|고도화|구축|유지보수|유지관리|시스템|플랫폼|홈페이지|앱|웹|AI|인공지능|데이터|클라우드|정보화|DB|전산)")

# 규칙 제외 중 "SW 지원 검토였을 가능성이 있는" 공고만 excl_sw로 모은다(유지관리·시스템 같은 흔한 말은 제외)
STRONG_SW = re.compile(r"(소프트웨어|SW|개발|고도화|구축|플랫폼|홈페이지|앱|웹|AI|인공지능|데이터|클라우드|DB)")

# 층 이름: 규칙 결과 × 제목에 SW 키워드가 있는지. 총 60건, 개발용은 각 층의 약 1/3
DEFAULT_QUOTAS = {
    "pass_sw": (8, 16),     # (개발, 평가) 규칙 통과, SW 키워드 있음
    "pass_other": (4, 8),   # 규칙 통과, SW 키워드 없음
    "excl_sw": (5, 11),     # 규칙 제외, SW 키워드 있음(취소공고 제외): 규칙의 오제외를 재는 층
    "excl_other": (3, 5),   # 규칙 제외, SW 키워드 없음(취소공고 포함)
}


def stratum_of(notice: Notice, rules: Rules) -> str:
    res = apply_rules(notice, rules)
    sw = bool(SW_KEYWORDS.search(notice.title))
    if res.decision == "pass":
        return "pass_sw" if sw else "pass_other"
    if STRONG_SW.search(notice.title) and not any(r.startswith("notice_kind:") for r in res.reasons):
        return "excl_sw"  # 취소공고는 SW처럼 보여도 규칙 오제외 측정에 쓰지 않는다
    return "excl_other"


def draw(notices: list[Notice], rules: Rules, seed: int, quotas: dict | None = None) -> list[dict]:
    """각 층에서 (개발+평가) 건수를 뽑고 split을 붙인다. 층 안 건수가 모자라면 ValueError."""
    quotas = quotas or DEFAULT_QUOTAS
    pools: dict[str, list[Notice]] = {k: [] for k in quotas}
    for n in sorted(notices, key=lambda n: n.notice_id):
        s = stratum_of(n, rules)
        if s in pools:
            pools[s].append(n)
    rng = random.Random(seed)
    out = []
    for stratum, (n_dev, n_eval) in quotas.items():
        pool = pools[stratum]
        if len(pool) < n_dev + n_eval:
            raise ValueError(f"층 {stratum}: 후보 {len(pool)}건 < 필요 {n_dev + n_eval}건")
        picked = rng.sample(pool, n_dev + n_eval)
        for i, n in enumerate(picked):
            out.append({"notice": n, "stratum": stratum, "split": "dev" if i < n_dev else "eval"})
    rng.shuffle(out)  # 라벨 시트에서 층이 뭉쳐 보이지 않게 섞는다
    return out


def eval_ids_hash(ids: list[str]) -> str:
    return hashlib.sha256("\n".join(sorted(ids)).encode("utf-8")).hexdigest()
