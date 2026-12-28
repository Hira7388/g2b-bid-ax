"""첨부 읽기와 과업 내용·참가 자격 위치 찾기. 네트워크 없이 가상 파일로만 확인한다."""
import http.client
import io
import zipfile

import pytest

from g2b_ax import attachments as att
from g2b_ax.models import Notice

URL = "https://www.g2b.go.kr/pn/downloadFile.do?fileSeq=1"
NS = "http://www.hancom.co.kr/hwpml/2011/paragraph"


def hwpx(*lines, extra=""):
    body = "".join(f"<hp:p><hp:run><hp:t>{x}</hp:t></hp:run></hp:p>" for x in lines)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Contents/section0.xml", f'{extra}<hs:sec xmlns:hs="urn:s" xmlns:hp="{NS}">{body}</hs:sec>')
    return buf.getvalue()


@pytest.mark.parametrize("url", [
    "http://www.g2b.go.kr/a", "https://example.com/a", "https://www.g2b.go.kr.example.com/a",
    "https://user@example.com/a", "file:///etc/passwd"])
def test_only_https_g2b_hosts_are_fetched(url):
    with pytest.raises(att.AttachmentError):
        att.fetch(url, open_url=lambda u: pytest.fail("요청하면 안 된다"))


def test_redirect_outside_g2b_is_rejected():
    with pytest.raises(att.AttachmentError):
        att._Redirect().redirect_request(None, None, 302, "Found", {}, "https://example.com/a")


def test_too_large_download_is_rejected(monkeypatch):
    monkeypatch.setattr(att, "MAX_BYTES", 10)
    with pytest.raises(att.AttachmentError):
        att.fetch(URL, open_url=lambda u: io.BytesIO(b"x" * 11))


def test_network_error_becomes_attachment_error():
    def blocked(u):
        raise OSError("HTTP Error 403")

    with pytest.raises(att.AttachmentError, match="403"):
        att.fetch(URL, open_url=blocked)


@pytest.mark.parametrize("data", [b"<html>login</html>", b"PK\x03\x04broken", b"%PDF-broken", b""])
def test_unreadable_content_is_reported(data):
    pytest.importorskip("pypdf")
    with pytest.raises(att.AttachmentError):
        att.extract_lines(data)


def test_zip_bomb_and_dtd_are_rejected(monkeypatch):
    with pytest.raises(att.AttachmentError):
        att.extract_lines(hwpx("a", extra='<!DOCTYPE x [<!ENTITY a "b">]>'))
    monkeypatch.setattr(att, "MAX_UNZIPPED", 100)
    with pytest.raises(att.AttachmentError):
        att.extract_lines(hwpx("긴 문장" * 100))


@pytest.mark.parametrize("error", [http.client.IncompleteRead(b""), http.client.InvalidURL("bad"), ValueError("bad")])
def test_any_download_error_becomes_attachment_error(error):
    def broken(u):
        raise error

    with pytest.raises(att.AttachmentError):
        att.fetch(URL, open_url=broken)


def test_slow_download_is_cut_off(monkeypatch):
    clock = iter(range(0, 1000, 25))
    monkeypatch.setattr(att.time, "monotonic", lambda: next(clock))

    class Drip:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            return b"x"

    with pytest.raises(att.AttachmentError, match="오래"):
        att.fetch(URL, open_url=lambda u: Drip())


def notice(*names, url=URL):
    raw = {}
    for i, name in enumerate(names, 1):
        raw |= {f"ntceSpecFileNm{i}": name, f"ntceSpecDocUrl{i}": f"{url}{i}"}
    return Notice(notice_id="A-000", title="t", raw=raw)


def test_work_description_comes_first_then_notice_then_rest():
    n = notice("협약서.pdf", "공고문.hwpx", "과업지시서.hwpx", "제안요청서.hwp")
    assert [(f.name, f.readable) for f in att.files_of(n)] == [
        ("과업지시서.hwpx", True), ("제안요청서.hwp", False), ("공고문.hwpx", True), ("협약서.pdf", True)]


def test_same_document_in_two_formats_is_listed_once_as_the_readable_one():
    n = notice("공고문.pdf", "공고문.hwpx", "과업 지시서.hwp", "과업지시서.pdf", "서식.hwp")
    assert [f.name for f in att.files_of(n)] == ["과업지시서.pdf", "공고문.hwpx", "서식.hwp"]


def test_outside_hosts_and_missing_urls_are_not_listed():
    assert att.files_of(notice("a.hwpx", url="https://example.com/")) == []
    assert att.files_of(Notice(notice_id="A-000", title="t", raw={"ntceSpecFileNm1": "a.pdf"})) == []


