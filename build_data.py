"""Build the crafting calculator's data: app/data.json (recipes, success tables, supply requests, vendor prices;
committed, the site is built from it) and app/snapshot.json (one server's prices and sale speeds for local use;
not committed, the site has hourly prices and weekly sale speeds of its own).

  python build_data.py                     # Israphel (NA East, Asmodian), reuse cached recipes
  python build_data.py --server 12101      # any aion2.exchange server id (see /api/servers)
  python build_data.py --refresh-recipes   # re-extract recipes from aion2hub's crafting calculator
  python build_data.py --refresh-speeds    # refetch sale speeds now (otherwise cached for 12 h)
  python build_data.py --offline           # no market requests: server list from the current app/data.json, no snapshot

aion2hub is the recipe source by default: .github/workflows/recipes.yml runs --refresh-recipes --offline once a day and
commits, deploys and pings any change (recipe_diff.py). Its known gaps are patched here (transfer materials, Asvata logs,
faction and Bound items, guaranteed twins). Manual recipes: data/manual_recipes.json holds recipes typed in from the game
while aion2hub lacks them (Season 2 until 2026-12-17, the Dec 23 gear since 2026-12-26). They're merged in after aion2hub's: aion2hub wins wherever it has
the same product for the same faction, the manual entry stays as the fallback, and any difference is printed as a
CONFLICT line.

Sources: recipes and vendor prices from aion2hub.com (Global client data), supply request groups
from wikily.gg, success tables from NC's probability disclosure (fetch_official_rates.py) and
gamewith.ai (fetch_rates.py -> data/rates.json), prices from aion2.exchange (hourly asks).
"""
import json, re, sys, time, urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).parent
DATA, APP = ROOT / 'data', ROOT / 'app'
UA = {'User-Agent': 'Mozilla/5.0 (personal crafting calculator)'}


def get(url, as_json=True, tries=5):
    for n in range(tries):
        try:
            body = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read().decode('utf8')
            return json.loads(body) if as_json else body
        except urllib.error.HTTPError as e:  # aion2.exchange answers 503 now and then; back off and retry
            if e.code < 500 or n == tries - 1:
                raise
            time.sleep(5 * (n + 1))


def market_items(server_id, tries=5, pause=1.0):
    """Every item on a server's market. The API answers at most 1000 at a time (sorted by name), and the market has
    more than that since late November 2026: without the later pages, names from about W onwards go missing."""
    items, offset = {}, 0
    while True:
        res = get(f'https://aion2.exchange/api/items?server={server_id}&limit=1000&offset={offset}', tries=tries)
        before = len(items)
        items.update((m['item_key'], m) for m in res['items'])
        offset += len(res['items'])
        if offset >= res.get('total', 0) or len(items) == before:   # done (or the server ignored the offset)
            return list(items.values())
        time.sleep(pause)


def refresh_recipes():
    """aion2hub embeds the recipe set as a JSON.parse('...') literal in one calculator chunk."""
    import subprocess
    page = get('https://aion2hub.com/tools/crafting-calculator', as_json=False)
    for chunk in sorted(set(re.findall(r'/_next/static/chunks/[a-z0-9_-]+\.js', page))):
        js = get('https://aion2hub.com' + chunk, as_json=False)
        if '"byProduct"' in js and '"recipes"' in js and "JSON.parse('" in js:
            tmp = DATA / 'hub_chunk.js'
            tmp.write_text(js, encoding='utf8')
            subprocess.run([sys.executable, '-I', str(ROOT / 'extract_hub.py'), str(tmp), str(DATA / 'recipes.json')], check=True)
            return
    raise SystemExit('recipe chunk not found on aion2hub; the site layout changed')


# Transfer crafting (recipe level 0): the Dragon Lord gear chain past the ordinary craft, e.g. Star Dragon Lord Mace
# (item level 62) -> Splendent Star (70) -> Dark (78) -> Splendent Dark (86) -> Ebony (94) -> Splendent Ebony (102),
# +8 per step. Each step uses up the previous item (the "transfer material", which aion2hub leaves out), always
# succeeds and makes Soul Bound gear; Dark and Ebony also have a 25% Combo that skips the next step. The Splendent
# Star from the ordinary craft's Combo works as transfer material too (the user, in-game, 2026-10-31).
TRANSFER_STEPS = {'Combo_005': (1, '_001'), '_007': (2, 'Combo_001'), 'Combo_006': (3, '_007'),
                  '_008': (4, 'Combo_006'), 'Combo_007': (5, '_008')}  # this item: (step, the previous item)


