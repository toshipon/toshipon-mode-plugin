#!/usr/bin/env bash
# SessionStart hook: engineering principles の INDEX を毎セッションの context に入れる。
# plain stdout は Claude の context に入る（上限 10,000 文字）。compact・clear・resume の後にも入れ直す。
set -u

[ -n "${CLAUDE_PLUGIN_ROOT:-}" ] || exit 0
refs="$CLAUDE_PLUGIN_ROOT/skills/toshipon-mode/references"
[ -f "$refs/principles/INDEX.md" ] || exit 0

cat <<EOF
toshipon-mode plugin が注入した engineering principles の index です。
原則の本文は $refs/principles/ にあります。適用する原則は本文を読んでから使い、応答では「原則名 + それが変えた具体的選択」を明示してください。
関連: TDD は toshipon-mode:tdd skill、コミット規約は toshipon-mode:commit-rules skill、品質の指針は toshipon-mode:quality skill、委譲先モデルの選び方は $refs/common/performance.md、agent の使い分けは $refs/common/agents.md、commit 前のセキュリティチェックは $refs/common/security.md、作業モード（dev / review / research）は $refs/contexts/ にあります。

EOF
cat "$refs/principles/INDEX.md"
