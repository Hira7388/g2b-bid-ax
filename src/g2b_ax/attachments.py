"""공고 첨부(hwpx·pdf)를 글자로 읽고 '과업 내용'과 '참가 자격'의 위치를 찾는다. 화면 표시용이며 판정에는 쓰지 않는다(ADR-0011).

사람이 버튼을 누른 파일 1개만 받는다. 저장하지 않고, 차단되면 우회하지 않는다. 파일은 외부 데이터로 취급한다.
"""
import http.client
import io
import re
import time
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit
from xml.etree import ElementTree

from .models import Notice

MAX_BYTES = 20 * 1024 * 1024
MAX_UNZIPPED = 20 * 1024 * 1024  # XML 트리는 원문보다 몇 배 크게 메모리를 쓴다
MAX_PAGES = 50
MAX_SECONDS = 60  # 받기와 PDF 읽기 각각의 전체 시간. 화면 스레드를 오래 잡지 않는다
WORK, ELIGIBILITY = "과업 내용", "참가 자격"
# 제목 앞의 번호와 기호: Ⅰ. / 제2조 / 1.6 / 3) / 가. / □ / 【
MAX_HEADING = 100  # 이보다 긴 줄은 제목이 아니다. 비정상적으로 긴 줄에서 정규식이 느려지는 것도 막는다
_MARKER = re.compile(r"^(?:[Ⅰ-Ⅻ]\.?|[IVX]+\.|제\d+조|\d+(?:[.\-]\d+)*[.)]?|[가-하][.)]|[□■○●◦ㅇ§◇◆▣❍【\[<])+")
_TOC = re.compile(r"(?:\s|[.·…]{2,})\d{1,3}$")  # 목차 줄은 쪽 번호로 끝난다
_LEADER = re.compile(r"[.·…‥]{4,}")  # 목차의 점선
# 공백·번호·괄호를 뺀 제목 전체가 맞아야 한다: 본문 문장에 나온 같은 말은 제목이 아니다
_WORK = re.compile(r"(?:본)?(?:과업|사업|용역|제안요청|유지관리|유지보수)(?:의|수행)?(?:주요)?(?:목적|개요|대상|범위|내용|안내)(?:및(?!결과).{1,12})?")
_OVERVIEW = re.compile(r"(?:입찰|공고|견적)(?:의)?개요|(?:입찰|견적)에부치는사항")  # 과업 제목이 없는 공고문에서만
_ELIGIBILITY = re.compile(r".{0,12}(?:참가자격|자격요건|자격조건|입찰자격|계약자격)(?:요건|조건)?(?:및.{1,12})?")


KINDS = (("제안요청", "제안요청서"), ("과업", "과업지시서"), ("공고", "공고문"))
_NUMBER = re.compile(r"^\s*\d{1,3}(?:[-.]\d{1,2})*\s*[._)]\s*")


class AttachmentError(Exception):
    pass


@dataclass(frozen=True)
class File:
    name: str
    url: str

    @property
    def readable(self) -> bool:
        return self.name.lower().endswith((".hwpx", ".pdf"))

    @property
    def kind(self) -> str:
        return next((kind for word, kind in KINDS if word in self.name), "")

    @property
    def label(self) -> str:
        """기관이 붙인 앞 번호(1. / 01_ / 1-2.)를 뺀 이름. 우리가 정한 순서와 섞여 보이지 않게 한다."""
        text = _NUMBER.sub("", self.name)
        return text if "." in text else self.name  # '1.pdf'처럼 번호가 이름의 전부면 그대로


def files_of(notice: Notice) -> list[File]:
    """과업지시서·제안요청서, 공고문, 나머지 순. 확장자만 다른 같은 문서는 읽기 좋은 형식만 남긴다."""
    groups: dict[str, list[File]] = {}
    for i in range(1, 11):
        url = notice.raw.get(f"ntceSpecDocUrl{i}")
        if not isinstance(url, str) or not allowed(url):
            continue
        f = File(str(notice.raw.get(f"ntceSpecFileNm{i}") or f"첨부 {i}"), url)
        stem = "".join(f.name.rsplit(".", 1)[0].split())
        groups.setdefault(stem, []).append(f)
    # 이름과 형식이 모두 같으면 다른 파일일 수 있어 둘 다 남긴다
    kept = [f for g in groups.values() for f in g if _format_rank(f) == min(map(_format_rank, g))]
    return sorted(kept, key=lambda f: 0 if re.search("과업|제안요청", f.name) else 1 if "공고" in f.name else 2)


def _format_rank(f: File) -> int:
    name = f.name.lower()
    return 0 if name.endswith(".hwpx") else 1 if name.endswith(".pdf") else 2


def allowed(url: str) -> bool:
    parts = urlsplit(url)
    host = parts.hostname or ""
    return parts.scheme == "https" and (host == "g2b.go.kr" or host.endswith(".g2b.go.kr"))


