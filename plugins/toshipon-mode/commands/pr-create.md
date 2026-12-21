---
description: Git 変更分析に基づく自動 PR 作成
---

# /toshipon-mode:pr-create

現在のブランチの変更から Draft PR を作る。

## 守ること

- **必ず Draft で作る。** Ready for Review にするのは、CI の成功と品質を確認した後である（`gh pr ready`）。
- **既にある説明を変えない。** PR の説明がすでに書かれているなら、一文字も変えず、空のセクションだけを埋める。
- **テンプレートの構造を保つ。** `.github/PULL_REQUEST_TEMPLATE.md` があれば必ず使う。見出し、`---` の区切り線、`<!-- ... -->` のコメントをすべて残す。`<!-- Copilot review rule -->` のように、コメント自体が機能しているものがある。
- **ラベルは既存のものだけを最大 3 個付ける。** 新しく作らない。合うものがなければ付けない。
- **本文は `gh api` の `--field` で渡す。** `gh pr edit` は HTML コメントをエスケープし、シェルの処理で `EOF < /dev/null` のような文字列が混ざることがある。
- 日本語と半角英数字の間に半角スペースを入れる。

## 手順

1. `/sync-main` でベースブランチの最新を取り込む。
2. ブランチを確かめる。ベースブランチにいるなら `{type}-{subject}` の名前で切る（例: `feat-user-profile`、`fix-login-error`）。
3. 未 commit の変更があれば、`git status` と `git diff` を読み、この PR に入れるファイルだけを名指しで stage する。無関係な変更や秘密情報を巻き込まないよう、`git add .` は使わない。メッセージは `{type}: {description}` とし、commit の分け方は commit-rules skill に従う。
4. ブランチ全体の変更を読む。commit した後は `git diff --cached` が空になるので、ベースとの差分を見る。

   ```bash
   git fetch origin <base>
   git log --oneline origin/<base>..HEAD
   git diff --stat origin/<base>...HEAD
   git diff origin/<base>...HEAD
   ```

5. 本文を一時ファイルに書く。元にするのは、既存の PR 説明、`.github/PULL_REQUEST_TEMPLATE.md`、どちらもなければ目的・変更内容・検証方法の 3 節、の順である。検証の欄には、実際に走らせたものだけを書く。
6. push して Draft PR を作る。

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

7. `gh label list` で既存のラベルを見て、変更内容に合うものを付ける。

   ```bash
   gh api repos/{owner}/{repo}/issues/<number>/labels --raw-field 'labels[]=<label>'
   ```

8. PR の URL、付けたラベル、CI の状況（`/check-github-ci`）を報告する。
