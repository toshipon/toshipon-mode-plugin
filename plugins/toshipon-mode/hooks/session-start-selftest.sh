#!/usr/bin/env bash
# session-start.sh の selftest。plugin root を渡して実行し、
# 原則 INDEX が全文・絶対パス付きで、SessionStart の上限（10,000 文字）に収まって出ることを確かめる。
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
principles="$root/skills/toshipon-mode/references/principles"
fail() { echo "FAIL: $*" >&2; exit 1; }

out="$(CLAUDE_PLUGIN_ROOT="$root" bash "$root/hooks/session-start.sh")" || fail "hook exited non-zero"

# INDEX の各原則の行がすべて出ている
while IFS= read -r line; do
  grep -qF -- "$line" <<<"$out" || fail "INDEX line missing: $line"
done < <(grep '^- \*\*\[' "$principles/INDEX.md")

# 原則本文の絶対パスが出ていて、INDEX が指す本文がそこにある
grep -qF -- "$principles/" <<<"$out" || fail "absolute principles path missing"
for f in $(grep -o '([a-z-]*\.md)' "$principles/INDEX.md" | tr -d '()'); do
  [ -f "$principles/$f" ] || fail "INDEX links to missing $f"
done

# 注入文が指す絶対パスがすべて存在する（plugin 内でファイルを移したときのリンク切れを捕まえる）
while IFS= read -r path; do
  [ -e "$path" ] || fail "injected path does not exist: $path"
done < <(grep -oE "$root/[^ 、。]+" <<<"$out" | sort -u)

# JSON と誤認されない（plain stdout として扱われる）
[ "${out:0:1}" != "{" ] || fail "output starts with '{'"

chars="$(printf '%s' "$out" | wc -m | tr -d ' ')"
[ "$chars" -lt 10000 ] || fail "output is $chars chars, over the 10000-char SessionStart cap"

# CLAUDE_PLUGIN_ROOT が無ければ何も出さずに 0 で終わる（セッションを止めない）
[ -z "$(env -u CLAUDE_PLUGIN_ROOT bash "$root/hooks/session-start.sh")" ] || fail "output without CLAUDE_PLUGIN_ROOT"

echo "OK: session-start.sh ($chars chars)"