def test_every_line_of_hwpx_is_kept():
    assert att.extract_lines(hwpx("1. 개요", "가상 사업", "3. 참가 자격")) == ["1. 개요", "가상 사업", "3. 참가 자격"]


@pytest.mark.parametrize("heading", [
    "1. 사업개요", "제2조 과업의 목적", "1.6 과업의 범위", "Ⅰ. 과업안내", "Ⅱ. 과업의  대상", "□ 용역 내용", "5. 과업범위",
    "용역내용", "3. 제안요청 내용", "가. 사업의 목적 및 필요성", "II. 과업 내용", "1. 과업 개요 : 유지보수", "【 과업내용 】", "5. 유지관리 범위"])
def test_work_heading_styles(heading):
    assert att.find_sections(["표지", heading, "본문"]) == {"과업 내용": 1}


@pytest.mark.parametrize("heading", [
    "3. 견적 제출 참가자격", "4. 입찰참가 자격", "다. 제안(입찰) 참가자격", "3. 과업수행 자격요건(아래조건을 모두 만족하는 업체)",
    "1.4.1 입찰참가 자격", "가. 입찰자격", "4. 계약자격", "7. 입찰자격조건", "6. 자격조건", "3. 입찰참가자격 및 방법"])
def test_eligibility_heading_styles(heading):
    assert att.find_sections(["표지", heading, "본문"]) == {"참가 자격": 1}


@pytest.mark.parametrize("line", [
    "과업지시서", "3) 주요 과업 내용의 방침 및 기준의 설정 또는 변경", "경우 입찰참가자격이 없습니다.", "3-2. 입찰참가자격 등록",
    "‐ 사업완료에 따른 과업내용 및 결과 확인", "제1조 과업의 명칭", "※ 입찰참가자격 공지사항"])
def test_sentences_are_not_headings(line):
    assert att.find_sections([line]) == {}


def test_table_of_contents_is_skipped():
    lines = ["목차", "1. 과업개요  1", "2. 사업범위 ···· 05", "3. 참가자격 ..... 7", "1. 과업개요", "본문", "3. 참가자격"]
    assert att.find_sections(lines) == {"과업 내용": 4, "참가 자격": 6}


def test_chapter_title_without_page_number_in_contents_is_skipped():
    lines = ["Ⅰ. 과업 개요", "1. 개요 ············ 1", "2. 사업 범위 ············", "Ⅰ. 과업 개요", "1. 기간 : ~ 12. 31"]
    assert att.find_sections(lines) == {"과업 내용": 3}


def test_notice_overview_is_used_only_when_there_is_no_work_heading():
    assert att.find_sections(["1. 입찰개요", "본문"]) == {"과업 내용": 0}
    assert att.find_sections(["1. 입찰에 부치는 사항", "본문", "2. 과업내용"]) == {"과업 내용": 2}


def test_same_name_and_format_files_are_both_kept():
    n = notice("과업지시서.hwpx", "과업지시서.hwpx", "과업지시서.pdf")
    assert [f.url for f in att.files_of(n)] == [URL + "1", URL + "2"]


def test_table_cells_and_text_after_table_are_separate_lines():
    def p(inner):
        return f"<hp:p><hp:run>{inner}</hp:run></hp:p>"

    table = "".join(f"<hp:tc>{p(f'<hp:t>{x}</hp:t>')}</hp:tc>" for x in ("구분", "과업 내용"))
    xml = f'<s xmlns:hp="{NS}">{p(f"<hp:t>표지</hp:t><hp:tbl>{table}</hp:tbl><hp:t>뒤 문장</hp:t>")}</s>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Contents/section0.xml", xml)
    assert att.extract_lines(buf.getvalue()) == ["표지", "구분", "과업 내용", "뒤 문장"]


def test_very_long_lines_do_not_stall():
    import time
    start = time.perf_counter()
    assert att.find_sections(["." * 50_000 + "x", "(" * 50_000, "1. 과업내용"]) == {"과업 내용": 2}
    assert time.perf_counter() - start < 1


@pytest.mark.parametrize("name,kind,label", [
    ("2. 2027년 스마트 과업지시서.hwpx", "과업지시서", "2027년 스마트 과업지시서.hwpx"),
    ("01_공고문_2027년.pdf", "공고문", "공고문_2027년.pdf"), ("1-2. 제안요청서.hwp", "제안요청서", "제안요청서.hwp"),
    ("73.공고문(2027년).hwpx", "공고문", "공고문(2027년).hwpx"), ("2027년 협약서.pdf", "", "2027년 협약서.pdf"),
    ("3-2차 회의.pdf", "", "3-2차 회의.pdf"), ("1.pdf", "", "1.pdf")])
def test_display_name_drops_the_agency_number(name, kind, label):
    f = att.File(name, URL)
    assert (f.kind, f.label) == (kind, label)
