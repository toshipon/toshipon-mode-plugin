# Verification evidence

実行時の挙動を変える変更で、何を確かめ、結果をどう PR に残すかを決める。検証の手段の選び方（既存を使う、create-verification-skill で作る、一度きりで済ませる）は [SKILL.md](../SKILL.md) の「実行時の挙動を変える変更」の項目に従う。

## 実装前
- 依頼・issue・設計書・既存コードから、確かめる要求を挙げる。出典がない期待値は仮説として区別し、重大な未決事項は承認を求める。
- 要求ごとに、操作と期待値を決める。正常系・拒否系・境界・副作用・復旧から、その変更に関わる観点だけを選ぶ。
- 「全項目が通っても要求に反する例」を探し、足りない項目を足してから条件を固定する。影響の大きい変更では、実装担当と別のコンテキストに探させる。実装後に条件を緩めたら、理由を PR に書く。

## 実行
- 安価な静的検査を先に行い、既存の動的検証を再利用し、変更固有の検証を足す。共有環境の変更は競合を避ける。
- IaC は plan と実際の適用後の観測を区別する。承認済みテスト環境・対象アカウント・権限を確認し、既存の適用・承認規則を守る。未承認の適用、破壊的操作、本番変更をこのルールで許可しない。
- 失敗を直したら、その項目と影響範囲をもう一度確かめる。

## PR の証跡
PR 本文の検証の節に、次の表を置く。列の名前と順序は変えない。

| 要求 | 操作 | 期待 | 実測 | 状態 |
|---|---|---|---|---|
| 期限切れの token を拒否する | 期限切れの token で `GET /me` を送る | 401 | 401、`token_expired` | PASS |
| 復旧後に再接続する | テスト環境の DB を再起動する | 30 秒以内に復帰 | 未実行 | NOT_RUN: テスト環境の権限が無い |

- 1 行に 1 つの要求を書く。要求に ID があれば添える。操作は、読んだ人が同じことをできるコマンドか手順にする。長い手順は表の下に置く。
- 状態は PASS / FAIL / BLOCKED / NOT_RUN / NOT_APPLICABLE のどれかにする。PASS 以外は理由を続けて書く。実測が無い項目を PASS にしない。
- 修正前の結果も取ったなら、実測に「修正前 → 修正後」で書く。
- 表の前後に、対象 commit、実行日時、環境を 1 行で書く。ログや画像は、読む人が開ける場所にあるときだけリンクする。
- 静的検査（型、lint、unit test）の結果は、表と別に 1 行でまとめてよい。
- 秘密・個人情報・内部識別子は、PR の公開範囲に応じて除く。

## 証跡を機械で検査する
表の内容を JSON にしておくと、`${CLAUDE_PLUGIN_ROOT}/scripts/check_evidence.py` が、対象の変更に合わない証跡を拒む。形は [verification-evidence.schema.json](verification-evidence.schema.json) に従い、`checks` の 1 件が表の 1 行にあたる。使うのは、リポジトリがこの検査を求めているときだけでよい。

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check_evidence.py" <証跡の directory>/manifest.json \
  --head "$(git rev-parse HEAD)" --environment staging
```

- 拒むのは、別の commit の証跡（`stale_head`）、別の環境の証跡（`environment_mismatch`）、証跡 file の欠落・改変・directory の外への参照（`artifact_*`）、失敗（`check_failed`）、未実行（`check_not_run`）である。exit code は 0 が合格、1 が拒否、2 が入力の誤りで、0 以外は通さない。
- PASS には実測と、sha256 を付けた証跡 file が 1 つ以上要る。それ以外の状態には理由が要る。
- 証跡は commit に含めない。含めると head が変わり、記録した commit と合わなくなる。
- 検査に `jsonschema` が要る（`${CLAUDE_PLUGIN_ROOT}/scripts/requirements.txt`）。無ければ exit 2 になる。
- 分かるのは記録が変更に合うことだけで、記録が本当かは分からない。秘密が入っていないことも見ない。
- IaC の承認からデプロイまでの記録は、sre-harness の `iac validate` で検査する。

### CI で必須にする
必須の検査と、人が認めた例外は、リポジトリの `.github/evidence-policy.json` に書き、`--policy` で渡す。例外の項目は `context-freshness-check` の `accepted-gaps.json` と同じである。

```json
{
  "schema_version": 1,
  "required_checks": ["expired-token", "db-reconnect"],
  "exceptions": [
    { "id": "db-reconnect", "reason": "staging の権限を申請中", "accepted_by": "<承認した人>", "expires_on": "2026-01-31" }
  ]
}
```

- 必須の検査は、manifest に無ければ `check_missing`、NOT_APPLICABLE なら `check_not_run` で拒む。
- 例外が認めるのは未実行だけで、失敗と記録漏れは認めない。`expires_on` の日（UTC）を過ぎると `exception_expired` で拒む。
- policy は base branch から読む。PR の側から読むと、PR が自分で例外を足せる。
- `--head` には PR の head を渡す。`pull_request` の `GITHUB_SHA` は merge commit なので、証跡の commit と合わない。

既存の CI に足す job の例を示す。`<...>` はリポジトリに合わせる。

```yaml
on: pull_request
permissions:
  contents: read
jobs:
  evidence:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@<commit SHA>
        with:
          ref: ${{ github.event.pull_request.head.sha }}
          path: head
      - run: <検証を動かし、$RUNNER_TEMP/evidence に manifest.json と証跡を書くコマンド>
        working-directory: head
      - uses: actions/checkout@<commit SHA>
        with:
          ref: ${{ github.event.pull_request.base.sha }}
          path: base
      - uses: actions/checkout@<commit SHA>
        with:
          repository: toshipon/toshipon-mode-plugin
          ref: <この plugin の commit SHA>
          path: tool
      - run: python3 -m venv "$RUNNER_TEMP/venv" && "$RUNNER_TEMP/venv/bin/pip" install -r tool/plugins/toshipon-mode/scripts/requirements.txt
      - run: >-
          "$RUNNER_TEMP/venv/bin/python" tool/plugins/toshipon-mode/scripts/check_evidence.py
          "$RUNNER_TEMP/evidence/manifest.json" --head "$HEAD_SHA" --environment ci
          --policy base/.github/evidence-policy.json
        env:
          HEAD_SHA: ${{ github.event.pull_request.head.sha }}
```

merge を実際に止めるのは、この job を必須にする branch の保護設定である。workflow、検証コマンド、policy を PR が書き換えることは、この検査では防げない。CODEOWNERS などで人の review を必須にする。PR のコードを動かす job に secret や書き込み権限を渡さず、`pull_request_target` で動かさない。
