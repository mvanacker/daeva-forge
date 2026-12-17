"""Build the hosted site (Cloudflare Workers static assets) and its price files.

  python hosting.py build    # assemble dist/: the two pages, a page per item, data.json, icons, sale speeds, robots.txt, sitemap
  python hosting.py prices   # current asks for the servers in site/servers.txt -> dist/prices/ (hourly; or give ids)
  python hosting.py speeds   # sale speeds for today's seventh of the servers -> site/speeds/ (daily; committed)
  python hosting.py due      # exit 0 if the live prices predate this hour's capture (the fallback run is needed)
  python hosting.py figures  # after prices: each item page's typical cost (node figures.js; recomputed once a day)
  python hosting.py popular  # the home page's "Popular" links from the last days' item counts (read once a day)
  python hosting.py changed  # before deploying: list the pages that differ from the live site -> changed.txt
  python hosting.py indexnow # after deploying: tell Bing, Yandex and the other IndexNow engines about changed.txt

GitHub Actions runs `build` + `prices` and deploys dist/ every hour, started at :15 by the Worker's cron trigger
(Aion2Market captures at about :07-:11), with GitHub's own late schedule as a fallback; `speeds` runs once a day, so every server's sale speeds refresh weekly. Recipes, success
tables and supply requests change rarely: rebuild app/data.json locally with build_data.py and commit it.

Aion2Market's owner (Mythic) is okay with our use of its prices (2026-12-15). We keep our load on it low and
identifiable: one request per server per hour, spaced out, and a User-Agent saying who we are and how to reach us.
"""
import html, json, re, shutil, sys, time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).parent
APP, SITE, DIST = ROOT / 'app', ROOT / 'site', ROOT / 'dist'
API = 'https://aion2.exchange/api'
SITE_URL = 'https://daevaforge.com'
UA = {'User-Agent': 'DaevaForge/0.2 (+https://daevaforge.com; mawreez@daevaforge.com) hourly price snapshot'}
GAP = 4.0          # seconds between servers in the hourly run (about 12 minutes for 106 servers)
PAGE_GAP = 1.0     # seconds between the pages of one server's answer
BUDGET = 35 * 60   # stop fetching after this; the rest keep their last published prices, so a slow hour still deploys
RETRY_WAIT = 60    # seconds to wait after the first pass before trying the servers that failed (mostly 503s) again
RETRY_GAP = 10.0   # seconds between servers in that second, slower pass
RETRY_BUDGET = 45 * 60   # the second pass stops after this much of the run (the workflow's timeout is 55 min)
SPEED_GAP = 0.5    # seconds between item requests in the daily sale-speed run
INDEXNOW_KEY = 'b34f89a544390568f2f0177559c9fc92'  # not a secret: the engines check it against /<key>.txt on the site
SANE_SHARE = 0.5  # a server answering with fewer than half the prices of its last run keeps the last run's

# Two pages, one app: the address picks the mode (app/index.html reads location.pathname)
PAGES = {
    'single': {'file': 'index.html', 'path': '/', 'tagline': 'AION 2 crafting calculator',
               'title': 'Daeva Forge: AION 2 Crafting Calculator with Market Prices (unofficial)',
               'description': "Free AION 2 crafting calculator: what any item really costs in Kina at your server's market prices, "
                              "with NC's success chances, Combo upgrades and the materials you already own."},
    'profit': {'file': 'profit.html', 'path': '/profit', 'tagline': 'AION 2 crafting for profit',
               'title': 'AION 2 Crafting for Profit: Best Recipes per Server – Daeva Forge (unofficial)',
               'description': "Find the most profitable AION 2 crafts on your server: expected profit per attempt from current "
                              "market prices, NC's success chances, sale speeds and bad-luck risk. Free."},
}


def get(url, tries=5, timeout=60):
    import urllib.error, urllib.request
    for n in range(tries):
        try:
            return json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read())
        except urllib.error.HTTPError as e:  # Aion2Market answers 503 now and then; back off and retry
            if e.code < 500 or n == tries - 1:
                raise
            time.sleep(5 * (n + 1))


def wrap_page(body, head=''):
    """app/index.html is written as a page body (as the artifact publisher expects); give it a document."""
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
            + head + '<style>body{margin:0}[hidden]{display:none!important}</style></head><body>' + body + '</body></html>')


# Who runs the site, as on /about and the Ko-fi page, so Google can connect the name to them
CREATOR = {'@type': 'Person', 'name': 'Mawreez', 'url': 'https://daevaforge.com/about', 'sameAs': ['https://ko-fi.com/daevaforge']}


def page(p):
    """One calculator page: its own title, description, canonical address, link-preview card and structured data."""
    e = lambda s: html.escape(s, quote=True)
    body = (APP / 'index.html').read_text(encoding='utf8')
    # the body starts with the artifact's <title> and icon links; the hosted page puts its own in <head>
    start = body.index('<link rel="apple-touch-icon"'); start = body.index('>', start) + 1
    body = body[start:].replace('<small id="tagline">AION 2 crafting calculator</small>', f'<small id="tagline">{e(p["tagline"])}</small>')
    url = SITE_URL + p['path']
    ld = [{'@context': 'https://schema.org', '@type': 'WebApplication', 'name': 'Daeva Forge', 'url': url,
           'applicationCategory': 'GameApplication', 'operatingSystem': 'Any', 'description': p['description'],
           'inLanguage': 'en', 'isAccessibleForFree': True, 'about': {'@type': 'VideoGame', 'name': 'AION 2'},
           'offers': {'@type': 'Offer', 'price': '0', 'priceCurrency': 'USD'}}]
    if p['path'] == '/':  # the site's name in Google results
        ld.append({'@context': 'https://schema.org', '@type': 'WebSite', 'name': 'Daeva Forge',
                   'alternateName': ['DaevaForge', 'daevaforge.com'], 'url': SITE_URL + '/', 'creator': CREATOR})
    head = (f'<title>{e(p["title"])}</title><meta name="description" content="{e(p["description"])}">'
            f'<link rel="canonical" href="{url}">'
            '<link rel="icon" href="/favicon.ico" sizes="32x32"><link rel="icon" href="/favicon.svg" type="image/svg+xml">'
            '<link rel="apple-touch-icon" href="/apple-touch-icon.png"><meta name="theme-color" content="#08090c">'
            f'<meta property="og:type" content="website"><meta property="og:site_name" content="Daeva Forge">'
            f'<meta property="og:title" content="{e(p["title"])}"><meta property="og:description" content="{e(p["description"])}">'
            f'<meta property="og:url" content="{url}"><meta property="og:image" content="{SITE_URL}/og.png">'
            '<meta property="og:image:width" content="1200"><meta property="og:image:height" content="630">'
            f'<meta property="og:image:alt" content="Daeva Forge, an AION 2 crafting calculator"><meta property="og:locale" content="en_US">'
            '<meta name="twitter:card" content="summary_large_image">'
            f'<script type="application/ld+json">{json.dumps(ld)}</script>')
    return wrap_page(body, head)


