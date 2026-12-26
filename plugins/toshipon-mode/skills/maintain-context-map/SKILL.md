---
name: maintain-context-map
description: 情報源マップの参照切れ・移動・欠落を検出し、承認付きで更新する。
---

# maintain-context-map

情報源マップの参照切れ・移動・欠落を検出し、承認付きで更新する。
## 手順
1. 現行 map と既存 project-local skill、最近の収集失敗、レビュー指摘、関連 repo/チャンネルの変更を調査。許可された範囲のみ読む。
2. locator、scope、authority、approval_rule、revision_method、required、owner の差分を提案。アクセス拒否を削除理由にしない。新しい正本や優先順位は人が確認する。
3. 新旧 map で同じ作業を収集し、欠落・重複・誤った承認判定・参照切れを比較する。旧 map と snapshot は保持。承認後に version を更新し、既存作業に freshness 再確認を促す。
4. 見落としの原因が共通ロジックなら harness-evolution に改善候補を渡す。権限変更、外部公開、push/merge は別途承認。
