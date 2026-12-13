# Agent Orchestration

利用できる agent の一覧と用途は harness が提示する。ここではその使い分けの方針だけを書く。この plugin が同梱する agent は `architect`（`${CLAUDE_PLUGIN_ROOT}/agents/architect.md`）などで、planner や code-reviewer は利用者が `~/.claude/agents/` に置いている場合にだけ使える。

- 複数ファイルにまたがる機能の計画には planner、まとまった量のコードを書いた後の確認には code-reviewer、設計判断には `toshipon-mode:architect` を使う。20 行以下の変更や 1 ファイルで閉じる作業には agent を立てない（起動と要約のコストが見合わないため）
- 互いに依存しない調査・レビューは、1 回の応答で複数の agent を同時に起動する
- 判断が割れそうな複雑な問題では、事実確認・設計・セキュリティ・一貫性など観点を分けた agent に並行で見させる
