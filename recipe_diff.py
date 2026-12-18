"""What changed in app/data.json's recipes since the last commit (the daily recipe refresh, .github/workflows/recipes.yml).

  python recipe_diff.py [build.log]   # prints a short summary; exit 0 = changed, 1 = unchanged, 2 = looks broken (don't publish)

Recipes are compared by product name, faction and guaranteed or not, so new ids alone don't count as a change. A build
that lost more than a tenth of its recipes, success tables or supply requests is taken as a source having trouble, not as the game removing them.
The log's CONFLICT lines (manual recipe vs aion2hub, see build_data.py) are counted too.
"""
import json, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).parent


def index(d):
    name = lambda k: d['items'].get(str(k), [str(k)])[0]  # noqa: E731
    out = {}
    for r in d['recipes']:
        key = (name(r['p']), r['race'], bool(r.get('g')))
        out.setdefault(key, []).append(repr((r['ml'], r.get('tr'), r['y'], r['fee'], sorted((name(k), q) for k, q in r['c']),
                                             (name(r['combo']['p']), r['combo']['pct']) if r['combo'] else None)))
    return {k: sorted(v) for k, v in out.items()}


def main():
    old = json.loads(subprocess.run(['git', 'show', 'HEAD:app/data.json'], capture_output=True, text=True, encoding='utf8',
                                    check=True, cwd=ROOT).stdout)
    new = json.load(open(ROOT / 'app' / 'data.json', encoding='utf8'))
    conflicts = 0
    if len(sys.argv) > 1 and Path(sys.argv[1]).exists():
        conflicts = sum(line.startswith('CONFLICT') for line in open(sys.argv[1], encoding='utf8'))
    a, b = index(old), index(new)
    for what, n_old, n_new in [('recipes', len(a), len(b)), ('success tables', len(old['official']), len(new['official'])),
                               ('supply request groups', len(old['groups']), len(new['groups']))]:
        if n_new < 0.9 * n_old:
            print(f'only {n_new} {what}, {n_old} before: a source looks broken, not publishing')
            return 2
    added = sorted({k[0] for k in b.keys() - a.keys()})
    removed = sorted({k[0] for k in a.keys() - b.keys()})
    changed = sorted({k[0] for k in a.keys() & b.keys() if a[k] != b[k]})
    if not (added or removed or changed or conflicts):
        print('recipes unchanged')
        return 1
    show = lambda xs: ', '.join(xs[:8]) + (f' +{len(xs) - 8} more' if len(xs) > 8 else '')  # noqa: E731
    parts = [f'{len(added)} new ({show(added)})' if added else '', f'{len(removed)} removed ({show(removed)})' if removed else '',
             f'{len(changed)} changed ({show(changed)})' if changed else '', f'{conflicts} CONFLICT lines' if conflicts else '']
    print('Recipes from aion2hub: ' + '; '.join(p for p in parts if p))
    return 0


if __name__ == '__main__':
    sys.exit(main())
