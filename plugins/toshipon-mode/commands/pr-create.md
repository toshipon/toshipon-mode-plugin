---
description: Git 変更分析に基づく自動 PR 作成
---

# /toshipon-mode:pr-create

現在のブランチの変更から Draft PR を作る。

## 守ること

- **必ず Draft で作る。** Ready for Review にするのは、CI の成功と品質を確認した後である（`gh pr ready`）。
- **既にある説明を変えない。** PR の説明がすでに書かれているなら、一文字も変えず、空のセクションだけを埋める。
- **テンプレートの構造を保つ。** `.github/PULL_REQUEST_TEMPLATE.md` があれば必ず使う。見出し、`---` の区切り線、`<!-- ... -->` のコメントをすべて残す。`<!-- Copilot review rule -->` のように、コメント自体が機能しているものがある。
- **理由を推測で埋めない。** 作者の答えも記録も無い判断は「理由は未記録」と書く。
- **ラベルは既存のものだけを最大 3 個付ける。** 新しく作らない。合うものがなければ付けない。
- **本文は `gh api` の `--field` で渡す。** `gh pr edit` は HTML コメントをエスケープし、シェルの処理で `EOF < /dev/null` のような文字列が混ざることがある。
- 日本語と半角英数字の間に半角スペースを入れる。

## 手順

1. `/toshipon-mode:sync-main` でベースブランチの最新を取り込む。
2. ブランチを確かめる。ベースブランチにいるなら `{type}-{subject}` の名前で切る（例: `feat-user-profile`、`fix-login-error`）。
3. 未 commit の変更があれば、`git status` と `git diff` を読み、この PR に入れるファイルだけを名指しで stage する。無関係な変更や秘密情報を巻き込まないよう、`git add .` は使わない。メッセージは `{type}: {description}` とし、commit の分け方は commit-rules skill に従う。
4. ブランチ全体の変更を読む。commit した後は `git diff --cached` が空になるので、ベースとの差分を見る。

   ```bash
   git fetch origin <base>
   git log --oneline origin/<base>..HEAD
   git diff --stat origin/<base>...HEAD
   git diff origin/<base>...HEAD
   ```

5. 理由がどこにも残っていない判断を、作者に聞く。
   - **探す。** 差分から、後で変える人が理由を知らないと困る判断を拾う。例: 上限・期限・回数などの値、依存の追加や入れ替え、互換性やデータの形の変更、検査や権限を緩める変更、わざと対象から外したもの。リポジトリの規約どおりのもの、コードを読めば理由が分かるもの、簡単に戻せて影響の小さいものは外す。
   - **記録を確かめる。** commit メッセージ、ADR や設計書、既存の PR 説明と紐づく issue、コードのコメント、この会話での作者の発言を読む。理由があれば聞かず、出典とともに本文に使う。この会話で agent が自分で選んだものは、作者の理由とせず「agent の判断」と書く。
   - **聞く。** 残ったもののうち、理由を知らずに変えたときの影響が大きい順に最大 3 つを、`file:line` と「何を選んだか」を添えて 1 回にまとめて聞く。推測した理由を選択肢や例として見せない。3 つは上限で、埋めるための数ではない。聞く前に「理由を知らない人がこれを逆にしたら、何が起きるか」を考え、困ることを具体的に言えないものは落とす。1 つも残らなければ、聞かずに進む。
   - **答えを書く。** 答えは意味を変えずに本文の「判断の理由」に入れる。分からない、答えない、と言われたものは「理由は未記録」と書く。長く残す判断（後の変更を縛るもの、覆すと高くつくもの）には、ADR の下書きを会話の中で提案する。形式は既存の ADR に合わせ、ファイルにするのは作者が同意してからにする。
   - **無人の実行では止まらない。** `claude -p`、loop の tick、定期実行、subagent など、答える人がいない実行では聞かずに「理由は未記録」と書いて進み、最後の報告に挙げる。人がいるか分からないときも、こちらにする。

6. 本文を一時ファイルに書く。元にするのは、既存の PR 説明、`.github/PULL_REQUEST_TEMPLATE.md`、どちらもなければ目的・変更内容・検証方法の 3 節、の順である。検証の欄には、実際に走らせたものだけを結果として書く。実行時の挙動を変える変更では、この欄に `要求 | 操作 | 期待 | 実測 | 状態` の表を置き、走らせていない項目は NOT_RUN と理由を書く。書き方は `${CLAUDE_PLUGIN_ROOT}/skills/toshipon-mode/references/verification-evidence.md` に従う。「判断の理由」は、背景・理由・トレードオフにあたる欄があればそこに入れ、無ければ末尾に節を足す。既存の PR 説明では空の欄にだけ入れる。入れる欄が無ければ説明を変えず、書くはずだった文を報告に載せる。
7. push して Draft PR を作る。

   ```bash
   git push -u origin HEAD
   gh api repos/{owner}/{repo}/pulls \
     --raw-field title='<type>: <description>' \
     --raw-field head="$(git branch --show-current)" \
     --raw-field base='<base>' \
     --field body=@<本文のファイル> \
     --field draft=true \
     --jq '.number, .html_url'
   ```

   PR がすでにあるなら、本文だけを更新する。

   ```bash
   gh api -X PATCH repos/{owner}/{repo}/pulls/<number> --field body=@<本文のファイル>
   ```

8. `gh label list` で既存のラベルを見て、変更内容に合うものを付ける。

   ```bash
   gh api repos/{owner}/{repo}/issues/<number>/labels --raw-field 'labels[]=<label>'
   ```

9. PR の URL、付けたラベル、CI の状況（`/toshipon-mode:check-github-ci`）、「理由は未記録」と書いた判断を報告する。

## 使い分け

手順 5 は、作者しか知らない理由を PR に残すためのものである。履歴や文書から理由を探すのは `why`、読む側が PR を理解するのは `understand-pr` と `socratic-pr-review`、変更の欠陥を探すのは `blast-radius` と `interrogate` を使う。
