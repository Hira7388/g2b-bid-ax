import json
import subprocess
import time

import pytest

from g2b_ax.evaluate import (EVAL_IDS_FILE, RUNS_FILE, LockError, build_extra, build_manifest, check_dev_run, check_lock, class_metrics,
                             evaluate, f1_score, format_report, freeze, mark_started, paired_bootstrap_f1_diff, record_run,
                             sha256_file, wilson)
from g2b_ax.models import LlmJudgement, ReviewItem, RuleResult
from g2b_ax.sampling import eval_ids_hash

P, X, A = "지원 검토", "제외", "애매"


# ---------- 통계: 손계산과 비교 ----------
@pytest.mark.parametrize("k,n,lo,hi", [(0, 10, 0.0, 0.2775), (5, 10, 0.2366, 0.7634), (10, 10, 0.7225, 1.0)])
def test_wilson_known_values(k, n, lo, hi):
    got = wilson(k, n)
    assert got[0] == pytest.approx(lo, abs=1e-3) and got[1] == pytest.approx(hi, abs=1e-3)


def test_wilson_empty_is_none():
    assert wilson(0, 0) is None


GOLD = [P, P, P, P, X, X, X, X, A, X]
RULES = [P, P, P, X, P, P, P, X, X, X]  # TP 3, FP 3, FN 1


def test_f1_by_hand():
    assert f1_score(GOLD, RULES) == pytest.approx(2 * 3 / (2 * 3 + 3 + 1))  # 0.6
    assert f1_score([X, X], [X, X]) == 0.0  # 양성이 없으면 0으로 정의


def test_class_metrics_counts():
    m = class_metrics(GOLD, RULES)
    assert m["precision"] == (3, 6) and m["recall"] == (3, 4)
    assert m["ambiguous"] == (0, 10)  # 예측에 애매가 없다


def test_bootstrap_is_deterministic_and_brackets_point():
    better = [P, P, P, P, X, X, X, X, X, X]
    a = paired_bootstrap_f1_diff(GOLD, better, RULES, seed=1)
    assert a == paired_bootstrap_f1_diff(GOLD, better, RULES, seed=1)
    point, lo, hi = a
    assert point == pytest.approx(f1_score(GOLD, better) - f1_score(GOLD, RULES)) and lo <= point <= hi
    assert paired_bootstrap_f1_diff(GOLD, better, RULES, seed=2) != a


def test_identical_conditions_have_zero_diff():
    assert paired_bootstrap_f1_diff(GOLD, RULES, RULES) == (0.0, 0.0, 0.0)


# ---------- 평가 종합 ----------
def item(i, route, rule="pass", label=P):
    return ReviewItem(notice_id=i, rule=RuleResult(decision=rule), llm=LlmJudgement(label=label) if rule == "pass" else None, route=route)


def test_evaluate_burden_auto_wrong_and_missed():
    gold = {"a": P, "b": P, "c": X, "d": X}
    items = [item("a", "auto"),                      # 전결 지원 검토, 정답 지원 검토 -> 맞음
             item("b", "auto", rule="exclude"),      # 전결 제외인데 정답은 지원 검토 -> 놓침, 틀림
             item("c", "queue", label=X),            # 결재함
             item("d", "auto", rule="exclude")]      # 전결 제외, 정답 제외 -> 맞음
    conds = {"규칙만": {"a": P, "b": X, "c": P, "d": X}, "규칙+LLM": {"a": P, "b": X, "c": A, "d": X}}
    r = evaluate(gold, conds, items)
    assert r["human_burden"] == (1, 4) and r["auto_wrong"] == (1, 3) and r["missed_support"] == (1, 2)
    assert r["base_rate"] == (2, 4) and "f1_diff_rules_llm_vs_rules" in r
    text = format_report(r)
    assert "1/3" in text and "[" in text and "쌍체 부트스트랩" in text


# ---------- 잠금: 임시 git 저장소로 ----------
def git(repo, *a):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)


IDS = [f"E{i}" for i in range(40)]


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    (r / "docs/eval").mkdir(parents=True)
    (r / "frozen.txt").write_text("prompt v1", encoding="utf-8")
    (r / "docs/eval/success_criteria.md").write_text("기준", encoding="utf-8")
    (r / EVAL_IDS_FILE).write_text(eval_ids_hash(IDS) + "\n", encoding="utf-8")
    git(r, "init", "-q")
    freeze(r, "m", 0.0, files=["frozen.txt"])
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "freeze")
    return r


def lock(repo, tmp_path, **kw):
    args = dict(eval_ids=IDS, model="m", temperature=0.0, now=time.time() + 100)
    args.update(kw)
    return check_lock(repo, tmp_path / "data", **args)


