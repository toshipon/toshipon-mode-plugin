# toshipon-mode-plugin

これは Claude Code 用のプラグインマーケットプレイスリポジトリです。非自明なタスクの標準エントリポイントである `toshipon-mode` skill と、それが呼び出すサブ skill 群、いくつかのコマンド、`architect` agent、`sync-main` スクリプトをひとまとめにしています。

## 由来

このプラグインは、Cursor 向けプラグイン [pstack](https://github.com/cursor/plugins/tree/main/pstack)（Lauren Tan 作、MIT License）を参考に作りました。`toshipon-mode` skill は pstack の `poteto-mode` を、principles や `how`、`why`、`unslop`、`interrogate`、`arena` などのサブ skill は pstack の同名 skill を元にしています。日本語に翻訳したうえで、Claude Code の Agent tool やモデル指定（`opus` / `sonnet` / `haiku`）に合わせて書き換えています。

upstream の変更は定期的に確認して取り込んでいます。最後に取り込んだのは pstack 0.15.51（cursor/plugins `aa9d1df`）です。このうち `/statechart` と、Cursor の model slug の更新は、この plugin に対応するものがないため取り込んでいません。principles のうち boundary-discipline、explain-the-number、fix-root-causes、minimize-reader-load、model-the-domain、prove-it-works、sequence-verifiable-units の 7 本は、upstream が圧縮した版に、それ以前の版にあった記述（理由、具体例、飛ばしたサインなど）を統合して残しています。upstream の変更を取り込むときは、これらの記述を消さないでください。

pstack 以外にも、次のコンポーネントは外部のリポジトリが元になっています。

- `architect`・`planner`・`code-reviewer`・`security-reviewer`・`build-error-resolver`・`refactor-cleaner` agent、`verification-loop`・`strategic-compact` skill、`references/common/security.md`、`references/contexts/`: [ECC（everything-claude-code）](https://github.com/affaan-m/ECC)（MIT License）
- `web-perf` skill: [cloudflare/skills](https://github.com/cloudflare/skills)（Apache License 2.0）
- `japanese-tech-writing` skill: [k16shikano の gist](https://gist.github.com/k16shikano/fd287c3133457c4fd8f5601d34aa817d)（Unlicense）

各ライセンスの著作権表示と本文は [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) にまとめています。

## ライセンス

[MIT License](LICENSE)。第三者由来の部分は、それぞれ元のライセンスに従います。

## インストール

Claude Code のセッション内で以下を実行してください。

```
/plugin marketplace add toshipon/toshipon-mode-plugin
/plugin install toshipon-mode@toshipon-tools
```

GitHub のレビュー履歴と仕様文書を読む `sre-harness` は別の plugin です。GitHub のトークンを扱うので、使う場合だけ入れてください。

```
/plugin install sre-harness@toshipon-tools
```

### microsoft/apm で入れる場合

[APM（Agent Package Manager）](https://github.com/microsoft/apm) を使う場合は、リポジトリ直下の `apm.yml` を経由して、本体と公開されている依存 skill をまとめて入れられます。

```bash
apm install toshipon/toshipon-mode-plugin
```

`apm.yml` は依存だけを宣言するファイルで、本体は `./plugins/toshipon-mode` への依存として解決されます。本体だけが必要な場合は `apm install toshipon/toshipon-mode-plugin/plugins/toshipon-mode` を使ってください。Claude Code の `/plugin` によるインストールは `apm.yml` を読まないため、上の手順には影響しません。

APM は plugin を skill・command・agent に分解して配置するので、`${CLAUDE_PLUGIN_ROOT}` を前提にした参照（`/toshipon-mode:sync-main` が呼ぶ `scripts/sync-main-branch.sh` など）は動かない可能性があります。Claude Code で使う場合は `/plugin` でのインストールを推奨します。

## 収録コンポーネント

### Skills

- `create-context-skill`: 決定・要求・設計の正本がどこにあるかの一覧（正本マップ）と、プロジェクト固有の収集 skill を提案し、人の承認後に保存します。`/toshipon-mode:create-context-skill <プロジェクトか作業の ID>` で起動します。
- `collect-context`: 正本マップの資料を読み、作業が依存する決定と出典の revision を snapshot に保存します。`/toshipon-mode:collect-context <作業の ID>` で起動します。
- `context-freshness-check`: 開始時の snapshot と今の資料を比べ、前提が変わっていないかを確かめて、進めるか止めるかを記録します。revision の比較は同梱の script が行い、影響は agent が判断します。`/toshipon-mode:context-freshness-check <作業の ID>` で起動します。
- `maintain-context-map`: 正本マップの参照切れや新しい正本を調べ、改訂案を別ファイルに作って、人の承認後に差し替えます。`/toshipon-mode:maintain-context-map <プロジェクト>` で起動します。
- `socratic-pr-review`: PR の目的・設計意図・動作・障害時の挙動を一問ずつ対話して理解する読み取り専用 skill。3 か月後に壊れたと仮定して原因を考える問いも出します。`/toshipon-mode:socratic-pr-review [PR 番号 | URL] [--depth quick|deep]` で起動します。理解確認は技術レビューや承認の代わりではありません。

- `explain-back`: 機能・ファイル・PR を利用者が自分の言葉で説明し、AI が聞き手として、コードとテストに照らした抜けと誤りを `file:line` つきで返します。PR がなくても使えます。読み取り専用です。`/toshipon-mode:explain-back <機能名 | ファイル | PR>` で起動します。
- `autonomous-improvement`: 成果物を、仮説・実行・評価・採否の台帳を残しながら反復改善します。採否は決定論的な評価で決め、停滞と完了時には独立監査にかけます。使い方は [専用 README](plugins/toshipon-mode/skills/autonomous-improvement/README.md) を参照してください。
- `harness-evolution`: 実行記録に繰り返し現れる失敗から Skill・指示・評価の改善候補を作り、現行版と同じ条件で比較して、ローカルのレビュー用提案にします。公開とマージは人の承認が要ります。
- `insight-discovery`: 作業に残った摩擦・やり直し・失敗から業務をまたぐ共通構造を探し、反証可能な仮説と最小実験を付けた研究課題の候補を最大 3 件出します。独立監査を通し、新規性は調べた範囲でしか述べません。使い方は [専用 README](plugins/toshipon-mode/skills/insight-discovery/README.md) を参照してください。
- `review-context-recovery`: PR のレビューコメントを 1 件ずつ、もとの意図・懸念・失敗のシナリオ・影響範囲・直し方と代案を出典と revision 付きで説明し、理解を 1 問で確かめて 3 行にまとめます。読み取り専用です。使い方は [専用 README](plugins/toshipon-mode/skills/review-context-recovery/README.md) を参照してください。
- `understand-pr`: 大きな PR（設計書・IaC・コード）から、目的・Before/After の構成図・障害シナリオ・設計判断と代替案・テスト証拠・未解決事項・全変更ファイルの対応を、commit 固定の根拠リンク付きで 1 枚の自己完結 HTML にします。Reviewer 向けのチェックリストと Author 向けの理解確認クイズを持ちます。読み取り専用です。使い方は [専用 README](plugins/toshipon-mode/skills/understand-pr/README.md) を参照してください。
- `project-context-explorer`: プロジェクトの entity を metadata だけの索引にし、問いに関係する原資料だけを取りに行って、概要・深掘り・学習用の問い・context packet・ローカルの HTML explorer を出します。読み取り専用です。使い方は [専用 README](plugins/toshipon-mode/skills/project-context-explorer/README.md) を参照してください。
- `nfr-design`: 議事録・Confluence・現行 AWS 構成から前提と要件を整理し、矛盾・承認・変更の影響を追跡します。承認済み要件から非機能要件定義書と AWS 方式設計書を生成、検証します。使い方は [専用 README](plugins/toshipon-mode/skills/nfr-design/README.md) を参照してください。
- `toshipon-mode`: 非自明なタスクの標準エントリポイント。playbook を逐語コピーして todolist 化し、principles を適用し、証拠で検証してから完了を宣言します。
- `how`: サブエージェントでコードベースを調査し、サブシステムの動作を解説します。
- `why`: 利用可能なツールを横断的に調査し、コードがそう作られた背景を根拠付きで解明します。
- `unslop`: 文章から AI 特有の癖を取り除きます。
- `technical-writing`: ドキュメント・RFC・PR 説明の構成と文の規律を扱います。
- `show-me-your-work`: 長時間・自律的な作業の判断記録を残します。
- `arena`: 同一タスクに対して複数候補を並列生成し、最良の候補に他の優れた部分を統合します。
- `interrogate`: 複数モデルティアの敵対者がコード変更や設計を壊しにかかり、実行で証明された所見だけを返します。
- `blast-radius`: 変更の影響範囲を評価します。
- `predict-then-run`: 変更や入力の結果を利用者が先に予想し、AI が使い捨ての写しの中で実際に動かして、差を説明します。写しの外への書き込みと通信は止めます（macOS の `sandbox-exec` か Linux の `bwrap` が必要）。`/toshipon-mode:predict-then-run <試したいこと>` で起動します。
- `web-perf`: Core Web Vitals などの Web パフォーマンスを分析します。
- `tdd`: テスト駆動開発のガイドラインです。
- `commit-rules`: コミット規約と変更管理のガイドラインです。
- `quality`: 設計原則、重複の扱い、ハードコーディングの禁止など、コード品質のガイドラインです。
- `strategic-compact`: 長い作業の区切りで、残す内容を指定した手動 `/compact` を提案します。
- `verification-loop`: PR 前の統合検証（ビルド、型チェック、lint、テスト、セキュリティ）を回します。
- `create-verification-skill`: 実アプリを起動・操作して証拠を残す、リポジトリ固有の検証 skill（`verify-<app>`）を生成します。
- `create-formal-verification-skill`: バグの代償が大きくテストが届きにくいコードを形式検証（TLA+ などの model checker、コード上の verifier）し、変更をその性質に照らして確かめるリポジトリ固有の skill を生成します。
- `maintain-formal-verification-skill`: コードの変更後に形式検証をコードに合わせ直し、各失敗が検証のずれかコードのバグかを判定します。
- `e2e-replay`: iOS シミュレータと cliclick で UI E2E シナリオを再生し、各ステップのスクリーンショットを残します。runner script（`scripts/e2e/run_scenario.sh`）は利用側のリポジトリで用意します。
- `typescript-best-practices`: `.ts` / `.tsx` を読み書きするときの TypeScript の規範です。
- `japanese-writing`: 日本語の文章を Claude が下書きし、Gemini（Antigravity CLI の `agy`）にレビューさせて統合します。同梱の `scripts/gemini-ja.sh` を使います。
- `japanese-tech-writing`: 日本語の技術文書の文章規範（段落の構成、論証の厳密さ、翻訳調の排除など）です。

### Commands

- `/toshipon-mode:pr-create`: 変更分析に基づく PR 作成を支援します。理由がどこにも残っていない判断は、PR を出す前に作者に最大 3 つ聞きます。
- `/toshipon-mode:pr-feedback`: レビューコメントへの対応と根本原因分析を支援します。
- `/toshipon-mode:check-github-ci`: GitHub Actions の CI 状況を監視します。
- `/toshipon-mode:sync-main`: メインブランチの最新を現在のブランチに取り込みます。
- `/toshipon-mode:correct`: agent が繰り返すミスを見つけ、リポジトリの構造を変えて起こせなくします。
- `/toshipon-mode:no-prose`: agent 向けの文章を棚卸しし、強制できるルールをコード・型・lint・テストに置き換えます。残す文章は、盲検の ablation で価値を示したものだけにします。
- `/toshipon-mode:reframe`: 作っているものを表す専門用語を教え、その言葉で説明を書き直します。
- `/toshipon-mode:sharpen`: タスクを大きくせずに深くし、プロンプトを書き直して返します。
- `/toshipon-mode:in-your-own-words`: ユーザーの目的と解こうとしている問題を、自分の言葉で言い直します。
- `/toshipon-mode:ketchup`: 前回のメッセージ以降に何が変わったかを、平易な言葉と小さな図で伝えます。
- `/toshipon-mode:loop-init`・`/toshipon-mode:loop-status`・`/toshipon-mode:loop-tick`: 仮説検証ループの雛形を置く、盤面を出す、1 tick を手で回すコマンドです。

### Agent

- `nfr-auditor`: 非機能要件と AWS 方式設計の独立監査 agent です。
- `improvement-auditor`: 改善ループと Harness 改善候補を、別のコンテキストで監査する agent です。読むだけで、合格条件も成果物も変更しません。
- `harness-evolution`: 実行記録の失敗パターンから改善仮説を立て、隔離 worktree に候補版を作る agent です。
- `insight-discovery`: 記録された摩擦から観測・共通構造・仮説・最小実験の草案を作る agent です。ツールを持たず、採否や順位は決めません。
- `insight-auditor`: 研究課題の候補を、既存手法で足りないか・問題設定が誤っていないか・反証可能かの 3 点で監査する agent です。
- `architect`: システムアーキテクト agent です。実装前に並列で設計を探索する用途に使います。
- `planner`: 複数ファイルにまたがる機能やリファクタリングの実装計画を立てる agent です。
- `code-reviewer`: 書いたコードを品質・セキュリティ・保守性の観点でレビューする agent です。
- `security-reviewer`: 入力処理・認証・API・機密データを扱うコードの脆弱性を探して直す agent です。
- `build-error-resolver`: ビルドや型のエラーを最小の変更で解消する agent です。
- `refactor-cleaner`: 未使用コードを解析ツールで見つけて安全に削除する agent です。

### Scripts

- `sync-main-branch.sh`: `/toshipon-mode:sync-main` コマンドが呼び出す、メインブランチ同期の実処理です。
- `check_evidence.py`: 検証の証跡（JSON）が、対象の commit と環境に合い、欠落や改変が無いことを検査します。必須の検査と、期限つきの例外も指定できます。

### Hooks

- `SessionStart`（`hooks/session-start.sh`）: engineering principles の名前と file 名の一覧を、原則本文と関連資料（common/performance.md、agents.md、security.md、contexts/）の場所と一緒に毎セッションの context に入れます。一覧は `skills/toshipon-mode/references/principles/INDEX.md` から取り出します。各原則の要約と使う場面は出力せず、`INDEX.md` にだけ置きます。compact・clear・resume の後にも入れ直します。`~/.claude/CLAUDE.md` から原則のコピーを `@` import しなくても、plugin を有効にしたすべてのセッションに原則の一覧が届きます。不要なら plugin を無効にしてください。全原則が載ることと、出力が plugin の path を除いて 2,000 byte 未満であることを `hooks/session-start-selftest.sh` が確かめます。

## 外部参照している skill（未収録）

このプラグインの skill は、以下の skill を名前で参照しますが、このプラグインには含まれていません。`/plugin` でインストールした場合は、利用側の環境に別途インストールされている前提です。

APM でインストールした場合は、公開されている取得元があるものだけ `apm.yml` の依存として一緒に入ります。

| skill | `apm.yml` での扱い |
|---|---|
| `hdd:hypothesis-first`、`hdd:verify`、`hdd:grilling`、`hdd:source-traceability`（`japanese-writing` が参照） | 依存として宣言済み（[toshipon/hypothesis-driven-development-skills](https://github.com/toshipon/hypothesis-driven-development-skills) の `plugin/`） |
| `superset:orchestrate`、`superset:browser` | 未宣言。Superset アプリが提供する skill のため |
| `claude-in-chrome` | 未宣言。Claude Code に組み込まれている skill のため |

`unslop`、`create-verification-skill`、`e2e-replay` はこのプラグインに収録済みです。

`yomiyasu`（[nanaism/yomiyasu](https://github.com/nanaism/yomiyasu)、MIT License）は、Claude Code の plugin 依存として宣言しています。`/plugin` で `toshipon-mode` を入れると一緒に入り、skill は `yomiyasu:yomiyasu` という名前になります。AI が書いた日本語を書き換えたあと、前後の版で意味が変わっていないかを検査するために使います。中身は同梱せず、`marketplace.json` から取得元のコミットを固定して参照します。`apm.yml` では未宣言です。

## 注意: skill の二重ロードについて

このプラグインが収録している skill と同名の skill が、すでに `~/.claude/skills/` 配下にインストールされているマシンでは、両方が二重にロードされます。該当する skill 名（`autonomous-improvement`、`harness-evolution`、`insight-discovery`、`review-context-recovery`、`socratic-pr-review`、`explain-back`、`predict-then-run`、`understand-pr`、`project-context-explorer`、`create-context-skill`、`collect-context`、`context-freshness-check`、`maintain-context-map`、`nfr-design`、`toshipon-mode`、`how`、`why`、`unslop`、`technical-writing`、`show-me-your-work`、`arena`、`interrogate`、`blast-radius`、`web-perf`、`tdd`、`commit-rules`、`quality`、`strategic-compact`、`verification-loop`、`create-verification-skill`、`create-formal-verification-skill`、`maintain-formal-verification-skill`、`e2e-replay`、`typescript-best-practices`、`japanese-writing`、`japanese-tech-writing`）が個人設定側にもある場合は、どちらか片方を削除してください。agent も同じで、`~/.claude/agents/` に `planner`、`code-reviewer`、`security-reviewer`、`build-error-resolver`、`refactor-cleaner` がある場合は、この plugin の `toshipon-mode:` 付きの agent と両方が一覧に出ます。

## 成果物と Harness の継続改善

`/toshipon-mode:autonomous-improvement` は、目的・制約・ベースライン・合格条件・予算を最初に固定し、仮説の登録、実験、測定、採否を追記専用の台帳に残しながら成果物を改善します。回帰した実験は自分の変更だけを戻し、利用者の未コミット変更には触れません。同じ失敗が 3 回、または採用の無い試行が 3 回続くと独立監査を求め、未達を合格として終了できません。

`/toshipon-mode:harness-evolution` は、その実行記録から繰り返す失敗を拾い、Skill や指示の候補版を隔離 worktree に作って、現行版と train / holdout のケースで比較します。事前に決めた改善条件と独立監査を通った候補だけが、差分・測定結果・リスク・ロールバック手順を含むローカルの提案になります。評価 suite の変更、提案の承認、公開は人が記録します。

実行記録は repository の外（既定 `~/.local/state/ai-harness/`）に置きます。Claude Code の hook と launchd による自動起動は設定例と手順だけを同梱し、既定では何も有効になりません。Python 3.10 以上と `jsonschema` が必要です。手順、設定、停止方法、制限は [autonomous-improvement README](plugins/toshipon-mode/skills/autonomous-improvement/README.md) にあります。

## 研究課題の発見

`/toshipon-mode:insight-discovery` は、成果物でも作業手法でもなく、問題設定を扱います。作業メモ、土台の実行記録、レビュー指摘、Claude Code `/insights` が残した構造化項目を証拠として取り込み、異なる業務に共通する形を探して、前提を疑う仮説を作ります。モデルが返すのは各段の JSON だけで、証拠 ID の実在、引用が原文にあること、複数の業務にまたがること、反証条件があることを script が検査します。独立監査が「既存の手法で足りる」とした候補は autonomous-improvement / harness-evolution 宛てのメモとして引き渡し、研究課題だけを最大 3 件残します。

週次では、利用者が自分の仮説を先に書いてから生成された仮説を読み、実験を 1 件だけ選びます。既存手法の外部検索は、対話で実行ごとに承認したときだけ行い、調べていない候補は「未調査」と表示します。日次・週次の実行は autonomous-improvement の scheduler に載せられますが、既定では何も自動起動しません。手順、入力の形式、制限は [insight-discovery README](plugins/toshipon-mode/skills/insight-discovery/README.md) にあります。

## 文脈の回復

AI のセッションを切り替えたとき、PR のレビューに戻ったとき、大きなプロジェクトに戻ったときに、理解し直すのにかかる時間を短くするための skill が 3 つあります。どちらも読み取り専用で、文書を増やすのではなく、必要な分だけ原資料を取りに行きます。

`/toshipon-mode:review-context-recovery <PR 番号>` は、レビューコメントを 1 件ずつ扱います。agent が、もとの意図と今の実装の違い、レビュアーの懸念、失敗のシナリオ、影響範囲、直し方と代案を、ファイル・revision・コメントを引いて説明し、理解を確かめる問いを 1 つ出して、利用者の答えを待ちます。script は、説明の引用が出典のその revision に実在するかを照合し、まとめが記録されるまで次のコメントに進ませません。コメントの resolve、コードの変更、デプロイは行いません。

`/toshipon-mode:understand-pr [PR 番号]` は、レビューの前に PR 全体を理解するためのものです。agent が書いた分析を、script が全変更ファイルの網羅と引用の実在で照合してから、外部通信をしない 1 枚の HTML に描きます。最初の画面の概要は、リポジトリを知らない人に向けて「何の話か・何が困っていたか・どう変わるか」の順に書き、続けて構成図の Before/After、主要リスクと判断すべきこと、未解決事項を並べます。ここまでが 1 枚で読め、根拠・全変更ファイル・テスト証拠などは同じページの下で必要なときに開きます。障害シナリオによる影響範囲の強調、PR 記載のテストと独立検証の区別、Author 向けのクイズを持ちます。

`/toshipon-mode:project-context-explorer` は、entity の id・種類・1 行の説明・設定の path・出典の locator・revision・hash・関係だけを索引にします。問いが来たら関係を上限付きでたどり、取得手順を返します。理由を書いた出典が無い設定値、食い違う決定、索引を作ったあとに変わった参照は、埋めずに欠落として出します。Overview、Deep Dive、Learning の 3 つの mode があり、新しいセッションに貼る context packet と、通信をしない 1 ファイルの HTML explorer を作れます。sre-harness の Decision / Requirement Registry があれば、決定と要求はそこから取り込みます。

理解し直すためでなく、作業の前提を固定して後で変わっていないかを確かめるときは、`create-context-skill`、`collect-context`、`context-freshness-check`、`maintain-context-map` を使います。

索引と記録は repository の外（既定 `~/.local/state/ai-harness/`）に置きます。Python 3.10 以上と git があれば動き、追加の package は要りません。合成データで試す手順、測定の結果と測っていないもの、制約は [review-context-recovery README](plugins/toshipon-mode/skills/review-context-recovery/README.md) と [project-context-explorer README](plugins/toshipon-mode/skills/project-context-explorer/README.md) にあります。

## レビューの学習と仕様の整合性（sre-harness plugin）

`sre-harness` は、GitHub のレビュー履歴から改善候補を作る Review Learning、決定と要求を open PR にまたがって追跡する Specification Consistency、IaC の変更記録を状態遷移と証跡の契約で検査する IaC Delivery、承認済みの規範のうち 1 つの作業に当てはまるものだけをアクセス区分と token の予算の中で返す Knowledge Retrieval を、読み取り専用で提供します。push、merge、クラウドの変更は行わず、実行データは repository の外（既定 `~/.local/state/ai-harness/sre-harness/`）に置きます。認証なしに合成データで試す手順、制約、認証、保存場所、未検証の事項は [sre-harness README](plugins/sre-harness/README.md) にあります。

## 非機能要件と AWS 方式設計

`/toshipon-mode:nfr-design <workspace>` で、議事録・Confluence・現行構成を版と引用付きで取り込み、既存の Doc workflow に非機能設計の検証を追加できます。出典の食い違いは自動で決着させず、人が確認した要件だけを設計へ渡します。`diff` は出典変更による要件・設計・検証の見直し候補を出します。Python 3.10 以上と `jsonschema` が必要です。専用 venv を利用側に用意し、plugin cache は変更しません。認証不要のデモ、Claude Code の API key / subscription login による生成、独立監査、既定 3 回の反復に対応します。

実行手順、データ契約、テストは [nfr-design README](plugins/toshipon-mode/skills/nfr-design/README.md) にあります。生成物は新しい run ディレクトリに保存し、既存の台帳や文書を上書きしません。文書品質の通過は業務承認や AWS 上の実測達成とは別です。既存 `loop-engineering` のマージ・デプロイループは起動しません。

この Skill の launcher は plugin の同梱パスを使います。まず Claude Code の `/plugin` 配布を対象とし、APM が runtime・Schema・Agent を同じ配置で保持しない構成は未検証です。
