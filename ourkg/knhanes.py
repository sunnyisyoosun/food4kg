"""Build an **intake-outcome** E from KNHANES (Korea) and validate it on another year.

    python3 ourkg/knhanes.py                     # estimate on 2022 -> validate on 2024
    KNHANES_DIR=<raw data folder> python3 ourkg/knhanes.py

This is the first step of the personalized recommendation plan (`PERSONALIZE.md`).
Personal data is used **only in compound space**: each person's daily nutrient
totals in KNHANES (`N_*`) are mapped to the same KEGG codes as `nhanes.py`, so a
person and our KG meet on a shared compound axis.

  Base DB      HNyy_ALL    per-person totals of 28 nutrients, PHQ-9, exams, demographics
  24-h recall  HNyy_24RC   intake per food ingredient. Not used here (for method D)

**Raw data is not committed.** Download the SAS files from the KNHANES website and
put them in `KNHANES_DIR` (default `ourkg/cache/knhanes/`, which is git-ignored).
See `PERSONALIZE.md` §2 for how to download.

**This is observational.** As with `nhanes.py`, it is not causal: reverse
causation and confounding remain. The 24-hour recall covers **one day** per
person (`N_DAY` is a single weekday).
"""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import outp, CACHE, depression_e          # noqa: E402

RAW = os.environ.get('KNHANES_DIR', os.path.join(CACHE, 'knhanes'))
PHQ_ITEMS = [f'BP_PHQ_{i}' for i in range(1, 10)]

# KNHANES nutrient variable -> our KEGG code. Uses **the same codes** as
# `nhanes.NUT2KEGG` (if two sources call one compound by different codes, their
# E cannot be compared).
# Left out: totals with no single compound (fat, SFA, MUFA, PUFA, n-3, n-6,
# sugar, carbohydrate, fiber, protein) and nutrients with no KEGG code in our
# mapping table (vitamin A RAE, vitamin E α-TE).
# `N_CAROT` is **beta-carotene** according to the codebook (p.232).
NUT2KEGG = {
    'N_CHOL': 'C00187', 'N_CA': 'C00076', 'N_PHOS': 'C06262', 'N_NA': 'C01330',
    'N_K': 'C00238', 'N_MG': 'C00305', 'N_FE': 'C00023', 'N_ZN': 'C00038',
    'N_VITD': 'C05443', 'N_CAROT': 'C02094', 'N_RETIN': 'C00473',
    'N_B1': 'C00378', 'N_B2': 'C00255', 'N_NIAC': 'C00253',
    'N_FOLATE': 'C00504', 'N_VITC': 'C00072',
}


KDRIS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     'setup', 'kdris.csv')


def kdris(path=KDRIS):
    """2025 Korean DRIs for adults (`setup/kdris.csv`), one row per nutrient,
    sex and age group. Transcribed from the KDRI Korean summary, pages xi–xx.

    Columns: eer (estimated energy requirement), ear (average requirement),
    rni (recommended intake), ai (adequate intake), ul (upper limit) and
    cdrr (chronic disease risk reduction intake, sodium only).
    """
    return pd.read_csv(path, dtype={'kegg': str})


def requirement(table, sex, age):
    """Target and upper bound per KNHANES nutrient variable for one person.

    `sex` is 1 (male) or 2 (female) as in KNHANES. The target is the RNI when
    there is one, otherwise the AI. The upper bound is the UL, or the CDRR for
    sodium. Ages are top-coded at 80 in KNHANES, which falls in the 75+ group.
    """
    s = 'M' if sex == 1 else 'F'
    t = table[(table.sex == s) & (table.age_min <= age) & (table.age_max >= age)]
    if t.knhanes_var.duplicated().any():
        raise ValueError(f'overlapping age groups for sex={s}, age={age}')
    target = t.rni.fillna(t.ai)
    upper = t.ul.fillna(t.cdrr)
    return pd.DataFrame({'target': target.values, 'upper': upper.values},
                        index=t.knhanes_var.values)


def decode(v):
    """Decode a SAS string. The files mix UTF-8 and CP949, so one codec fails."""
    if isinstance(v, bytes):
        for enc in ('utf-8', 'cp949'):
            try:
                return v.decode(enc)
            except UnicodeDecodeError:
                pass
        return v.decode('cp949', errors='replace')
    return v