def test_lock_passes_when_everything_is_in_place(repo, tmp_path):
    assert len(lock(repo, tmp_path)) == 64


def test_lock_rejects_missing_success_criteria(repo, tmp_path):
    git(repo, "rm", "-q", "-f", "docs/eval/success_criteria.md")
    with pytest.raises(LockError, match=r"\(1\)"):
        lock(repo, tmp_path)


def test_lock_rejects_uncommitted_success_criteria_change(repo, tmp_path):
    (repo / "docs/eval/success_criteria.md").write_text("기준을 몰래 바꿈", encoding="utf-8")
    with pytest.raises(LockError, match=r"\(1\).*커밋되지 않은 변경"):
        lock(repo, tmp_path)


def test_lock_rejects_criteria_not_before_run(repo, tmp_path):
    with pytest.raises(LockError, match=r"\(1\).*앞서지 않음"):
        lock(repo, tmp_path, now=0)


def test_lock_rejects_changed_frozen_file_even_if_committed_after(repo, tmp_path):
    (repo / "frozen.txt").write_text("prompt v2", encoding="utf-8")
    with pytest.raises(LockError, match=r"\(2\).*frozen.txt"):
        lock(repo, tmp_path)
    git(repo, "add", "-A"); git(repo, "commit", "-q", "-m", "tweak")
    with pytest.raises(LockError, match=r"\(2\).*frozen.txt"):  # 커밋해도 manifest와 다르면 거부
        lock(repo, tmp_path)


def test_lock_rejects_changed_model_or_temperature(repo, tmp_path):
    with pytest.raises(LockError, match="model/temperature"):
        lock(repo, tmp_path, model="other")
    with pytest.raises(LockError, match="model/temperature"):
        lock(repo, tmp_path, temperature=0.7)


def test_lock_rejects_eval_ids_that_differ_from_committed_hash(repo, tmp_path):
    with pytest.raises(LockError, match=r"\(3\)"):
        lock(repo, tmp_path, eval_ids=IDS[:-1] + ["E999"])  # split을 바꿔 평가용 목록을 위장


def test_second_run_is_rejected_after_record(repo, tmp_path):
    mh = lock(repo, tmp_path)
    record_run(repo, tmp_path / "data", mh, "# 결과")
    with pytest.raises(LockError, match=r"\(4\)"):
        lock(repo, tmp_path)
    (tmp_path / "data" / RUNS_FILE).unlink()  # 한쪽 기록만 지워도 다른 쪽이 막는다
    with pytest.raises(LockError, match=r"\(4\).*results-v2-"):
        lock(repo, tmp_path)


def test_lock_reports_all_problems_at_once(repo, tmp_path):
    (repo / "frozen.txt").write_text("x", encoding="utf-8")
    git(repo, "rm", "-q", "-f", "docs/eval/success_criteria.md")
    with pytest.raises(LockError) as e:
        lock(repo, tmp_path, eval_ids=["zzz"])
    assert len(e.value.problems) == 3


def test_dev_run_cannot_touch_eval_ids():
    check_dev_run(["D1", "D2"], IDS)
    with pytest.raises(LockError, match="평가용 공고 1건"):
        check_dev_run(["D1", "E3"], IDS)


def test_manifest_contains_model_and_temperature(repo):
    m = build_manifest(repo, "m", 0.0, ["frozen.txt"])
    assert m["model"] == "m" and m["temperature"] == 0.0 and len(m["files"]["frozen.txt"]) == 64
    assert json.loads((repo / "docs/eval/lock_manifest.json").read_text(encoding="utf-8")) == m


# ---------- 검사 에이전트가 찾은 우회로 ----------
def test_manifest_must_contain_all_required_frozen_files(repo, tmp_path):
    """빈 manifest나 항목을 뺀 manifest로 잠금을 통과하면 안 된다."""
    (repo / "config").mkdir()
    (repo / "config" / "rules.v1.yaml").write_text("version: v1", encoding="utf-8")
    git(repo, "add", "-A"); git(repo, "commit", "-q", "-m", "add rules")
    with pytest.raises(LockError, match=r"\(2\).*빠진 동결 대상.*rules.v1.yaml"):
        lock(repo, tmp_path)
    freeze(repo, "m", 0.0, files=[])  # 빈 manifest
    git(repo, "add", "-A"); git(repo, "commit", "-q", "-m", "empty manifest")
    with pytest.raises(LockError, match="빠진 동결 대상"):
        lock(repo, tmp_path)


