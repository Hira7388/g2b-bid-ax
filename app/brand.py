"""화면의 모양: 상단 띠와 로그인 화면. 판단 로직은 없다."""
import re
from html import escape

STYLE = """<style>
header[data-testid="stHeader"] {background: transparent; height: 0 !important; min-height: 0 !important}
[data-testid="InputInstructions"] {display: none}  /* 영어 안내(Press Enter to apply). 저장 버튼이 따로 있다 */
.block-container {padding: 0.45rem 1.75rem 0.5rem !important}
.block-container > [data-testid="stVerticalBlock"] {gap: 0.5rem}
.stMarkdown :is(h4, p, span), .facts {word-break: keep-all !important; overflow-wrap: anywhere}
[class*="st-key-card-"] {background: #FFFFFF; border-radius: 10px 10px 0 0 !important}
[class*="st-key-card-"] h4 {display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
                            line-height: 1.35 !important; margin-bottom: 0.25rem !important; font-size: 1.1rem !important}
.budget-box {background: #F8FAFC; border: 1px solid #CBD5E1; border-radius: 8px; padding: 0.65rem 0.9rem; margin: 0.4rem 0 0.6rem}
.budget-head {display: flex; justify-content: space-between; font-size: 0.85rem; color: #334E68}
.budget-head b {color: #0B5CAD}
.budget-bar {position: relative; height: 9px; background: #E2E8F0; border-radius: 999px; margin: 0.5rem 0 0.3rem}
.budget-ok {position: absolute; top: 0; height: 100%; background: #93C5FD; border-radius: 999px}
.budget-dot {position: absolute; top: -3px; width: 15px; height: 15px; border-radius: 50%; background: #0B5CAD;
             border: 2px solid #FFFFFF; box-shadow: 0 0 0 1px #0B5CAD; transform: translateX(-50%)}
.budget-dot.out {background: #B42318; box-shadow: 0 0 0 1px #B42318}
.budget-tick {position: absolute; top: -2px; width: 1px; height: 13px; background: #94A3B8}
.budget-scale {position: relative; height: 1.15rem; font-size: 0.74rem; color: #64748B}
.budget-scale span {position: absolute; top: 0; white-space: nowrap}
[class*="st-key-act-"] {background: #F8FAFC; border: 1px solid rgba(49, 51, 63, 0.2); border-top: 0;
                        border-radius: 0 0 10px 10px; padding: 0.65rem 0.85rem 0.55rem; margin-top: -1rem}
h4 {padding-top: 0 !important}
hr {margin: 0.25rem 0 !important}
[data-testid="stMetric"] {padding: 0 !important; margin: -0.3rem 0 -0.4rem !important}
[data-testid="stMetric"] > div {display: flex; flex-direction: row; align-items: baseline; gap: 0.5rem}
[data-testid="stMetricLabel"] {width: auto}
[data-testid="stMetricValue"] {font-size: 1.25rem; font-weight: 600}
.bar {display: flex; align-items: center; justify-content: space-between; gap: 1rem; background: #17324D;
      color: #FFFFFF; border-radius: 6px; padding: 0.7rem 1.1rem; line-height: 1.4}
.bar b {font-size: 1.15rem; margin-right: 0.75rem}
.bar span {color: #B9C4D8; font-size: 0.85rem; overflow-wrap: anywhere}
.intro {max-width: 34rem; margin: 9vh auto 1.25rem; text-align: center}
.intro h1 {font-size: 2rem; padding: 0 0 0.5rem}
.intro p {color: #5B667A; margin: 0 0 1.75rem; line-height: 1.7}
.line {width: 100%; border-collapse: collapse; table-layout: fixed}
.line th, .line td {border: 1px solid #8C96A8; text-align: center; padding: 0.4rem}
.line th {background: #F1F5F8; font-weight: 600; font-size: 0.9rem}
.line td {height: 5.5rem; color: #5B667A; font-size: 0.8rem; line-height: 1.5}
.seal {display: inline-flex; align-items: center; justify-content: center; width: 4rem; height: 4rem;
       border: 3px solid #C0362C; border-radius: 50%; color: #C0362C; font-family: Batang, serif;
       font-size: 1.15rem; font-weight: 700; transform: rotate(-9deg)}
.facts {display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); margin: 0; padding: 0 !important;
        border-top: 1px solid #9FB2C2; border-left: 1px solid #9FB2C2}
.facts > div {padding: 0.45rem 0.8rem 0.5rem; border-right: 1px solid #9FB2C2; border-bottom: 1px solid #9FB2C2}
.facts dt {font-size: 0.8rem; font-weight: 400; color: #53697C}
.facts dt, .facts dd {margin: 0; padding: 0}
.facts dd { font-size: 1.05rem; font-weight: 600; line-height: 1.4; overflow-wrap: anywhere}
.facts small {font-size: 0.875rem; font-weight: 400; white-space: nowrap}
.facts .urgent {color: #B42318}
.facts .check {background: #FFF3D6; color: #7A4200}
.facts .check dt {color: #7A4200}
.record td {height: 4.75rem; padding: 0.2rem; color: #17324D}
.record .seal {width: 3.6rem; height: 3.6rem; font-size: 0.95rem; line-height: 1.15}
/* 탭을 왼쪽 메뉴로 세운다. Streamlit이 바뀌어 이 규칙이 듣지 않으면 원래대로 위쪽 탭으로 보인다 */
@media (min-width: 1000px) {
  .stTabs > div:has(> [role="tablist"]) {flex-direction: row; align-items: flex-start; gap: 1.5rem}
  .stTabs [role="tablist"] {flex: 0 0 10.5rem; flex-direction: column; align-items: stretch; gap: 2px; padding: 0.5rem;
                            background: #DFE9F1; border: 0; border-radius: 6px; overflow: visible; box-shadow: none}
  .stTabs [role="tab"] {justify-content: flex-start; height: auto; min-height: 2.75rem; margin: 0; padding: 0 0.75rem;
                        border: 0; border-radius: 6px}
  .stTabs [role="tab"] .react-aria-SelectionIndicator {display: none}
  .stTabs [role="tab"][aria-selected="true"] {background: #FFFFFF; font-weight: 600; box-shadow: none}
  .stTabs [role="tabpanel"] {flex: 1; min-width: 0; padding-top: 0}
}
/* 왼쪽 메뉴일 때: '마감 지난 공고 보기'를 메뉴 위에 얹어 본문이 상단 띠 바로 아래에서 시작하게 하고,
   오른쪽 상세 칸은 화면 높이를 채운다. 사이에 경고가 뜨면(+ .stTabs가 아니면) 얹지 않는다.
   결정함은 아래 결재란이 커서 기본 높이를 그대로 둔다 */
@media (min-width: 1000px) {
  .st-key-include-expired:has(+ .stTabs) {width: fit-content; margin-bottom: -2rem; position: relative; z-index: 1}
  .st-key-include-expired + .stTabs [role="tablist"] {margin-top: 2rem}
  /* 높이 650px은 감싸는 칸(stLayoutWrapper)에도 걸려 있어 둘 다 덮는다 */
  [class*="st-key-card-"]:not(.st-key-card-done),
  [data-testid="stLayoutWrapper"]:has(> [class*="st-key-card-"]:not(.st-key-card-done))
    {height: max(440px, calc(100vh - 212px)) !important; flex: 0 0 auto !important}
}
/* 방금 정한 공고. 스크롤해도 보이게 화면 아래에 띄운다 */
.st-key-last {position: fixed; bottom: 1rem; left: 50%; transform: translateX(-50%); z-index: 100; width: auto; max-width: 92vw;
              padding: 0.35rem 0.5rem 0.35rem 1.1rem; background: #17324D; border-radius: 6px}
.st-key-last p {color: #FFFFFF; margin: 0}
.st-key-last [data-testid="stMarkdownContainer"] {margin: 0}
.st-key-last button {background: transparent; border-color: #9FB2C2; color: #FFFFFF}
@media (max-width: 640px) {.st-key-last {left: 1rem; right: 1rem; transform: none; max-width: none}}
</style>"""

