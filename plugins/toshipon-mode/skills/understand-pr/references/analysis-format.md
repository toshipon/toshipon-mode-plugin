# analysis.json の形

`schema` は `understand-pr/analysis@3`。項目の id には section ごとの接頭辞を付ける（主張 `c`、リスク `r`、判断 `d`、シナリオ `s`、テスト `t`、未解決 `o`、チェックリスト `k`、クイズ `q`）。図のノードの id は自由。参照（`claims`、`covered_by`、`refs`、`affected`）はすべて validate が存在を確かめる。完全な実例は [`examples/context-atlas-pr20/analysis.json`](../examples/context-atlas-pr20/analysis.json)、最小の例は `tests/support.py` の `analysis_for` にある。

| 項目 | 中身 |
|---|---|
| `pr` | `repo`・`number`・`head`。bundle と一致しなければ拒否される |
| `summary` | 最初の 1 枚の先頭に出る概要。`headline`（ページの見出しになる 1 文）、`about`（何の話か）、`problem`（何が困っていたか）、`change`（どう変わるか）、`review_decisions`（レビューで判断すべき `d` の id）。どれも必須で、書き方は SKILL.md の「概要の書き方」にある。4 つの文に、ADR 番号・節番号・option 名・`_` でつないだ識別子・ファイルの path・分析の id を括弧の外で書くと validate が拒否する |
| `claims` | `id`・`status`（`fact` / `inference` / `unknown`）・`text`・`evidence`。`unknown` は `searched` を持つ |
| `risks` | `id`・`severity`（`high` / `medium` / `low`）・`title`・`detail`・`claims` |
| `decisions` | `id`・`title`・`chosen`・`why`・`alternatives`・`claims`。`why` と `alternatives` の形は下の「理由と代替案の出どころ」にある |
| `diagram` | `nodes`（`id`・`label`・`kind`・`layer`・`status`・`detail`・`claims`）と `edges`（`from`・`to`・`label`・`status`）。`status` が `added` のものは Before に、`removed` のものは After に出ない |
| `scenarios` | `id`・`title`・`trigger`・`before`・`after`・`affected`（ノード id）・`claims`。選ぶと図の該当ノードが強調される |
| `tests` | `id`・`kind`（`claimed` / `independent`）・`title`・`result`・`claims`。`independent` は `command` と `ran_at` が要る |
| `migration` | `forward`・`rollback`・`claims` |
| `iac` | `{"applies": false, "reason": …}`、または `{"applies": true, "areas": [...]}`。`areas` は `iam`・`network`・`data-protection`・`availability`・`destructive` の 5 つすべてに `finding` を書く |
| `open_items` | `id`・`title`・`detail`・`owner`（任意）・`claims` |
| `checklist` | Reviewer 向け。`id`・`text`・`refs`（任意の id） |
| `quiz` | Author 向け。`kind` が `choice` なら `choices`（`text`・`correct`・`feedback`、正解は 1 つ）、`explain` なら `rubric`（`point`・`if_missing`・`claims`）。どちらも `question`・`rationale`・`claims` を持つ |
| `files` | PR の全変更ファイルを 1 回ずつ。`path`・`role` と、`covered_by`（説明している id）か `uncovered_reason` |
| `unavailable` | 分析中に取れなかったもの（`what`・`why`）。collect のものと合わせて表示される |

## 理由と代替案の出どころ（`basis`）

`why` は object、`alternatives` は 1 件以上の list で、それぞれに `basis` が要る。どれに当たるかの決め方は SKILL.md の「理由と代替案は誰の言葉か」にある。

| `basis` | ページの表示 | `why` に書くもの | `alternatives` の 1 件に書くもの |
|---|---|---|---|
| `author` | 作者の記録 | `text`・`evidence`（1 件以上） | `option`・`evidence`（1 件以上）。`tradeoff` は作者が書いているときだけ書く。省けば「記録なし」と出る |
| `inference` | AI の推測 | `text` | `option`・`tradeoff` |
| `unrecorded` | 記録なし | `searched`（探した場所） | `searched`。この 1 件だけを置く |

`evidence` を持てるのは `author` だけで、`check` は使えない。推測の材料になった事実は判断の `claims` に書く。

```json
"why": {"basis": "author", "text": "混雑時の応答に 45 秒かかるため。", "evidence": [{"source": "pr-body", "quote": "answers within 45 seconds at peak"}]},
"alternatives": [{"basis": "inference", "option": "失敗したら送り直す", "tradeoff": "相手への負荷が増える。"}]
```

## 根拠（`evidence`）

| `source` | 書くもの | 照合 |
|---|---|---|
| `file`（既定） | `side`（`head` / `base`）・`path`・`lines`（`[開始, 終了]`）・`quote` | その SHA のその行範囲に `quote` がある（空白の違いは無視） |
| `pr-body` | `quote` | PR 本文にある |
| `comment` | `id`・`quote` | bundle のそのコメントにある |
| `commit` | `oid`（40 桁）・`quote` | bundle のその commit の message（件名と本文）にある |
| `check` | `name` | bundle の CI にその名前がある |

`quote` は 6 文字以上。リンクは render が作る。ファイルは `https://github.com/<repo>/blob/<SHA>/<path>#L<開始>-L<終了>` で、削除されたファイルの行は base の SHA を指す。