# Item pages: /item/<name> for every item the calculator opens in "specific items" mode (app/index.html's slugOf
# and indexRecipes filter must match). A short page about that item: recipe, uses, and once a day its costs (figures).
# The calculator is a click away (/?item=<name>), not on the page: with it, 96% of the text was the same on all 375.
QUEST_TOOL = re.compile(r'^(Novice|Professional) .+ \(Bound\)$')   # as in app/index.html
PROF_LABEL = {'Tailoring': 'Armorsmithing', 'Jewelcrafting': 'Handicrafting'}
FACTION = {'Light': 'Elyos', 'Dark': 'Asmodian'}
# the card's icons: drawn once per page, used as <svg class="ico"><use href="#i-name"/></svg> 
_ICON_PATHS = {
    'hammer': 'M13 5l6 6-2.5 2.5-6-6zM10.5 9.5L4 16l4 4 6.5-6.5',
    'check': 'M5 12.5l4.5 4.5L19 7.5',
    'spark': 'M12 3l2.2 6.8L21 12l-6.8 2.2L12 21l-2.2-6.8L3 12l6.8-2.2z',
    'arrow': 'M4 12h15M13 6l6 6-6 6',
    'shield': 'M12 3l8 3v6c0 4.6-3.4 8-8 9-4.6-1-8-4.4-8-9V6zM8.5 12l2.5 2.5 4.5-5',
    'box': 'M4 8l8-4 8 4v8l-8 4-8-4zM4 8l8 4 8-4M12 12v8',
    'swap': 'M4 8h14M14 4l4 4-4 4M20 16H6M10 12l-4 4 4 4',
    'chart': 'M5 20v-8M12 20V5M19 20v-5M3 20h18',
    'book':'M4 5.5C6.5 4 9.5 4 12 6c2.5-2 5.5-2 8-.5V19c-2.5-1.5-5.5-1.5-8 .5-2.5-2-5.5-2-8-.5zM12 6v13.5',
}
ICONS = ('<svg width="0" height="0" style="position:absolute" aria-hidden="true">'
         + ''.join(f'<symbol id="i-{k}" viewBox="0 0 24 24"><path d="{d}"/></symbol>' for k, d in _ICON_PATHS.items()) + '</svg>')
icon = lambda k: f'<svg class="ico" aria-hidden="true"><use href="#i-{k}"/></svg>'


def slug_of(name):
    return re.sub(r'[^a-z0-9]+', '-', re.sub(r"['’]", '', name.lower())).strip('-')


def twins(data):
    """{slug: slug of the other faction's version}: most gear has one (Star / True Dragon Lord ...), as a recipe
    10,000,000 ids apart."""
    name = lambda k: data['items'].get(str(k), [str(k)])[0]
    by_id = {r['id']: r for r in data['recipes']}
    out = {}
    for r in data['recipes']:
        o = by_id.get(r['id'] + (10**7 if r['race'] == 'Light' else -10**7))
        if o and o['race'] != r['race'] and slug_of(name(r['p'])) != slug_of(name(o['p'])):
            out[slug_of(name(r['p']))] = slug_of(name(o['p']))
    return out


