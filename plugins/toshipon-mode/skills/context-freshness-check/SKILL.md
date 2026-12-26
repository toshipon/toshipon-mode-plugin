---
name: context-freshness-check
description: 作業開始時の snapshot と今の資料を比べ、作業が依存する決定が変わっていないかを確かめて、進めるか止めるかを freshness-report.json に残す。Use before a design review, implementation, PR review or merge when the work has a snapshot from collect-context. snapshot が無い軽い変更には使わない。
---

# context-freshness-check

## 手順
1. 比較元の snapshot（baseline）と対象成果物の revision を指定。なければ collect-context を実行し、既存成果物との整合を全件確認する（過去の前提を推測しない）。
2. baseline と同じ map revision で、map の全 source の現在 revision を collect-context で取り、新しい snapshot（current）に保存する。差分取得が保証される場合だけ cursor を使用し、削除・編集・ページ欠落時は再取得する。map が改訂済みなら、先に旧 map で比べてから maintain-context-map の手順 4 で baseline を取り直す。
3. baseline の後に作られたか更新された関連チケット、PR、決定記録を、作業の ID と主題の語で検索する。見つけたものは次のどちらかに分ける。検索した範囲と語も記録する。
   - 作業の前提に関わるか、関わるかどうか判断できないもので、map に無いもの: 新しい `id` で current の `sources` に足す。読めないものも `ok: false` で足す。
   - 中身を読んで、前提に関わらないと判断したもの: `sources` に足さない。足すと CHANGED になり、前提の変化と区別できなくなる。report の `out_of_scope` に locator、revision、関わらないと判断した理由だけを残す。
4. 次を実行し、出力を report に入れる。`accepted-gaps.json` が無ければ `--accepted-gaps` を省く。

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/skills/context-freshness-check/scripts/freshness.py" \
     <context-map.json> <baseline の snapshot.json> <current の snapshot.json> --accepted-gaps <accepted-gaps.json>
   ```

   | 終了コード | status | 意味と次の行動 |
   |---|---|---|
   | 0 | UNCHANGED | 比べられた必須 source に変化がない。手順 5 で optional_changed だけ見る |
   | 1 | CHANGED | `changed`（revision が変わった）、`newly_readable`（受け入れた欠落が読めるようになった）、`unmapped`（map に無い資料が増えたか変わった）を手順 5 で評価する |
   | 2 | UNKNOWN | `unknown` の source を判定できない。`map_status` は map が未承認（`status` が `approved` でない）、`map_revision` は map と snapshot の版の不一致を表す。`error` があれば入力の誤り。`unconfirmed_copies` にもある source は、正本と照合できていない写しである。正本を読み直して `read_from: "origin"` で取り直すと比べられる。BLOCKED にする。`changed` などが入っていればそれも評価する |

   `unconfirmed_copies` は、`read_from` が `"origin"` でないまま版が記録された source の一覧で、必須でないものも map に無いものも入る。写しは古いかもしれないので、版が同じでも「変化なし」の根拠にしない。

   script が比べるのは revision だけである。決定の中身と影響は手順 5 で判断する。
5. 変わった source を読み、決定 ID・status・根拠 revision の差分、追加・削除・置換・矛盾を列挙する。設計・コード・検証への影響を評価し、影響なしにも根拠を付ける。`optional_changed` も同じように見る。
6. 判定する。
   - BLOCKED: UNKNOWN、前提に関わるのに読めない `unmapped`、baseline の後に生じたか変わった重大な矛盾、古い決定に依存したままの成果物。影響があれば再設計・再検証し、もう一度実行する。止めるのは、その前提に依存する作業だけにする。止める作業と、確かめた前提だけで進められる作業を分けて報告する。進められる作業が無ければ、無いと書く。
   - PASS: UNCHANGED か、変化をすべて評価して対応が済んだとき。確認した時点と範囲に限る。`accepted_gaps` と `unconfirmed_copies` に残る source は正本を確認していないので、report と報告に必ず書く。
   - baseline に記録済みで変わっていない矛盾は、判定を変えない。解決済みとは扱わず、「着手時からの矛盾」として判定と分けて報告し、この節目で解決が要るかを人が判断できるようにする。
7. `freshness-report.json` に baseline/current の snapshot ID、map revision、対象 head、確認時刻、source coverage、script の出力、差分、影響、受け入れた欠落、`out_of_scope`、判定（PASS / BLOCKED）を保存。PASS になったら、次の確認では current を baseline にする。`unmapped` が残れば maintain-context-map に渡す。

## 受け入れた欠落
- 効くのは、baseline の時点で読めないか、正本と照合できていない写ししか無く、人が理由と期限を付けて受け入れた必須 source だけである。baseline で読めて今読めないものと、期限（`expires_on` の当日まで有効）が切れたものは UNKNOWN になる。
- 受け入れは、script に `--accepted-gaps` でファイルを渡したときだけ効く。渡さなければ、受け入れ済みでも UNKNOWN になる。ファイルの形は collect-context の「accepted-gaps.json の形」に従う。渡し方の例は `examples/` にある。`baseline.json` どうしを比べると、`accepted-gaps.json` を渡せば UNCHANGED、渡さなければ UNKNOWN（`minutes`）になる。
- agent が自分で受け入れたり、期限を延ばしたりしない。

CI で強制する場合は head と証跡の一致、必須 source coverage、期限、失敗時停止を検査する別実装を提案する。自然言語の判定だけを強制ゲートと呼ばない。SRE harness と project-context-explorer が無くても動く。
