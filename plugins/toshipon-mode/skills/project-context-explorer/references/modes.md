# Mode 別の操作

## Mode

### Overview

`$CE overview` が、目的、構成、要求、決定、変更、リスク、未解決の問いの件数と先頭の数件、欠落の件数を返す。これを骨組みに、各節を 2〜3 行で書く。詳しく知りたい節は、利用者が選んでから 3 の手順で掘る。

### Deep Dive

利用者が選んだ resource か property から、要求、実装、PR、議事録、代案、変更の影響をたどる。

1. `$CE explore --entity <id> --question "<問い>"` で範囲を決め、3 の手順で主張を作る。
2. `$CE packet --entity <id> --question "<問い>" --mode deep-dive --claims claims.json [--out <repository の外の path>]` で context packet を作る。packet は、対象の entity、問い、参照（locator と revision）、取得手順、token の予算、照合済みの主張、欠落を持ち、本文は持たない。照合に通らない主張があると作られない。
3. packet の `prompt` を、新しいセッションか fork したセッションに貼る。そのセッションが取得手順に従って原資料を読む。

### Learning

利用者が自分の理解を確かめる mode である。

1. 対象の範囲を 3 の手順で読み、問いを作る。種類は `recognition`（これは何か）、`dependency`（何に依存するか）、`rationale`（なぜそうなっているか）、`failure_scenario`（何が起きると壊れるか）。答えには照合に通る主張を付ける。rationale の問いは、理由を書いた出典を引く confirmed か conflict の主張が無いと登録されない。
2. `$CE learn add --file questions.json` で登録し、`$CE learn next` で 1 問ずつ出す。答えは利用者が書く。
3. 利用者が答えたら、`$CE learn answer <id> --result correct|partial|wrong [--note]` で記録する。返ってきた答えと出典を示して解説する。
4. `$CE learn weak` が、entity と種類ごとの正答率と、弱いところを返す。次の問いは、未出題のもの、直近で間違えたものの順に出る。記録はローカルにだけ置かれる。

## Browser で見る

`$CE html [--out <repository の外の path>]` が、1 つの HTML ファイルを作る。metadata の検索、クリックできる構成図、段階的に開く詳細（関係、出典、欠落）、コピーできる context prompt がある。外部の asset を読み込まず、通信もしない。

静的な HTML は MCP を呼べない。資料の取得は、コピーした prompt を貼った agent のセッションが行う。HTML から直接取得する bridge は実装していない。作る場合は、認可・送信先・保存の設計を先に決める。