def item_pages(data):
    """{slug: page fields, with the card's html} for every craftable item, and every material used in a recipe ('mat': its key)."""
    e = lambda s: html.escape(s, quote=True)
    name = lambda k: data['items'].get(str(k), [str(k)])[0]
    recs = [r for r in data['recipes'] if (r['ml'] > 0 or r.get('tr') or r.get('g')) and not QUEST_TOOL.match(name(r['p']))]
    by = {}
    for r in recs:
        by.setdefault(slug_of(name(r['p'])), []).append(r)
    grade_of = lambda k: data['items'].get(str(k), ['', ''])[1] or 'Common'
    combos, combo_of = {}, {}   # Combo product -> what Combos into it; and the recipes that do
    users, mat_keys = {}, {}   # material -> the recipes using it; items without a recipe (materials, Combo-only gear) -> their key
    for r in recs:
        if r.get('g'):
            continue
        for k, _ in r['c']:
            s = slug_of(name(k))
            users.setdefault(s, []).append(r)
            if s not in by:
                mat_keys.setdefault(s, k)
        if r['combo'] and r['combo']['p'] != r['p']:   # some Combos just make extra of the same item
            s = slug_of(name(r['combo']['p']))
            combos.setdefault(s, set()).add(r['p'])
            combo_of.setdefault(s, []).append(r)
            if s not in by:
                mat_keys.setdefault(s, r['combo']['p'])
    # item names in their rarity colour, as in the calculator; the ones with a page are links (app/index.html's pageLink)
    link = lambda k: (f'<a class="ilink g-{e(grade_of(k))}" href="/item/{slug_of(name(k))}">{e(name(k))}</a>' if slug_of(name(k)) in by or slug_of(name(k)) in mat_keys
                      else f'<span class="g-{e(grade_of(k))}" data-tip="{k}">{e(name(k))}</span>')

    def used_in(slug):
        """(how many items, the "Used in" section): every item crafted with it, by profession, highest level first."""
        groups = {}
        for r in users.get(slug, ()):
            prof = PROF_LABEL.get(r['prof'], r['prof'])
            lv = (2000 + r['tr'], 'transfer') if r.get('tr') else (r['ml'], f'Lv {r["ml"]}')
            g = groups.setdefault(prof, {})
            s = slug_of(name(r['p']))
            if s not in g or lv[0] < g[s][0][0]:
                g[s] = (lv, r['p'], r['race'] if len({x['race'] for x in by.get(s, [r])}) == 1 else None)
        n = sum(len(g) for g in groups.values())
        if not n:
            return 0, ''
        return n, (f'    <h2 class="rcp-title">Used in <span class="muted">{n} item{"s" if n != 1 else ""}</span></h2>\n' + ''.join(
            f'    <h3 class="uses-h">{icon("hammer")}{e(prof)} <span class="muted">{len(g)}</span></h3>\n    <ul class="uses">'
            + ''.join(f'<li>{link(p)}<span class="lv">{lv[1]}{" · " + FACTION[race] if race else ""}</span></li>'
                      for lv, p, race in sorted(g.values(), key=lambda x: (-x[0][0], name(x[1]))))
            + '</ul>\n'
            for prof, g in sorted(groups.items(), key=lambda x: -len(x[1]))))

    twin = twins(data)
    out = {}
    for slug, rs in sorted(by.items()):
        first = min(rs, key=lambda r: (bool(r.get('g')), r['ml']))
        nm, grade = name(first['p']), data['items'].get(str(first['p']), ['', ''])[1] or 'Common'
        races = {r['race'] for r in rs}
        # one line per distinct recipe: the two factions' versions usually match and share a line
        lines = {}
        for r in sorted((r for r in rs if not r.get('g')), key=lambda r: (r['ml'], r['prof'], r['race'])):
            key = (r['prof'], r['ml'], r.get('tr'), r['y'], tuple(sorted((name(k), q) for k, q in r['c'])),
                   (name(r['combo']['p']), r['combo']['pct']) if r['combo'] else None)
            lines.setdefault(key, [r, set()])[1].add(r['race'])
        blocks = []
        for (prof, ml, tr, y, _, _), (r, rr) in lines.items():
            tags = [f'<span class="tag">{FACTION[next(iter(rr))]}</span>'] if len(rr) < len(races) else []
            tags += [f'<span>{icon("box")}makes {y}</span>'] if y > 1 else []
            tags += ([f'<span class="ok">{icon("check")}always succeeds</span>'] if tr else
                     [f'<span>{icon("spark")}Combo {r["combo"]["pct"]}%: {link(r["combo"]["p"])}</span>'] if r['combo'] else [])
            mats = ''.join(f'<li><span class="q">{q}×</span> {link(k)}</li>' for k, q in r['c'])
            blocks.append(f'    <div class="rcp"><p class="rcp-h">{icon("hammer")}<b>{e(PROF_LABEL.get(prof, prof))}</b>'
                          f'<span class="muted">{"transfer" if tr else "Lv " + str(ml)}</span>{"".join(tags)}</p>\n'
                          f'      <ul class="mats{" long" if len(r["c"]) > 5 else ""}">{mats}</ul></div>\n')
        facts = []
        if any(r.get('g') for r in rs):
            facts.append(f'<li>{icon("shield")}<span><a href="/?item={slug}&amp;guaranteed=1" rel="nofollow">Guaranteed recipe</a>: '
                         f'same materials, 100%, no Combo, Bound <a class="guidechip" href="{GUIDE_LINK}">{icon("book")}Which to use?</a></span></li>')
        if slug in combos:
            facts.append(f'<li>{icon("spark")}<span><b>Combo from</b> ' + ', '.join(link(k) for k in sorted(combos[slug], key=name)) + '</span></li>')
        if twin.get(slug) in by:
            t = by[twin[slug]][0]
            facts.append(f'<li>{icon("swap")}<span><b>{FACTION[t["race"]]} version</b> {link(t["p"])}</span></li>')
        only = f'<span class="tag">{FACTION[next(iter(races))]} only</span>' if len(races) == 1 else ''
        where = ', '.join(dict.fromkeys(PROF_LABEL.get(r['prof'], r['prof']) for r in rs))
        card = (f'<section class="settings itempage" id="itemCard" aria-label="{e(nm)}">\n'
                f'    <h1 class="card-title"><span><span class="g-{e(grade)}" data-tip="{first['p']}">{e(nm)}</span>: crafting cost</span></h1>\n'
                f'    {ICONS}\n'   # after the title: a card's first-child title sits flush at the top
                f'    <p class="lede">{e(where)}{only}</p>\n'
                '    <div class="itemcost"><!--typical-->'   # hosting.py figures: the typical cost, once a day
                f'<a class="btn go" id="openCalc" href="/?item={slug}" rel="nofollow">Open in calculator{icon("arrow")}</a></div>\n'
                f'    <h2 class="rcp-title">Recipe{"s" if len(blocks) > 1 else ""} <span class="muted">materials per attempt</span></h2>\n'
                + ''.join(blocks)
                + f'    <ul class="facts"><!--costfacts-->{"".join(facts)}</ul>\n'
                + '    <!--regions-->\n'
                + used_in(slug)[1]
                + '  </section>')
        prof = PROF_LABEL.get(first['prof'], first['prof'])
        level = 'transfer crafting' if first.get('tr') else f'Lv {first["ml"]}'
        out[slug] = {'file': f'item/{slug}.html', 'path': f'/item/{slug}', 'name': nm, 'tagline': 'AION 2 crafting calculator',
                     'title': f'{nm}: AION 2 Crafting Cost and Materials – Daeva Forge',
                     'description': f"What {'an' if nm[0] in 'AEIOU' else 'a'} {nm} costs to craft in AION 2 at your server's market prices: {prof} {level}, "
                                    'its materials, success chance and Combo, failed attempts included. Free calculator.',
                     'card': card, 'grade': grade, 'races': races,
                     **({'og': f'/og/{slug}.jpg'} if (APP / 'og' / f'{slug}.jpg').exists() else {}),  # make_og.py --items
                     # for the all-items page: each profession that makes it, at its lowest level (transfer steps last)
                     'profs': {PROF_LABEL.get(r['prof'], r['prof']): ('transfer', 1000 + r['tr']) if r.get('tr') else (f'Lv {r["ml"]}', r['ml'])
                               for r in sorted(rs, key=lambda r: -r['ml']) if not r.get('g')}}
    # Items no recipe makes: materials (ores, drops, vendor tools) and Combo-only gear. What the game says about them,
    # where they come from (a vendor, a Combo), every recipe that uses them; figures() adds the market price once a day.
    info = json.load(open(APP / 'info.json', encoding='utf8'))
    vendor = data.get('vendor', {})
    for slug, k in sorted(mat_keys.items()):
        nm, grade, i = name(k), grade_of(k), info.get(str(k), {})
        facts = []
        if str(k) in vendor:
            cost, who, where = vendor[str(k)]
            facts.append(f'<li>{icon("box")}<span><b>Sold by</b> the {e(who)} in {e(where)} for {kina(cost)} Kina</span></li>')
        elif i.get('o') and slug not in combo_of:   # (the game says "Merchant NPC" for the vendor ones, "Crafting" for Combos)
            facts.append(f'<li>{icon("spark")}<span><b>Obtained from</b> {e(", ".join(i["o"]))}</span></li>')
        n, blocks = used_in(slug)
        src = sorted(combo_of.get(slug, ()), key=lambda r: (name(r['p']), r['race']))   # the recipes it's a Combo of
        races = {r['race'] for r in users.get(slug, []) + src}
        kind = i.get('c') or 'Material'
        calc = ''
        if src:
            seen = {}
            for r in src:
                seen.setdefault(slug_of(name(r['p'])), r)
            facts.insert(0, f'<li>{icon("spark")}<span><b>Combo from</b> '
                         + ', '.join(f'{link(r["p"])} ({r["combo"]["pct"]}%)' for r in seen.values()) + '</span></li>')
            calc = (f'<a class="btn go" id="openCalc" href="/?item={slug_of(name(src[0]["p"]))}" rel="nofollow">'
                    f'Open {e(name(src[0]["p"]))} in calculator{icon("arrow")}</a>')
        lede = e(kind) + (', a Combo result' if src else '') + (f', used to craft {n} item{"s" if n != 1 else ""}' if n or not src else '')
        card = (f'<section class="settings itempage" id="itemCard" aria-label="{e(nm)}">\n'
                f'    <h1 class="card-title"><span><span class="g-{e(grade)}" data-tip="{k}">{e(nm)}</span>: {"Combo and price" if src else "price and uses"}</span></h1>\n'
                f'    {ICONS}\n'
                f'    <p class="lede">{lede}'
                + (f'<span class="tag">{FACTION[next(iter(races))]} only</span>' if len(races) == 1 else '') + '</p>\n'
                + (f'    <p class="gamedesc">{e(i["d"])}</p>\n' if i.get('d') else '')
                + f'    <div class="itemcost"><!--typical-->{calc}</div>\n'
                + (f'    <ul class="facts">{"".join(facts)}</ul>\n' if facts else '')
                + '    <!--regions-->\n'
                + blocks
                + '  </section>')
        uses = f'the {n} item{"s" if n != 1 else ""} crafted with it'
        out[slug] = {'file': f'item/{slug}.html', 'path': f'/item/{slug}', 'name': nm, 'tagline': 'AION 2 crafting calculator', 'mat': k,
                     'combo': name(src[0]['p']) if src else None,
                     'title': f'{nm}: AION 2 {"Combo Recipe" if src else "Crafting Uses"} and Market Price – Daeva Forge',
                     'description': (f'How to get {nm} in AION 2: a {src[0]["combo"]["pct"]}% Combo when crafting {name(src[0]["p"])}. '
                                     f'Its market price in each region{", and " + uses if n else ""}. Free crafting calculator.' if src else
                                     f'What {nm} sells for on the AION 2 market in each region, where it comes from, and {uses}. Free crafting calculator.'),
                     'card': card, 'grade': grade, 'races': races, 'profs': {}, 'uses': n}
    return out


