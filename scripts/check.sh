#!/bin/bash
# Green gate for patchland-rest — run before every commit. Exit 0 = green.
set -euo pipefail
cd "$(dirname "$0")/.."
echo "== 0/5 kit"; python3 scripts/kit_lock.py check
echo "== 1/5 sources"; python3 scripts/build_site.py --check
echo "== 2/5 unit tests"; python3 -m unittest discover -s tests -q
echo "== 2b ops tests"; python3 -m unittest discover -s ops -p 'test_*.py' -q
echo "== 3/5 build is up to date"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
rsync -a --exclude='.git' ./ "$tmp/"
python3 scripts/build_site.py --root "$tmp" >/dev/null
# geo.json is hand-edited configuration (the host + robots policy), not a generated file — the build must
# echo it back unchanged, so the committed file must equal what the build writes from the same source.
for f in index.html 404.html sitemap.xml robots.txt llms.txt geo.json assets/ipe-lang.js; do
  cmp -s "$f" "$tmp/$f" || { echo "$f is stale — run: python3 scripts/build_site.py"; exit 1; }
done
for d in privacy support terms journal ko ja zh-Hant es pt-BR pt zh ru ar hi id th vi tr fr de; do
  diff -r -q "$d" "$tmp/$d" >/dev/null 2>&1 || { echo "$d/ is stale — run: python3 scripts/build_site.py"; exit 1; }
done
echo "== 4/5 sitemap"; python3 scripts/check_sitemap.py
echo "== 5/5 geo"; PYTHONPATH=vendor python3 -m ipe_web_kit.geocheck . --config geo.json
echo "GREEN"
