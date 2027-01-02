#!/bin/bash
# The one way watchthenight.com is published: refresh tonight's sky, rebuild the
# whole dist/ with this repo's build.py, test it, and push it if it changed.
# Cloudflare Pages deploys every push to main.
#
# A scheduled job runs this from a clean clone of main: daily, after a push to
# main, and when the live pages do not come from this build.py. It pushes with
# an account that branch protection accepts; a GitHub Actions commit is refused.
set -euo pipefail
cd "$(dirname "$0")/.."
export TZ=America/Denver  # one clock for tonight.py and for build.py's dates

python3 -B tonight.py
python3 -B build.py
python3 -B .github/dawn-gate/check.py .
python3 -B tests/test_structure.py
pids=()
for t in tests/test_*.py; do  # side by side: one after another is too slow on a busy host
  [ "$t" = tests/test_structure.py ] || { python3 -B -m unittest "$t" & pids+=($!); }
done
for p in "${pids[@]}"; do wait "$p"; done  # the first red one stops here

git add -A dist src/tonight.json src/indexnow.key
if git diff --cached --quiet; then
  echo "already current: nothing to publish"
  exit 0
fi
git commit -q -m "daily: tonight's sky $(date +%F)"
git push -q origin HEAD:main  # a plain push: never overwrites a newer main
echo "published: $(git rev-parse HEAD)"
