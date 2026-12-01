"""Method D: item-item collaborative filtering on KNHANES recall days, and a hybrid
with the nutrition score of method A.

    python3 ourkg/knhanes_cf.py

Plan: `PERSONALIZE.md` §4-D. A 24-hour recall is implicit feedback: the
(person × food) matrix of what each adult ate that day. Foods are the Korean pool
of `personalize.korean_foods` (FDC foods linked from the reviewed KNHANES
ingredient map), so CF and the nutrition score rank the same items.

Similarities (item × item, diagonal 0)
--------------------------------------
  S_cf   cosine of the 2022 (person × food) eaten/not-eaten matrix (co-occurrence)
  S_kg   cosine of the foods' compound profiles in our KG (log1p of the amount per
         100 g of every KEGG compound in `food_compound_long.csv`)
  S(a)   a · S_cf + (1 - a) · S_kg, a in `ALPHAS`

A person's CF score for food i is the sum of S(i, j) over the foods j the person
ate. Popularity (share of 2022 adults who ate the food) is the baseline.
Each method is scored twice: on all pool foods, and without staples (foods eaten
by more than `STAPLE_SHARE` of 2022 adults), where popularity has less to go on.

Evaluation (no person is in both years)
---------------------------------------
Train on 2022 adults, test on 2024 adults with at least `MIN_ITEMS` pool foods.
For each test person, `HIDE_SHARE` of the foods eaten that day are hidden; the
rest is what the model sees. Rank every unseen food and score recall@10 and
NDCG@10 of the hidden foods. This measures whether a method suggests foods that
this kind of person really eats (acceptability), not whether the food is healthy.

Hybrid (§5 step 4)
------------------
For the same test people, the candidate list is the pool minus the visible foods,
minus foods that break the person's limits (method C). Rank by

  beta · pct(CF score) + (1 - beta) · pct(nutrition score)

(percentile ranks inside the candidate list; nutrition score = method A with
KNHANES E). For each beta: recall@10 of the hidden foods (acceptability) and the
number of KDRI nutrients still below target after the Top-3 (benefit).

Outputs (aggregates only): `personalize_cf_eval.csv`, `personalize_cf_hybrid.csv`.
"""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import outp                                    # noqa: E402
import personalize as P                                    # noqa: E402

TRAIN, TEST = 2022, 2024
K = 10
MIN_ITEMS = 5
HIDE_SHARE = 0.2
ALPHAS = (0.0, 0.25, 0.5, 0.75, 1.0)
BETAS = (0.0, 0.25, 0.5, 0.75, 1.0)
SEED = 0
# Foods eaten by more than this share of 2022 adults (garlic, salt, onions, sesame
# oil, kimchi, ...) are staples: everyone eats them, so popularity alone predicts
# them. The second evaluation drops them from both the candidates and the hidden
# foods, to see whether a method adds anything beyond popularity.
STAPLE_SHARE = 0.3


# ---------------------------------------------------------------- similarities
def cosine(M):
    """Cosine similarity between the columns of M, diagonal set to 0."""
    M = np.asarray(M, dtype=float)
    norm = np.linalg.norm(M, axis=0)
    norm[norm == 0] = 1.0
    S = (M.T @ M) / np.outer(norm, norm)
    np.fill_diagonal(S, 0.0)
    return S


def eaten_matrix(eaten, items):
    """Binary (person × item) matrix from {person: set(items)}."""
    col = {k: j for j, k in enumerate(items)}
    X = np.zeros((len(eaten), len(items)))
    for r, foods in enumerate(eaten.values()):
        for f in foods:
            if f in col:
                X[r, col[f]] = 1.0
    return X


def kg_profiles(items):
    """(compound × item) matrix of log1p amounts per 100 g from our KG."""
    long = pd.read_csv(outp('food_compound_long.csv'))
    long = long[long.food_key.isin(items)]
    F = long.pivot_table(index='kegg', columns='food_key', values='amount_g', fill_value=0.0)
    return np.log1p(F.reindex(columns=items).fillna(0.0).values * 1e3)   # g -> mg scale


# ---------------------------------------------------------------- ranking metrics
def recall_ndcg(ranked, hidden, k=K):
    """recall@k and NDCG@k of a ranked list against a set of hidden items."""
    top = ranked[:k]
    hits = [1.0 if f in hidden else 0.0 for f in top]
    recall = sum(hits) / min(len(hidden), k)
    dcg = sum(h / np.log2(r + 2) for r, h in enumerate(hits))
    idcg = sum(1.0 / np.log2(r + 2) for r in range(min(len(hidden), k)))
    return recall, dcg / idcg


def split(foods, rng, share=HIDE_SHARE):
    """Hide `share` of a person's foods (at least one); return (visible, hidden)."""
    foods = sorted(foods)
    n = max(1, int(round(share * len(foods))))
    hidden = set(rng.choice(foods, n, replace=False))
    return [f for f in foods if f not in hidden], hidden


def pct_rank(s):
    """Percentile rank in (0, 1]; ties share the average rank."""
    return s.rank(pct=True, method='average')


