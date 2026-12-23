# 原則と skill の棚卸し（2026-12-23）

毎セッション読み込む原則 17 本について、元になった事例と、最後に選択を変えた例があるかを 1 回だけ手で調べた記録です。原則も skill も、この表では削除していません。残す・統合する・外すの判断はオーナーが行います。

考え方は書籍『ソフトウェアダークファクトリー』12.5（使われないルールを見直す）を参考にしました。

## 調べ方

1. 直近 20 件の PR（#75〜#85、#87〜#95）の本文、commit message、レビューを、原則の名前で検索しました。
2. 手元に残っている 2026-07-15 以降の作業の報告文を、原則の名前で検索しました。名前の出た行を読み、選択を変えたと書いてあるものだけを例に数えました。原則の追加や訳の修正で名前が出たものは除きました。
3. skill は、名前を指定した呼び出しの記録があるかを同じ期間で数えました。

## わかったこと

- PR の本文、commit message、レビューには、原則を使って選択を変えたという記述が 1 件もありませんでした。名前が出た PR は、原則そのものを足したり直したりしたものです（#81、#82、#83 など）。
- 報告文まで広げると、17 本のうち 10 本に例がありました。7 本には見つかりませんでした。
- 例の無い 7 本のうち 4 本は、2026-12-13 に足したばかりです。
- どの原則の本文にも、元になった事例は書かれていません。17 本とも pstack から取り込んだもので、この repo で起きた失敗から作ったものではありません。

**名前が出ないことは、不要であることの証明ではありません。** 適用しても名前を書かなかった場合は数えられません。別の端末の記録と、すでに消えた記録も見ていません。

## 原則

「元の事例」の列は、17 本とも「pstack。事例の記載なし」なので、代わりにこの repo に入った日を書きます。

| 原則 | この repo に入った日 | 最後に選択を変えた例 | 提案 |
|---|---|---|---|
| Laziness Protocol | 2026-09-07 | ほかの作業で、使う相手のいない列や部品を足さなかった（2026-12） | 残す |
| Attack the Premise | 2026-12-13 | 見つからない | 残す（追加から 10 日。2027-03 に見直す） |
| Subtract Before You Add | 2026-09-07 | この repo: 別の plugin の command 39 本を取り込まず、取得元に任せる案を選んだ（#84 の作業、2026-12-13） | 残す |
| Minimize Reader Load | 2026-09-07 | 見つからない | 統合を検討。「層を畳む」は Laziness Protocol と、「state を導出する」は Model the Domain と重なる |
| Build the Lever | 2026-12-13 | この repo: hook の確認を手で行わず、selftest と CI job にした（#82） | 残す |
| Model the Domain | 2026-09-07 | ほかの作業で、分岐に散らばる条件を 1 つの表にまとめた（2026-11） | 残す |
| Boundary Discipline | 2026-09-07 | ほかの作業で、検証を読み込み時の 1 か所に置いた（2026-11） | 残す |
| Make Operations Idempotent | 2026-12-13 | 見つからない | 残す（追加から 10 日。2027-03 に見直す） |
| Separate Before Serializing Shared State | 2026-12-13 | 見つからない | 残す（追加から 10 日。2027-03 に見直す） |
| Prove It Works | 2026-09-07 | ほかの作業で、合成データのテストで終えず、実物を動かして確かめた（2026-12） | 残す |
| Fix Root Causes | 2026-09-07 | ほかの作業で、値の衝突を guard で隠さず、値の作り方を直した（2026-11） | 残す |
| Sequence Verifiable Units | 2026-09-07 | この repo: commit を「selftest → 取り込み → 参照 → 版」の順に積んだ（#84） | 残す |
| Test Behavior, Not Implementation | 2026-12-13 | 見つからない | 残す（追加から 10 日。2027-03 に見直す） |
| Explain the Number | 2026-10-17 | ほかの作業で、測り方を実装より前に固定した（2026-11） | 残す |
| Never Block on the Human | 2026-09-07 | 見つからない | 残す。止まらずに進めたことは記録に出にくい。4 本の playbook が参照している |
| Guard the Context Window | 2026-09-07 | 見つからない | 残す。出力を減らしたことは記録に出にくい。6 つの文書が参照している |
| Encode Lessons in Structure | 2026-09-07 | ほかの作業で、注意書きを足さず、同じ書き方を落とすテストにした（2026-12） | 残す |

## skill

- 呼び出しの記録がある（7 本。括弧は最後の月）: `create-verification-skill`（2026-11）、`japanese-tech-writing`（2026-12）、`japanese-writing`（2026-11）、`loop-engineering`（2026-11）、`socratic-pr-review`（2026-12）、`toshipon-mode`（2026-12）、`verification-loop`（2026-11）
- 記録が見つからない（24 本）: `arena`、`autonomous-improvement`、`blast-radius`、`commit-rules`、`create-formal-verification-skill`、`e2e-replay`、`harness-evolution`、`how`、`insight-discovery`、`interrogate`、`maintain-formal-verification-skill`、`nfr-design`、`project-context-explorer`、`quality`、`review-context-recovery`、`show-me-your-work`、`strategic-compact`、`tdd`、`technical-writing`、`typescript-best-practices`、`understand-pr`、`unslop`、`web-perf`、`why`

記録が無い skill には、最近足したもの、ほかの skill や command が本文を読んで使うもの、年に数回の作業のためのものが混ざっています。呼び出しの回数だけでは外す候補を選べないので、skill ごとの提案は書きません。

## 提案

1. **今は 1 本も外さない。** 例が無い 7 本は、足したばかりか、記録に出にくい原則か、重なりのある 1 本です。
2. **`minimize-reader-load` の統合を検討する。** 本文の 2 つの柱が、ほかの 2 本と重なっています。統合するなら、「読み手が 30 秒以内に答えられるか」という確かめ方は残す価値があります。README は、この原則に以前の版の記述を残すよう求めています。統合するときは、その注意書きも合わせて直す必要があります。
3. **新しい 4 本は 2027-03 にもう一度数える。** そのときも例が無ければ、外すか、使う playbook を決めるかを選びます。
4. **日付を更新するだけの列は足さない。** index に「最終確認日」を持たせると、中身を見ずに日付だけを直す作業になりやすいためです。
