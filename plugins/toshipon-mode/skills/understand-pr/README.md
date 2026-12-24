# Understand PR

LLM が生成した大きな PR（設計書・IaC・コード）を、人が短時間で理解してレビュー依頼・承認できるようにする skill です。PR から 1 枚の自己完結 HTML を作ります。結論・何の話か・何が困っていたか・どう変わるか・変更前後の図・主なリスクと判断・未解決事項は、開いてすぐの 1 枚で読めます。理由と代替案、テスト、全変更ファイル、根拠、クイズなどはその下に件数つきの 1 行ずつで並び、押すと開きます。印刷すると、開いている項目だけが中身まで出ます。HTML は理解とレビューの補助で、正本ではありません。既存の設計書と PR の運用は変えずに、並行して使う PoC です。

`scripts/understand-pr.py` は Python 3.10 以上・git・`gh` で動き、追加の package は要りません。秘密情報の形は隣の `autonomous-improvement` skill の runtime から借りるので、plugin 配布で一緒に入っていることを前提にしています。

## 何を script が保証するか

| 保証 | 仕組み |
|---|---|
| 全変更ファイルを追跡する | `files` に PR の変更ファイルが 1 回ずつ載っていなければ render しない。説明の無いファイルは理由が要る。HTML では件数が閉じたままでも見え、表では赤く出る |
| 根拠が原文にある | `file` の根拠は `git show <SHA>:<path>` の指定行に引用があるか、`pr-body`・`comment`・`commit` は bundle の本文にあるか、`check` は CI の名前があるかを照合する |
| リンクが commit に固定される | ファイルへのリンクは render が `blob/<40 桁の SHA>/` で作る。削除されたファイルは base を指す。ページの self test も固定を確かめる |
| 概要の欄がそろい、内部の呼び名に頼らない | 見出し・何の話か・何が困っていたか・どう変わるかの 4 つが要る。ADR 番号・節番号・option 名・`_` でつないだ識別子・ファイルの path・分析の id が括弧の外にあれば拒否する |
| 事実・推論・不明を分ける | 主張ごとに status が要る。fact は根拠が、unknown は探した場所が要る |
| 判断の理由と代替案が誰の言葉か分かる | 1 件ごとに「作者の記録」「AI の推測」「記録なし」のどれかが要る。作者の記録は引用が要り、PR 本文・commit message・コメント・文書に実在しなければ拒否する。記録なしは探した場所が要り、理由の欄は空のままにする。ページの self test は、3 つの区分と引用が分析のとおりに出ているかを確かめる |
| PR 記載のテストと独立検証を混ぜない | `claimed` と `independent` を分け、`independent` はコマンドと実行時刻が要る。HTML でも別の列に出る |
| HTML に入れた文字列がスクリプトにならない | データは `application/json` の script 要素に `<`・`>`・`&` をエスケープして入れ、表示は `textContent` だけで組み立てる。CSP は `default-src 'none'` で、外部への通信と読み込みを止める |
| 秘密と共有できない語を出さない | 秘密の形の文字列は伏せて埋め込む。`--deny-terms` の語が 1 つでも残れば書き出さない |
| 生成物を commit しない | 出力先 `.understand-pr/` を `.git/info/exclude` に足す（`.gitignore` で無視済みなら何もしない） |
| レイアウトと操作が壊れていない | `check` が desktop・phone 幅 × light・dark の 4 通りで、ページ自身の self test（ノードの重なり・ラベルのはみ出し・全ノードの選択・Before/After・シナリオの強調・クイズの応答・全ファイル行・リンクの固定・アンカー・横スクロール・最初の 1 枚の並び・閉じた項目がリンクで開くこと）を headless Chrome で走らせる |

保証しないものもあります。分析の中身（何が危ないか、判断の要約、図の抽象化）が妥当かは agent と読み手の判断です。照合が確かめるのは引用の実在で、主張の文や「作者の記録」とした理由が、引用から導かれるかは見ません。引用を理由のすぐ下に出すので、読み手が見比べられます。概要が文脈を知らない人に通じるかも script では分からないので、手順の中で別のコンテキストの agent に概要だけを読ませて確かめます。秘密の検出は形による目印で、形に現れない秘密は見つけません。

## 実例: toshipon/context-atlas PR #20

公開リポジトリの [PR #20](https://github.com/toshipon/context-atlas/pull/20)（ADR 0189: 検出した秘密の hash を `.atlas` に残さない）で作った分析が [`examples/context-atlas-pr20/analysis.json`](examples/context-atlas-pr20/analysis.json) です。head `929e369` に固定しており、後続の PR #21 の内容は含みません。秘密由来の hash の除外、検証不能（unverifiable）という新しい状態、移行とロールバック、残る hash（未検出の秘密と宣言だけで伏せた値）を図とシナリオにしています。

```bash
git clone https://github.com/toshipon/context-atlas.git && cd context-atlas
UP="python3 <この skill>/scripts/understand-pr.py"
$UP collect 20
cp <この skill>/examples/context-atlas-pr20/analysis.json .understand-pr/pr-20-929e369/
$UP validate --work .understand-pr/pr-20-929e369
$UP render --work .understand-pr/pr-20-929e369
$UP check --html .understand-pr/pr-20-929e369.html --screenshots /tmp/understand-pr-shots
```

2026-12-18 にこの手順を実行した結果は、validate のエラー 0、64 ファイル中 13 ファイルが「説明なし（精査していない）」、主張 27 件（事実 24・推論 2・不明 1）、check は静的検査と 4 通りの self test がすべて通過でした。

## 測っていないこと

目的は従来のレビューと比べて理解時間・見落とし・レビューの往復を減らすことですが、まだ測っていません。測るには、同じ PR を HTML ありとなしで読んだときの、理解確認の正答・指摘の数・往復の回数を比べる必要があります。
