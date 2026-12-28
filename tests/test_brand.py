"""첨부 팝업에 그리는 문서. 원문 줄은 하나도 빠지지 않고, 외부 글자는 모두 이스케이프한다."""
import sys

from g2b_ax.config import ROOT

sys.path.insert(0, str(ROOT / "app"))
import brand  # noqa: E402

LINES = ["1. 과업내용", "가. 개발 <script>alert(1)</script>", "※ 참고", "이어지는 줄", "2. 참가자격"]


def test_all_lines_are_shown_and_escaped():
    out = brand.document(LINES, {"과업 내용": 0, "참가 자격": 4})
    assert out.count('<p class="') == len(LINES)
    assert "alert(1)</script>" not in out and "&lt;script&gt;alert(1)&lt;/script&gt;" in out


def test_opens_at_work_then_eligibility_then_top():
    both = brand.document(LINES, {"과업 내용": 0, "참가 자격": 4})
    assert 'jump("line-0")' in both and 'data-to="line-4"' in both and 'data-to="line-0"' in both
    only = brand.document(LINES, {"참가 자격": 4})
    assert 'jump("line-4")' in only and "과업 내용</button>" not in only
    assert "jump(" not in brand.document(LINES, {}).split("// 처음 위치")[1]


def test_buttons_glide_but_opening_and_reduced_motion_do_not():
    out = brand.document(LINES, {"과업 내용": 0})
    assert "glide(b.dataset.to)" in out and "glide(" not in out.split("// 처음 위치")[1]
    assert "prefers-reduced-motion: reduce" in out and "if (still.matches) return jump(id)" in out
