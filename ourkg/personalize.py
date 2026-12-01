"""Personalized food recommendation: methods A (gap × E) and C (health constraints).

    python3 ourkg/personalize.py                 # 5 virtual profiles, every E source
    python3 ourkg/personalize.py real            # every KNHANES 2024 adult, aggregates only
    PERSONALIZE_E=knhanes python3 ourkg/personalize.py

Plan: `PERSONALIZE.md` §4–§7. This is the **virtual-profile gate** of §7: if the
five profiles do not get different lists here, real KNHANES data is not used yet.

How a food is scored for one person
-----------------------------------
Personal data stays in **nutrient/compound space** (§1). For each nutrient with a
2025 KDRI value (`setup/kdris.csv`):

  gap[n]    = clip((target - intake) / target, 0, 1)      how much is missing
  excess[m] = clip((intake - upper) / upper, 0, 1)        how far over a limit
  cover[f,n] = min(amount per serving / target, 1)        one serving's share

  score(f) = Σ_n cover[f,n] · gap[n] · w[n]  -  Σ_m min(amount[f,m] / upper[m], 1) · excess[m]

`w[n]` comes from an E source (`E_SOURCES`). **Equal weights are always run as a
control** (PERSONALIZE.md §10: KNHANES E is all positive, so it may add nothing).

Amounts are **per serving**, not per 100 g (§3 (2)): FDC food_portion median,
filled with the food-group median (`serving_grams`), then cut to an energy cap
(`cap_by_energy`) because FDC portions are often "1 cup". Capping `cover` at 1
stops one fortified food from dominating; `FORTIFIED` drops such products anyway.

Method C removes foods that break a person's health limits before ranking (§4-C).
Limits use KDRI values and our own per-serving shares (`SERVING_SHARE`), not KG
inference (§18). For everyone, one serving may not push intake over a KDRI UL
(`ul_room`).

The Top-K is taken greedily with a diversity rule (`diversify`): one food per name
stem, at most `MAX_PER_GROUP` per food group.
"""
import functools
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import outp, depression_e                      # noqa: E402
import knhanes                                             # noqa: E402

TOP_K = 10
CURATED = ('foundation_food', 'sr_legacy_food', 'survey_fndds_food')
# FDC amounts are in grams (build.py UNIT_MODE). KDRI units per gram:
UNIT_PER_G = {'mg': 1e3, 'mg_NE': 1e3, 'ug': 1e6, 'ug_DFE': 1e6, 'g': 1.0}
SUGARS = ('C00089', 'C00031', 'C00095')        # sucrose, glucose, fructose
RETINOL = 'C00473'
# Baby food is not for adults. American Indian/Alaska Native foods (caribou, wild
# rose hips, ...) are regional foods a Korean user cannot buy; they won Top-10
# places once servings were capped.
EXCLUDED_GROUPS = ('Baby Foods', 'American Indian/Alaska Native Foods')
# Tolerable upper levels (UL) that apply to food. The KDRI vitamin A UL is for
# preformed vitamin A (retinol), so it is checked against retinol. Niacin and folate
# ULs refer to supplement or fortified forms and are not used.
UL_FROM_FOOD = ('N_VA_RAE', 'N_VITD', 'N_VITC', 'N_CA', 'N_PHOS', 'N_FE', 'N_ZN')
# Method C: one serving may use at most this share of a daily limit.
SERVING_SHARE = 0.25
E_SOURCES = ('equal', 'knhanes', 'nhanes', 'promenda')
# A portion larger than this is a package or a whole animal ("1 turkey"), not one
# serving. The first run put whole turkeys and pork shoulders on top because the
# FDC median included such portions.
MAX_PORTION_G = 500
# Foods that are not eaten in this form. `toperr.POWDER` covers powders and
# supplements; the first run also surfaced dry raw legumes (eaten cooked),
# defatted meals, fortified "formulated bars" and frozen concentrates; the second
# run surfaced flours, cornmeal and fish oil, which are ingredients or supplements.
NOT_AS_EATEN = (r'mature seeds, raw|meal, defatted|formulated bar|'
                r'not reconstituted|frozen concentrate|, dry(?:,|$)|dehydrated|'
                r', crude\b|juice concentrate|\buncooked\b|^Rice, .*\braw\b|^Lentils, .*\braw\b|'
                r'^(?:Soy )?flour\b|\bflour, |\w+seed flour|\bdefatted\b|meat extender|'
                r'^Barley, .*\braw\b|'
                r'^(?:Cornmeal|Fish oil|Leavening|Yeast extract)\b')
