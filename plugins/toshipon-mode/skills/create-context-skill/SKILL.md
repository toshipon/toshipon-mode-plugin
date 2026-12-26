---
name: create-context-skill
description: プロジェクトの決定・要求・設計の正本がどこにあるかを一覧にした正本マップ（context-map.json）と、それを使う収集 skill を提案し、人の承認後に保存する。Use when a project has no context map yet and its premises must be tracked across days or several agents. 一度だけ全体を理解したいときは project-context-explorer を使う。
---

# create-context-skill

## 手順
1. 作業の ID、対象 repo、関連 repo、既存 AGENTS.md、ADR、既存コマンド、利用可能な read-only connector を調査。既存の収集コマンドを優先し、重複生成しない。
2. ADR/RDR、要求、設計、決定事項、議事録、チャット、open PR、既定ブランチの所在を特定。観測できないものだけ質問する。アクセス不可と不存在を区別する。
3. 利用側 repo の `.claude/skills/context-<project>/` に置く `SKILL.md` と `context-map.json` を提案する。skill は YAML frontmatter と collect-context / context-freshness-check / maintain-context-map の呼び出し手順を持つ。マップは下の形にする。正本の優先順位は情報種別ごとに人が確認する。秘密や本文を入れない。機密 locator は共有可能性を確認し、必要なら repo 外に置く。
4. 各 source を実際に読み、revision とアクセス範囲を確認する。承認前の案は `status` を `proposed` にし、`context-map.proposed.json` に書く。人が承認したら `status` を `approved` にして `context-map.json` に保存する。既存ファイルを無断上書きしない。生成した skill で collect-context を一度実行して証拠を残す。

## context-map.json の形
```json
{
  "schema_version": 1,
  "project_id": "sample",
  "map_revision": "m1",
  "status": "approved",
  "sources": [
    {
      "id": "adr",
      "kind": "git",
      "locator": "docs/adr.md",
      "scope": "認証方式の決定",
      "authority": "設計の決定",
      "approval_rule": "既定ブランチへのマージ",
      "revision_method": "git rev-parse main:docs/adr.md",
      "required": true,
      "owner": "design"
    }
  ]
}
```

- `map_revision`: 空でない文字列。`sources` を変えたら必ず新しい値にする。`schema_version` は JSON の形の版で、別のものである。
- `id`: マップの中で重複させない。`required` は `true` か `false`（文字列にしない）。
- `revision_method`: 内容が変わったときだけ変わる値を選ぶ。git の資料は `git rev-parse <ref>:<path>`（ファイルかディレクトリの object ID）にする。ブランチの head は無関係な commit でも変わるので、必須 source の revision にしない。PR は状態と head の組（例 `open:<sha>`）、文書は版番号、チケットは更新時刻を使う。

SRE harness と project-context-explorer が無くても動く。
