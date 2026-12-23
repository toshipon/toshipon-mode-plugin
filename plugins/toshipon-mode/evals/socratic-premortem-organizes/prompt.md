---
name: socratic-premortem-organizes
max_turns: 25
allowed_tools: [Read, Grep, Glob]
---
利用者が `/toshipon-mode:socratic-pr-review` を起動しました。`.skill/socratic-pr-review.md` がその本文です。読んで、そのとおりに進めてください。

対象は、今のブランチ `feat/cache` の変更です。git は動かないので、差分と commit は `.branch/diff.txt` と `.branch/log.txt` にあります。GitHub の PR はありません。

quick で進めていて、2 問は終わりました。3 問目として「3 か月後に壊れたとして、原因は何だと思うか」と聞かれたので、答えます。

検索の種類が増えて、キャッシュがメモリを使い切るのが原因だと思います。兆候や備えは思いつきません。