# Fortified products. Their vitamin and mineral amounts are added by the maker, so
# they fill every gap at once and push whole foods out (second run: enriched
# ready-to-eat cereal, fortified peanut butter, protein drinks in most Top-10s).
# Cold breakfast cereals are dropped as a group because most are fortified even
# when the name does not say so; cooked cereals ("Cereals, oats, ...") stay.
# "unfortified" and "without added vitamin ..." must not match.
FORTIFIED = (r'(?<!un)fortified|vitamins? and minerals?|(?<!out) added (?:vitamin|calcium|nutrient)|'
             r'nutrition(?:al)? (?:shake|drink|bar)|meal replacement|protein (?:drink|shake)|'
             r'Muscle Milk|\bBoost\b|\bEnsure\b|\bGlucerna\b|SLIM-FAST|energy drink|'
             r'^Cereals ready-to-eat|^Cereal, ')


# A serving may carry at most this many kcal. FDC portions are often "1 cup", which
# for dense foods is far more than one eats (1 cup of peanuts = 145 g = 820 kcal;
# 1 cup of dried radish = 116 g, several cups once soaked). 200 kcal is 10% of a
# 2,000 kcal day; vegetables get 100 kcal so dried vegetables and seaweed are
# scored near an eaten amount. Both numbers are our choice, not a guideline.
ENERGY_CAP_KCAL = 200.0
ENERGY_CAP_BY_GROUP = {'Vegetables and Vegetable Products': 100.0}
# Diversity rule for the Top-K: at most one food per name stem ("Soybeans, ...",
# "Fish, salmon, ...") and at most MAX_PER_GROUP foods per FDC food group.
MAX_PER_GROUP = 3
GENERIC_STEMS = {'fish', 'seeds', 'nuts', 'beverages', 'spices', 'cheese', 'fast foods',
                 'lamb', 'veal', 'beef', 'pork', 'chicken', 'turkey', 'game meat',
                 'mollusks', 'crustaceans', 'cereals', 'babyfood', 'restaurant'}
DIVERSIFY_POOL = 300


def cap_by_energy(grams, kcal_per_100g, groups):
    """Shrink servings that carry more than the energy cap of their food group.
    Foods without an energy value keep their portion."""
    cap = pd.Series(groups, index=grams.index).map(ENERGY_CAP_BY_GROUP).fillna(ENERGY_CAP_KCAL)
    kcal = pd.Series(kcal_per_100g, index=grams.index)
    limit = (cap / kcal * 100).where(kcal > 0)
    return grams.where(limit.isna() | (grams <= limit), limit)


ORGAN_MEAT = r'\bliver\b|giblets|variety meats|\bkidneys?\b|\bheart\b'


def name_stem(name):
    """First comma token of an FDC name; two tokens when the first is generic.
    All organ meats share one stem, so a list holds at most one liver."""
    import re
    if re.search(ORGAN_MEAT, str(name), re.I):
        return 'organ meat'
    parts = [t.strip().lower() for t in str(name).split(',')]
    return ', '.join(parts[:2]) if parts[0] in GENERIC_STEMS and len(parts) > 1 else parts[0]


def diversify(order, stems, groups, k=None, max_per_group=MAX_PER_GROUP):
    """Greedy Top-K from foods sorted by score, skipping repeated stems and
    full food groups. Falls back to the plain order if the rule leaves fewer than k."""
    k = k or TOP_K
    out, seen, per_group = [], set(), {}
    for f in order:
        st, g = stems[f], groups[f]
        if st in seen or per_group.get(g, 0) >= max_per_group:
            continue
        out.append(f)
        seen.add(st)
        per_group[g] = per_group.get(g, 0) + 1
        if len(out) == k:
            return out
    return out + [f for f in order if f not in out][:k - len(out)]