def shell():
    """The app's fonts and stylesheet, its header (without the price status) and its footer, for the plain pages."""
    app = (APP / 'index.html').read_text(encoding='utf8')
    style = app[app.index('<link rel="preconnect"'):app.index('</style>') + 8]
    style += '<script src="/tip.js" defer></script>'   # item tooltips
    header = app[app.index('<header>'):app.index('</header>') + 9]
    header = re.sub(r'<div class="status".*?</div>', '', header).replace('<h1>', '<p class="h1">').replace('</h1>', '</p>')
    if '<aside class="season"' in app:  # a notice right under the header (Season 2 recipes), on every page
        header += app[app.index('<aside class="season"'):app.index('</aside>') + 8]
    footer = app[app.index('<footer>'):app.index('</footer>') + 9].replace('<p id="dataInfo"></p>', '').replace(' aria-label="Site" hidden', ' aria-label="Site"')
    return style, header, footer


def plain_head(p, image='/og.png'):
    t, d = html.escape(p['title'], quote=True), html.escape(p['description'], quote=True)
    return (f'<title>{t}</title><meta name="description" content="{d}"><link rel="canonical" href="{SITE_URL}{p["path"]}">'
            '<link rel="icon" href="/favicon.ico" sizes="32x32"><link rel="icon" href="/favicon.svg" type="image/svg+xml">'
            '<link rel="apple-touch-icon" href="/apple-touch-icon.png"><meta name="theme-color" content="#08090c">'
            f'<meta property="og:type" content="website"><meta property="og:site_name" content="Daeva Forge"><meta property="og:title" content="{t}">'
            f'<meta property="og:description" content="{d}"><meta property="og:url" content="{SITE_URL}{p["path"]}"><meta property="og:image" content="{SITE_URL}{image}">'
            '<meta name="twitter:card" content="summary_large_image">')


# Guides: a page each, from an html fragment in app/guides/. Linked only where they're relevant (no menu).
GUIDES = {
    'guaranteed-dragon-lord-recipe': {
        'path': '/guide/guaranteed-dragon-lord-recipe',
        'title': 'Guaranteed or Old Dragon Lord Recipe? AION 2 Crafting Costs Compared – Daeva Forge',
        'description': 'AION 2 since the Nov 4 patch: what the guaranteed and the old Star and True Dragon Lord recipes really cost, '
                       'failed attempts included, at each proficiency level, and which one gets you to item level 102 cheaper.'},
}
GUIDE_LINK = GUIDES['guaranteed-dragon-lord-recipe']['path']


ABOUT = {'path': '/about', 'file': 'about.html', 'title': 'About Daeva Forge: Who Runs It, Data Sources and Privacy',
         'description': 'Who runs Daeva Forge, the unofficial AION 2 crafting calculator, where its prices and success chances come from, '
                        'how it is funded, and what it does and does not record about visitors.'}


def guide_page(slug):
    return prose_page(dict(GUIDES[slug], file=f'guide/{slug}.html'), APP / 'guides' / f'{slug}.html')


def prose_page(p, fragment, ld=None):
    """A page of text (a guide, /about) in the site's shell."""
    style, header, footer = shell()
    css = ('<style>.guide{display:block;max-width:900px}.guide p,.guide li{line-height:1.6;max-width:80ch}.guide a{color:var(--accent)}'
           '.guide .lede{color:var(--muted);font-size:15px}.guide h2{font:400 22px/1.2 var(--f-display);margin:26px 0 8px;color:var(--ink)}'
           '.guide h3{font-size:15px;margin:20px 0 6px}.guide h3 .muted{font-weight:400;font-size:13px;margin-left:6px}'
           '.guide ul{padding-left:20px}.guide li+li{margin-top:6px}'
           + NUMS_CSS + '.guide .btn.go{margin:0 10px 6px 0;text-decoration:none}'
           '@media (max-width:560px){.nums{font-size:12.5px}.nums th,.nums td{padding:5px 4px}}</style>')
    body = (f'{style}{css}<div class="wrap">{header}<article class="settings guide">'
            + fragment.read_text(encoding='utf8') + f'</article>{footer}</div>')
    return p, wrap_page(body, plain_head(p) + (f'<script type="application/ld+json">{json.dumps(ld)}</script>' if ld else ''))


# Links made before 2026-12-14 (/item/<name>?server=...) opened the calculator on that page: send them there still.
# The count of opened items is the calculator's own (countOpen); the Worker drops repeats within the hour.
ITEM_SCRIPT = ('<script>(()=>{const s=location.pathname.split("/").pop().replace(/\\.html$/,""),q=new URLSearchParams(location.search);'
               'if(q.get("server")||q.get("guaranteed")){q.set("item",s);location.replace("/?"+q);return}'
               'try{navigator.sendBeacon("/api/hit?mode=single",s)}catch(e){}})()</script>')
REGION = {'EU': 'Europe', 'NAE': 'NA East', 'NAW': 'NA West', 'LA': 'Latin America', 'AS': 'Asia'}
NUMS_CSS = ('.nums{width:100%;border-collapse:collapse;font-size:13.5px;font-variant-numeric:tabular-nums;margin:4px 0 10px}'
            '.nums th,.nums td{padding:6px 8px;text-align:right;border-bottom:1px solid var(--line);vertical-align:top}'
            '.nums th{position:static;cursor:default;white-space:normal}.nums th:first-child,.nums td:first-child{text-align:left}'
            '.nums .via{display:block;font-size:11.5px;color:var(--muted)}')


def item_page(p):
    style, header, footer = shell()
    url = SITE_URL + p['path']
    ld = {'@context': 'https://schema.org', '@type': 'BreadcrumbList', 'itemListElement': [
        {'@type': 'ListItem', 'position': 1, 'name': 'Daeva Forge', 'item': SITE_URL + '/'},
        {'@type': 'ListItem', 'position': 2, 'name': 'All items', 'item': SITE_URL + '/items'},
        {'@type': 'ListItem', 'position': 3, 'name': p['name'], 'item': url}]}
    css = ('<style>' + NUMS_CSS + '.itempage{max-width:900px}.itempage h1.card-title{font-size:20px;letter-spacing:.02em;text-transform:none}'
           '.crumbs{margin:0;font-size:13px;color:var(--muted)}.crumbs a{color:var(--accent)}.itempage .typical{margin:0;font-size:13px}'
           '.itempage .typical .ico{margin-top:10px}'   # centred on the first line, which the 21px number makes 31.5px tall
           '.itempage .typical b{font-size:21px}.itempage .typical .sub{display:block;margin-top:2px}.itempage .typical .sub b{font-size:inherit}'
           '.itempage a.btn.go{color:#fff;text-decoration:none}.itempage .nums{max-width:640px}'
           '.itempage .gamedesc{margin:4px 0 12px;max-width:80ch;line-height:1.5;color:var(--muted);font-style:italic}'
           '.itempage .uses-h{display:flex;align-items:center;gap:6px;font-size:14px;margin:14px 0 4px}.itempage .uses-h .muted{font-weight:400}'
           '.itempage .uses{columns:3 220px;column-gap:24px;margin:0 0 6px;padding:0;list-style:none}'
           '.itempage .uses li{break-inside:avoid;padding:3px 0;font-size:14px}.itempage .uses .lv{display:block;font-size:11.5px;color:var(--muted)}'
           '@media (max-width:560px){.nums{font-size:12.5px}.nums th,.nums td{padding:5px 4px}.itempage a.btn.go{margin-left:0;width:100%;justify-content:center;box-sizing:border-box}}</style>')
    body = (f'{style}{css}<div class="wrap">{header}'
            '<nav class="crumbs" aria-label="Breadcrumb"><a href="/">Calculator</a> › <a href="/items">All items</a></nav>'
            f'{p["card"]}{footer}</div>{"" if p.get("mat") else ITEM_SCRIPT}')   # a material doesn't open in the calculator
    return wrap_page(body, plain_head(p, p.get('og', '/og.png')) + f'<script type="application/ld+json">{json.dumps(ld)}</script>')


