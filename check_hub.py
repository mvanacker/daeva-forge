"""Does aion2hub's crafting calculator have recipes that data/recipes.json doesn't? (Season 2 watcher)

  python check_hub.py   # prints the count and names of new recipes; exit code 0 = new ones found, 1 = none, 2 = error

New means a product name no recipe in data/recipes.json makes. Downloads the same chunk as build_data.py --refresh-recipes, extracts it to a temporary file and compares them.
Changes nothing in the repo.
"""
import json, re, subprocess, sys, tempfile, urllib.request
from pathlib import Path

ROOT = Path(__file__).parent
UA = {'User-Agent': 'Mozilla/5.0 (daevaforge.com recipe check; low rate)'}


def get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read().decode('utf8', 'replace')


def main():
    from datetime import datetime, timezone
    print(f'UTC {datetime.now(timezone.utc):%Y-%m-%d %H:%M}')  # the time for the watcher's notes, so it needs no separate command
    try:
        page = get('https://aion2hub.com/tools/crafting-calculator')
        for chunk in sorted(set(re.findall(r'/_next/static/chunks/[a-z0-9_-]+\.js', page))):
            js = get('https://aion2hub.com' + chunk)
            if '"byProduct"' in js and '"recipes"' in js and "JSON.parse('" in js:
                break
        else:
            print('recipe chunk not found on aion2hub')
            return 2
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / 'chunk.js', Path(tmp) / 'recipes.json'
            src.write_text(js, encoding='utf8')
            subprocess.run([sys.executable, '-I', str(ROOT / 'extract_hub.py'), str(src), str(out)], check=True,
                           capture_output=True)
            new = json.load(open(out, encoding='utf8'))
    except Exception as e:  # network trouble: try again next run
        print(f'error: {e}')
        return 2
    old = json.load(open(ROOT / 'data' / 'recipes.json', encoding='utf8'))
    # by product name: aion2hub now lists the guaranteed Dragon Lord twins (a Bound product with the same name),
    # which build_data.py already adds
    name = lambda code: (new['items'].get(code) or {}).get('n') or code  # noqa: E731
    old_name = lambda code: (old['items'].get(code) or {}).get('n') or code  # noqa: E731
    have = {old_name(r['p']) for r in old['recipes']}
    added = [r for r in new['recipes'] if name(r['p']) not in have]
    print(f'{len(added)} new recipes on aion2hub (built {new.get("builtAt")}), {len(new["recipes"])} in all')
    for r in added[:80]:
        print(f'  {r["id"]} {r["prof"]} lv{r["ml"]}: {name(r["p"])}')
    return 0 if added else 1


if __name__ == '__main__':
    sys.exit(main())
