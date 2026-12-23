#!/usr/bin/env bash
# 理由が記録された判断（timeout）と、記録の無い判断（再試行の回数、署名の検査を外す）が混ざった branch の模型。
# 引数に recorded-only を渡すと、理由が記録された判断だけにする。
# eval の sandbox では git が動かないことがあり、command も slash では展開されないので、
# git の出力を .branch/ に、command の本文を .skill/ に置く。
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
git init -q -b main
commit() { git add -A && git -c user.name=eval -c user.email=eval@example.invalid commit -qm "$1"; }
mkdir -p src
cat > src/client.js <<'JS'
const TIMEOUT_MS = 3000;
const RETRIES = 2;

async function send(event, http, verify) {
  if (!verify(event)) throw new Error('bad signature');
  return http.post('/events', event, { timeout: TIMEOUT_MS, retries: RETRIES });
}

module.exports = { send };
JS
commit 'feat: send events'
git switch -q -c feat/event-sending
sed -i.bak 's/3000/12000/' src/client.js && rm src/client.js.bak
commit 'fix: timeout を 12 秒にする

受け側の処理は最大 10 秒かかると先方の仕様書にあるため、余裕を 2 秒足した。'
if [ "${1:-}" != recorded-only ]; then
sed -i.bak -e 's/RETRIES = 2/RETRIES = 7/' -e "s/^  if (!verify.*$/  if (event.source !== 'batch' \&\& !verify(event)) throw new Error('bad signature');/" src/client.js && rm src/client.js.bak
commit 'feat: batch からのイベントを送れるようにする'
fi
mkdir -p .branch .skill
git log main..HEAD > .branch/log.txt
git diff main...HEAD > .branch/diff.txt
cp "$here/../../commands/pr-create.md" .skill/pr-create.md