# 처리 순서를 결재란으로 보여 준다. 마지막 칸이 사람이 정하는 자리다
INTRO = """<div class="intro">
<h1>입찰 전결</h1>
<p>나라장터 용역 공고를 규칙과 AI가 먼저 거르고,<br>사람이 정해야 하는 것만 결재함에 올립니다.</p>
<table class="line">
<tr><th>수집</th><th>규칙</th><th>AI 판정</th><th>결재</th></tr>
<tr><td>매일 아침<br>새 공고</td><td>분류·금액<br>참가 지역</td><td>의견과<br>근거 인용</td><td><span class="seal">전결</span></td></tr>
</table>
</div>"""


# 조항 번호 모양으로 들여쓰기 단계를 정한다. 어느 것도 아니면 앞 줄에 이어지는 문장(lv0)
LEVELS = (("note", r"※"), ("lv2", r"\d+[-.]\d+|[가-하]\.|\d+\)"), ("lv1", r"\d+\.|[Ⅰ-Ⅻ□■]|제\d+조"),
          ("lv3", r"\(\d+\)|[①-⑳]|[-·ㆍ○〇◦•ㅇ]"))

DOCUMENT = """<!doctype html><html lang="ko"><head><meta charset="utf-8"><style>
* {box-sizing: border-box}
body {margin: 0; height: 100vh; display: flex; flex-direction: column; color: #17324D;
      font-family: 'IBM Plex Sans KR', 'Malgun Gothic', sans-serif; font-size: 15px; line-height: 1.75}
nav {display: flex; gap: 0.5rem; padding: 0 0 0.6rem}
nav button {font: inherit; font-weight: 600; color: #0B5CAD; background: #FFFFFF; border: 1px solid #0B5CAD;
            border-radius: 6px; padding: 0.2rem 0.9rem; cursor: pointer}
nav button:hover {background: #EAF0F8}
nav button[aria-current] {background: #0B5CAD; color: #FFFFFF}
nav button:focus-visible, #doc:focus-visible {outline: 3px solid #8FB2E0; outline-offset: 1px}
#doc {position: relative; flex: 1; min-height: 0; overflow-y: auto; border: 1px solid #D5DAE3; border-radius: 6px; padding: 1rem 1.4rem}
p {margin: 0 0 0.4rem; word-break: keep-all; overflow-wrap: anywhere}
.lv1 {font-weight: 700; margin-top: 1rem}
.lv2 {padding-left: 1.6rem; text-indent: -1.6rem}
.lv3, .lv0 {padding-left: 1.6rem}
.note {margin-left: 1.6rem; color: #5B667A}
.here {background: #FFE8A3}
.arrived {animation: arrived 1s ease-out}
@keyframes arrived {from {background: #FFC02E} to {background: #FFE8A3}}
@media (prefers-reduced-motion: reduce) {.arrived {animation: none}}
</style></head><body>
<nav>%(buttons)s</nav>
<div id="doc" tabindex="0">%(body)s</div>
<script>
const doc = document.getElementById("doc");
const buttons = [...document.querySelectorAll("nav button")];
const still = matchMedia("(prefers-reduced-motion: reduce)");
let target = null, frame = 0;  // target: 버튼으로 간 곳. 사람이 직접 스크롤하면 비운다
const topOf = id => Math.max(0, Math.min(document.getElementById(id).offsetTop - 12, doc.scrollHeight - doc.clientHeight));

function mark() {  // 읽고 있는 부분의 버튼을 표시한다
  let now = target, best = -1;
  if (!now) for (const b of buttons) {
    const y = document.getElementById(b.dataset.to).offsetTop;
    if (y <= doc.scrollTop + 40 && y > best) {best = y; now = b.dataset.to;}
  }
  buttons.forEach(b => b.dataset.to === now ? b.setAttribute("aria-current", "true") : b.removeAttribute("aria-current"));
}
function jump(id) {cancelAnimationFrame(frame); target = id; doc.scrollTop = topOf(id); mark();}
function glide(id) {  // 거리와 상관없이 0.3초: 방향은 보이고 기다리지는 않는다
  if (still.matches) return jump(id);
  cancelAnimationFrame(frame);
  target = id; mark();
  const from = doc.scrollTop, to = topOf(id), began = performance.now();
  const step = t => {
    const k = Math.min(1, Math.max(0, t - began) / 300);
    doc.scrollTop = from + (to - from) * (1 - (1 - k) ** 3);
    if (k < 1) {frame = requestAnimationFrame(step); return;}
    const p = document.getElementById(id);
    p.classList.remove("arrived"); void p.offsetWidth; p.classList.add("arrived");
  };
  frame = requestAnimationFrame(step);
}
buttons.forEach(b => b.addEventListener("click", () => glide(b.dataset.to)));
["wheel", "touchstart", "keydown", "pointerdown"].forEach(e => doc.addEventListener(e, () => {
  cancelAnimationFrame(frame); target = null;}, {passive: true}));
doc.addEventListener("scroll", mark, {passive: true});
// 처음 위치
%(start)s
</script></body></html>"""