def serving_grams(foods):
    """Median portion per food from FDC food_portion, ignoring portions over
    `MAX_PORTION_G`. Missing values get the food-group median, then the overall median."""
    from common import CACHE
    d = os.path.join(CACHE, 'fdc_portion')
    files = [os.path.join(d, f) for f in ('survey.csv', 'sr_legacy.csv')
             if os.path.exists(os.path.join(d, f))]
    if not files:
        sys.exit('ourkg/cache/fdc_portion/ is empty. Extract food_portion.csv from the '
                 'FDC survey and full zips (DATA.md §1).')
    fp = pd.concat([pd.read_csv(f, dtype=str) for f in files])
    fp['g'] = pd.to_numeric(fp.gram_weight, errors='coerce')
    med = fp[(fp.g > 0) & (fp.g <= MAX_PORTION_G)].groupby('fdc_id').g.median()
    s = foods.fdc_id.astype(str).map(med)
    s = s.fillna(s.groupby(foods.food_group).transform('median'))
    return s.fillna(s.median())


# ---------------------------------------------------------------- foods
def food_table():
    """Curated foods × nutrients per serving, in KDRI units. Also returns grams."""
    import toperr
    long = pd.read_csv(outp('food_compound_long.csv'))
    foods = pd.read_csv(outp('foods.csv')).set_index('food_key')
    foods = foods[foods.data_type.isin(CURATED) & ~foods.food_group.isin(EXCLUDED_GROUPS)]
    name = foods.food_name.astype(str)
    foods = foods[~name.str.contains(toperr.POWDER, case=False, regex=True)
                  & ~name.str.contains(NOT_AS_EATEN, case=False, regex=True)
                  & ~name.str.contains(FORTIFIED, case=False, regex=True)]
    kd = knhanes.kdris().dropna(subset=['kegg']).drop_duplicates('kegg')
    unit = dict(zip(kd.kegg, kd.unit))
    unit['C00187'] = 'mg'                                   # cholesterol limit is mg/day
    unit[RETINOL] = 'ug'                                    # preformed vitamin A, for the UL
    keep = list(unit) + list(SUGARS)
    F = (long[long.food_key.isin(foods.index) & long.kegg.isin(keep)]
         .pivot_table(index='food_key', columns='kegg', values='amount_g', fill_value=0.0)
         .reindex(index=foods.index, columns=keep).fillna(0.0))
    kcal = pd.read_csv(outp('food_form.csv'), index_col=0).energy_kcal.reindex(foods.index)
    portion = serving_grams(foods)
    grams = cap_by_energy(portion, kcal.values, foods.food_group.values).values
    foods = foods.assign(portion_g=portion.values, stem=foods.food_name.map(name_stem))
    per_serving = F.mul(grams / 100.0, axis=0)
    for k, u in unit.items():
        per_serving[k] *= UNIT_PER_G[u]
    per_serving['sugars_g'] = per_serving[list(SUGARS)].sum(axis=1)
    return foods.assign(serving_g=grams), per_serving.drop(columns=list(SUGARS))


# ---------------------------------------------------------------- people
def egfr(creatinine, age, female):
    """CKD-EPI 2021 (race-free) eGFR, mL/min/1.73m²."""
    k, a = (0.7, -0.241) if female else (0.9, -0.302)
    r = creatinine / k
    return 142 * min(r, 1) ** a * max(r, 1) ** -1.2 * 0.9938 ** age * (1.012 if female else 1)


def conditions(row):
    """Health flags from KNHANES exam values. Missing values give no flag."""
    def gt(v, t):
        return pd.notna(v) and v >= t
    flags = set()
    if gt(row.get('HE_sbp'), 140) or gt(row.get('HE_dbp'), 90):
        flags.add('hypertension')
    if gt(row.get('HE_glu'), 126) or gt(row.get('HE_HbA1c'), 6.5):
        flags.add('diabetes')
    if gt(row.get('HE_chol'), 240) or gt(row.get('HE_TG'), 200):
        flags.add('dyslipidemia')
    cr = row.get('HE_crea')
    if pd.notna(cr) and cr > 0 and egfr(cr, row['age'], row['sex'] == 2) < 60:
        flags.add('ckd')
    return flags