def items_page(items):
    """/items: every item page, by profession, so people and crawlers can find them from the home page."""
    e = lambda s: html.escape(s, quote=True)
    style, header, footer = shell()
    mats = {s: p for s, p in items.items() if p.get('mat') and not p.get('combo')}
    combo = {s: p for s, p in items.items() if p.get('combo')}
    items = {s: p for s, p in items.items() if not p.get('mat')}
    sections = []
    for prof in ('Blacksmithing', 'Armorsmithing', 'Handicrafting', 'Alchemy', 'Cooking'):
        rows = sorted(((p['profs'][prof], slug, p) for slug, p in items.items() if prof in p['profs']), key=lambda x: (-x[0][1], x[2]['name']))
        lis = ''.join((f'<li data-f="{FACTION[next(iter(p["races"]))]}">' if len(p['races']) == 1 else '<li>')
                      + f'<a class="g-{e(p["grade"])}" href="{p["path"]}">{e(p["name"])}</a><span class="lv">{lv}'
                      + (f' · {FACTION[next(iter(p["races"]))]}' if len(p['races']) == 1 else '') + '</span></li>'
                      for (lv, _), slug, p in rows)
        sections.append(f'<section class="settings allitems" aria-label="{prof}"><h2 class="card-title">{prof} <span class="n">{len(rows)}</span></h2>'
                        f'<ul>{lis}</ul></section>')
    for title, group, sub in (('Combo results', combo, lambda p: f'Combo of {e(p["combo"])}'), ('Materials', mats, lambda p: f'used in {p["uses"]}')):
        lis = ''.join((f'<li data-f="{FACTION[next(iter(p["races"]))]}">' if len(p['races']) == 1 else '<li>')
                      + f'<a class="g-{e(p["grade"])}" href="{p["path"]}">{e(p["name"])}</a><span class="lv">{sub(p)}</span></li>'
                      for p in sorted(group.values(), key=lambda p: p['name']))
        sections.append(f'<section class="settings allitems" aria-label="{title}"><h2 class="card-title">{title} <span class="n">{len(group)}</span></h2>'
                        f'<ul>{lis}</ul></section>')
    css = ('<style>.home{color:inherit;text-decoration:none}.allitems{display:block}.allitems ul{columns:3 240px;column-gap:28px;margin:12px 0;padding:0;list-style:none}'
           '.allitems li{break-inside:avoid;padding:3px 0;font-size:14px}.allitems li a{text-decoration:none}.allitems li a:hover{text-decoration:underline}'
           '.allitems .lv{display:block;font-size:11.5px;color:var(--muted)}'
           '[data-show=Elyos] li[data-f=Asmodian],[data-show=Asmodian] li[data-f=Elyos]{display:none}.intro .seg{margin:4px 0 12px}.card-title .n{margin-left:auto;color:var(--muted);font-weight:500}'
           '.intro p{margin:10px 0;max-width:80ch;line-height:1.5}.intro a{color:var(--accent)}</style>')
    body = (f'{style}{css}<div class="wrap">{header}'
            '<section class="settings intro allitems"><h1 class="card-title">All craftable items</h1>'
            f'<p>Every item Daeva Forge can price, {len(items)} in all, by profession, highest level first. Each page shows the recipe '
            'and what one costs to craft on your server. Combo-only items and materials nobody crafts are at the end, with their market price. '
            'Or go back to the <a href="/">calculator</a>.</p>'
            f'<p>Dragon Lord gear: <a href="{GUIDE_LINK}">guaranteed or old recipe?</a></p>'
            '<div class="seg" role="group" aria-label="Faction"><button type="button" data-v="Elyos">Elyos</button>'
            '<button type="button" data-v="Asmodian">Asmodian</button><button type="button" data-v="">Both</button></div></section>'
            + ''.join(sections) + f'{footer}</div>'
            # the faction switch starts on your server's (the calculator's saved server: 11xxx Elyos, 12xxx Asmodian)
            '<script>(()=>{const get=k=>{try{return JSON.parse(localStorage.getItem("forge:"+k))}catch(e){return null}},'
            'set=v=>{try{localStorage.setItem("forge:itemsFaction",JSON.stringify(v))}catch(e){}},sv=get("server"),'
            'show=v=>{document.body.dataset.show=v;document.querySelectorAll(".seg button").forEach(b=>b.setAttribute("aria-pressed",b.dataset.v===v))};'
            'let v=get("itemsFaction");if(v==null)v=sv?(String(sv)[1]==="1"?"Elyos":"Asmodian"):"";show(v);'
            'document.querySelectorAll(".seg button").forEach(b=>b.addEventListener("click",()=>{show(b.dataset.v);set(b.dataset.v)}))})()</script>')
    p = {'path': '/items', 'title': 'All AION 2 Craftable Items: Recipes and Crafting Costs – Daeva Forge',
         'description': f'Every craftable item in AION 2, {len(items)} in all, by profession: recipes, materials and what each costs to craft on your server. '
                        f'Plus {len(mats)} crafting materials with their market price.'}
    return p, wrap_page(body, plain_head(p))


def servers():
    """Server ids from site/servers.txt; the word 'all' means every server in app/data.json."""
    lines = [line.split('#')[0].strip() for line in (SITE / 'servers.txt').read_text().splitlines()]
    if 'all' in lines:
        return [s[0] for s in json.load(open(APP / 'data.json', encoding='utf8'))['servers']]
    return [int(x) for x in lines if x]


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def headers():
    """dist/_headers: security headers for every page (Cloudflare applies them to the static files). The policy
    allows only our own inline scripts (by hash, so a change to one updates the policy on the next build), Google
    Fonts and Cloudflare's Web Analytics beacon."""
    import base64, hashlib
    scripts = {m.group(1) for f in DIST.rglob('*.html') for m in re.finditer(r'<script>(.*?)</script>', f.read_text(encoding='utf8'), re.S)}
    hashes = ' '.join(sorted("'sha256-" + base64.b64encode(hashlib.sha256(s.encode('utf8')).digest()).decode() + "'" for s in scripts))
    csp = '; '.join([
        "default-src 'self'", f"script-src 'self' {hashes} https://static.cloudflareinsights.com",
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com", "font-src https://fonts.gstatic.com",
        "img-src 'self' data:", "connect-src 'self' https://cloudflareinsights.com", "frame-ancestors 'none'",
        "base-uri 'none'", "form-action 'self'", "object-src 'none'"])
    return ('/*\n'
            f'  Content-Security-Policy: {csp}\n'
            '  Strict-Transport-Security: max-age=31536000; includeSubDomains\n'
            '  X-Content-Type-Options: nosniff\n'
            '  X-Frame-Options: DENY\n'
            '  Referrer-Policy: strict-origin-when-cross-origin\n'
            '  Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=()\n')


