import json
from datetime import datetime

import pytest

from g2b_ax.collector import CollectError, build_url, decode_key, fetch_all, parse_page


def page(items, total):
    return json.dumps({"response": {"header": {"resultCode": "00", "resultMsg": "정상"},
                                    "body": {"items": items, "totalCount": total}}})


NOW = datetime(2026, 12, 23, 9, 0)


def run(responses, **kw):
    calls = iter(responses)
    return list(fetch_all("http://x", "op", "KEY", NOW, NOW, fetcher=lambda u, t: next(calls),
                          sleep=lambda s: None, **kw))


def test_decode_key_only_when_encoded():
    assert decode_key("ab%2Bc") == "ab+c"
    assert decode_key("ab+c") == "ab+c"


def test_build_url_has_params_and_single_encoding():
    u = build_url("http://x/", "op", "a%2Bb", NOW, NOW, 2, 100)
    assert "serviceKey=a%2Bb" in u and "pageNo=2" in u and "inqryBgnDt=202612230900" in u


def test_parse_page_error_envelope():
    body = json.dumps({"nkoneps.com.response.ResponseError": {"header": {"resultCode": "07", "resultMsg": "입력범위값 초과 에러"}}})
    with pytest.raises(CollectError, match="07"):
        parse_page(body)


def test_parse_page_items_shapes():
    assert parse_page(page([{"a": 1}], 1)) == (1, [{"a": 1}])
    assert parse_page(page([{"item": {"a": 1}}], 1)) == (1, [{"a": 1}])


def test_fetch_all_paginates():
    got = run([(200, page([{"n": 1}, {"n": 2}], 3)), (200, page([{"n": 3}], 3))], rows=2)
    assert [g["n"] for g in got] == [1, 2, 3]


def test_retry_then_success():
    assert run([(503, ""), (200, page([{"n": 1}], 1))]) == [{"n": 1}]


def test_gives_up_after_retries_and_hides_key():
    with pytest.raises(CollectError) as e:
        run([(503, "")] * 5, retries=2)
    assert "KEY" not in str(e.value) and "503" in str(e.value)


def test_non_transient_error_not_retried():
    calls = []
    def f(u, t):
        calls.append(1); return 401, ""
    with pytest.raises(CollectError):
        list(fetch_all("http://x", "op", "KEY", NOW, NOW, fetcher=f, sleep=lambda s: None))
    assert len(calls) == 1


def test_personal_fields_are_removed():
    got = run([(200, page([{"n": 1, "ntceInsttOfclNm": "홍길동", "ntceInsttOfclTelNo": "02", "exctvNm": "x"}], 1))])
    assert got == [{"n": 1}]


def test_missing_page_is_an_error_not_a_short_list():
    with pytest.raises(CollectError, match="덜 받"):
        run([(200, page([{"n": 1}], 2)), (200, page([], 2))], rows=1)
