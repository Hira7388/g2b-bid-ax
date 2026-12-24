"""용역 공고를 기간 단위로 받아 원본 JSON Lines로 저장한다(저장소 밖 data 폴더).

사용: python scripts/collect_snapshot.py --days 7 --out raw_servc_7d.jsonl
호출 횟수와 건수만 출력한다(키·공고 내용은 출력하지 않는다).
"""
import argparse
import json
import sys
from datetime import datetime, time, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from g2b_ax.collector import CollectError, fetch_all  # noqa: E402
from g2b_ax.config import SERVC_OPERATION, Settings  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--out", default="raw_servc.jsonl")
    ap.add_argument("--rows", type=int, default=100)
    a = ap.parse_args()
    s = Settings.load()
    if not s.g2b_key:
        print("G2B_SERVICE_KEY 없음", file=sys.stderr)
        return 1
    end = datetime.now()
    # 조회 범위는 7일 미만만 허용(07 입력범위값 초과). 오늘 포함 N일 = (N-1)일 전 자정부터
    begin = datetime.combine(end.date() - timedelta(days=max(1, min(a.days, 7)) - 1), time.min)
    out = s.data_dir / "raw" / a.out
    out.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    try:
        with out.open("w", encoding="utf-8") as f:
            for it in fetch_all(s.base_url, SERVC_OPERATION, s.g2b_key, begin, end, rows=a.rows):
                f.write(json.dumps(it, ensure_ascii=False) + "\n")
                n += 1
    except CollectError as e:
        print(f"수집 실패(여기까지 {n}건 저장): {e}", file=sys.stderr)
        return 2
    print(f"{n}건 저장: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