class _Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl):
            raise AttachmentError("나라장터 밖 주소로 넘어가 중단했습니다")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "g2b-ax"})
    return urllib.request.build_opener(_Redirect).open(req, timeout=30)


def fetch(url: str, *, open_url: Callable = _open) -> bytes:
    if not allowed(url):
        raise AttachmentError("나라장터(https) 주소가 아니라 받지 않습니다")
    try:
        deadline = time.monotonic() + MAX_SECONDS
        data = bytearray()
        with open_url(url) as resp:
            while len(data) <= MAX_BYTES:
                chunk = resp.read(min(65536, MAX_BYTES + 1 - len(data)))
                if not chunk:
                    break
                data += chunk
                if time.monotonic() > deadline:  # 조금씩 보내는 응답은 소켓 timeout에 걸리지 않는다
                    raise AttachmentError("받는 데 너무 오래 걸려 중단했습니다")
    except (OSError, http.client.HTTPException, ValueError) as e:  # 403·시간 초과 등. 재시도하거나 우회하지 않는다
        raise AttachmentError(f"받지 못했습니다: {e}") from None
    if len(data) > MAX_BYTES:
        raise AttachmentError(f"파일이 {MAX_BYTES // 1024 // 1024}MB를 넘어 읽지 않습니다")
    return bytes(data)


def _hwpx_lines(data: bytes) -> list[str]:
    lines: list[str] = []
    left = MAX_UNZIPPED
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = [n for n in z.namelist() if n.startswith("Contents/section") and n.endswith(".xml")]
        for name in sorted(names, key=lambda n: (len(n), n)):
            with z.open(name) as f:
                xml = f.read(left + 1)  # 헤더의 크기를 믿지 않고 읽은 양으로 센다
            left -= len(xml)
            if left < 0:
                raise AttachmentError("압축을 푼 크기가 너무 큽니다")
            if b"<!DOCTYPE" in xml:
                raise AttachmentError("예상하지 못한 XML 형식입니다")
            line: list[str] = []
            for event, el in ElementTree.iterparse(io.BytesIO(xml), events=("start", "end")):
                tag = el.tag.rsplit("}", 1)[-1]
                if tag == "p" and line:  # 문단 안에 표(문단을 담은 칸)가 들어 있어 시작과 끝에서 모두 끊는다
                    lines.append("".join(line))
                    line = []
                elif tag == "t" and event == "end":
                    line.append("".join(el.itertext()))
            lines.append("".join(line))
    return lines


def _pdf_lines(data: bytes) -> list[str]:
    try:
        from pypdf import PdfReader
    except ImportError:
        raise AttachmentError('PDF를 읽을 라이브러리가 없습니다. `pip install -e ".[dev,app]"`를 실행하세요') from None
    reader = PdfReader(io.BytesIO(data))
    deadline = time.monotonic() + MAX_SECONDS
    lines: list[str] = []
    for page in reader.pages[:MAX_PAGES]:
        lines += (page.extract_text() or "").splitlines()
        if time.monotonic() > deadline:
            break
    return lines


def extract_lines(data: bytes) -> list[str]:
    if data.startswith(b"%PDF"):
        read = _pdf_lines
    elif data.startswith(b"PK"):
        read = _hwpx_lines
    else:
        raise AttachmentError("hwpx·pdf가 아닌 응답입니다(로그인 화면일 수 있습니다)")
    try:
        lines = [x.strip() for x in read(data) if x.strip()]
    except AttachmentError:
        raise
    except Exception as e:  # 깨진 파일에서 라이브러리가 내는 오류는 종류가 많다
        raise AttachmentError(f"파일을 읽지 못했습니다({type(e).__name__})") from None
    if not lines:
        raise AttachmentError("글자를 뽑지 못했습니다(스캔한 문서일 수 있습니다)")
    return lines


def _title(line: str) -> str:
    """제목 비교용: 공백, 앞 번호, 괄호 안, ':' 뒤를 뺀다."""
    text = _MARKER.sub("", "".join(line.split()))
    return re.sub(r"\([^)]*\)", "", text).split(":")[0].rstrip("】]>")


def find_sections(lines: list[str]) -> dict[str, int]:
    """{'과업 내용': 줄 번호, '참가 자격': 줄 번호}. 찾지 못한 항목은 없다. 위치만 찾고 내용은 고르지 않는다."""
    # 쪽 번호가 없는 목차의 장 제목은 바로 다음 줄이 점선이다
    titles = [(i, _title(line)) for i, line in enumerate(lines)
              if len(line) <= MAX_HEADING and not _TOC.search(line) and not any(_LEADER.search(x) for x in lines[i:i + 2])]

    def first(pattern: re.Pattern) -> int | None:
        return next((i for i, t in titles if pattern.fullmatch(t)), None)

    work = first(_WORK)
    found = {WORK: first(_OVERVIEW) if work is None else work, ELIGIBILITY: first(_ELIGIBILITY)}
    return {name: i for name, i in found.items() if i is not None}


def read_lines(url: str) -> list[str]:
    return extract_lines(fetch(url))
