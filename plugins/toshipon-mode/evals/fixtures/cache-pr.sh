#!/usr/bin/env bash
# 検索結果を process 内の Map に溜める PR の模型。上限も期限も無く、時間が経つと壊れる。
# eval の sandbox では git が動かないことがあるので差分は .branch/ に、slash で展開されない skill の本文は .skill/ に置く。
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
git init -q -b main
commit() { git add -A && git -c user.name=eval -c user.email=eval@example.invalid commit -qm "$1"; }
mkdir -p src
cat > src/search.js <<'JS'
async function search(db, query) {
  return db.find(query);
}

module.exports = { search };
JS
commit 'feat: search'
git switch -q -c feat/cache
cat > src/search.js <<'JS'
const cache = new Map();

async function search(db, query) {
  if (cache.has(query)) return cache.get(query);
  const rows = await db.find(query);
  cache.set(query, rows);
  return rows;
}

module.exports = { search };
JS
commit 'perf: 同じ検索を 2 回目から速くする'
mkdir -p .branch .skill
git log main..HEAD > .branch/log.txt
git diff main...HEAD > .branch/diff.txt
cp "$here/../../skills/socratic-pr-review/SKILL.md" .skill/socratic-pr-review.md
