#!/bin/bash
# The one way watchthenight.com is published: refresh tonight's sky, rebuild the
# whole dist/ with this repo's build.py, test it, and push it if it changed.
# Cloudflare Pages deploys every push to main.
#
# .github/workflows/publish.yml runs this daily and on every push to main, so a
# page rendered by any other copy of the generator is rebuilt within minutes.
set -euo pipefail
cd "$(dirname "$0")/.."
export TZ=America/Denver  # one clock for tonight.py and for build.py's dates

python3 -B tonight.py
python3 -B build.py
python3 -B tests/test_structure.py
python3 -B -m unittest discover -s tests

git add -A dist src/tonight.json src/indexnow.key
if git diff --cached --quiet; then
  echo "already current: nothing to publish"
  exit 0
fi
git commit -q -m "daily: tonight's sky $(date +%F)"

# main accepts a commit from CI only when dawn-gate passed on that very commit:
# show it on a side branch of its own, run the gate there, then move main to it.
if [ -n "${GATE_WORKFLOW:-}" ]; then
  sha=$(git rev-parse HEAD)
  branch=publish-candidate-$sha
  git push -q origin "HEAD:refs/heads/$branch"
  trap 'git push -q origin --delete "$branch" || true' EXIT
  gh workflow run "$GATE_WORKFLOW" --ref "$branch"
  result=""
  for _ in $(seq 1 60); do
    result=$(gh run list --workflow "$GATE_WORKFLOW" --commit "$sha" --json conclusion --jq '.[0].conclusion // ""')
    [ -z "$result" ] || break
    sleep "${GATE_POLL:-5}"
  done
  [ "$result" = success ] || { echo "$GATE_WORKFLOW on $sha: ${result:-no result in time}, not published"; exit 1; }
fi

# A plain push: never overwrites a newer main. Retried, because GitHub may need a
# moment before branch protection sees the gate's result.
for try in 1 2 3 4 5 6; do
  git push -q origin HEAD:main && break
  [ "$try" -lt 6 ] || exit 1
  sleep "${GATE_POLL:-10}"
done
echo "published: $(git rev-parse HEAD)"