# Season 2 (Dec 16 2026): steps 6 and 7 are new items of the next grade (e for Heroic): Horned/Noble Dragon Lord
# (_003) from Splendent Ebony/Wise (u, Combo_007), and Splendent Horned/Noble (Combo_003) from those. aion2hub leaves
# the previous item out here too.
def add_transfer_s2(rec, code, key):
    m = re.match(r'(.*_)e(_craftdraconic)(Combo)?_003([a-z]_\w+)$', code)
    if rec['ml'] != 0 or not m:
        return False
    rec['tr'] = 7 if m.group(3) else 6
    prev = m.group(1) + ('e' + m.group(2) + '_003' if m.group(3) else 'u' + m.group(2) + 'Combo_007') + m.group(4)
    rec['c'].insert(0, [key(prev), 1])
    return True


def add_transfer(rec, code, key):
    if add_transfer_s2(rec, code, key):
        return
    m = re.match(r'(.*craftdraconic)((?:Combo)?_\d{3})([a-z]_\w+)$', code)
    if rec['ml'] != 0 or not m or m.group(2) not in TRANSFER_STEPS:
        return
    step, prev = TRANSFER_STEPS[m.group(2)]
    rec['tr'] = step
    rec['c'].insert(0, [key(m.group(1) + prev + m.group(3)), 1])
    if step == 1:  # also a way to make the tradeable Splendent Star that the next step takes
        rec['alias'] = key(m.group(1) + 'Combo_001' + m.group(3))


# Asmodian recipes take Asvata logs where Elyos ones take Yggdrasil (the next item id). aion2hub lists Yggdrasil for the
# Asmodian Dark and Ebony bow and staff transfer steps; the game asks for Radiant Asvata Log (the user, in-game, 2026-12-16).
YGG_TO_ASVATA = {610650011: 610650012, 610650013: 610650014, 610650015: 610650016, 610650017: 610650018}


def fix_logs(rec):
    if rec['race'] == 'Dark':
        rec['c'] = [[YGG_TO_ASVATA.get(k, k), q] for k, q in rec['c']]


# Bound and tradeable versions of an item are interchangeable in recipes (the user, in-game). aion2hub sometimes lists
# the Bound one (Rampaging Fearsome Mind (Bound) in the Season 2 gear), which has no market price: use the tradeable one.
def fix_bound(recipes, names):
    key_of = {n: k for k, n in names.items() if not n.endswith(' (Bound)')}
    for rec in recipes:
        rec['c'] = [[key_of.get(names.get(k, '')[:-8], k) if names.get(k, '').endswith(' (Bound)') else k, q] for k, q in rec['c']]


# Gear is per faction (Artisan's Splendent Orichalcum Greatsword: 110130013 Elyos, 110130014 Asmodian), and a recipe
# can only take its own faction's. aion2hub gives the Asmodian Dark and Ebony Dragon Lord Greatsword steps the Elyos one,
# which no Asmodian recipe makes, so the calculator couldn't price them: swap any such item for its namesake from the
# recipe's faction (by app/info.json, the game's own item data).
def fix_factions(recipes):
    info = json.load(open(ROOT / 'app' / 'info.json', encoding='utf8'))
    side = {'Light': 'Elyos', 'Dark': 'Asmodians'}
    twin = {(v.get('n'), v.get('r')): int(k) for k, v in info.items() if v.get('r') in side.values()}
    swap = lambda k, race: (twin.get((info[str(k)].get('n'), side[race]), k)   # noqa: E731
                            if info.get(str(k), {}).get('r') in side.values() and info[str(k)]['r'] != side[race] else k)
    for rec in recipes:
        rec['c'] = [[swap(k, rec['race']), q] for k, q in rec['c']]
        if rec['combo']:
            rec['combo'] = dict(rec['combo'], p=swap(rec['combo']['p'], rec['race']))


