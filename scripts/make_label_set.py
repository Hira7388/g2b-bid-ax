"""라벨링용 표본 60건(개발 20 / 평가 40)을 뽑아 라벨 시트 CSV를 만든다. 결과는 저장소 밖 data 폴더.

사용: python scripts/make_label_set.py [--seed 20261223]
이미 라벨 시트가 있으면 덮어쓰지 않는다(사용자가 붙인 라벨 보호).
층(stratum)은 라벨러에게 보이지 않게 sample_meta.json에만 둔다.
"""
import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from g2b_ax.config import Settings  # noqa: E402
from g2b_ax.rules import load_rules  # noqa: E402
from g2b_ax.sampling import draw, eval_ids_hash  # noqa: E402
from g2b_ax.store import connect, load_all  # noqa: E402

COLUMNS = ["번호", "notice_id", "split", "제목", "기관", "추정가격(원)", "분류", "계약방법", "낙찰방법",
           "공고종류", "입찰마감", "원문 링크", "라벨(지원 검토/제외/애매)", "메모", "걸린 시간(초, 개발용만)"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seed", type=int, default=20261223)
    a = ap.parse_args()
    s = Settings.load()
    out_dir = s.data_dir / "labels"
    sheet = out_dir / "label_sheet.csv"
    if sheet.exists():
        print(f"이미 있습니다(덮어쓰지 않음): {sheet}", file=sys.stderr)
        return 1
    conn = connect(s.data_dir / "snapshot.db", read_only=True)
    picked = draw(load_all(conn), load_rules(), a.seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    with sheet.open("w", encoding="utf-8-sig", newline="") as f:  # BOM: 엑셀에서 한글이 깨지지 않게
        w = csv.writer(f)
        w.writerow(COLUMNS)
        for i, p in enumerate(picked, 1):
            n = p["notice"]
            w.writerow([i, n.notice_id, p["split"], n.title, n.agency, n.estimated_price, n.class_name,
                        n.contract_method, n.award_method, n.notice_kind,
                        n.deadline.isoformat(sep=" ") if n.deadline else "", n.detail_url, "", "", ""])
    meta = [{"notice_id": p["notice"].notice_id, "split": p["split"], "stratum": p["stratum"]} for p in picked]
    (out_dir / "sample_meta.json").write_text(json.dumps({"seed": a.seed, "items": meta}, ensure_ascii=False, indent=1), encoding="utf-8")
    eval_ids = [m["notice_id"] for m in meta if m["split"] == "eval"]
    (out_dir / "eval_ids.sha256").write_text(eval_ids_hash(eval_ids) + "\n", encoding="utf-8")
    print(f"{len(picked)}건 저장: {sheet}")
    print("split×층:", dict(Counter((m["split"], m["stratum"]) for m in meta)))
    print("평가용 ID 해시:", eval_ids_hash(eval_ids))
    return 0


if __name__ == "__main__":
    sys.exit(main())
