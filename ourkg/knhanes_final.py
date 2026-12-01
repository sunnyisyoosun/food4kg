"""The final personalized recommender: every part in one pipeline, with one default
setting, and an ablation that shows what each part adds.

    python3 ourkg/knhanes_final.py

Default setting (`DEFAULT`)
---------------------------
  weights     KNHANES E (nutrient weights estimated on KNHANES 2022)
  bonus       familiarity bonus with lambda = 2 (`personalize.familiarity_bonus`)
  CF mix      beta = 0.25 (`knhanes_cf`): final rank = beta * pct(CF) + (1 - beta) * pct(score)
  diversity   one food per name stem, at most 3 per food group (`personalize.diversify`)

For one person:
  1. needs: nutrient gaps and excess against the 2025 KDRI, health flags from exam values
  2. safety filter (method C): drop foods that break the person's limits or a KDRI UL
  3. nutrition score (method A) with KNHANES E; only foods with a positive score stay
  4. familiarity bonus, then the CF mix (CF score 0 for foods outside the Korean pool)
  5. diversity rule -> Top-10

Evaluation
----------
Every 2024 adult with at least `knhanes_cf.MIN_ITEMS` Korean-pool foods on the
recall day. As in `knhanes_cf`, 20% of those foods are hidden: CF sees only the rest,
and the visible foods are not recommended back. Four settings are compared on the
same people and the same split:

  nutrition only    lambda 0, beta 0
  + familiarity     lambda 2, beta 0
  + CF              lambda 0, beta 0.25
  final (default)   lambda 2, beta 0.25

Measures: nutrients below target after the Top-3 (benefit), limit violations
(safety), distinct lists and the most frequent food (personalization), share of
Korean-pool foods and their familiarity (realism), recall@10 of the hidden foods
(acceptability). Output: `personalize_final.csv`, `personalize_final_foods.csv`
(aggregates only).
"""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import outp                                    # noqa: E402
import knhanes_cf as CF                                    # noqa: E402
import personalize as P                                    # noqa: E402

DEFAULT = {'e_source': 'knhanes', 'lam': 2.0, 'beta': 0.25}
SETTINGS = {
    'nutrition only': (0.0, 0.0),
    '+ familiarity': (2.0, 0.0),
    '+ CF': (0.0, 0.25),
    'final (default)': (DEFAULT['lam'], DEFAULT['beta']),
}


def final_rank(score_s, familiarity, cf_s, lam, beta):
    """Steps 4 of the pipeline: familiarity bonus, then the CF mix by percentile rank.
    `score_s` holds only allowed foods with a positive score; `cf_s` may miss foods
    (outside the Korean pool), which count as CF 0."""
    b = P.familiarity_bonus(score_s, familiarity, lam)
    if beta == 0:
        return b.sort_values(ascending=False, kind='stable')
    cf = cf_s.reindex(b.index).fillna(0.0)
    mix = beta * CF.pct_rank(cf) + (1 - beta) * CF.pct_rank(b)
    return mix.sort_values(ascending=False, kind='stable')