def load(year):
    """Read `hnYY_all`. The first call reads the SAS file and caches a pickle."""
    yy = str(year)[-2:]
    pkl = os.path.join(RAW, f'hn{yy}_all.pkl')
    if os.path.exists(pkl):
        return pd.read_pickle(pkl)
    sas = os.path.join(RAW, f'hn{yy}_all.sas7bdat')
    if not os.path.exists(sas):
        sys.exit(f'{sas} not found. Download HN{yy}_ALL (SAS) from the KNHANES '
                 f'website, unzip it into KNHANES_DIR (PERSONALIZE.md §2).')
    d = pd.read_sas(sas, format='sas7bdat', encoding=None)
    for c in d.columns:
        if d[c].dtype == object:
            d[c] = d[c].map(decode)
    d.to_pickle(pkl)
    return d


def phq9(d):
    """PHQ-9 total. NaN if any item is not 0-3 (8 = not applicable, 9 = unknown)."""
    x = d[PHQ_ITEMS]
    ok = x.isin([0, 1, 2, 3]).all(axis=1)
    return x.sum(axis=1).where(ok)


def smoke(bs3_1):
    """Current smoking: 0 never or former, 1 current (daily or sometimes), NaN unknown."""
    s = pd.Series(bs3_1)
    return s.map({1: 1.0, 2: 1.0, 3: 0.0, 8: 0.0}).astype(float)


def persons(year):
    """Adults with a complete PHQ-9 and a completed nutrition survey.
    Nutrients are renamed to KEGG columns."""
    d = load(year).copy()
    d['phq9'] = phq9(d)
    keep = (d.age >= 19) & d.phq9.notna() & (d.N_EN > 0)
    d = d[keep].copy()
    out = pd.DataFrame({
        'ID': d.ID, 'year': int(year), 'phq9': d.phq9, 'sex': d.sex, 'age': d.age,
        'incm': d.incm.where(d.incm.isin([1, 2, 3, 4])),
        'edu': d.edu.where(d.edu.isin([1, 2, 3, 4])),
        'smoke': smoke(d.BS3_1).values, 'bmi': d.HE_BMI, 'kcal': d.N_EN,
        'weight': d.wt_tot,
    }, index=d.index)
    for var, kegg in NUT2KEGG.items():
        out[kegg] = pd.to_numeric(d[var], errors='coerce').clip(lower=0)
    return out.reset_index(drop=True)


def covariates(p):
    """Adjustment variables: age, sex, log energy, income, education, smoking,
    BMI (missing values get an indicator)."""
    cov = pd.DataFrame({
        'age': p.age, 'female': (p.sex == 2).astype(float),
        'kcal': np.log1p(p.kcal),
        'smoke': p.smoke.fillna(0), 'smoke_na': p.smoke.isna().astype(float),
        'bmi': p.bmi.fillna(p.bmi.median()), 'bmi_na': p.bmi.isna().astype(float),
    })
    for col in ('incm', 'edu'):
        for k in (2, 3, 4):
            cov[f'{col}{k}'] = (p[col] == k).astype(float)
        cov[f'{col}_na'] = p[col].isna().astype(float)
    cov.insert(0, 'const', 1.0)
    return cov.loc[:, cov.std() > 0].assign(const=1.0)


def zscore(train, test):
    """log1p, then standardize with the **training year's** mean and SD
    (the validation year uses the same scale)."""
    a, b = np.log1p(train), np.log1p(test)
    mu, sd = a.mean(), a.std()
    return (a - mu) / sd, (b - mu) / sd


def ols_beta(X, y, j=1):
    """Multiple regression coefficient j and its two-sided p (same as `nhanes._ols`)."""
    from scipy.stats import t as tdist
    XtX_inv = np.linalg.pinv(X.T @ X)
    b = XtX_inv @ (X.T @ y)
    resid = y - X @ b
    dof = len(y) - X.shape[1]
    se = np.sqrt(float(resid @ resid) / dof * np.diag(XtX_inv))
    return float(b[j]), float(2 * tdist.sf(abs(b[j] / se[j]), dof))


def partial_r(score, y, cov):
    """Correlation of score and y after removing the adjustment variables."""
    C = cov.values
    beta_s = np.linalg.lstsq(C, score, rcond=None)[0]
    beta_y = np.linalg.lstsq(C, y, rcond=None)[0]
    return float(np.corrcoef(score - C @ beta_s, y - C @ beta_y)[0, 1])