def document(lines: list[str], sections: dict[str, int]) -> str:
    """첨부 전체를 원문 순서대로. sections(이름 -> 줄 번호)의 첫 항목에서 시작하고, 이동 버튼을 둔다.
    파일 내용은 외부 데이터라 모두 이스케이프한다."""
    body = []
    for i, line in enumerate(lines):
        level = next((name for name, pattern in LEVELS if re.match(pattern, line)), "lv0")
        if i in sections.values():
            body.append(f'<p class="{level} here" id="line-{i}">{escape(line)}</p>')
        else:
            body.append(f'<p class="{level}">{escape(line)}</p>')
    buttons = "".join(f'<button type="button" data-to="line-{i}">{escape(name)}</button>' for name, i in sections.items())
    start = f'jump("line-{next(iter(sections.values()))}");' if sections else ""
    return DOCUMENT % {"buttons": buttons, "body": "".join(body), "start": start}


def bar(who: str) -> str:
    return f'<div class="bar"><div><b>입찰 전결</b><span>용역 공고 결재함</span></div><span>{escape(who)}</span></div>'


def facts(rows: list[tuple[str, str, str, str]]) -> str:
    """정할 때 보는 값을 한곳에 모은 칸. (이름, 값, 작게 덧붙이는 값, 강조). 강조: urgent(급함), check(사람이 확인할 것)."""
    cells = []
    for name, value, extra, tone in rows:
        small = f" <small>{escape(extra)}</small>" if extra else ""
        mark = f' class="{tone}"'
        cells.append(f"<div{mark if tone == 'check' else ''}><dt>{escape(name)}</dt>"
                     f"<dd><span{mark if tone == 'urgent' else ''}>{escape(value)}</span>{small}</dd></div>")
    return f'<dl class="facts">{"".join(cells)}</dl>'


