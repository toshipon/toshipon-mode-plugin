#!/usr/bin/env bash
# SessionStart hook: engineering principles の名前と file 名を毎セッションの context に入れる。
# 要約と使う場面は INDEX.md に置き、ここには出さない。一覧は INDEX.md から取り出す。
# plain stdout は Claude の context に入る（上限 10,000 文字）。compact・clear・resume の後にも入れ直す。
set -u

[ -n "${CLAUDE_PLUGIN_ROOT:-}" ] || exit 0
refs="$CLAUDE_PLUGIN_ROOT/skills/toshipon-mode/references"
[ -f "$refs/principles/INDEX.md" ] || exit 0

cat <<EOF
toshipon-mode plugin が注入した engineering principles の一覧（名前と file 名）です。
以下の path の基点は $refs/ です。
原則の本文は principles/、要約と使う場面は principles/INDEX.md にあります。適用する原則は INDEX.md で選び、本文を読んでから使い、応答では「原則名 + それが変えた具体的選択」を明示してください。
関連: TDD は toshipon-mode:tdd skill、コミット規約は toshipon-mode:commit-rules skill、品質の指針は toshipon-mode:quality skill、委譲先モデルの選び方は common/performance.md、agent の使い分けは common/agents.md、commit 前のセキュリティチェックは common/security.md、作業モード（dev / review / research）は contexts/ にあります。

EOF
# LC_ALL=C: 不正な UTF-8 が混ざっても sed を止めない
LC_ALL=C sed -nE 's/^- \*\*\[([^]]+)\]\(([^)]+)\)\*\*.*/- \1: \2/p' "$refs/principles/INDEX.md"
