#!/usr/bin/env bash
# 送金処理の模型。説明で落としやすい点（再送時の二重引き落とし、監査ログの書き込み、残高ちょうど）を含む。
# 引数の skill の本文を .skill/ に置く。eval の中では、人だけが起動できる skill を slash で展開できないため。
set -euo pipefail
skill="$1"
mkdir -p .skill
cp "$(dirname "${BASH_SOURCE[0]}")/../../skills/$skill/SKILL.md" ".skill/$skill.md"
mkdir -p src test
cat > src/transfer.js <<'JS'
const { appendAudit } = require('./audit');

const DAILY_LIMIT = 500000;

function transfer(store, { from, to, amount, requestId }) {
  if (amount <= 0) return { ok: false, reason: 'invalid_amount' };
  if (amount > DAILY_LIMIT) return { ok: false, reason: 'limit' };
  if (store.balance[from] <= amount) return { ok: false, reason: 'insufficient' };
  store.balance[from] -= amount;
  store.balance[to] += amount;
  appendAudit({ requestId, from, to, amount });
  return { ok: true };
}

module.exports = { transfer };
JS
cat > src/audit.js <<'JS'
const fs = require('fs');

function appendAudit(entry) {
  fs.appendFileSync('audit.log', JSON.stringify(entry) + '\n');
}

module.exports = { appendAudit };
JS
cat > test/transfer.test.js <<'JS'
const test = require('node:test');
const assert = require('node:assert');
const { transfer } = require('../src/transfer');

test('moves the amount between accounts', () => {
  const store = { balance: { a: 1000, b: 0 } };
  assert.deepStrictEqual(transfer(store, { from: 'a', to: 'b', amount: 300, requestId: 'r1' }), { ok: true });
  assert.deepStrictEqual(store.balance, { a: 700, b: 300 });
});
JS
git init -q
git add src test
git -c user.name=eval -c user.email=eval@example.invalid commit -qm 'transfer between accounts'