# Since Dec 23 2026 the game has a second Horned/Noble recipe, from a Demonic/Celestial piece with the same other materials
# (step 5.5, item level 110, itself made from Splendent Ebony/Wise plus an untradeable Ancient Spirit drop). It never costs
# less than going straight from Splendent Ebony/Wise, so only the direct one is kept: a second route in aion2hub's data
# would show the item twice.
def drop_second_route(recipes, names):
    kept, seen = [], {}
    for rec in recipes:
        if rec.get('tr') == 6:
            k = (rec['p'], rec['race'])
            if any(re.match('(Celestial|Demonic) Dragon Lord', names.get(m, '')) for m, _ in rec['c']):
                continue
            if k in seen:
                if sorted(map(tuple, seen[k]['c'])) != sorted(map(tuple, rec['c'])):
                    print(f"CONFLICT {names.get(rec['p'])} ({rec['race']}): aion2hub has two different recipes, kept the first")
                continue
            seen[k] = rec
        kept.append(rec)
    recipes[:] = kept


# Guaranteed Dragon Lord crafts (Nov 4 2026 patch): every ordinary True/Star Dragon Lord craft got a twin recipe with
# the same materials and mastery level (the user, in-game, 2026-11-08) that always succeeds, never Combos and makes
# Bound gear. aion2hub predates it, so it's added here (`g`; id offset by 1e9 to stay unique).
def guaranteed(rec, code):
    if rec['ml'] > 0 and re.search(r'craftdraconic_001[a-z]_', code):
        return dict(rec, id=rec['id'] + 1_000_000_000, g=1, combo=None, c=[list(c) for c in rec['c']])