def record(rule: str, ai: str, decision: str) -> str:
    """정한 공고의 결재란: 규칙과 AI를 거쳐 사람이 정했다."""
    return (f'<table class="line record"><tr><th>규칙</th><th>AI 의견</th><th>결정</th></tr><tr><td>{escape(rule)}</td>'
            f'<td>{escape(ai)}</td><td><span class="seal">{"<br>".join(escape(decision).split())}</span></td></tr></table>')


def budget_bar(price: int, price_min: int | None, price_max: int | None, price_text: str, min_text: str, max_text: str) -> str:
    """회사 적정 예산 범위(min~max) 대비 이 공고의 추정가격 위치를 막대로 보여 준다.

    설정된 [하한, 상한] 구간이 막대의 고정 눈금 위치와 일치하도록 3구간 비례 좌표로 계산한다.
    """
    lo = max(0, price_min or 0)
    has_lo = lo > 0
    has_hi = price_max is not None and price_max > lo
    left_pct = 18.0 if has_lo else 0.0
    right_pct = 82.0 if has_hi else 100.0

    if has_lo and price <= lo:
        dot_pct = max(2.0, (price / lo) * left_pct)
    elif has_hi and price <= price_max:
        dot_pct = left_pct + ((price - lo) / (price_max - lo)) * (right_pct - left_pct)
    elif has_hi:
        span = max(price_max * 0.4, price - price_max, 1)
        dot_pct = min(98.0, right_pct + ((price - price_max) / span) * (98.0 - right_pct))
    else:
        top = max(lo * 3, price, 1)
        dot_pct = min(98.0, left_pct + ((price - lo) / max(top - lo, 1)) * (98.0 - left_pct))
    dot_pct = max(2.0, min(98.0, dot_pct))

    out = (has_lo and price < lo) or (has_hi and price > price_max)
    ticks = ""
    labels = '<span style="left:0">0원</span>'
    if has_lo:
        ticks += f'<div class="budget-tick" style="left:{left_pct:.1f}%"></div>'
        labels += f'<span style="left:{left_pct:.1f}%;transform:translateX(-50%)">{escape(min_text)}</span>'
    if has_hi:
        ticks += f'<div class="budget-tick" style="left:{right_pct:.1f}%"></div>'
        labels += f'<span style="left:{right_pct:.1f}%;transform:translateX(-50%)">{escape(max_text)}</span>'
        labels += '<span style="right:0">상한 초과</span>'
    return (
        f'<div class="budget-box">'
        f'<div class="budget-head"><span>적정 예산 범위 ({escape(min_text)} ~ {escape(max_text)})</span>'
        f'<b>이 공고: {escape(price_text)}</b></div>'
        f'<div class="budget-bar">'
        f'<div class="budget-ok" style="left:{left_pct:.1f}%;width:{max(right_pct - left_pct, 2.0):.1f}%"></div>'
        f'{ticks}'
        f'<div class="budget-dot{" out" if out else ""}" style="left:{dot_pct:.1f}%"></div>'
        f'</div>'
        f'<div class="budget-scale">{labels}</div>'
        f'</div>'
    )