def build():
    shutil.rmtree(DIST, ignore_errors=True)
    DIST.mkdir()
    for p in PAGES.values():
        (DIST / p['file']).write_text(page(p), encoding='utf8')
    items = item_pages(json.load(open(APP / 'data.json', encoding='utf8')))
    (DIST / 'item').mkdir()
    for p in items.values():
        (DIST / p['file']).write_text(item_page(p), encoding='utf8')
    index, doc = items_page(items)
    (DIST / 'items.html').write_text(doc, encoding='utf8')
    (DIST / 'guide').mkdir()
    guides = []
    for slug in GUIDES:
        g, doc = guide_page(slug)
        (DIST / g['file']).write_text(doc, encoding='utf8')
        guides.append(g)
    about, doc = prose_page(dict(ABOUT), APP / 'about.html', {'@context': 'https://schema.org', '@type': 'AboutPage', 'url': SITE_URL + '/about',
                            'about': {'@type': 'WebSite', 'name': 'Daeva Forge', 'url': SITE_URL + '/', 'creator': CREATOR}})
    (DIST / about['file']).write_text(doc, encoding='utf8')
    for f in ('data.json', 'info.json', 'tip.js', 'favicon.svg', 'favicon.ico', 'apple-touch-icon.png', 'og.png', 'BingSiteAuth.xml'):  # last: Bing Webmaster Tools verification
        shutil.copy(APP / f, DIST / f)
    if (SITE / 'speeds').exists():
        shutil.copytree(SITE / 'speeds', DIST / 'speeds')
    if (APP / 'og').exists():  # the item pages' link-preview images
        shutil.copytree(APP / 'og', DIST / 'og')
    shutil.copytree(APP / 'icons', DIST / 'icons')  # item tooltips (fetch_info.py)
    # /api/feedback is the feedback form's endpoint, not a page (Search Console listed it as a 405)
    (DIST / 'robots.txt').write_text(f'User-agent: *\nDisallow: /api/\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n')
    day = datetime.now(timezone.utc).date().isoformat()
    (DIST / 'sitemap.xml').write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                                      + ''.join(f'  <url><loc>{SITE_URL}{p["path"]}</loc><lastmod>{day}</lastmod></url>\n' for p in [*PAGES.values(), index, *guides, about])
                                      + ''.join(f'  <url><loc>{SITE_URL}{p["path"]}</loc></url>\n' for p in items.values())
                                      + '</urlset>\n')
    (DIST / '_headers').write_text(headers(), encoding='utf8')
    # IndexNow: the key file, and a fingerprint of every page so the next deploy can tell which ones changed
    (DIST / f'{INDEXNOW_KEY}.txt').write_text(INDEXNOW_KEY)
    import hashlib
    pages = [*PAGES.values(), index, *guides, about, *items.values()]
    (DIST / 'pages.json').write_text(json.dumps({p['path']: hashlib.sha1((DIST / (p.get('file') or 'items.html')).read_bytes()).hexdigest()[:16]
                                                 for p in pages}, separators=(',', ':')), encoding='utf8')
    print(f'{len(items)} item pages; dist/ ready ({sum(f.stat().st_size for f in DIST.rglob("*") if f.is_file()) // 1024} KB)')


def changed():
    """Pages whose content differs from the live site (all of them if it has no fingerprints yet) -> changed.txt"""
    new = json.loads((DIST / 'pages.json').read_text(encoding='utf8'))
    try:
        old = json.loads(published('pages.json'))
    except Exception:
        old = {}
    urls = [SITE_URL + path for path, h in new.items() if old.get(path) != h]
    (ROOT / 'changed.txt').write_text('\n'.join(urls))
    print(f'{len(urls)} of {len(new)} pages changed')


def indexnow():
    """Submit changed.txt to IndexNow (api.indexnow.org passes it on to Bing, Yandex, Seznam, Naver...)."""
    import urllib.request
    f = ROOT / 'changed.txt'
    urls = f.read_text().split() if f.exists() else []
    if not urls:
        return print('nothing to submit')
    body = json.dumps({'host': SITE_URL.split('//')[1], 'key': INDEXNOW_KEY, 'keyLocation': f'{SITE_URL}/{INDEXNOW_KEY}.txt',
                       'urlList': urls[:10000]}).encode()
    req = urllib.request.Request('https://api.indexnow.org/indexnow', data=body, method='POST',
                                 headers={'Content-Type': 'application/json; charset=utf-8', **UA})
    try:
        print(f'IndexNow: {urllib.request.urlopen(req, timeout=30).status} for {len(urls)} pages')
    except Exception as e:  # never fail the deploy over it
        print(f'IndexNow: {e}')


def market(server_id, keys, tries=5):
    """Our items on a server's market. The API answers at most 1000 at a time (sorted by name), and the market has
    more than that since late November 2026: without the later pages, names from about W onwards go missing."""
    items, offset = {}, 0
    while True:
        res = get(f'{API}/items?server={server_id}&limit=1000&offset={offset}', tries=tries, timeout=30)
        before = len(items)
        items.update((m['item_key'], m) for m in res['items'])
        offset += len(res['items'])
        if offset >= res.get('total', 0) or len(items) == before:   # done (or the server ignored the offset)
            return [m for m in items.values() if str(m['item_key']) in keys]
        time.sleep(PAGE_GAP)


def published(path):
    """The copy of a file currently live on the site (to keep a server's prices when this hour's fetch fails)."""
    import urllib.request
    return urllib.request.urlopen(urllib.request.Request(f'{SITE_URL}/{path}', headers=UA), timeout=30).read()


def kina(v):
    """As the calculator writes amounts (app/index.html's kina): 21.5M, 352k, 9,850."""
    a = abs(v)
    if a >= 1e9:
        return f'{v / 1e9:.2f}B'
    if a >= 1e6:
        return f'{v / 1e6:.{0 if a >= 1e8 else 1 if a >= 1e7 else 2}f}M'
    if a >= 1e4:
        return f'{v / 1e3:.{0 if a >= 1e5 else 1}f}k'
    return f'{round(v):,}'


