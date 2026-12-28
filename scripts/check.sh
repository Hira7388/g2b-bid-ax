#!/usr/bin/env bash
# 최소 하네스: ADR 형식·번호, 인덱스 누락, 비밀 파일 추적 여부를 확인한다.
set -u
cd "$(dirname "$0")/.."
fail=0
err() { echo "FAIL: $*"; fail=1; }

adr_dir=docs/adr
nums=""
for f in "$adr_dir"/[0-9][0-9][0-9][0-9]-*.md; do
  [ -e "$f" ] || continue
  base=$(basename "$f")
  n=${base%%-*}
  nums="$nums $n"
  grep -qE '^- 상태: (Proposed|Accepted|Superseded|Deprecated)$' "$f" || err "$base: '- 상태:' 줄이 없거나 값이 올바르지 않음"
  grep -qE '^- 날짜: [0-9]{4}-[0-9]{2}-[0-9]{2}$' "$f" || err "$base: '- 날짜:' 줄이 없거나 형식이 올바르지 않음"
  for h in "## 맥락" "## 결정" "## 대안" "## 결과"; do
    grep -q "^$h" "$f" || err "$base: '$h' 섹션 없음"
  done
  grep -q "$base" "$adr_dir/README.md" || err "$base: docs/adr/README.md 인덱스에 없음"
done

dups=$(printf '%s\n' $nums | sort | uniq -d)
[ -z "$dups" ] || err "ADR 번호 중복: $dups"

tracked=$(git ls-files 2>/dev/null | grep -E '(^|/)\.env$|\.key$|(^|/)secrets\.toml$' || true)
[ -z "$tracked" ] || err "비밀 파일이 추적 중: $tracked"

if [ "$fail" -eq 0 ]; then echo "OK"; fi
exit "$fail"