def run():
    foods, per_serving = P.food_table()
    fam_tr, eaten_tr = P.korean_foods(foods, CF.TRAIN)
    familiarity, eaten_te = P.korean_foods(foods, CF.TEST)
    items = sorted(set(fam_tr.index) | set(familiarity.index))
    idx = {k: j for j, k in enumerate(items)}
    S = CF.cosine(CF.eaten_matrix(eaten_tr, items))          # CF alone (alpha = 1)
    korean = set(familiarity.index)

    people = P.real_people(CF.TEST).set_index('ID')
    w = P.e_weights(DEFAULT['e_source'], per_serving.columns)
    kd = P._kdris().dropna(subset=['kegg']).drop_duplicates('knhanes_var')
    kegg_of = dict(zip(kd.knhanes_var, kd.kegg))
    nut = [v for v in people.columns if v in kegg_of]

    rng = np.random.default_rng(CF.SEED)
    test = {pid: CF.split(f, rng) for pid, f in eaten_te.items()
            if len(f) >= CF.MIN_ITEMS and pid in people.index}
    print(f'[1/3] foods {len(foods):,}; Korean pool {len(korean)}; test adults {len(test):,}')

    tops = {name: {} for name in SETTINGS}
    acc = {name: {'rec': [], 'after': [], 'viol': 0} for name in SETTINGS}
    before_all = []
    for pid, (vis, hid) in test.items():
        p = people.loc[pid]
        intake = p[nut]
        gap, excess, target, upper = P.person_needs(intake, p.sex, p.age)
        room = P.ul_room(p, p.sex, p.age)
        ok = P.allowed(per_serving, p.cond, target, upper, room)
        sc = P.score(per_serving[ok], gap, excess, target, upper, w)
        sc = sc[(sc > 0) & ~sc.index.isin(vis)]
        cand_items = [f for f in sc.index if f in idx]
        cf_s = pd.Series(S[np.ix_([idx[f] for f in cand_items], [idx[f] for f in vis])].sum(axis=1)
                         if cand_items and vis else 0.0, index=cand_items, dtype=float)
        intake_kegg = pd.Series({kegg_of[v]: x for v, x in intake.items()})
        for name, (lam, beta) in SETTINGS.items():
            order = final_rank(sc, familiarity, cf_s, lam, beta)
            top = P.diversify(order.index[:P.DIVERSIFY_POOL], foods.stem, foods.food_group)
            tops[name][pid] = top
            before, after = P.gap_after(per_serving, top, intake_kegg, target)
            acc[name]['after'].append(after)
            acc[name]['rec'].append(CF.recall_ndcg(top, hid)[0])
            acc[name]['viol'] += int((~P.allowed(per_serving.loc[top], p.cond, target, upper, room)).sum())
        before_all.append(before)

    rows, food_rows = [], []
    for name, (lam, beta) in SETTINGS.items():
        lists = list(tops[name].values())
        freq = pd.Series([f for t in lists for f in t]).value_counts()
        rows.append({
            'setting': name, 'lambda': lam, 'beta_cf': beta, 'e_source': DEFAULT['e_source'],
            'users': len(lists),
            'below_target_before_median': float(np.median(before_all)),
            'below_target_after_top3_median': float(np.median(acc[name]['after'])),
            'below_target_after_top3_mean': float(np.mean(acc[name]['after'])),
            'constraint_violations': acc[name]['viol'],
            'distinct_top10': len({tuple(sorted(t)) for t in lists}),
            'top_food_share': float(freq.iloc[0] / len(lists)),
            'food_groups_per_list_median': float(np.median([foods.loc[t, 'food_group'].nunique() for t in lists])),
            'korean_food_share': float(np.mean([np.mean([f in korean for f in t]) for t in lists if t])),
            'familiar_share_mean': float(np.mean([familiarity.reindex(t).fillna(0).mean() for t in lists if t])),
            'recall_at_10_hidden': float(np.mean(acc[name]['rec'])),
            'short_lists': int(sum(len(t) < CF.K for t in lists)),
        })
        for k, c in freq.head(15).items():
            food_rows.append({'setting': name, 'food_name': foods.loc[k, 'food_name'],
                              'food_group': foods.loc[k, 'food_group'],
                              'serving_g': round(float(foods.loc[k, 'serving_g']), 1),
                              'share_of_people': c / len(lists), 'korean_pool': k in korean})
    t = pd.DataFrame(rows)
    t.to_csv(outp('personalize_final.csv'), index=False)
    f = pd.DataFrame(food_rows)
    f.to_csv(outp('personalize_final_foods.csv'), index=False)
    print('[2/3] four settings on the same people and split')
    print(t.to_string(index=False))
    print('[3/3] most often recommended foods, final setting')
    print(f[f.setting == 'final (default)'].to_string(index=False))
    return t, f


if __name__ == '__main__':
    run()
