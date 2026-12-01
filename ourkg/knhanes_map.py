"""Method D, step 1: candidate links from KNHANES ingredients to FDC foods.

    python3 ourkg/knhanes_map.py            # top 300 ingredients of KNHANES 2024 adults
    python3 ourkg/knhanes_map.py search apples raw    # find an fdc_id while reviewing
    KNHANES_MAP_N=500 python3 ourkg/knhanes_map.py

Plan: `PERSONALIZE.md` §4-D. KNHANES 24-hour recall (24RC) is recorded per
ingredient code (`N_FCODE`, about 2,300 codes). The 300 codes eaten most by weight
cover about 87% of all grams, so reviewing 300 links by hand is enough to rank
foods that Korean adults actually eat.

What this script does
---------------------
1. Rank ingredient codes by total grams eaten by adults (19+) in KNHANES 2024.
2. Give each code an English name. 2024 has `N_ENAME` for most codes; brand items
   (e.g. "맥주,카스맥주") borrow the name of the most eaten generic code with the
   same Korean head word ("맥주").
3. Find FDC candidates among Foundation and SR Legacy foods (ingredient-level, like
   24RC): text similarity of the English names (character and word TF-IDF), a
   bonus when the head noun matches, a penalty for extra head words ("Rice flour"
   for "Rice"), and a small penalty when energy per 100 g differs.
4. Write a **review sheet** `setup/knhanes_fdc_map.csv` with three candidates per
   code and a confidence label. A person fills `fdc_id` and `review`.

The review columns (`fdc_id`, `review`, `note`) are kept when the script is run
again, so manual work is never overwritten.

`review` values: `ok` (fdc_id is right), `changed` (fdc_id was edited by hand),
`no_match` (no FDC food is close enough, e.g. most kimchi, soju, gochujang),
empty = not reviewed yet. `draft_ok`, `draft_changed` and `draft_no_match` are
proposals written by an assistant for the top 100 rows; a person confirms each one
by removing the `draft_` prefix (or corrects it).

The sheet holds only ingredient-level totals, not person-level rows, so it can be
committed (KNHANES microdata itself cannot).
"""
import os
import re
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import outp, CACHE                             # noqa: E402

N_TOP = int(os.environ.get('KNHANES_MAP_N', 300))
YEAR = 2024
SHEET = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     'setup', 'knhanes_fdc_map.csv')
POOL_TYPES = ('foundation_food', 'sr_legacy_food')
N_CAND = 3
REVIEW_COLS = ('fdc_id', 'review', 'note')
# Words that mean the same food in KNHANES and FDC English.
SYNONYMS = {'yoghurt': 'yogurt', 'mandarin': 'tangerine', 'tangor': 'tangerine',
            'mungbean': 'mung bean', 'soymilk': 'soymilk', 'ramyeon': 'ramen',
            'chinese cabbage': 'cabbage chinese', 'welsh onion': 'onion welsh',
            'oriental melon': 'melon', 'red pepper': 'pepper red'}
# Leading words that are a category, not the food ("Beverages, coffee, ...").
CATEGORY_PREFIX = r'^(?:alcoholic beverages?|beverages?|carbonated beverage)\s*,?\s*'
# Score and energy rules for the confidence label.
HIGH_SCORE, MEDIUM_SCORE = 0.6, 0.4
ENERGY_OK = 1.5                         # FDC/KNHANES kcal ratio within 1/1.5 .. 1.5


def clean(s):
    """Lower-case English name without romanized Korean in parentheses."""
    s = re.sub(r'\([^)]*\)', ' ', str(s)).lower()
    for a, b in SYNONYMS.items():
        s = re.sub(rf'\b{a}\b', b, s)
    s = re.sub(r'[^a-z0-9, ]', ' ', s)
    return re.sub(r'\s+', ' ', s).replace(' ,', ',').strip()


def singular(w):
    """Crude English singular: berries -> berry, tomatoes -> tomato, peaches -> peach,
    apples -> apple. Words ending in ss stay."""
    if len(w) <= 3 or w.endswith('ss'):
        return w
    if w.endswith('ies'):
        return w[:-3] + 'y'
    if w.endswith('oes'):
        return w[:-2]
    if re.search(r'(?:s|x|z|ch|sh)es$', w):
        return w[:-2]
    return w[:-1] if w.endswith('s') else w


