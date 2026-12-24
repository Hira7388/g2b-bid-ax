"""평가 동결: 프롬프트·규칙·핵심 코드·평가용 라벨·평가용 공고·모델·온도의 해시를 docs/eval/lock_manifest.json에 쓴다.
평가용 100건의 라벨이 모두 채워져 있어야 한다. 이미 평가용 실행 기록이 있으면 거부한다."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from g2b_ax.config import ROOT, Settings  # noqa: E402
from g2b_ax.evaluate import LockError, build_extra, freeze  # noqa: E402
from run_eval import load_split  # noqa: E402


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    s = Settings.load()
    _, gold, notices = load_split(s, "eval")
    try:
        h = freeze(ROOT, s.gemini_model, s.temperature, extra=build_extra(gold, notices), data_dir=s.data_dir)
    except LockError as e:
        print(e, file=sys.stderr)
        return 2
    print(f"동결 완료: 모델 {s.gemini_model}, 온도 {s.temperature}, 평가용 {len(gold)}건, manifest 해시 {h[:12]}")
    print("다음: docs/eval/success_criteria.md 와 eval_ids.sha256 을 먼저 커밋하고, 그 뒤에 lock_manifest.json 을 커밋하세요(성공 기준이 동결보다 먼저여야 합니다).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