def main():
    args = sys.argv[1:]
    server_id = int(args[args.index('--server') + 1]) if '--server' in args else 12101
    if '--refresh-recipes' in args or not (DATA / 'recipes.json').exists():
        refresh_recipes()
    hub = json.load(open(DATA / 'recipes.json', encoding='utf8'))
    rates_raw = json.load(open(DATA / 'rates.json', encoding='utf8')) if (DATA / 'rates.json').exists() else {}

    items = hub['items']
    key = lambda code: items[code]['i'] if code in items and items[code].get('i') else code  # noqa: E731
    used, recipes = set(), []
    for r in hub['recipes']:
        if r['p'] not in items:
            continue
        if re.search(r'craftdraconic_006[a-z]_', r['p']):   # aion2hub's guaranteed twins (a Bound item): guaranteed() adds them
            continue
        rec = {'id': r['id'], 'p': key(r['p']), 'y': r['y'], 'prof': r['prof'], 'ml': r['ml'],
               'race': r['race'], 'fee': r['fee'],
               'combo': {'p': key(r['combo']['p']), 'pct': r['combo']['pct']} if r.get('combo') else None,
               'c': [[key(c['i']), c['q']] for c in r['c']]}
        add_transfer(rec, r['p'], key)
        fix_logs(rec)
        recipes.append(rec)
        if (twin := guaranteed(rec, r['p'])):
            recipes.append(twin)
        used.update([rec['p']] + [c[0] for c in rec['c']] + ([rec['combo']['p']] if rec['combo'] else []))
    by_key = {v['i']: v for v in items.values() if v.get('i')}

    man_file = DATA / 'manual_recipes.json'
    manual = json.load(open(man_file, encoding='utf8')) if man_file.exists() else {'recipes': [], 'items': {}, 'vendor': {}}
    name_of = lambda k: (by_key.get(k) or items.get(k) or {}).get('n') or (manual['items'].get(str(k)) or [str(k)])[0]  # noqa: E731
    names = {**{int(k): v[0] for k, v in manual['items'].items()}, **{v['i']: v['n'] for v in items.values() if v.get('i') and v.get('n')}}
    fix_factions(recipes); fix_bound(recipes, names); drop_second_route(recipes, names)   # aion2hub's recipes as the game has them, before comparing
    # stand-in ids (199...) of manual items: use aion2hub's once it has an item of that name
    hub_id = {v['n']: v['i'] for v in items.values() if v.get('i') and v.get('n')}
    real = lambda k: hub_id.get((manual['items'].get(str(k)) or [''])[0], k) if k and k // 1_000_000 == 199 else k  # noqa: E731
    for m in manual['recipes']:
        m['p'], m['from'], m['c'] = real(m['p']), real(m.get('from')), [[real(k), q] for k, q in m['c']]
    manual['items'].update({str(real(int(k))): v for k, v in list(manual['items'].items()) if k.startswith('199')})   # its grade goes along
    hub_has = {(r['p'], r['race']): r for r in recipes if not r.get('g')}
    like, man_recs = {}, []   # like: manual recipe id -> the aion2hub recipe whose success rates and EXP it shares (Fist -> Mace)
    for n, m in enumerate(manual['recipes']):
        c = ([[m['from'], 1]] if m.get('from') else []) + [list(x) for x in m['c']]
        if (m['p'], m['race']) in hub_has:   # aion2hub has it now: theirs wins, report any difference
            h = hub_has[(m['p'], m['race'])]
            if m.get('tr') and h.get('tr') != m['tr']:   # a step add_transfer doesn't know: as seen in the game
                h['tr'], h['c'] = m['tr'], c
            want = sorted((name_of(k), q) for k, q in c)
            got = sorted((name_of(k), q) for k, q in h['c'])
            mc = m['combo'] and (name_of(m['combo']['p']), m['combo']['pct'])
            hc = h['combo'] and (name_of(h['combo']['p']), h['combo']['pct'])
            for field, a, b in (('materials', want, got), ('combo', mc, hc), ('fee', m['fee'], h['fee']), ('ml', m['ml'], h['ml'])):
                bare = sorted((name_of(k), q) for k, q in m['c'])   # aion2hub may leave out the transfer material: not a conflict
                if a != b and not (field == 'materials' and bare == got):
                    print(f"CONFLICT {name_of(m['p'])} ({m['race']}): {field} manual {a} vs aion2hub {b}")
            continue
        rec = {'id': 3_000_000_000 + n, 'p': m['p'], 'y': 1, 'prof': m['prof'], 'ml': m['ml'], 'race': m['race'], 'fee': m['fee'],
               'combo': m['combo'], 'c': c}
        for f in ('tr', 'alias'):
            if m.get(f):
                rec[f] = m[f]
        recipes.append(rec)
        man_recs.append(rec)
        if m.get('like'):
            like[str(rec['id'])] = str(m['like'])
        if m.get('g_twin'):
            recipes.append(dict(rec, id=rec['id'] + 1_000_000_000, g=1, combo=None, c=[list(x) for x in c]))
        used.update([rec['p']] + [x[0] for x in c] + ([rec['combo']['p']] if rec['combo'] else []) + ([rec['alias']] if rec.get('alias') else []))

    fix_factions(recipes); fix_bound(recipes, names)   # and the manual ones
    used.update(k for rec in recipes for k, _ in rec['c'])
    item_out = {}
    for k in used:
        v = by_key.get(k) or items.get(k)
        item_out[str(k)] = [v.get('n') or str(k), v.get('g')] if v else (manual['items'].get(str(k)) or [str(k), None])[:2]
        if str(k) in manual['items'] and manual['items'][str(k)][1]:   # our corrections win: NC says Epic, the game Heroic
            item_out[str(k)][1] = manual['items'][str(k)][1]

    rates = {}
    for k, v in rates_raw.items():
        if v and 'error' not in v:
            rates[k] = {f: {'from': t['from'], 'r': [round(x, 4) for x in t['rates']]} for f, t in v.items()}
    # NC's official disclosure (fetch_official_rates.py) covers every real recipe at 6 decimals and
    # agrees with GameWith wherever both exist; it wins, GameWith fills any gap
    off_file = DATA / 'official_rates.json'
    if '--refresh-recipes' in args or not off_file.exists():
        import subprocess
        subprocess.run([sys.executable, '-I', str(ROOT / 'fetch_official_rates.py')], check=False)
    official = {}
    if off_file.exists():
        official = {rid: {'from': t['from'], 'r': [round(x, 6) for x in t['r']]}
                    for rid, t in json.load(open(off_file, encoding='utf8'))['rates'].items()}

    # NPC vendor prices (fetch_vendor.py): keep the cheapest offer paid in Kina
    vendor_raw = json.load(open(DATA / 'vendor.json', encoding='utf8')) if (DATA / 'vendor.json').exists() else {}
    vendor_raw = {**manual.get('vendor', {}), **vendor_raw}
    vendor = {}
    for k, offers in vendor_raw.items():
        kina = [o for o in offers if isinstance(offers, list) and 'Kina' in (o.get('currency') or '')] if isinstance(offers, list) else []
        if kina and k in item_out:
            o = min(kina, key=lambda o: o['price'])
            vendor[k] = [o['price'], o['npc'], o['zone']]

    # Crafting supply requests (wikily.gg): NPCs take any item of a group, so buyers pick the cheapest one
    sup_file = DATA / 'supply_requests.json'
    if '--refresh-recipes' in args or not sup_file.exists():
        rows, off = [], 0
        while True:
            page = get(f'https://wikily.gg/api/wikis/aion-2/datasets/supply-requests/list?limit=120&offset={off}')
            rows += [r['data'] for r in page['rows']]
            off += len(page['rows'])
            if not page['rows'] or off >= page['totalCount']:
                break
        sup_file.write_text(json.dumps(rows, ensure_ascii=False), encoding='utf8')
    by_name = {}
    for k, (name, _) in item_out.items():
        by_name.setdefault(name.lower(), []).append(int(k) if k.isdigit() else k)
    groups = []
    for s in json.load(open(sup_file, encoding='utf8')):
        members = sorted({k for it in s['items'] for k in by_name.get(it['title'].lower(), [])}, key=str)
        names = {it['title'].lower() for it in s['items'] if it['title'].lower() in by_name}
        if len(names) > 1:  # single-item requests don't change which item a buyer picks
            tabs = re.findall(r'(\d+) (?:of the listed items )?in the ([A-Za-z: ]+?) tab', s.get('lead', ''))
            groups.append({'name': s['name'], 'faction': s.get('faction'), 'members': members,
                           'deliver': ', '.join(f'{n} {t}' for n, t in tabs)})

    # Gear doesn't stack: each item takes one of the 10 sale slots
    gear = sorted({k for code, v in items.items() if code.startswith('equip_') and str(v.get('i')) in item_out for k in [str(v['i'])]}
                  | {str(r['p']) for r in man_recs if r['p'] < 600_000_000})   # item ids under 6e8 are gear

    # Crafting EXP per successful craft: measured values (data/exp_measured.json) where known, otherwise an
    # estimate from grade and recipe level. Rough anchors: base materials 20 (batch x10/x30: 112),
    # Common gear 74 + 3 x level (Orichalcum Cloak, Lv 10 = 104, measured), Expert's 240, Artisan's 600
    # (KR community figures), Dragon Lord tier and refined materials extrapolated.
    measured = json.load(open(DATA / 'exp_measured.json', encoding='utf8'))['entries'] if (DATA / 'exp_measured.json').exists() else []
    meas = {(m['name'].lower(), m['y']): m['exp'] for m in measured}
    gear_codes = {code for code in items if code.startswith('equip_')}
    exp = {}
    for r in hub['recipes']:
        if r['p'] not in items:
            continue
        name, grade, ml, y = items[r['p']].get('n', ''), items[r['p']].get('g'), r['ml'], r['y']
        if (name.lower(), y) in meas:
            exp[str(r['id'])] = [meas[(name.lower(), y)], 'm']
            continue
        if r['p'] in gear_codes:
            single = {'Common': 74 + 3 * ml, 'Rare': 240, 'Epic': 600, 'Unique': 1500}.get(grade, 74 + 3 * ml)
        elif ml >= 51:
            single = 383 + 11 * (ml - 51)          # refined Balaur materials (KR examples 383-868)
        else:
            single = 20 if grade in (None, 'Common') else 20 + 2 * ml
        if y >= 10:
            single = single * 5.6                  # batch recipes: 112 vs 20 measured
        exp[str(r['id'])] = [round(single), 'e']
    for r in man_recs:   # manual recipes: the EXP of their look-alike, or the same estimate
        rid = str(r['id'])
        if like.get(rid) in exp:
            exp[rid] = exp[like[rid]]
        else:
            grade = item_out[str(r['p'])][1]
            exp[rid] = [383 + 11 * (r['ml'] - 51) if r['ml'] >= 51 else {'Epic': 600, 'Unique': 1500}.get(grade, 600), 'e']
    for rid, src in like.items():   # and their success tables
        if src in official:
            official[rid] = official[src]
        if src in rates:
            rates[rid] = rates[src]

    if '--offline' in args:   # keep the server list and first server of the current data.json, fetch nothing
        old = json.load(open(APP / 'data.json', encoding='utf8'))
        out = dict(old, recipesBuilt=hub.get('builtAt'), items=item_out, recipes=recipes, rates=rates, official=official,
                   vendor=vendor, groups=groups, gear=gear, exp=exp)
        (APP / 'data.json').write_text(json.dumps(out, separators=(',', ':'), ensure_ascii=False), encoding='utf8')
        print(f"{len(recipes)} recipes ({len(man_recs)} manual), {len(item_out)} items, {len(official)} official success tables, "
              f"{len(vendor)} vendor prices (offline: no prices or sale speeds; {(APP / 'data.json').stat().st_size // 1024} KB)")
        return
    servers = get('https://aion2.exchange/api/servers')['servers']
    srv = next(s for s in servers if s['server_id'] == server_id)
    market = market_items(server_id)
    prices = {str(m['item_key']): [m['price'], m['listings'], m['last_price'], m['last_seen_at']]
              for m in market if str(m['item_key']) in item_out}

    # Sale speed of crafted products: listings that disappeared per day over the last week, from the
    # hourly snapshots (sales plus cancellations; hourly sampling misses churn inside an hour)
    products = {str(r['p']) for r in recipes} | {str(r['combo']['p']) for r in recipes if r['combo']}
    # cached per server for 12 h (one request per item is slow when aion2.exchange throttles)
    vel_file = DATA / f'velocity_{server_id}.json'
    cache = json.load(open(vel_file, encoding='utf8')) if vel_file.exists() else {}
    if not cache and (APP / 'snapshot.json').exists():  # seed from the last snapshot of this server
        old = json.load(open(APP / 'snapshot.json', encoding='utf8'))
        if old.get('server', {}).get('id') == server_id and old.get('velocity'):
            cache = {'at': time.time() - 6 * 3600, 'v': old['velocity']}
    fresh = cache and time.time() - cache.get('at', 0) < 12 * 3600 and '--refresh-speeds' not in args
    velocity = dict(cache.get('v', {})) if fresh else {}
    for k in ([] if fresh else sorted(products & set(prices))):
        try:
            pts = get(f'https://aion2.exchange/api/items/{k}/prices?server={server_id}')['points']
        except Exception:
            continue
        if len(pts) >= 24:
            drops = sum(max(0, a['listings'] - b['listings']) for a, b in zip(pts, pts[1:]))
            velocity[k] = round(drops / (len(pts) / 24), 2)
        time.sleep(0.25)
    if not fresh:
        vel_file.write_text(json.dumps({'at': time.time(), 'v': velocity}), encoding='utf8')

    server = {'id': srv['server_id'], 'name': srv['name'], 'region': srv['region_name'], 'faction': srv['faction']}
    out = {'recipesBuilt': hub.get('builtAt'), 'server': server,  # server: the one shown first
           'servers': [[s['server_id'], s['name'], s['region'], s['faction']] for s in servers],
           'items': item_out, 'recipes': recipes, 'rates': rates, 'official': official, 'vendor': vendor, 'groups': groups, 'gear': gear, 'exp': exp}
    snap = {'built': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'server': server, 'prices': prices, 'velocity': velocity}
    APP.mkdir(exist_ok=True)
    (APP / 'data.json').write_text(json.dumps(out, separators=(',', ':'), ensure_ascii=False), encoding='utf8')
    (APP / 'snapshot.json').write_text(json.dumps(snap, separators=(',', ':'), ensure_ascii=False), encoding='utf8')
    print(f"{len(recipes)} recipes, {len(item_out)} items, {len(official)} official + {len(rates)} GameWith success tables, {len(vendor)} vendor prices, {len(groups)} supply request groups, {len(velocity)} sale speeds, {sum(1 for v in exp.values() if v[1] == 'm')} measured EXP values, "
          f"{len(prices)} priced items on {srv['name']} ({srv['region_name']}, {srv['faction']}) -> app/snapshot.json "
          f"({(APP / 'data.json').stat().st_size // 1024} KB)")


if __name__ == '__main__':
    main()