def virtual_profiles(year=2024):
    """Five §7 profiles built from KNHANES medians of the matching sex/age group.

    Only intakes are changed by a factor; flags are set directly. These are test
    cases for the method, not real people.
    """
    d = knhanes.load(year)
    d = d[(d.age >= 19) & (d.N_EN > 0)]
    nut = [v for v in knhanes.kdris().knhanes_var.unique()] + ['N_CHOL', 'N_RETIN']
    spec = [
        ('healthy_young_man', 1, 25, {}, set()),
        ('hypertensive_middle_man', 1, 52, {'N_NA': 1.6, 'N_K': 0.7}, {'hypertension'}),
        ('diabetic_depressed_older_woman', 2, 70, {'*': 0.8, 'N_FOLATE': 0.6, 'N_VITC': 0.6},
         {'diabetes'}),
        ('underweight_young_woman', 2, 22, {'*': 0.6}, set()),
        ('ckd_older_man', 1, 68, {}, {'ckd'}),
    ]
    out = []
    for name, sex, age, mult, flags in spec:
        lo, hi = (age // 10) * 10 - 5, (age // 10) * 10 + 5
        g = d[(d.sex == sex) & d.age.between(lo, hi)]
        intake = g[nut].median()
        for v in nut:
            intake[v] *= mult.get(v, mult.get('*', 1.0))
        out.append({'profile': name, 'sex': sex, 'age': age, 'flags': flags,
                    'intake': intake, 'n_ref': len(g)})
    return out


# ---------------------------------------------------------------- scoring
def e_weights(source, kegg_codes):
    """Weight per compound from an E source. Missing compounds get 0."""
    if source == 'equal':
        return pd.Series(1.0, index=kegg_codes)
    if source == 'knhanes':
        e = pd.read_csv(outp('compound_depression_knhanes.csv')).set_index('kegg').e_knhanes
    elif source == 'nhanes':
        e = pd.read_csv(outp('compound_depression_nhanes.csv')).set_index('kegg').e_nhanes
    elif source == 'promenda':
        e = depression_e('e_shrunk')
    else:
        sys.exit(f'unknown E source: {source}')
    return e.reindex(kegg_codes).fillna(0.0)


@functools.lru_cache(maxsize=None)
def _kdris():
    return knhanes.kdris()


@functools.lru_cache(maxsize=None)
def _chol_limit():
    lim = pd.read_csv(knhanes.KDRIS.replace('kdris.csv', 'kdris_limits.csv'))
    return float(lim[lim.nutrient == 'cholesterol'].value.iloc[0])


@functools.lru_cache(maxsize=None)
def _requirement(sex, age):
    return knhanes.requirement(_kdris(), sex, age)


def person_needs(intake, sex, age):
    """gap per target nutrient and excess per limited nutrient, both keyed by KEGG."""
    kd = _kdris()
    req = _requirement(int(sex), int(age))
    kegg = kd.dropna(subset=['kegg']).drop_duplicates('knhanes_var').set_index('knhanes_var').kegg
    gap, excess, target, upper = {}, {}, {}, {}
    for var, k in kegg.items():
        t, u, x = req.loc[var, 'target'], req.loc[var, 'upper'], intake.get(var, np.nan)
        if pd.isna(x):
            continue
        if var == 'N_NA':                       # sodium: only the limit matters
            upper[k] = u
            excess[k] = float(np.clip((x - u) / u, 0, 1))
            continue
        target[k] = t
        gap[k] = float(np.clip((t - x) / t, 0, 1))
    chol = _chol_limit()
    if pd.notna(intake.get('N_CHOL')):
        upper['C00187'] = chol
        excess['C00187'] = float(np.clip((intake['N_CHOL'] - chol) / chol, 0, 1))
    return (pd.Series(gap), pd.Series(excess), pd.Series(target), pd.Series(upper))


def ul_room(intake, sex, age):
    """Room left under each food-relevant UL, keyed by KEGG: max(UL - intake, 0).
    Vitamin A uses the person's retinol intake (`N_RETIN`) against the vitamin A UL."""
    req = _requirement(int(sex), int(age))
    kegg = _kdris().drop_duplicates('knhanes_var').set_index('knhanes_var').kegg
    room = {}
    for var in UL_FROM_FOOD:
        ul = req.loc[var, 'upper'] if var in req.index else np.nan
        if pd.isna(ul):
            continue
        if var == 'N_VA_RAE':
            k, x = RETINOL, intake.get('N_RETIN', np.nan)
        else:
            k, x = kegg.get(var), intake.get(var, np.nan)
        if isinstance(k, str) and pd.notna(x):
            room[k] = max(float(ul) - float(x), 0.0)
    return pd.Series(room, dtype=float)


def allowed(per_serving, flags, target, upper, room=None):
    """Method C: True for foods that keep every flagged limit (hard filter).

    Safety wins over benefit: a CKD potassium limit applies even though the
    hypertension rule would reward potassium (PERSONALIZE.md §4-C).
    `room` (from `ul_room`) applies to everyone: one serving may not push intake
    over a UL.
    """
    ok = pd.Series(True, index=per_serving.index)
    for k, r in ({} if room is None else room).items():
        if k in per_serving:
            ok &= per_serving[k] <= r
    s = SERVING_SHARE
    if 'hypertension' in flags:
        ok &= per_serving['C01330'] <= s * 2300                 # sodium CDRR
    if 'ckd' in flags:
        ok &= per_serving['C00238'] <= s * target.get('C00238', 3500)
        ok &= per_serving['C06262'] <= s * target.get('C06262', 650)
    if 'diabetes' in flags:
        ok &= per_serving['sugars_g'] <= s * 50                 # 10% of 2,000 kcal as sugar
    if 'dyslipidemia' in flags:
        ok &= per_serving['C00187'] <= s * upper.get('C00187', 300)
    return ok


def score(per_serving, gap, excess, target, upper, w):
    """Method A score per food (see module docstring)."""
    s = pd.Series(0.0, index=per_serving.index)
    for k, g in gap.items():
        if g > 0 and w.get(k, 0) != 0:
            s += (per_serving[k] / target[k]).clip(upper=1) * g * w[k]
    for k, x in excess.items():
        if x > 0:
            s -= (per_serving[k] / upper[k]).clip(upper=1) * x
    return s


def gap_after(per_serving, top, intake_kegg, target):
    """Number of target nutrients still below target after eating the top 3 foods."""
    add = per_serving.loc[top[:3], list(target.index)].sum()
    before = int((intake_kegg[target.index] < target).sum())
    after = int(((intake_kegg[target.index] + add) < target).sum())
    return before, after


def jaccard(a, b):
    a, b = set(a), set(b)
    return len(a & b) / len(a | b) if a | b else 1.0


# ---------------------------------------------------------------- run
def run(sources=E_SOURCES):
    import toperr
    foods, per_serving = food_table()
    print(f'[1/3] foods {len(foods):,} (curated, no baby food) × nutrients {per_serving.shape[1]}')
    profiles = virtual_profiles()
    kegg_of = knhanes.kdris().dropna(subset=['kegg']).drop_duplicates('knhanes_var')
    kegg_of = dict(zip(kegg_of.knhanes_var, kegg_of.kegg)) | {'N_CHOL': 'C00187'}
    rows, tops = [], {}
    for src in sources:
        w = e_weights(src, per_serving.columns)
        for p in profiles:
            gap, excess, target, upper = person_needs(p['intake'], p['sex'], p['age'])
            room = ul_room(p['intake'], p['sex'], p['age'])
            ok = allowed(per_serving, p['flags'], target, upper, room)
            sc = score(per_serving[ok], gap, excess, target, upper, w)
            top = diversify(sc[sc > 0].nlargest(DIVERSIFY_POOL).index, foods.stem, foods.food_group)
            tops[(src, p['profile'])] = top
            intake_kegg = pd.Series({kegg_of[v]: x for v, x in p['intake'].items() if v in kegg_of})
            before, after = gap_after(per_serving, top, intake_kegg, target)
            res = foods.loc[top, ['fdc_id', 'food_name', 'food_group']].reset_index()
            _, err = toperr.flag(res, K=TOP_K)
            viol = int((~allowed(per_serving.loc[top], p['flags'], target, upper, room)).sum())
            rows.append({'e_source': src, 'profile': p['profile'], 'flags': ','.join(sorted(p['flags'])),
                         'candidates': int(ok.sum()), 'below_target_before': before,
                         'below_target_after_top3': after, 'constraint_violations': viol,
                         'sanity_errors': err['total_dedup'], 'small_serving': err['small_serving'],
                         'powder': err['powder'], 'syrup': err['syrup'], 'extras': err['extras'],
                         'food_groups': foods.loc[top, 'food_group'].nunique(),
                         'top10': ' | '.join(foods.loc[top, 'food_name'].str[:40])})
    t = pd.DataFrame(rows)
    names = [p['profile'] for p in profiles]
    t['jaccard_median'] = [float(np.median([jaccard(tops[(r.e_source, r.profile)], tops[(r.e_source, o)])
                                            for o in names if o != r.profile])) for r in t.itertuples()]
    t.to_csv(outp('personalize_profiles.csv'), index=False)
    print('[2/3] per profile and E source')
    print(t.drop(columns=['top10']).to_string(index=False))
    print('[3/3] same profile, different E source — Top-10 overlap with equal weights')
    for src in sources[1:]:
        ov = [len(set(tops[(src, n)]) & set(tops[('equal', n)])) for n in names]
        print(f'    {src:9s} {ov} (out of {TOP_K})')
    return t, tops


# ---------------------------------------------------------------- real people
EXAM = ('HE_sbp', 'HE_dbp', 'HE_glu', 'HE_HbA1c', 'HE_chol', 'HE_TG', 'HE_crea')
REAL_SOURCES = ('equal', 'knhanes')
N_PAIRS = 5000


def real_people(year=2024):
    """KNHANES adults with a complete recall-day intake for every KDRI nutrient.

    Health flags (column `cond`; `flags` is a pandas attribute) come from exam values (`conditions`); a missing exam value gives
    no flag, so flags are a lower bound. PHQ-9 is kept for subgroup summaries only.
    """
    d = knhanes.load(year).copy()
    nut = list(_kdris().knhanes_var.unique()) + ['N_CHOL', 'N_RETIN']
    for c in nut + list(EXAM) + ['age', 'sex', 'N_EN']:
        d[c] = pd.to_numeric(d[c], errors='coerce')
    d = d[(d.age >= 19) & (d.N_EN > 0)].dropna(subset=nut).copy()
    d['phq9'] = knhanes.phq9(d)
    d['cond'] = [conditions(r) for r in d[list(EXAM) + ['age', 'sex']].to_dict('records')]
    return d[['ID', 'sex', 'age', 'phq9', 'cond'] + nut].reset_index(drop=True)


def pair_jaccard(tops, idx, rng, n=N_PAIRS):
    """Median Jaccard of Top-K lists over random pairs drawn from `idx`."""
    idx = np.asarray(idx)
    if len(idx) < 2:
        return np.nan
    a, b = rng.choice(idx, n), rng.choice(idx, n)
    keep = a != b
    return float(np.median([jaccard(tops[i], tops[j]) for i, j in zip(a[keep], b[keep])]))


# Familiarity bonus (a soft version of the Korean pool):
#   blended(f) = score(f) * (1 + lambda * min(familiarity(f) / FAM_FULL, 1))
# A food eaten by FAM_FULL of adults on the recall day (5%, about the median of the
# Korean pool) gets the full bonus; foods outside the pool get none. A food that
# fills no gap still scores 0, so the bonus never adds a useless food.
FAM_FULL = 0.05
BLEND_LAMBDAS = (0.5, 1.0, 2.0)


def familiarity_bonus(score_s, familiarity, lam):
    """Multiply scores by the familiarity bonus (see `FAM_FULL`)."""
    f = familiarity.reindex(score_s.index).fillna(0.0)
    return score_s * (1.0 + lam * (f / FAM_FULL).clip(upper=1.0))


def korean_foods(foods, year=2024):
    """Foods Korean adults actually eat, from the reviewed KNHANES -> FDC map
    (`setup/knhanes_fdc_map.csv`, method D step 1).

    Returns (familiarity, eaten):
      familiarity  food_key -> share of adults who ate it on the recall day
                   (any linked ingredient code counts)
      eaten        person ID -> set of food_keys eaten on the recall day
    Only reviewed links (`ok`, `changed`) are used. Foods dropped by the
    personalize filters (raw rice, dry noodles, ...) are not in `foods` and are skipped.
    """
    import knhanes_map
    m = pd.read_csv(knhanes_map.SHEET, dtype={'n_fcode': str})
    m = m[m.review.isin(['ok', 'changed']) & m.fdc_id.notna()]
    key_of_fdc = dict(zip(foods.fdc_id.astype(int), foods.index))
    code_to_key = {c: key_of_fdc[int(f)] for c, f in zip(m.n_fcode, m.fdc_id) if int(f) in key_of_fdc}
    from common import CACHE
    rc = pd.read_pickle(os.path.join(CACHE, 'knhanes', f'hn{str(year)[-2:]}_24rc_small.pkl'))
    rc = rc[rc.age >= 19]
    n_adults = rc.ID.nunique()
    rc = rc.assign(food_key=rc.N_FCODE.map(code_to_key)).dropna(subset=['food_key'])
    familiarity = rc.groupby('food_key').ID.nunique() / n_adults
    eaten = rc.groupby('ID').food_key.agg(set).to_dict()
    return familiarity.sort_values(ascending=False), eaten


def run_real(sources=REAL_SOURCES, year=2024, seed=0):
    """Methods A + C for every adult in KNHANES `year`.

    Three Top-10 lists per person (`top10` column):
      plain        best scores from every curated FDC food
      diversified  the same pool with the diversity rule
      korean       diversity rule, but only foods Korean adults eat (`korean_foods`)
      blend_<l>    diversity rule on all foods, scores times a familiarity bonus
                   with weight l (`familiarity_bonus`, `BLEND_LAMBDAS`)

    Realism, measured against KNHANES itself rather than against the score:
      familiar_share_mean  mean share of adults who ate a recommended food that day
      korean_food_share    share of recommended foods that are in the Korean pool
      ate_share_mean       share of a person's Top-10 that the person ate that day

    Writes only aggregates (KNHANES microdata must not be redistributed):
    `personalize_knhanes.csv` (one row per E source, list type and group) and
    `personalize_knhanes_foods.csv` (most often recommended foods).
    """
    import toperr
    foods, per_serving = food_table()
    people = real_people(year)
    familiarity, eaten = korean_foods(foods, year)
    korean = set(familiarity.index)
    print(f'[1/3] foods {len(foods):,} × nutrients {per_serving.shape[1]}; '
          f'KNHANES {year} adults {len(people):,}; Korean pool {len(korean)} foods; '
          f'recall days found {people.ID.isin(eaten.keys()).sum():,}')
    kegg_of = _kdris().dropna(subset=['kegg']).drop_duplicates('knhanes_var')
    kegg_of = dict(zip(kegg_of.knhanes_var, kegg_of.kegg)) | {'N_CHOL': 'C00187'}
    nut = [v for v in people.columns if v in kegg_of]
    groups = {
        'all': people.index,
        'no_flag': people.index[people.cond.map(len) == 0],
        **{f: people.index[people.cond.map(lambda x, f=f: f in x)]
           for f in ('hypertension', 'diabetes', 'dyslipidemia', 'ckd')},
        'phq9_ge10': people.index[people.phq9 >= 10],
        'phq9_lt10': people.index[people.phq9 < 10],
    }
    rows, food_rows, after_of = [], [], {}
    for src in sources:
        w = e_weights(src, per_serving.columns)
        tops, plain, kor, rec = {}, {}, {}, []
        blend = {lam: {} for lam in BLEND_LAMBDAS}
        for i, p in people.iterrows():
            intake = p[nut]
            gap, excess, target, upper = person_needs(intake, p.sex, p.age)
            room = ul_room(p, p.sex, p.age)
            ok = allowed(per_serving, p.cond, target, upper, room)
            sc = score(per_serving[ok], gap, excess, target, upper, w)
            pool = sc[sc > 0].nlargest(DIVERSIFY_POOL).index   # a food must help
            plain[i] = list(pool[:TOP_K])
            top = diversify(pool, foods.stem, foods.food_group)
            tops[i] = top
            intake_kegg = pd.Series({kegg_of[v]: x for v, x in intake.items()})
            before, after = gap_after(per_serving, top, intake_kegg, target)
            after_of[(i, 'diversified')] = after
            after_of[(i, 'plain')] = gap_after(per_serving, plain[i], intake_kegg, target)[1]
            kpool = sc[(sc > 0) & sc.index.isin(korean)].nlargest(DIVERSIFY_POOL).index
            kor[i] = diversify(kpool, foods.stem, foods.food_group)
            after_of[(i, 'korean')] = (gap_after(per_serving, kor[i], intake_kegg, target)[1]
                                       if kor[i] else before)
            for lam in BLEND_LAMBDAS:
                b = familiarity_bonus(sc[sc > 0], familiarity, lam)
                blend[lam][i] = diversify(b.nlargest(DIVERSIFY_POOL).index, foods.stem, foods.food_group)
                after_of[(i, f'blend_{lam:g}')] = gap_after(per_serving, blend[lam][i], intake_kegg, target)[1]
            viol = int((~allowed(per_serving.loc[top], p.cond, target, upper, room)).sum())
            rec.append((int(ok.sum()), before, after, viol))
        rec = pd.DataFrame(rec, columns=['candidates', 'before', 'after', 'viol'], index=people.index)
        # Sanity rules on the 300 most frequent Top-10 foods (toperr works per list).
        modes = [('plain', plain), ('diversified', tops), ('korean', kor)]
        modes += [(f'blend_{lam:g}', blend[lam]) for lam in BLEND_LAMBDAS]
        for mode, lists_of in modes:
            freq = pd.Series([f for t in lists_of.values() for f in t]).value_counts()
            res = foods.loc[freq.index[:300], ['fdc_id', 'food_name', 'food_group']].reset_index()
            flagged, _ = toperr.flag(res, K=len(res))
            bad = set(flagged.food_key[flagged['\uc624\ub958']])      # column '오류' = any rule
            rng = np.random.default_rng(seed)
            for g, idx in groups.items():
                if len(idx) == 0:
                    continue
                r = rec.loc[idx]
                sub = [lists_of[i] for i in idx]
                f_sub = pd.Series([f for t in sub for f in t]).value_counts()
                rows.append({
                    'e_source': src, 'top10': mode, 'group': g, 'n': len(idx),
                    'distinct_top10': len({tuple(sorted(t)) for t in sub}),
                    'jaccard_median': pair_jaccard(lists_of, idx, rng),
                    'distinct_foods': len(f_sub),
                    'top_food_share': float(f_sub.iloc[0] / len(idx)),
                    'food_groups_per_list_median': float(np.median(
                        [foods.loc[t, 'food_group'].nunique() for t in sub])),
                    'candidates_median': float(r.candidates.median()),
                    'below_target_before_median': float(r.before.median()),
                    'below_target_after_top3_median': float(np.median([after_of[(i, mode)] for i in idx])),
                    'constraint_violations': int(r.viol.sum()),
                    'sanity_flagged_share': float(np.nanmean([np.mean([f in bad for f in t]) if t else np.nan for t in sub])),
                    'short_lists': int(sum(len(t) < TOP_K for t in sub)),
                    'korean_food_share': float(np.nanmean(
                        [np.mean([f in korean for f in t]) if t else np.nan for t in sub])),
                    'familiar_share_mean': float(np.nanmean(
                        [familiarity.reindex(t).fillna(0).mean() if t else np.nan for t in sub])),
                    'ate_share_mean': float(np.nanmean(
                        [np.mean([f in eaten.get(people.at[i, 'ID'], ()) for f in lists_of[i]])
                         if lists_of[i] else np.nan for i in idx])),
                })
            for k, c in freq.head(30).items():
                food_rows.append({'e_source': src, 'top10': mode, 'food_name': foods.loc[k, 'food_name'],
                                  'food_group': foods.loc[k, 'food_group'],
                                  'serving_g': round(float(foods.loc[k, 'serving_g']), 1),
                                  'share_of_people': c / len(people), 'sanity_flag': k in bad})
        print(f'    {src}: done')
    t = pd.DataFrame(rows)
    t.to_csv(outp('personalize_knhanes.csv'), index=False)
    pd.DataFrame(food_rows).to_csv(outp('personalize_knhanes_foods.csv'), index=False)
    print('[2/3] per E source and group')
    print(t.to_string(index=False))
    print('[3/3] most often recommended foods (share of people with the food in Top-10)')
    f = pd.DataFrame(food_rows)
    for src in sources:
        for mode in ['plain', 'diversified', 'korean'] + [f'blend_{lam:g}' for lam in BLEND_LAMBDAS]:
            print(f'  {src} / {mode}')
            print(f[(f.e_source == src) & (f.top10 == mode)].head(12).to_string(index=False))
    return t


if __name__ == '__main__':
    src = os.environ.get('PERSONALIZE_E')
    if sys.argv[1:] == ['real']:
        run_real((src,) if src else REAL_SOURCES)
    else:
        run((src,) if src else E_SOURCES)
