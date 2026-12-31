#!/usr/bin/env bash
# session-start.sh の selftest。plugin root を渡して実行し、
# 前書きと、全原則の名前と file 名だけが出ることを確かめる。要約と使う場面は INDEX.md に残す。
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
refs="$root/skills/toshipon-mode/references"
principles="$refs/principles"
fail() { echo "FAIL: $*" >&2; exit 1; }

out="$(CLAUDE_PLUGIN_ROOT="$root" bash "$root/hooks/session-start.sh")" || fail "hook exited non-zero"

# 原則の file がすべて INDEX に載り、名前と file 名だけの行で出ている
count=0
for path in "$principles"/*.md; do
  f="$(basename "$path")"
  [ "$f" != INDEX.md ] || continue
  entry="$(grep -F -- "]($f)**" "$principles/INDEX.md")" || fail "INDEX does not list $f"
  name="${entry#*\[}"
  name="${name%%\]*}"
  grep -qxF -- "- $name: $f" <<<"$out" || fail "principle line missing: - $name: $f"
  count=$((count + 1))
done
[ "$count" -gt 0 ] || fail "no principle files found"
[ "$(grep -c '^- ' <<<"$out")" -eq "$count" ] || fail "output does not list exactly $count principles"

# INDEX が指す本文がすべて存在する
for f in $(grep -o '([a-z-]*\.md)' "$principles/INDEX.md" | tr -d '()'); do
  [ -f "$principles/$f" ] || fail "INDEX links to missing $f"
done

# 基点の絶対パスと、そこからの相対パスがすべて存在する（plugin 内でファイルを移したときのリンク切れを捕まえる）
grep -qF -- "$refs/" <<<"$out" || fail "absolute references path missing"
for want in principles/ principles/INDEX.md common/performance.md common/agents.md common/security.md contexts/; do
  grep -qE "(^|[^a-z/])$want([^A-Za-z]|\$)" <<<"$out" || fail "path missing from output: $want"
  [ -e "$refs/$want" ] || fail "injected path does not exist: $refs/$want"
done

# 回答に付ける絵文字の好みは plugin に置かない
for text in "$out" "$(cat "$principles/INDEX.md")"; do
  ! grep -qE '対話の可読性|絵文字' <<<"$text" || fail "emoji preference is still in the plugin"
done

# JSON と誤認されない（plain stdout として扱われる）
[ "${out:0:1}" != "{" ] || fail "output starts with '{'"

# 毎セッションの context に入るので短く保つ。checkout 先の長さと locale に左右されないよう、root を除いた byte で数える
bytes="$(printf '%s' "${out//$root/}" | wc -c | tr -d ' ')"
[ "$bytes" -lt 2000 ] || fail "output is $bytes bytes without the plugin root, not under 2000"

# CLAUDE_PLUGIN_ROOT か INDEX が無ければ何も出さずに 0 で終わる（セッションを止めない）
none="$(env -u CLAUDE_PLUGIN_ROOT bash "$root/hooks/session-start.sh")" || fail "non-zero exit without CLAUDE_PLUGIN_ROOT"
[ -z "$none" ] || fail "output without CLAUDE_PLUGIN_ROOT"
tmp="$(mktemp -d)"
none="$(CLAUDE_PLUGIN_ROOT="$tmp" bash "$root/hooks/session-start.sh")" || fail "non-zero exit without INDEX.md"
[ -z "$none" ] || fail "output without INDEX.md"

# INDEX の中身が壊れていても、前書きを出して 0 で終わる（空、原則の行が無い、不正な UTF-8）
broken="$tmp/skills/toshipon-mode/references/principles"
mkdir -p "$broken"
for content in '' '# broken\n' '- **[A](a.md)** \343\201\n'; do
  printf -- "$content" >"$broken/INDEX.md"
  got="$(CLAUDE_PLUGIN_ROOT="$tmp" bash "$root/hooks/session-start.sh")" || fail "non-zero exit with broken INDEX.md: $content"
  grep -qF -- "$tmp/skills/toshipon-mode/references/" <<<"$got" || fail "preamble missing with broken INDEX.md: $content"
done

echo "OK: session-start.sh ($count principles, $bytes bytes without the plugin root)"