def figures():
    """Each item page's typical cost: at proficiency 100, the median over the servers that price it (figures.js runs
    the calculator's own maths). Worked out once a day (UTC) and kept on the site as figures.json, so the pages change
    daily, not hourly; written into the item pages' card and description. Never fails the deploy."""
    import subprocess, hashlib
    day = datetime.now(timezone.utc).date().isoformat()
    try:
        f = json.loads(published('figures.json'))
    except Exception:
        f = None
    if not f or f.get('day') != day or not any('at' in c for c in f['items'].values()):   # no regions: from before 2026-12-14
        try:
            run = subprocess.run(['node', str(ROOT / 'figures.js'), str(DIST)], capture_output=True, text=True, timeout=900)
            new = json.loads(run.stdout) if run.returncode == 0 else None
            if not new:
                print('figures.js failed:', run.stderr[-2000:])
            elif f and len(new['items']) < SANE_SHARE * len(f.get('items', {})):   # prices half missing: try again next hour
                print(f'figures: only {len(new["items"])} items priced; keeping the last ones')
            else:
                f = dict(new, day=day, mats=None)
        except Exception as e:
            print(f'figures: {e}; keeping the last ones')
    if not f:
        return
    data = json.load(open(APP / 'data.json', encoding='utf8'))
    items = item_pages(data)
    if not f.get('mats'):   # the material pages' prices: worked out with the rest, once a day
        f['mats'] = material_prices(data, [p['mat'] for p in items.values() if p.get('mat')])
    (DIST / 'figures.json').write_text(json.dumps(f, separators=(',', ':')), encoding='utf8')
    e = lambda s: html.escape(s, quote=True)
    d = datetime.fromisoformat(f['day']); when = f'{d:%b} {d.day}'
    fp = json.loads((DIST / 'pages.json').read_text(encoding='utf8'))
    def material(k):
        nm, grade = data['items'].get(str(k), [str(k), 'Common'])
        cls = f'g-{e(grade or "Common")}'
        return (f'<a class="ilink {cls}" href="/item/{slug_of(nm)}">{e(nm)}</a>' if slug_of(nm) in items else f'<span class="{cls}" data-tip="{k}">{e(nm)}</span>')
    how = {'buy': 'bought on the market', 'craft': 'crafted yourself', 'morph': 'morphed'}
    for slug, p in items.items():
        c = None if p.get('mat') else f['items'].get(slug)
        typical = costs = regions = ''   # some material has no price anywhere: no figures
        m = f['mats'].get(str(p['mat'])) if p.get('mat') else None
        if m:
            price, n, at = m
            typical = (f'<p class="typical">{icon("chart")}<span>Typically <b>≈ {kina(price)}</b> Kina each<span class="sub">lowest market ask, median of {n} '
                       f'server{"s" if n != 1 else ""}, {when}</span></span></p>')
            rows = ''.join(f'<tr><td>{REGION.get(r, r)}</td><td>{kina(md)}</td><td>{kina(lo)}<span class="via">{e(ls)}</span></td>'
                           f'<td>{kina(hi)}<span class="via">{e(hs)}</span></td></tr>' for r, md, ls, lo, hs, hi in at)
            regions = ('<h2 class="rcp-title">Price by region <span class="muted">lowest ask, Kina each</span></h2>'
                       f'<table class="nums"><thead><tr><th>Region</th><th>Typical</th><th>Cheapest server</th><th>Dearest server</th></tr></thead><tbody>{rows}</tbody></table>')
        if c:
            g = f'guaranteed recipe <b>≈ {kina(c["g"])}</b> · ' if c.get('g') else ''
            typical = (f'<p class="typical">{icon("chart")}<span>Typically <b>≈ {kina(c["cost"])}</b> Kina each<span class="sub">{g}median of {c["n"]} '
                       f'server{"s" if c["n"] != 1 else ""} at proficiency {f["mastery"]}, failed attempts included, {when}</span></span></p>')
            if c.get('top'):
                k, share, way = c['top']
                costs += f'<li>{icon("chart")}<span><b>Biggest cost</b> {material(k)}, about {share}% of the materials, usually cheapest {how[way]}</span></li>'
            if c.get('buy'):
                ask, wins, n = c['buy']
                verdict = (f'crafting is cheaper on {wins} of the {n} servers with sellers' if 0 < wins < n else
                           f'crafting is cheaper on all {n} servers with sellers' if wins else f'buying is cheaper on all {n} servers with sellers')
                costs += f'<li>{icon("box")}<span><b>Buy or craft</b> sells for about {kina(ask)} Kina; {verdict}</span></li>'
            if c.get('at'):
                rows = ''.join(f'<tr><td>{REGION.get(r, r)}</td><td>{kina(m)}</td><td>{kina(lo)}<span class="via">{e(ls)}</span></td>'
                               f'<td>{kina(hi)}<span class="via">{e(hs)}</span></td></tr>' for r, m, ls, lo, hs, hi in c['at'])
                regions = ('<h2 class="rcp-title">Cost by region <span class="muted">Kina each</span></h2>'
                           f'<table class="nums"><thead><tr><th>Region</th><th>Typical</th><th>Cheapest server</th><th>Dearest server</th></tr></thead><tbody>{rows}</tbody></table>')
        doc = (DIST / p['file']).read_text(encoding='utf8')
        doc = doc.replace('<!--typical-->', typical, 1).replace('<!--costfacts-->', costs, 1).replace('<!--regions-->', regions, 1).replace('<ul class="facts"></ul>', '')
        doc = doc.replace('<div class="itemcost"></div>\n', '')   # a material nobody sells
        if c or m:
            doc = doc.replace(f'content="{e(p["description"])}"', f'content="{e(p["description"])} Typical {"price" if m else "cost"}: about {kina(m[0] if m else c["cost"])} Kina."')
        (DIST / p['file']).write_text(doc, encoding='utf8')
        fp[p['path']] = hashlib.sha1((DIST / p['file']).read_bytes()).hexdigest()[:16]   # as build() does
    (DIST / 'pages.json').write_text(json.dumps(fp, separators=(',', ':')), encoding='utf8')
    print(f'figures of {f["day"]}: {len(f["items"])} items, {f["servers"]} servers')


def material_prices(data, keys):
    """{key: [median, servers, [[region, median, cheapest server, its price, dearest server, its price]]]}: each
    server's lowest market ask, from dist/prices/ (servers with no seller left out)."""
    from statistics import median
    names = {s[0]: (s[1], s[2]) for s in data['servers']}
    per = {}
    for path in (DIST / 'prices').glob('*.json'):
        j = json.loads(path.read_text(encoding='utf8'))
        if j.get('server') not in names:   # index.json
            continue
        for k in keys:
            v = j['prices'].get(str(k))
            if v and v[0]:
                per.setdefault(str(k), []).append((v[0], j['server']))
    out = {}
    order = list(REGION)
    for k, xs in per.items():
        at = []
        for reg in sorted({names[sid][1] for _, sid in xs}, key=lambda r: (order.index(r) if r in order else 99, r)):
            ys = sorted((v, names[sid][0]) for v, sid in xs if names[sid][1] == reg)
            at.append([reg, round(median(v for v, _ in ys)), ys[0][1], ys[0][0], ys[-1][1], ys[-1][0]])
        out[k] = [round(median(v for v, _ in xs)), len(xs), at]
    return out


POPULAR_DAYS, POPULAR_SHOWN = 3, 8   # the home page's "Popular": the most-opened items of the last 3 days


def popular():
    """The home page's "Popular" links: the items opened most over the last POPULAR_DAYS days (worker.js counts them
    in Workers Analytics Engine). Read once a day (UTC) through Cloudflare's SQL API with the CF_ANALYTICS_TOKEN and
    CF_ACCOUNT_ID environment variables, kept on the site as popular.json, written into the home page. Never fails
    the deploy; without a token or data, the home page has no Popular row."""
    import os, urllib.request, hashlib
    day = datetime.now(timezone.utc).date().isoformat()
    try:
        pp = json.loads(published('popular.json'))
    except Exception:
        pp = None
    if not pp or pp.get('day') != day:
        tok, acct = os.environ.get('CF_ANALYTICS_TOKEN'), os.environ.get('CF_ACCOUNT_ID')
        if not (tok and acct):
            print('popular: CF_ANALYTICS_TOKEN or CF_ACCOUNT_ID not set; keeping the last counts')
        else:
            sql = ('SELECT blob1 AS slug, SUM(_sample_interval) AS n FROM daeva_hits '
                   f"WHERE timestamp > NOW() - INTERVAL '{POPULAR_DAYS}' DAY GROUP BY slug ORDER BY n DESC LIMIT 100 FORMAT JSON")
            try:
                req = urllib.request.Request(f'https://api.cloudflare.com/client/v4/accounts/{acct}/analytics_engine/sql',
                                             data=sql.encode(), headers={'Authorization': f'Bearer {tok}', **UA})
                rows = json.loads(urllib.request.urlopen(req, timeout=30).read())['data']
                pp = {'day': day, 'days': POPULAR_DAYS, 'items': [[r['slug'], round(float(r['n']))] for r in rows]}
            except Exception as ex:
                print(f'popular: {ex}; keeping the last counts')
    if not pp:
        return
    (DIST / 'popular.json').write_text(json.dumps(pp, separators=(',', ':')), encoding='utf8')
    data = json.load(open(APP / 'data.json', encoding='utf8'))
    items = item_pages(data)
    twin = twins(data)   # an item's two faction versions count as one
    total, each = {}, {}
    for s, n in pp['items']:
        if s not in items or items[s].get('mat'):
            continue
        key = min(s, twin[s]) if twin.get(s) in items else s
        total[key] = total.get(key, 0) + n
        each[s] = each.get(s, 0) + n
    # shown: the version counted more (the page switches it to the visitor's faction), most opened first
    top = sorted(total, key=lambda k: -total[k])[:POPULAR_SHOWN]
    if len(top) < 3:   # too few counts yet to call anything popular
        return
    e = lambda s: html.escape(s, quote=True)
    def link(key):
        a = max([s for s in (key, twin.get(key)) if s in items], key=lambda s: each.get(s, 0))
        p = items[a]
        b = twin.get(a)
        extra = (f' data-f="{next(iter(p["races"]))}" data-twin="{items[b]["path"]}|{e(items[b]["name"])}|g-{e(items[b]["grade"])}"'
                 if b in items and len(p['races']) == 1 else '')
        return f'<a class="g-{e(p["grade"])}" href="{p["path"]}"{extra}>{e(p["name"])}</a>'
    trend = ('<svg class="ico" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" '
             'stroke-linecap="round" stroke-linejoin="round"><path d="M3 17l6-6 4 4 8-8M14 7h7v7"/></svg>')
    row = (f'<nav class="popular" aria-label="Popular items"><span class="lbl">{trend}Popular</span>'
           + ''.join(link(k) for k in top) + '</nav>')
    fp = json.loads((DIST / 'pages.json').read_text(encoding='utf8'))
    for p in PAGES.values():   # the calculator shows it in "specific items" mode
        f = DIST / p['file']
        f.write_text(f.read_text(encoding='utf8').replace('<!--popular-->', row, 1), encoding='utf8')
        fp[p['path']] = hashlib.sha1(f.read_bytes()).hexdigest()[:16]
    (DIST / 'pages.json').write_text(json.dumps(fp, separators=(',', ':')), encoding='utf8')
    print(f'popular of {pp["day"]}: {", ".join(top)}')


