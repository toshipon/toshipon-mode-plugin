---
name: maintain-context-map
description: 正本マップの参照切れ・移動・欠落・新しい正本を調べ、改訂案を別ファイルに作り、人の承認後に差し替える。Use when a freshness report lists unmapped or unreadable sources, or when a source of truth has moved.
---

# maintain-context-map

## 手順
1. 現行 map と既存 project-local skill、最近の収集失敗、freshness report の `unmapped`、レビュー指摘、関連 repo/チャンネルの変更を調査。許可された範囲のみ読む。
2. locator、scope、authority、approval_rule、revision_method、required、owner の差分を提案。案は現行の `context-map.json` を変えず、同じディレクトリの `context-map.proposed.json` に、新しい `map_revision` と `status: proposed` で書く。アクセス拒否を削除理由にしない。新しい正本や優先順位は人が確認する。
3. 新旧 map で同じ作業を収集し、欠落・重複・誤った承認判定・参照切れを比較する。人が承認したら旧 map を `context-map.<旧 map_revision>.json` として残し、案の `status` を `approved` にして `context-map.json` に置き換える。既存 snapshot は変えない。
4. `map_revision` が違う snapshot どうしは比べられず、UNKNOWN になる。進行中の作業ごとに、次の順で baseline を取り直す。
   1. 旧 map のまま context-freshness-check を行い、変化の評価を済ませる。先に取り直すと、それまでの変化が見えなくなる。
   2. PASS になったら、その current に記録した revision を使い、新 map の `id` と `map_revision` で新しい snapshot を作る。`rebased_from` に元の snapshot ID を書く。
   3. 新 map で増えた source は、人が今の内容を前提として確認したものだけ、今の revision を入れる。読めないものは `ok: false` にする。
   4. `accepted-gaps.json` も新 map の `id` に合わせる。欠落を増やすときは人の承認を取る。
5. 見落としの原因が共通ロジックなら skill の修正候補を記録する。権限変更、外部公開、push/merge は別途承認。

SRE harness と project-context-explorer が無くても動く。