def test_new_prompt_or_rules_version_is_picked_up_by_glob(repo, tmp_path):
    (repo / "config" / "prompts").mkdir(parents=True)
    (repo / "config" / "prompts" / "judge.v2.md").write_text("다른 프롬프트", encoding="utf-8")
    git(repo, "add", "-A"); git(repo, "commit", "-q", "-m", "v2")
    with pytest.raises(LockError, match=r"judge.v2.md"):
        lock(repo, tmp_path)


def test_dev_run_detects_split_tampering_via_committed_hash(repo):
    check_dev_run(["D1"], IDS, repo=repo)
    with pytest.raises(LockError, match="커밋된 해시와 다름"):
        check_dev_run(["D1", "E3"], [i for i in IDS if i != "E3"], repo=repo)  # E3를 eval에서 dev로 위장


def test_started_marker_blocks_rerun_even_if_run_crashed(repo, tmp_path):
    mh = lock(repo, tmp_path)
    mark_started(tmp_path / "data", mh)  # 이후 LLM 호출 도중 죽었다고 가정(완료 기록 없음)
    with pytest.raises(LockError, match=r"\(4\)"):
        lock(repo, tmp_path)


def test_any_results_file_blocks_even_after_refreeze(repo, tmp_path):
    mh = lock(repo, tmp_path)
    record_run(repo, tmp_path / "data", mh, "# 결과")
    (tmp_path / "data" / RUNS_FILE).unlink()
    (repo / "frozen.txt").write_text("prompt v2", encoding="utf-8")  # 결과를 본 뒤 고쳐서 재동결
    with pytest.raises(LockError, match="재동결"):
        freeze(repo, "m", 0.0, files=["frozen.txt"], data_dir=tmp_path / "data")
    freeze(repo, "m", 0.0, files=["frozen.txt"])  # 강제로 manifest를 만들고 커밋해도
    git(repo, "add", "-A"); git(repo, "commit", "-q", "-m", "refreeze")
    with pytest.raises(LockError, match=r"\(4\).*results-v2-"):
        lock(repo, tmp_path)


def test_labels_and_eval_notices_are_part_of_the_freeze(repo, tmp_path):
    gold = {i: "제외" for i in IDS}
    freeze(repo, "m", 0.0, files=["frozen.txt"], extra=build_extra(gold, []))
    git(repo, "add", "-A"); git(repo, "commit", "-q", "-m", "freeze with labels")
    assert lock(repo, tmp_path, extra=build_extra(gold, []))
    changed = dict(gold, E0="지원 검토")  # 결과를 본 뒤 라벨을 몰래 고침
    with pytest.raises(LockError, match="정답 라벨 또는 평가용 공고"):
        lock(repo, tmp_path, extra=build_extra(changed, []))


def test_hidden_change_with_assume_unchanged_is_still_caught(repo, tmp_path):
    git(repo, "update-index", "--assume-unchanged", "docs/eval/success_criteria.md")
    (repo / "docs/eval/success_criteria.md").write_text("몰래 바꾼 기준", encoding="utf-8")
    with pytest.raises(LockError, match=r"\(1\).*변경"):
        lock(repo, tmp_path)


def test_success_criteria_must_be_committed_before_the_freeze(repo, tmp_path):
    import os
    (repo / "docs/eval/success_criteria.md").write_text("나중에 고친 기준", encoding="utf-8")
    env = dict(os.environ, GIT_COMMITTER_DATE=str(int(time.time()) + 50) + " +0000")
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-am", "late criteria"],
                   check=True, capture_output=True, env=env)
    with pytest.raises(LockError, match="동결 커밋보다 늦게"):
        lock(repo, tmp_path, now=time.time() + 200)


def test_hash_ignores_line_ending_differences(tmp_path):
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_bytes(b"x\r\ny\r\n"); b.write_bytes(b"x\ny\n")
    assert sha256_file(a) == sha256_file(b)


def test_bootstrap_interval_contains_zero_for_noisy_equal_systems_and_excludes_it_for_clear_gain():
    gold = [P] * 20 + [X] * 20
    perfect = list(gold)
    bad = [X] * 20 + [X] * 20  # 양성을 전부 놓침
    point, lo, hi = paired_bootstrap_f1_diff(gold, perfect, bad)
    assert point == 1.0 and lo > 0.5  # 뚜렷한 차이는 구간이 0을 포함하지 않는다
    mixed = [P] * 15 + [X] * 5 + [X] * 20
    flipped = [P] * 16 + [X] * 4 + [X] * 20
    _, lo2, hi2 = paired_bootstrap_f1_diff(gold, mixed, flipped)
    assert lo2 <= 0 <= hi2  # 거의 같은 두 시스템은 구간이 0을 포함한다
