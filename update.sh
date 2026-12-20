#!/usr/bin/env bash
# Daily refresh: collect data, validate, and push site/data.json so Cloudflare Pages redeploys.
# Keeps a single "Daily data refresh" commit at the tip of main (amended each day) so history stays small.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
TMP=$(mktemp --suffix=.json)
trap 'rm -f "$TMP"' EXIT

validate() {
  python3 -I - "$1" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
s = d["status"]
ok = s.get("open_meteo") == "ok" and ("ok" in (s.get("nwac_avalanche"), s.get("onthesnow_wa")))
ok = ok and all(r.get("model") for r in d["resorts"])
print("status:", s)
sys.exit(0 if ok else 1)
PY
}

for attempt in 1 2; do
  if python3 -I refresh.py "$TMP" && validate "$TMP"; then break; fi
  if [ "$attempt" = 2 ]; then echo "refresh failed validation twice; leaving yesterday's data up" >&2; exit 1; fi
  sleep 300
done

git fetch -q origin main
git merge -q --ff-only origin/main
cp "$TMP" site/data.json
chmod 644 site/data.json
git add site/data.json
if git diff --cached --quiet; then echo "no change"; exit 0; fi
if [ "$(git log -1 --format=%s)" = "Daily data refresh" ]; then
  git commit -q --amend -m "Daily data refresh" --date=now
else
  git commit -q -m "Daily data refresh"
fi
git push -q --force-with-lease origin main
echo "pushed $(git rev-parse --short HEAD)"
