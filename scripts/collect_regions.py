"""고정 스냅샷 공고의 참가가능지역을 받아 `G2B_DATA_DIR/regions_snapshot.json`에 저장한다(평가용, 1회).

사용: python scripts/collect_regions.py
스냅샷은 고치지 않는다. 파일이 이미 있으면 덮어쓰지 않는다. 지역을 붙이는 데 필요한 세 필드만 남긴다.
"""
import json
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from backfill_regions import fetch_range  # noqa: E402
from g2b_ax import eligibility  # noqa: E402
from g2b_ax.collector import CollectError, fetch_all  # noqa: E402
from g2b_ax.config import Settings  # noqa: E402
from g2b_ax.store import connect, load_all  # noqa: E402
from run_eval import REGIONS_FILE  # noqa: E402

FIELDS = ("bidNtceNo", "bidNtceOrd", "prtcptPsblRgnNm")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    s = Settings.load()
    out = s.data_dir / REGIONS_FILE
    if out.exists():
        print(f"이미 있습니다(덮어쓰지 않음): {out}", file=sys.stderr)
        return 1
    if not s.g2b_key:
        print("G2B_SERVICE_KEY 없음", file=sys.stderr)
        return 1
    notices = load_all(connect(s.data_dir / "snapshot.db", read_only=True))
    published = [n.published_at for n in notices if n.published_at]
    ids = {n.notice_id for n in notices}

    def limits(b, e):
        return list(fetch_all(s.base_url, eligibility.REGION_OP, s.g2b_key, b, e, rows=999)), []

    try:
        rows, _ = fetch_range(limits, min(published) - timedelta(days=1), max(published) + timedelta(days=1))
    except CollectError as e:
        print(f"조회 실패(아무것도 저장하지 않음): {e}", file=sys.stderr)
        return 2
    kept = [{k: r.get(k) for k in FIELDS} for r in rows if eligibility._notice_id(r) in ids]
    out.write_text(json.dumps({"regions": kept}, ensure_ascii=False), encoding="utf-8")
    attached = eligibility.attach(notices, kept, [])
    print(f"지역 행 {len(kept)}건 저장(받은 {len(rows)}건). 스냅샷 {len(notices)}건 중 "
          f"지역 제한 있음 {sum(bool(n.allowed_regions) for n in attached)}, 확인 불가 {sum(n.region_unknown for n in attached)}: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
