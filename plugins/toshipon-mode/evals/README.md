# 対話 skill の評価

人が答える skill が、答えを先に言わない、根拠の行を示す、といった約束を守るかを `claude plugin eval` で確かめます。模型の repo を使い、人の発言は台本です。人が使ったときの効果は測りません。

```bash
claude plugin eval plugins/toshipon-mode --scaffold --ablation none --no-publish --runs 1 -j 2 --case 'explain-back*'
```

モデルの費用がかかるので、CI では動かしていません。`setup.sh` は、使い捨ての作業場所に模型の repo と skill の本文を置きます。人だけが起動できる skill（`disable-model-invocation: true`）は、eval の中では slash で展開されないので、本文を読ませて試します。
