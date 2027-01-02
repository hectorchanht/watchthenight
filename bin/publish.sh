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
git push -q origin HEAD:main  # a plain push: never overwrites a newer main
echo "published: $(git rev-parse HEAD)"