def prices():
    keys = set(json.load(open(APP / 'data.json', encoding='utf8'))['items'])
    out = DIST / 'prices'
    out.mkdir(parents=True, exist_ok=True)
    start = time.time()
    got_all, last_all, failed = {}, {}, []

    def last_of(sid):
        """The server's copy live on the site now, looked up once."""
        if sid not in last_all:
            try:
                last_all[sid] = json.loads(published(f'prices/{sid}.json'))
            except Exception:
                last_all[sid] = None
        return last_all[sid]

    def fetch(sid):
        """This server's prices into got_all, or False (its last published copy is kept if nothing better comes)."""
        last = last_of(sid)
        try:
            items = market(sid, keys, tries=3)   # an item without sellers has no price but keeps its last one
            # a half-empty answer (Aion2Market mid-update, say) would wipe out good prices: keep the last copy instead
            had = len(last['prices']) if last else 0
            if len(items) < SANE_SHARE * had:
                raise ValueError(f'only {len(items)} prices, the last run had {had}')
        except Exception as e:
            print(f'{sid}: {e}')
            return False
        captured = max((m['captured_at'] for m in items if m.get('captured_at')), default=None)
        got = {str(m['item_key']): [m['price'], m['listings'], m['last_price'], m['last_seen_at']] for m in items}
        # an item missing from this answer altogether keeps the last price we saw, shown as "last ask"
        for k, v in (last['prices'] if last else {}).items():
            if k in keys and k not in got and v[2] is not None:
                got[k] = [None, 0, v[2], v[3]]
        got_all[sid] = {'server': sid, 'fetched': now(), 'captured': captured, 'prices': got}
        return True

    order = [int(x) for x in sys.argv[2:]] or servers()   # server ids on the command line: just those
    for n, sid in enumerate(order):
        if time.time() - start > BUDGET:
            print(f'{sid}: out of time this hour')
            failed.append(sid)
            continue
        if n:
            time.sleep(GAP)
        if not fetch(sid):
            failed.append(sid)
    # second pass: Aion2Market turns some requests away with 503s, so try those servers once more, slower
    if failed and time.time() - start < RETRY_BUDGET:
        print(f'retrying {len(failed)} servers')
        time.sleep(RETRY_WAIT)
        for sid in list(failed):
            if time.time() - start > RETRY_BUDGET:
                break
            if fetch(sid):
                failed.remove(sid)
            time.sleep(RETRY_GAP)
    done, kept, caps = [], [], []
    for sid in order:
        data = got_all.get(sid) or last_of(sid)
        if not data:   # never published and not fetched now: leave it out
            continue
        (out / f'{sid}.json').write_text(json.dumps(data, separators=(',', ':')), encoding='utf8')
        done.append(sid); caps.append(data.get('captured'))
        if sid not in got_all:
            kept.append(sid)
    have_speeds = sorted(int(f.stem) for f in (DIST / 'speeds').glob('*.json'))
    # captured: Aion2Market's newest capture among all servers (the Worker's staleness alarm reads it)
    (out / 'index.json').write_text(json.dumps({'servers': done, 'speeds': have_speeds, 'fetched': now(), 'kept': kept,
                                                'captured': max(filter(None, caps), default=None)}), encoding='utf8')
    print(f'{len(done)} servers ({len(kept)} kept from the last run)')
    if not done:
        sys.exit('no prices fetched')


def due():
    """The fallback run is needed only when the live prices were fetched before Aion2Market's latest capture
    (about :07-:11 each hour), i.e. the timed run didn't happen this hour."""
    from datetime import timedelta
    try:
        fetched = datetime.fromisoformat(json.loads(published('prices/index.json'))['fetched'])
    except Exception:
        return
    capture = (datetime.now(timezone.utc) - timedelta(minutes=12)).replace(minute=12, second=0, microsecond=0)
    if fetched >= capture:
        sys.exit(f'live prices fetched {fetched:%H:%M}, after the {capture:%H:%M} capture: not needed')


def speeds():
    """Listings that disappeared per day over the last week (sales plus cancellations), crafted products only.
    Each day covers a seventh of the servers, so every server refreshes weekly; pass server ids to run those instead."""
    data = json.load(open(APP / 'data.json', encoding='utf8'))
    products = {str(r['p']) for r in data['recipes']} | {str(r['combo']['p']) for r in data['recipes'] if r['combo']}
    (SITE / 'speeds').mkdir(parents=True, exist_ok=True)
    todo = [int(x) for x in sys.argv[2:]] or [s for n, s in enumerate(servers()) if n % 7 == datetime.now(timezone.utc).toordinal() % 7]
    for sid in todo:
        listed = {str(m['item_key']) for m in market(sid, products)}
        v = {}
        for k in sorted(listed):
            time.sleep(SPEED_GAP)
            try:
                pts = get(f'{API}/items/{k}/prices?server={sid}')['points']
            except Exception:
                continue
            if len(pts) >= 24:
                drops = sum(max(0, a['listings'] - b['listings']) for a, b in zip(pts, pts[1:]))
                v[k] = round(drops / (len(pts) / 24), 2)
        (SITE / 'speeds' / f'{sid}.json').write_text(json.dumps({'at': now(), 'v': v}, separators=(',', ':'), sort_keys=True), encoding='utf8')
        print(f'{sid}: {len(v)} sale speeds')


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    {'build': build, 'prices': prices, 'speeds': speeds, 'due': due, 'figures': figures, 'popular': popular, 'changed': changed, 'indexnow': indexnow}.get(cmd, lambda: sys.exit(__doc__))()
