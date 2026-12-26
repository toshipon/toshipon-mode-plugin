---
name: create-context-skill
description: プロジェクト固有の正本マップと収集 skill を生成する。新規プロジェクト、既存マップ欠落時に使う。
---

# create-context-skill

プロジェクト固有の正本マップと収集 skill を生成する。新規プロジェクト、既存マップ欠落時に使う。
## 手順
1. Jira ID、対象 repo、関連 repo、既存 AGENTS.md、ADR、既存コマンド、利用可能な read-only connector を調査。既存の収集コマンドを優先し、重複生成しない。
2. ADR/RDR、要求、設計、決定事項、議事録、Slack、open PR、default branch の所在を特定。観測できないものだけ質問する。アクセス不可と不存在を区別する。
3. 利用側 repo の .claude/skills/context-<project>/SKILL.md と context-map.json を提案する。skill は YAML frontmatter と collect-context / context-freshness-check / maintain-context-map の呼び出し手順を持つ。マップは project_id、schema_version、sources（id、kind、locator、scope、authority、approval_rule、revision_method、required、owner）を持つ。正本の優先順位は情報種別ごとに人が確認する。秘密や本文を入れない。機密 locator は共有可能性を確認し、必要なら repo 外に置く。
4. 各 source を実際に読み、revision とアクセス範囲を確認する。未確認は draft。人の承認後に保存し、既存ファイルを無断上書きしない。生成した skill で collect-context を一度実行して証拠を残す。