# ---------------------------------------------------------------- run
def run():
    foods, per_serving = P.food_table()
    fam_tr, eaten_tr = P.korean_foods(foods, TRAIN)
    fam_te, eaten_te = P.korean_foods(foods, TEST)
    items = sorted(set(fam_tr.index) | set(fam_te.index))
    idx = {k: j for j, k in enumerate(items)}
    X = eaten_matrix(eaten_tr, items)
    S_cf, S_kg = cosine(X), cosine(kg_profiles(items))
    pop = pd.Series(X.mean(axis=0), index=items)
    print(f'[1/3] items {len(items)}; train {TRAIN} adults {X.shape[0]:,}; '
          f'test {TEST} adults {len(eaten_te):,}')

    rng = np.random.default_rng(SEED)
    test = {pid: split(f, rng) for pid, f in eaten_te.items() if len(f) >= MIN_ITEMS}
    rows = []
    staples = set(pop[pop > STAPLE_SHARE].index)
    methods = {'popularity': None} | {f'cf_kg_a{a:g}': a for a in ALPHAS}
    for pool_name, drop in (('all', set()), ('no_staples', staples)):
        for name, a in methods.items():
            S = None if a is None else a * S_cf + (1 - a) * S_kg
            rec, nd = [], []
            for vis, hid in test.values():
                hid = hid - drop
                if not hid:
                    continue
                cand = [f for f in items if f not in vis and f not in drop]
                if a is None:
                    sc = pop[cand]
                else:
                    sc = pd.Series(S[np.ix_([idx[f] for f in cand], [idx[f] for f in vis])].sum(axis=1),
                                   index=cand)
                r, n = recall_ndcg(list(sc.sort_values(ascending=False, kind='stable').index), hid)
                rec.append(r)
                nd.append(n)
            rows.append({'items': pool_name, 'n_items': len(items) - len(drop), 'method': name,
                         'alpha_cf': a, 'users': len(rec),
                         'recall_at_10': float(np.mean(rec)), 'ndcg_at_10': float(np.mean(nd))})
    ev = pd.DataFrame(rows)
    ev.to_csv(outp('personalize_cf_eval.csv'), index=False)
    print('[2/3] hide 20% of each 2024 recall day, rank the rest')
    print(ev.to_string(index=False))

    print(f'      staples (eaten by >{STAPLE_SHARE:.0%} of {TRAIN} adults): {len(staples)}')
    best = ev[(ev['items'] == 'all') & (ev.method != 'popularity')].sort_values('ndcg_at_10').iloc[-1]
    a = float(best.alpha_cf)
    S = a * S_cf + (1 - a) * S_kg
    hy = hybrid(foods, per_serving, items, idx, S, test)
    hy.insert(0, 'alpha_cf', a)
    hy.to_csv(outp('personalize_cf_hybrid.csv'), index=False)
    print(f'[3/3] hybrid with the nutrition score (KNHANES E), CF alpha = {a:g}')
    print(hy.to_string(index=False))
    return ev, hy


def hybrid(foods, per_serving, items, idx, S, test):
    """beta · pct(CF) + (1 - beta) · pct(nutrition) on the same hidden-food split."""
    people = P.real_people(TEST).set_index('ID')
    w = P.e_weights('knhanes', per_serving.columns)
    kd = P._kdris().dropna(subset=['kegg']).drop_duplicates('knhanes_var')
    kegg_of = dict(zip(kd.knhanes_var, kd.kegg))
    nut = [v for v in people.columns if v in kegg_of]
    ps = per_serving.loc[items]
    acc = {b: {'rec': [], 'after': [], 'viol': 0} for b in BETAS}
    before_all = []
    for pid, (vis, hid) in test.items():
        if pid not in people.index:
            continue
        p = people.loc[pid]
        intake = p[nut]
        gap, excess, target, upper = P.person_needs(intake, p.sex, p.age)
        room = P.ul_room(p, p.sex, p.age)
        cand = [f for f in items if f not in vis]
        ok = P.allowed(ps.loc[cand], p.cond, target, upper, room)
        cand = [f for f in cand if ok[f]]
        if not cand:
            continue
        nutr = P.score(ps.loc[cand], gap, excess, target, upper, w)
        cf = pd.Series(S[np.ix_([idx[f] for f in cand], [idx[f] for f in vis])].sum(axis=1), index=cand)
        intake_kegg = pd.Series({kegg_of[v]: x for v, x in intake.items()})
        before = None
        for b in BETAS:
            final = b * pct_rank(cf) + (1 - b) * pct_rank(nutr)
            top = list(final.sort_values(ascending=False, kind='stable').index[:K])
            acc[b]['rec'].append(recall_ndcg(top, hid)[0])
            before, after = P.gap_after(per_serving, top, intake_kegg, target)
            acc[b]['after'].append(after)
            acc[b]['viol'] += int((~P.allowed(ps.loc[top], p.cond, target, upper, room)).sum())
        before_all.append(before)
    return pd.DataFrame([{'beta_cf': b, 'users': len(acc[b]['rec']),
                          'recall_at_10': float(np.mean(acc[b]['rec'])),
                          'below_target_before_median': float(np.median(before_all)),
                          'below_target_after_top3_median': float(np.median(acc[b]['after'])),
                          'below_target_after_top3_mean': float(np.mean(acc[b]['after'])),
                          'constraint_violations': acc[b]['viol']} for b in BETAS])


if __name__ == '__main__':
    run()