def head_words(name):
    """Words of the first comma token, singular, after a category prefix."""
    s = re.sub(CATEGORY_PREFIX, '', clean(name))
    return [singular(w) for w in s.split(',')[0].split()]


# ---------------------------------------------------------------- KNHANES side
def ingredients(year=YEAR):
    """Ingredient codes ranked by grams eaten by adults, with an English name."""
    pkl = os.path.join(CACHE, 'knhanes', f'hn{str(year)[-2:]}_24rc_small.pkl')
    if not os.path.exists(pkl):
        sys.exit(f'{pkl} not found. Build it from HN{str(year)[-2:]}_24RC (PERSONALIZE.md §2).')
    d = pd.read_pickle(pkl)
    d = d[d.age >= 19]
    g = d.groupby('N_FCODE').agg(kname=('N_FNAME', 'first'), ename=('N_ENAME', 'first'),
                                 grams=('NF_INTK', 'sum'), kcal=('NF_EN', 'sum'),
                                 people=('ID', 'nunique'))
    g = g.sort_values('grams', ascending=False)
    g['share_g'] = g.grams / g.grams.sum()
    g['cum_share_g'] = g.share_g.cumsum()
    g['kcal100'] = (g.kcal / g.grams * 100).where(g.grams > 0)
    khead = g.kname.astype(str).str.split(',').str[0].str.strip()
    generic = g[g.ename.notna()].assign(khead=khead).drop_duplicates('khead')
    by_head = generic.set_index('khead').ename
    miss = g.ename.isna()
    g['ename_source'] = np.where(miss, 'borrowed', 'knhanes')
    g.loc[miss, 'ename'] = khead[miss].map(by_head)
    g.loc[g.ename.isna(), 'ename_source'] = 'none'
    return g.reset_index()


# ---------------------------------------------------------------- matching
def candidates(queries, pool, k=N_CAND):
    """Top-k FDC candidates per query row (needs `ename`, `kcal100`)."""
    from sklearn.feature_extraction.text import TfidfVectorizer
    fn = pool.food_name.map(clean)
    qn = queries.ename.fillna('').map(clean)
    both = pd.concat([fn, qn])
    vc = TfidfVectorizer(analyzer='char_wb', ngram_range=(3, 4), sublinear_tf=True).fit(both)
    vw = TfidfVectorizer(analyzer='word', token_pattern=r'[a-z0-9]+', sublinear_tf=True,
                         preprocessor=lambda x: ' '.join(singular(w) for w in re.findall(r'[a-z0-9]+', x))
                         ).fit(both)
    S = (0.5 * (vc.transform(qn) @ vc.transform(fn).T).toarray()
         + 0.5 * (vw.transform(qn) @ vw.transform(fn).T).toarray())
    fheads = pool.food_name.map(head_words).tolist()
    fkcal = pool.kcal100.values
    out = []
    for i, r in enumerate(queries.itertuples()):
        if not isinstance(r.ename, str):
            out.append([])
            continue
        qh = head_words(r.ename)
        scored = []
        for j in np.argsort(-S[i])[:50]:
            fh = fheads[j]
            adj = 0.0
            if qh and fh:
                adj += 0.15 if fh[0] == qh[0] else 0.0
                adj -= 0.15 * len([w for w in fh if w not in qh])
            e = fkcal[j]
            adj -= (0.1 * min(abs(np.log((e + 5) / (r.kcal100 + 5))), 2)
                    if pd.notna(e) and pd.notna(r.kcal100) else 0.1)
            scored.append((S[i, j] + adj, j))
        scored.sort(reverse=True)
        out.append(scored[:k])
    return out


def confidence(score, kcal_fdc, kcal_kn):
    if pd.isna(score):
        return 'none'
    ratio = (kcal_fdc + 5) / (kcal_kn + 5) if pd.notna(kcal_fdc) and pd.notna(kcal_kn) else np.nan
    energy_ok = pd.notna(ratio) and 1 / ENERGY_OK <= ratio <= ENERGY_OK
    if score >= HIGH_SCORE and energy_ok:
        return 'high'
    if score >= MEDIUM_SCORE:
        return 'medium'
    return 'low'