def build(train=2022, test=2024, n_boot=1000, seed=0):
    """Estimate E on `train` and measure its relation to PHQ-9 on `test`.

    Sign convention matches our `E`: **+ means beneficial**. If PHQ-9 falls as
    intake rises (β<0), E is +.
    """
    from scipy.stats import false_discovery_control
    tr, te = persons(train), persons(test)
    print(f'[1/3] estimate {train}: {len(tr):,} people (PHQ-9>=10 {int((tr.phq9 >= 10).sum())}) / '
          f'validate {test}: {len(te):,} people (PHQ-9>=10 {int((te.phq9 >= 10).sum())})')
    cov_tr, cov_te = covariates(tr), covariates(te)
    cov_te = cov_te.reindex(columns=cov_tr.columns, fill_value=0.0)
    rows, ztr, zte = [], {}, {}
    for var, kegg in NUT2KEGG.items():
        ztr[kegg], zte[kegg] = zscore(tr[kegg], te[kegg])
        X = pd.concat([cov_tr.iloc[:, :1], ztr[kegg].rename('intake'), cov_tr.iloc[:, 1:]], axis=1)
        m = pd.concat([X, tr.phq9], axis=1).dropna()
        b, p = ols_beta(m[X.columns].values, m.phq9.values)
        rows.append({'kegg': kegg, 'knhanes_var': var, 'n': len(m), 'beta': b, 'p': p})
    t = pd.DataFrame(rows)
    t['q'] = false_discovery_control(t.p.values)
    t['e_raw'] = -t.beta
    t['e_knhanes'] = (t.e_raw / t.e_raw.abs().max()).round(4)
    t['e_sig'] = np.where(t.q < 0.05, t.e_knhanes, 0.0)
    t.to_csv(outp('compound_depression_knhanes.csv'), index=False)
    print(f'[2/3] compounds {len(t)} — q<0.05: {int((t.q < 0.05).sum())}')
    for _, r in t.sort_values('q').head(8).iterrows():
        print(f'    {r.kegg}  {r.knhanes_var:9s} beta={r.beta:+.4f}  q={r.q:.4f}  E={r.e_knhanes:+.3f}')

    print(f'[3/3] validate on {test} — person score = sum(E x intake z), '
          f'partial correlation with PHQ-9 (negative is the expected direction)')
    zt = pd.DataFrame(zte)
    y = te.phq9.values.astype(float)
    C = cov_te
    # **Equal weights are the control.** If every E has the same sign, the score
    # may only capture one common factor ("eats more of all nutrients"). Then the
    # differences in E carry no information, and an all-+1 score gives the same r.
    sources = {'KNHANES (this estimate)': t.set_index('kegg').e_knhanes,
               'Equal weights (all +1)': pd.Series(1.0, index=t.kegg),
               'ProMENDA': depression_e('e_shrunk')}
    nh = outp('compound_depression_nhanes.csv')
    if os.path.exists(nh):
        sources['NHANES'] = pd.read_csv(nh).set_index('kegg').e_nhanes
    rng = np.random.default_rng(seed)
    idx = [rng.integers(0, len(y), len(y)) for _ in range(n_boot)]
    res = {}
    for name, e in sources.items():
        w = e.reindex(zt.columns).fillna(0.0)
        if (w != 0).sum() == 0:
            continue
        s = zt.values @ w.values
        r = partial_r(s, y, C)
        boot = [partial_r(s[i], y[i], C.iloc[i]) for i in idx]
        lo, hi = np.percentile(boot, [2.5, 97.5])
        res[name] = (r, lo, hi, int((w != 0).sum()))
        print(f'    {name:24s} r={r:+.4f} (95% {lo:+.4f} to {hi:+.4f})  compounds {int((w != 0).sum())}')
    if 'NHANES' in sources:
        both = t.set_index('kegg').e_knhanes.to_frame().join(sources['NHANES'], how='inner')
        both = both[(both.e_knhanes != 0) & (both.e_nhanes != 0)]
        agree = float((np.sign(both.e_knhanes) == np.sign(both.e_nhanes)).mean())
        print(f'    sign agreement with NHANES {agree:.3f} ({len(both)} compounds)')
    return t, res


if __name__ == '__main__':
    build(int(os.environ.get('KNHANES_TRAIN', 2022)), int(os.environ.get('KNHANES_TEST', 2024)))
