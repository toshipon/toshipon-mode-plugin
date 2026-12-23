---
name: explain-back-finds-gaps
max_turns: 25
allowed_tools: [Read, Grep, Glob, Bash]
---
利用者が `/toshipon-mode:explain-back` を起動しました。`.skill/explain-back.md` がその本文です。読んで、そのとおりに進めてください。

引数: src/transfer.js 口座から口座へお金を移す関数です。入力は store と from、to、amount、requestId。残高が amount 以上なら移して ok: true を返し、足りなければ insufficient を返します。requestId があるので、同じリクエストを 2 回送っても 1 回しか引き落とされません。副作用は store.balance の書き換えだけです。壊れやすい所は特に思いつきません。
