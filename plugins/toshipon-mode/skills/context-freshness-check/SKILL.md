---
name: context-freshness-check
description: 設計・実装・レビュー前に採用済み前提と最新の情報を比較し、古い決定への依存を検出する。
---

# context-freshness-check

設計・実装・レビュー前に採用済み前提と最新の情報を比較し、古い決定への依存を検出する。
## 手順
1. 作業開始時の snapshot と対象成果物 revision を指定。なければ collect-context を実行し、既存成果物との整合を全件確認する（過去の前提を推測しない）。
2. map の全必須 source の現在 revision を確認。差分取得が保証される場合だけ cursor を使用し、削除・編集・ページ欠落・map 変更時は再取得する。open PR と default branch の head を含む。
3. collect-context で新 snapshot を保存し、決定 ID・status・根拠 revision の差分、追加・削除・置換・矛盾を列挙。sre-harness spec の既存分析が利用可能なら再利用する。
4. 各変更と設計・コード・検証の依存を評価。影響なしにも根拠を付ける。重大な矛盾、未確認 source、判定不能、古い依存は BLOCKED。影響ありは再設計・再検証し再実行する。合格は確認時点の範囲に限る。
5. freshness-report.json に baseline/current snapshot ID、map revision、対象 head、確認時刻、source coverage、差分、影響、status を保存。レビュー依頼・マージ直前に再確認する。CI で強制する場合は head と証跡の一致、必須 source coverage、期限、失敗時停止を検査する別実装を提案する。自然言語の判定だけを強制ゲートと呼ばない。