def fdc_pool():
    foods = pd.read_csv(outp('foods.csv'))
    foods = foods[foods.data_type.isin(POOL_TYPES) & (foods.food_group != 'Baby Foods')].reset_index(drop=True)
    kcal = pd.read_csv(outp('food_form.csv'), index_col=0).energy_kcal
    return foods.assign(kcal100=foods.food_key.map(kcal))


def build(n=N_TOP, year=YEAR, path=SHEET):
    ing = ingredients(year).head(n).copy()
    pool = fdc_pool()
    print(f'[1/3] KNHANES {year}: top {len(ing)} ingredient codes cover '
          f'{ing.cum_share_g.iloc[-1]:.1%} of grams; FDC pool {len(pool):,} foods')
    cands = candidates(ing, pool)
    rows = []
    for r, cs in zip(ing.itertuples(), cands):
        row = {'rank': r.Index + 1, 'n_fcode': r.N_FCODE, 'kname': r.kname, 'ename': r.ename,
               'ename_source': r.ename_source, 'share_g': round(r.share_g, 5),
               'cum_share_g': round(r.cum_share_g, 4), 'people': r.people,
               'kcal100': round(r.kcal100, 1) if pd.notna(r.kcal100) else np.nan}
        for c in range(N_CAND):
            if c < len(cs):
                sc, j = cs[c]
                f = pool.iloc[j]
                row |= {f'cand{c+1}_fdc_id': f.fdc_id, f'cand{c+1}_name': f.food_name,
                        f'cand{c+1}_kcal100': f.kcal100, f'cand{c+1}_score': round(sc, 3)}
            else:
                row |= {f'cand{c+1}_fdc_id': np.nan, f'cand{c+1}_name': np.nan,
                        f'cand{c+1}_kcal100': np.nan, f'cand{c+1}_score': np.nan}
        row['confidence'] = confidence(row['cand1_score'], row['cand1_kcal100'], row['kcal100'])
        row['fdc_id'] = row['cand1_fdc_id'] if row['confidence'] == 'high' else np.nan
        row['review'], row['note'] = np.nan, np.nan
        rows.append(row)
    t = pd.DataFrame(rows)
    t = keep_review(t, path)
    t.to_csv(path, index=False, encoding='utf-8-sig')        # utf-8-sig: opens in Excel
    print('[2/3] confidence:', t.confidence.value_counts().to_dict())
    print('      reviewed:', int(t.review.notna().sum()), 'of', len(t))
    print(f'[3/3] wrote {os.path.relpath(path)}')
    return t


def keep_review(new, path):
    """Copy `REVIEW_COLS` from an existing sheet for codes it already reviewed."""
    if not os.path.exists(path):
        return new
    old = pd.read_csv(path, dtype={'n_fcode': str}).set_index('n_fcode')
    done = old[old.review.notna()]
    new = new.astype({'review': object, 'note': object})     # empty columns are float NaN
    for c in REVIEW_COLS:
        m = new.n_fcode.isin(done.index)
        new.loc[m, c] = new.loc[m, 'n_fcode'].map(done[c])
    return new


def search(words, n=15):
    """Print FDC foods whose name contains every word, to fill `fdc_id` by hand."""
    pool = fdc_pool()
    name = pool.food_name.str.lower()
    m = pd.Series(True, index=pool.index)
    for w in words:
        m &= name.str.contains(re.escape(w.lower()), regex=True)
    hit = pool[m].head(n)
    for r in hit.itertuples():
        kcal = f'{r.kcal100:.0f}' if pd.notna(r.kcal100) else '?'
        print(f'{r.fdc_id:>8}  {kcal:>4} kcal/100g  {r.food_name}')
    print(f'{int(m.sum())} match(es)')


if __name__ == '__main__':
    if sys.argv[1:2] == ['search']:
        search(sys.argv[2:])
    else:
        build()
