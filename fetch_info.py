"""Collect in-game tooltip text for every item in the calculator from NC's official item API (Global, English).

Materials carry a description ("desc"); gear has none but has category, class, level and main stats. Results go to
app/info.json (committed; the page loads it on the first tooltip), keyed by item id, short field names:
  n name, g grade, d desc, c category, r race (omitted for All), l equip level, k classes, s main stats [[name, value], ...], o sources
  m icon file in app/icons/ (the game's icon, shrunk to 96 px WebP so tooltips load fast and visitors never call NC)
Items already fetched are kept (delete the file to refetch everything).

Usage: python fetch_info.py [--delay 0.3]
"""
import html, io, json, re, sys, time, urllib.request
from PIL import Image
from pathlib import Path

ROOT = Path(__file__).parent
OUT = ROOT / 'app' / 'info.json'
ICONS = ROOT / 'app' / 'icons'
ICON_BASE = 'https://assets.playnccdn.com/static-aion2-gamedata/resources/'
UA = {'User-Agent': 'Mozilla/5.0 (daevaforge.com item tooltips; low rate)'}


def slim(j):
    out = {'d': (j.get('desc') or '').strip(), 'c': j.get('categoryName'), 'r': j.get('raceName'),
           'l': j.get('equipLevel') or 0, 'k': j.get('classNames') or [],
           's': [[s['name'], s['value']] for s in j.get('mainStats') or []], 'o': j.get('sources') or [],
           'm': (j.get('icon') or '').rsplit('/', 1)[-1]}   # the icon's file name; turned into ours below
    if out['r'] == 'All':
        del out['r']
    return {k: v for k, v in out.items() if v}


def from_hub(k):
    """aion2hub's item page, for items NC's API doesn't know (it answers id 0, e.g. Balaur's Essence 600590001)."""
    page = urllib.request.urlopen(urllib.request.Request(f'https://aion2hub.com/database/items/{k}', headers=UA), timeout=20).read().decode('utf8', 'replace')
    m = re.search(r'<meta name="description" content="[^"]*? (?:Common|Rare|Legendary|Epic|Unique|Heroic|Mythic) (.*?) in AION 2\. ([^"]*)"', page)
    if not m:
        return {}
    srcs = [html.unescape(t) for t in re.findall(r'tracking-\[0\.15em\]" style="[^"]*">([^<]+)</span>', page)]
    out = {'c': html.unescape(m.group(1)), 'd': html.unescape(m.group(2)).strip(), 'o': [x for x in srcs if x != 'Used in Crafting']}
    return {k: v for k, v in out.items() if v}


def main():
    delay = float(sys.argv[sys.argv.index('--delay') + 1]) if '--delay' in sys.argv else 0.3
    data = json.load(open(ROOT / 'app' / 'data.json', encoding='utf8'))
    keys = sorted({int(k) % 1_000_000_000 for k in data['items']})
    cache = json.load(open(OUT, encoding='utf8')) if OUT.exists() else {}
    cache = {k: v for k, v in cache.items() if not k.startswith('199') or int(k) in keys}   # stand-in ids (data/manual_recipes.json) that got a real one
    todo = [k for k in keys if k // 1_000_000 != 199 and not {'m', 'c'} <= set(cache.get(str(k), {}))]   # new items, and any whose icon or text failed
    print(f'{len(keys)} items, {len(todo)} to fetch', flush=True)
    for n, k in enumerate(todo, 1):
        try:
            req = urllib.request.Request(f'https://aion2.plaync.com/api/gameconst/item?id={k}&enchantLevel=0&lang=en', headers=UA)
            j = json.loads(urllib.request.urlopen(req, timeout=20).read().decode('utf8'))
            cache[str(k)] = slim(j) if j.get('id') else {**from_hub(k), 'm': cache.get(str(k), {}).get('m', '')}
        except Exception as e:
            print(k, str(e)[:80], flush=True)
        if n % 50 == 0:
            print(f'{n}/{len(todo)}', flush=True)
        time.sleep(delay)
    # icons: NC's file name (the recipe extract's names are partly outdated), shrunk to our own copy
    ICONS.mkdir(exist_ok=True)
    for k, v in cache.items():
        png = v.get('m', '')
        if not png.endswith('.png'):
            continue   # already ours
        name = png[:-4].lower() + '.webp'
        if not (ICONS / name).exists():
            try:
                raw = urllib.request.urlopen(urllib.request.Request(ICON_BASE + png, headers=UA), timeout=20).read()
                Image.open(io.BytesIO(raw)).convert('RGBA').resize((96, 96), Image.LANCZOS).save(ICONS / name, 'WEBP', quality=82, method=6)
                time.sleep(delay)
            except Exception as e:
                print(png, str(e)[:80], flush=True)
                del v['m']
                continue
        v['m'] = name[:-5]
    for k, v in cache.items():   # name and grade too, so pages without data.json can show the tooltip
        v['n'], v['g'] = data['items'].get(k) or data['items'].get(str(int(k) + 1_000_000_000)) or (v.get('n') or k, v.get('g'))   # no recipe uses it any more: as it was
        v['g'] = v['g'] or 'Common'
    OUT.write_text(json.dumps(dict(sorted(cache.items())), ensure_ascii=False, separators=(',', ':')), encoding='utf8', newline='\n')
    print(f'done: {len(cache)} items, {sum(1 for v in cache.values() if v.get("d"))} with a description', flush=True)


if __name__ == '__main__':
    main()
