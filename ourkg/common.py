"""ourkg 공통 유틸 — 재현 파이프라인(reconstruct.py 등)과 분리된 확장판."""
import io
import os
import re
import sys
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OURKG = os.path.join(BASE, 'ourkg')
OUT = os.path.join(OURKG, 'out')

# `out/` 에 파일이 97 개 쌓여 무엇이 정본이고 무엇이 민감도 기록인지 구분이 안
# 갔다. **파생물만** 하위 폴더로 내린다 — 정본(`foods.csv`·`recommendation.csv`
# ·`microbes.csv`·`eval_*`)은 코드 167 곳·문서 85 곳이 가리키므로 그대로 둔다.
# 규칙은 **여기 한 자리**이고 `check.py` 도 이 표로 경로를 찾는다.
# **루트에는 최종 산출물만 둔다.** 평평한 폴더에 97 개가 쌓여 무엇을 봐야
# 하는지 알 수 없었다. 규칙은 **여기 한 표**이고 순서대로 첫 일치를 쓴다.
# 쓰는 쪽·읽는 쪽이 모두 `outp(name)` 을 지나므로 표만 고치면 배치가 바뀐다.
#
# 루트에 남는 것: ourkg.nt · recommendation.csv/png · kg_stats.csv ·
#                provenance.json · README.md
OUT_SUB = (
    (r'_comparison\.csv$', 'sweep'),          # 쓸기 민감도표
    (r'^complication_', 'complication'),      # 합병증 추론
    (r'^consensus_', 'consensus'),             # 설정 합의
    (r'^metabolome_check_', 'metabolome'),     # 코호트별 상관
    # --- 평가·외부 기준 (eval_sparql.json 포함)
    (r'^(eval_|modimed_|bootstrap_ci|disagreement_by_group|group_comparison)',
     'eval'),
    # --- 미생물 축 (compound_microbe* 는 compound 가 아니라 여기다)
    (r'^(microbes?|compound_microbe|microbe_disease|microbe_neurotransmitter'
     r'|neurotransmitter_disease)', 'microbe'),
    # --- E 층 (compound 별 효과·근거)
    (r'^(compound_|promenda_records)', 'compound'),
    # --- F 층 (음식·성분 구성)
    (r'^(foods?|food_|group_composition|kegg_class|category_ontology)', 'food'),
    # --- 분석·검정 (추천 점수 자체가 아닌 것)
    (r'^(e_microbe|e_autism|power_bound|learned_|diet_intervention|personalize_)',
     'analysis'),
    # --- KG 구축 부산물
    (r'^(disease_tree|mikg_xref|neurotransmitter_pathway|linking_stats'
     r'|gutbrain_compounds)', 'kg'),
)


def out_sub(name):
    """산출물 이름 -> 하위 폴더 (없으면 '' = 루트의 최종 산출물)."""
    b = os.path.basename(name)
    for pat, sub in OUT_SUB:
        if re.search(pat, b):
            return sub
    return ''


def outp(name, mkdir=True):
    """산출물의 **전체 경로**. 파생물은 하위 폴더로 내려간다.

    `os.path.join(OUT, name)` 을 그대로 쓰면 파생물이 평평한 폴더에 쌓인다.
    쓰는 쪽과 읽는 쪽이 **같은 함수**를 써야 갈라지지 않는다.
    """
    sub = out_sub(name)
    d = os.path.join(OUT, sub) if sub else OUT
    if mkdir and sub:
        os.makedirs(d, exist_ok=True)
    return os.path.join(d, os.path.basename(name))
FDC_RAW = os.path.join(BASE, 'fdc_raw')
os.makedirs(OUT, exist_ok=True)

# 논문 §3.1 "The nutrients of the food are quantified in weight" — 전부 g 으로.
UNIT_TO_G = {'G': 1.0, 'MG': 1e-3, 'UG': 1e-6}

# **IU 는 단일 계수로 환산할 수 없다.** 비타민마다 다르다 — 표에 `'IU': 1e-6`
# 을 두고 있었는데(= 1 IU = 1 µg) 어느 비타민에도 맞지 않는다. 비타민 D 는
# 40 배 과대, 비타민 E 는 670 배 과소였다 (§58). `nutrient_id` 별로 적는다.
#
#   1104 Vitamin A, IU                 1 IU = 0.3 µg retinol
#   1110 Vitamin D (D2+D3), IU         1 IU = 0.025 µg
#   1124 Vitamin E (label entry)       1 IU = 0.67 mg (천연 d-α-tocopherol)
#
# **비타민 E 에는 줄지 않는 불확실성이 있다** — 합성 dl-α 는 1 IU = 0.45 mg 라
# 라벨만으로는 구분할 수 없다. 천연 쪽(0.67)을 쓰고 그 한계를 적어 둔다.
IU_TO_G = {1104: 3e-7, 1110: 2.5e-8, 1124: 6.7e-4}

# 논문 §3.2 라벨 정규화: 콤마 앞 영양소군 접두사 / 샘플코드 / 괄호 지역표기 제거.
NUTRIENT_PREFIX = (r'^(fatty acids|niacin|tocopherols|sugars|amino acids|'
                   r'cholesterol|pantothenic acid|starch|carotenoids|choline|'
                   r'folate|proximates|minerals|fa|vitamin [a-z0-9\- ]+)\s*[,\-]\s*')


# 논문 §3.2 가 명시한 음식 라벨 규칙 (2026-11-09 에 전부 구현).
#   (1) "splitting the food labels by commas and removing unnecessary words that
#        may follow the first comma, such as 'ready to drink' appearing after 'milk'"
#   (2) "exact matching is employed to merge foods with identical labels"
#   (3) "transform plural words into singular form"
#   (4) "convert uppercase letters to lowercase"
# LABEL_MODE=legacy 로 두면 2026-11-08 이전 동작(쉼표 유지·복수 유지)을 쓴다.
# 민감도 비교용이고 기본값은 paper 다.
LABEL_MODE = os.environ.get('LABEL_MODE', 'paper')

# (1) 은 **일괄 절단이 아니다.** 논문이 든 예는 "'ready to drink' appearing after
# 'milk'" 처럼 **불필요한 말**을 지우는 것이고, 논문 자신의 Table 2·3·4 음식명은
# 쉼표 뒤를 그대로 유지한다 — "Lettuce, Romaine" · "Broccoli, raw" ·
# "Goose egg, cooked" · "Milk, skim". 첫 쉼표에서 통째로 자르면 그 이름들이
# 나올 수 없다. 그래서 불필요어 목록을 지우는 방식으로 구현한다.
# (일괄 절단판은 §13 에 민감도로 기록했다 — A층 지표가 크게 퇴행한다.)
UNNECESSARY = (r',\s*(ready[ -]to[ -](?:drink|eat|serve|cook)|as purchased|'
               r'as consumed|includes? [^,]*|not further specified|nfs|'
               r'unprepared|prepared|from (?:concentrate|dry)|reconstituted|'
               r'undiluted|diluted[^,]*|commercially prepared|home ?made|'
               r'all types?|various|unspecified|regular|original)\b')

# 복수 -> 단수. 영어 규칙 최소판이며, 'ss/us/is/os' 로 끝나는 말은 건드리지 않는다
# (glass, citrus, analysis, potatos 아님). FDC 라벨은 명사구라 이 정도로 충분하다.
_PLURAL = [
    (r'\b([a-z]+?)ies\b', r'\1y'),                       # berries -> berry
    (r'\b([a-z]+?(?:ch|sh|ss|x|z))es\b', r'\1'),          # peaches -> peach
    (r'\b([a-z]+?o)es\b', r'\1'),                         # tomatoes -> tomato
    (r"\b([a-z]+?[^siu'])s\b", r'\1'),                    # carrots -> carrot
                                                           # 소유격 제외: McDONALD'S
]                                                          # ss/us/is 는 건드리지 않는다
                                                           # (glass, citrus, analysis)


def singularize(series):
    out = series
    for pat, rep in _PLURAL:
        out = out.str.replace(pat, rep, regex=True)
    return out


CACHE = os.path.join(OURKG, 'cache')


# ----------------------------------------------------------------------
# 산출물 출처 기록 (provenance)
#
# 같은 종류로 세 번 당했다 —
#   · e_mode_comparison.csv 가 기본값 아닌 E_MODES 로 만들어진 채 커밋됐다
#   · toperr_comparison.csv 가 1 행만 든 부분 실행 결과로 커밋됐다
#   · 11-05 산출물 9 개가 입력 재구축 뒤 20 일간 방치됐다 (food_key 표기가
#     달라져서 지금 산출물과 조인하면 Top/Bot30 60 개 중 19 개가 조용히 안 맞는다)
# 세 번 다 **우연히** 발견했다. 환경변수 55 개 · 단계 24 개에서 기억에 맡길 수
# 없다.
#
# 쓰는 자리가 50 곳이라 하나씩 계측하지 않는다. **프로세스가 끝날 때 이번
# 실행이 건드린 out/ 파일을 모아** 그때의 argv 와 **기본값이 아닌 환경변수**를
# 적는다. check.py 가 그걸 읽어 판정한다.
PROV = os.path.join(OUT, 'provenance.json')
_PROV_T0 = None


def _env_nondefault():
    """지금 환경 중 **소스가 적은 기본값과 다른** 것만 돌려준다."""
    import re
    found = {}
    for fn in sorted(f for f in os.listdir(OURKG) if f.endswith('.py')):
        src = open(os.path.join(OURKG, fn), encoding='utf-8').read()
        for m in re.finditer(r"environ\.get\(\s*'([A-Z_]+)'(?:,\s*'([^']*)')?",
                             src, re.S):
            found.setdefault(m.group(1), m.group(2))
    out = {}
    for k, default in found.items():
        cur = os.environ.get(k)
        if cur is not None and cur != default:
            out[k] = cur
    return out


def _record_provenance():
    import json
    import time
    if _PROV_T0 is None or not os.path.isdir(OUT):
        return
    try:
        # **하위 폴더까지 훑는다.** 파생물을 `out/sweep/` 등으로 내린 뒤
        # 평평하게 훑으면 그 40 개가 **출처 기록에서 조용히 빠진다**.
        touched = []
        for root, dirs, files in os.walk(OUT):
            dirs[:] = [d for d in dirs if d != 'legacy']
            for f in files:
                if f == os.path.basename(PROV):
                    continue
                if os.path.getmtime(os.path.join(root, f)) >= _PROV_T0 - 1:
                    touched.append(f)
        touched = sorted(set(touched))
        if not touched:
            return
        rec = {}
        if os.path.exists(PROV):
            try:
                rec = json.load(open(PROV))
            except Exception:
                rec = {}
        stamp = {'at': time.strftime('%Y-%m-%d %H:%M:%S'),
                 'argv': ' '.join(os.path.basename(a) for a in sys.argv),
                 'env': _env_nondefault()}
        for f in touched:
            rec[f] = stamp
        tmp = PROV + '.part'
        json.dump(dict(sorted(rec.items())), open(tmp, 'w'),
                  indent=1, ensure_ascii=False)
        os.replace(tmp, PROV)
    except Exception:
        # 기록이 실패해도 파이프라인을 멈추지 않는다 — 기록은 보조다.
        pass


def enable_provenance():
    """단계 스크립트가 import 시 한 번 켠다 (`build` · `analyze` 등)."""
    global _PROV_T0
    import atexit
    import time
    if _PROV_T0 is None:
        _PROV_T0 = time.time()
        atexit.register(_record_provenance)


def cached_get(name, fetch, ttl_days=30):
    """네트워크로 받은 것을 ourkg/cache/ 에 둔다.

    TTL 안이면 캐시를 쓰므로 **같은 창 안에서는 재현 가능**하고, 지나면 자동으로
    다시 받아 **최신성**을 얻는다. build.microbe() 와 build.kg() 가 공유한다.
    """
    os.makedirs(CACHE, exist_ok=True)
    import time
    p = os.path.join(CACHE, name)
    if os.path.exists(p) and (time.time() - os.path.getmtime(p)) < ttl_days * 86400:
        return open(p, encoding='utf-8').read()
    txt = fetch()
    open(p, 'w', encoding='utf-8').write(txt)
    return txt


def cached_covering(name, fetch, keys):
    """`cached_get` 인데 **캐시가 요청을 덮는지** 확인한다.

    `cached_get` 은 파일만 보고 입력 변화를 모른다. 요청 목록이 늘어도 옛 캐시를
    돌려주므로 새로 늘어난 것이 조용히 빠진다. 같은 함정을 두 번 당했다 —
    taxid 가 127 -> 162 로 늘었을 때, MeSH descriptor 가 244 -> 313 으로 늘었을 때
    (F03 판정이 15 -> 6 으로 줄었다). 그래서 검사를 코드 한 곳으로 모은다.

    `keys` 가 캐시의 키에 다 들어 있지 않으면 캐시를 버리고 다시 받는다.
    """
    import json
    data = json.loads(cached_get(name, fetch))
    missing = set(keys) - set(data)
    if missing:
        print(f'  캐시에 없는 {len(missing)} 건 — 다시 받는다')
        os.remove(os.path.join(CACHE, name))
        data = json.loads(cached_get(name, fetch))
    return data


def cached_bytes(name, fetch, ttl_days=30):
    """`cached_get` 의 바이너리판 — xlsx 같은 것을 받는다.

    텍스트판과 달리 디코딩하지 않는다. 받다가 끊긴 파일을 캐시로 굳히면 다음
    실행이 조용히 깨지므로, **임시 파일에 받아서 다 받은 뒤에 옮긴다.**
    """
    os.makedirs(CACHE, exist_ok=True)
    import time
    p = os.path.join(CACHE, name)
    if os.path.exists(p) and (time.time() - os.path.getmtime(p)) < ttl_days * 86400:
        return open(p, 'rb').read()
    blob = fetch()
    tmp = p + '.part'
    open(tmp, 'wb').write(blob)
    os.replace(tmp, p)
    return blob


# gutMDisorder v3 (bio-computing.hrbmu.edu.cn) — 논문 §2 가 든 미생물-질환 DB.
# 이전 호스트(bio-annotation.cn)가 죽어 Disbiome 으로 대체했는데, 하얼빈의대
# 새 호스트에서 v3 가 살아 있다. SPA 라 페이지에는 표가 없고 번들의
# /gutMDisorder_api/api/resource/download?fileName=... 가 xlsx 를 준다.
GMD_URL = ('https://bio-computing.hrbmu.edu.cn/gutMDisorder_api/api'
           '/resource/download?fileName=')
# (파일, 메타시트, 연관시트, taxid 열, 근거 열)
GMD_FILES = (
    ('gutMDisorder_v3_Literature-based_All.xlsx', 'Literature', 'Association',
     'GutMicrobiataNCBIID', 'PMID'),
    ('gutMDisorder_v3_Rawdata-based_All.xlsx', 'projectr', 'associationr',
     'GutMicrobeNCBIID', 'Projectnumber'),
)
GMD_HEALTH = 'D006262'          # MeSH "Health" — 대조군
GMD_PHENOTYPE = 'Gut microbiota associated with phenotype'
GMD_INTERVENTION = 'Interventions change the composition of gut microbiota'


def gutmdisorder(session=None):
    """gutMDisorder v3 → (taxid, mesh_id, 증감) 표.

    **방향을 신뢰할 수 있는 행만 남긴다.** 메타 시트의 Condition1 vs Condition2
    가 비교쌍이고 `Alteration` 은 1 기준 2 대비 증감인데, Condition2 가 Health
    인 행만 "질환에서 증가/감소" 로 읽을 수 있다. 나머지는
      - 중재 vs 대조 (Yogurt vs No yogurt),
      - 질환 vs 질환 (궤양성대장염 vs 크론병),
      - 중증도 (악화 vs 자연완화), 인구집단 (African American vs Non-Hispanic white)
    라서 질환 방향이 아니다. ResearchType 도 phenotype 으로 제한한다.
    Human 만 쓴다 — 마우스 행은 식품 추천의 근거가 될 수 없다.

    Condition1ID 는 동반질환이 `;` 로 붙고 MeSH 가 없으면 `*` 다. `D\d{6,}` 만
    뽑아 한 질환씩 행으로 펼친다.
    """
    import requests
    S = session or requests.Session()
    rows = []
    for fn, msheet, asheet, txcol, evcol in GMD_FILES:
        blob = cached_bytes(fn, lambda fn=fn: S.get(
            GMD_URL + fn, timeout=300).content)
        meta = pd.read_excel(io.BytesIO(blob), sheet_name=msheet)
        assoc = pd.read_excel(io.BytesIO(blob), sheet_name=asheet)
        keep = meta[(meta.HumanOrMouse.astype(str).str.strip() == 'Human')
                    & (meta.Condition2ID.astype(str).str.strip() == GMD_HEALTH)
                    & (meta.ResearchType == GMD_PHENOTYPE)]
        a = assoc.rename(columns={assoc.columns[0]: 'Index'}).merge(
            keep[['Index', 'Condition1', 'Condition1ID', evcol]], on='Index')
        for _, r in a.iterrows():
            if pd.isna(r[txcol]):
                continue
            alt = str(r['Alteration']).strip().lower()
            # increased/decreased 표기 혼용을 합치고, present/absent 는 증감이
            # 아니라 검출 여부라 방향으로 쓰지 않는다.
            alt = {'increased': 'increase', 'decreased': 'decrease'}.get(alt, alt)
            for mid in re.findall(r'D\d{6,}', str(r['Condition1ID'])):
                rows.append({
                    'taxid': str(int(r[txcol])), 'organism': r['GutMicrobe'],
                    'gmd_rank': str(r['Classification']).strip().lower(),
                    'mesh_id': mid, 'disease_name': str(r['Condition1']),
                    'alteration': alt, 'pvalue': r.get('PValue'),
                    'evidence': str(r[evcol]), 'gmd_source': msheet})
    g = pd.DataFrame(rows)
    # 같은 (균, 질환, 방향) 이 여러 논문/프로젝트에서 나오면 근거 수로 접는다.
    g['n_evidence'] = g.groupby(['taxid', 'mesh_id', 'alteration'])['evidence'
                                                                   ].transform('nunique')
    return g


def kegg_rest(path, session=None, timeout=180):
    """KEGG REST. rate limit(0.34s)을 지키고 캐시한다."""
    import time
    import requests

    def f():
        sess = session or requests.Session()
        sess.headers.setdefault('User-Agent', 'ourkg/1.0')
        r = sess.get(f'https://rest.kegg.jp/{path}', timeout=timeout)
        r.raise_for_status()
        time.sleep(0.34)
        return r.text

    return cached_get('kegg_' + path.replace('/', '_') + '.txt', f)


def normalize_label(series):
    """논문 §3.2 의 음식 라벨 정규화."""
    s = (series.astype(str).str.strip().str.lower()
         .str.replace(NUTRIENT_PREFIX, '', regex=True)
         .str.replace(r'\s*-\s*[a-z0-9]{6,12}\s*$', '', regex=True)   # 브랜드 샘플코드
         .str.replace(r'\s*\([^)]*\)\s*', ' ', regex=True)           # 괄호 지역표기
         # 괄호를 지우면 ", , raw" 처럼 빈 쉼표 구간이 남는다. 합쳐 준다.
         .str.replace(r'\s*,(\s*,)+', ',', regex=True)
         .str.replace(r'^\s*,\s*', '', regex=True))
    if LABEL_MODE == 'paper':
        s = s.str.replace(UNNECESSARY, '', regex=True)                # (1) 불필요어 제거
    s = (s.str.replace(r'[\s,]+$', '', regex=True)
         .str.replace(r'\s+', ' ', regex=True).str.strip())
    if LABEL_MODE == 'paper':
        s = singularize(s)                                            # (3) 복수 -> 단수
    return s


# FDC food_category (SR Legacy food group) id -> 이름. FDC 배포본 food_category.csv 와 동일.
FDC_CATEGORY = {
    1: 'Dairy and Egg Products', 2: 'Spices and Herbs', 3: 'Baby Foods',
    4: 'Fats and Oils', 5: 'Poultry Products', 6: 'Soups, Sauces, and Gravies',
    7: 'Sausages and Luncheon Meats', 8: 'Breakfast Cereals',
    9: 'Fruits and Fruit Juices', 10: 'Pork Products',
    11: 'Vegetables and Vegetable Products', 12: 'Nut and Seed Products',
    13: 'Beef Products', 14: 'Beverages', 15: 'Finfish and Shellfish Products',
    16: 'Legumes and Legume Products', 17: 'Lamb, Veal, and Game Products',
    18: 'Baked Products', 19: 'Sweets', 20: 'Cereal Grains and Pasta',
    21: 'Fast Foods', 22: 'Meals, Entrees, and Side Dishes', 23: 'Snacks',
    24: 'American Indian/Alaska Native Foods', 25: 'Restaurant Foods',
    26: 'Branded Food Products Database', 27: 'Quality Control Materials',
    28: 'Alcoholic Beverages',
}


def normkey(x, keep='a-z0-9 '):
    """이름 비교용 키. 구두점을 공백으로 지우고 소문자·공백 정규화.

    카테고리 철자 통합(build), 음식 이름 대조(analyze), FoodOn 매칭
    (foodon_match)이 전부 같은 규칙을 쓴다.
    """
    return re.sub(r'\s+', ' ', re.sub(f'[^{keep}]+', ' ', str(x).lower())).strip()


def mesh_lookup(names, session=None, pause=0.12):
    """자유 표기 질환명 -> MeSH descriptor. id.nlm.nih.gov/mesh/lookup REST.

    SPARQL 로 라벨 역조회를 하려다 0 건을 받았다 — MeSH 의 라벨 술어는
    `meshv:prefLabel` 이 아니라 `rdfs:label` 이고, 용어 계층
    (descriptor -> concept -> term) 을 모두 타야 해서 쿼리가 무거웠다. 전용
    lookup REST 가 같은 일을 한 번에 한다.

    `match=exact` 는 **descriptor 라벨만** 본다. 그래서 표기 변형 사다리를 둔다 —
    원문 -> 괄호 제거·쉼표 분해 -> 소유격(Parkinson's -> Parkinson) -> 복수 제거
    -> 'disorders' -> 'Disorder'. exact 를 먼저 보고 없으면 contains 로 내린다.
    먼저 걸린 것을 쓰고 어느 표기·어느 모드로 걸렸는지 함께 돌려준다 —
    해소 근거를 추적할 수 있어야 한다.

    **contains 는 앞에 붙는 수식어를 거르지 못한다.** 'Cognitive impairment' 가
    'Chemotherapy-Related Cognitive Impairment' 로 붙었다 — 화학요법 후 인지장애는
    다른 질환이다. 처음에는 '찾은 라벨이 질의어로 시작할 때만 받는다'는 규칙을
    걸었는데, **쓸 수 없는 기준이었다** — 걸려 떨어진 9 건 중 6 건이
    `Caries -> Dental Caries`, `Cirrhosis -> Liver Cirrhosis` 처럼 앞 수식어가
    질환을 바꾸지 않는 올바른 매칭이었다. 앞에 붙는 말이 해부 위치인지 원인인지는
    문자열로 가를 수 없다.

    그래서 거르지 않고 **`match` 열에 'contains' 라고 적어 감사 가능하게 둔다.**
    틀린 해소는 `setup/disease_alias.csv` 가 덮어쓴다 — 근거를 적어 두고 들어간다.
    이 수작업은 질환 **이름**에만 걸리므로, 어떤 미생물이 들어오는지는 바꾸지
    않는다. 축을 넓히는 기준 자체는 Disbiome 쪽에 그대로 있다.
    """
    import json, time, urllib.parse, urllib.request
    U = 'https://id.nlm.nih.gov/mesh/lookup/descriptor'

    def forms(n):
        f = []
        for part in [n] + re.split(r'\s*,\s*', n):
            part = re.sub(r'\s*\(.*?\)', '', part).strip().replace("'s", '').replace("'", '')
            if len(part) < 3:
                continue
            f.append(part)
            if part.lower().endswith('s'):
                f.append(part[:-1])
            f.append(re.sub(r'\bdisorders?\b', 'Disorder', part, flags=re.I))
        seen = []
        for x in f:
            if x not in seen:
                seen.append(x)
        return seen

    out = {}
    for i, n in enumerate(names):
        for form in forms(n):
            for mode in ('exact', 'contains'):
                q = U + '?' + urllib.parse.urlencode({'label': form, 'match': mode, 'limit': 5})
                try:
                    r = urllib.request.urlopen(urllib.request.Request(
                        q, headers={'User-Agent': 'ourkg/1.0'}), timeout=40)
                    res = json.load(r)
                except Exception:
                    res = []
                time.sleep(pause)
                if res:
                    out[n] = {'mesh_id': res[0]['resource'].rsplit('/', 1)[-1],
                              'mesh_label': res[0]['label'], 'term_used': form,
                              'match': mode}
                    break
            if n in out:
                break
        print(f'\r  MeSH 해소 {i + 1}/{len(names)} — {len(out)}', end='', flush=True)
    print()
    return out


def compound_microbe(sources=('kegg', 'vmh'), rank=None):
    """compound-미생물 링크를 **근거 수준을 걸러서** 읽는다.

    네 곳이 각자 `read_csv` 하고 있었고 아무도 `match_rank` 를 보지 않았다.
    그대로 두면 속 수준 링크가 종 수준과 같은 무게로 집계된다 — KEGG 링크
    14,918 중 **8,626(58%)**이 속 수준이라 과대평가가 작지 않다. 읽는 자리를
    하나로 합치고 거르는 기준을 여기 둔다.

    `rank`:
      'species'  종 수준 매칭만. **이름이 지정된 종을 묻는 질문**(§5.1 방법 1
                 `#6`·`#7` 은 Adlercreutzia equolifaciens, Bifidobacterium
                 longum 을 콕 집는다)에는 이쪽을 써야 한다. 속 링크로 답하면
                 "이 속의 어떤 유전체가" 를 "이 종이" 로 바꿔 읽는 것이다.
      None/'all' 전부. 커버리지를 말할 때와 KG 에 담을 때 쓴다 — 속 수준 링크도
                 실재하는 정보다. 버리지 않고 **구분해서** 담는다.

    VMH/AGORA2 쪽에는 `match_rank` 가 없다. 그쪽은 VMH 의 `ncbiId` 로 taxid 에
    직접 붙으므로 수준 문제가 없다 — 걸러낼 것이 없어 그대로 쓴다.
    """
    import pandas as pd
    out = []
    files = {'kegg': 'compound_microbe.csv', 'vmh': 'compound_microbe_vmh.csv'}
    for src in sources:
        path = outp(files[src])
        if not os.path.exists(path):
            continue
        df = pd.read_csv(path, dtype={'taxid': str})
        if src == 'kegg' and rank in ('species', 'genus'):
            df = df[df.get('match_rank', '') == rank]
        df = df[['taxid', 'kegg']].copy()
        df['source'] = src
        out.append(df)
    if not out:
        return pd.DataFrame(columns=['taxid', 'kegg', 'source'])
    df = pd.concat(out)
    # **정본 id 로 모은다.** 안 모으면 병합 taxid 를 가진 균이 두 번 세어진다
    # (taxid_alias 참조). 조인하는 쪽도 정본으로 맞춰야 한다.
    df['taxid'] = canon(df['taxid'])
    return df.drop_duplicates(['taxid', 'kegg'])


# 중재 행에서 "무중재 대조" 를 가리는 패턴. 대조군이 다른 식단이면 증감이
# "그 식단 대비" 라서 "먹으면 늘어난다" 로 읽을 수 없다.
GMD_NULL_CONTROL = re.compile(
    r'^(no\s|non[\s-]|placebo|habitual diet|normal chow|sedentary)', re.I)


def _gmd_parts(x):
    return [p.strip() for p in re.split(r'[;，]', str(x)) if p.strip() and p.strip() != '*']


def gutmdisorder_intervention(session=None):
    """gutMDisorder 의 **식이 중재** 행 → (중재, 미생물, 증감).

    `gutmdisorder()` 가 버리는 쪽이다. 저쪽은 "질환에서 늘어나는 균" 을 뽑으려고
    `Condition2 == Health` 만 남기는데, 중재 행은 Condition2 가 대조군이라 전부
    탈락한다. 그런데 **중재 행이야말로 `음식 → 미생물` 관측**이다 — 우리
    `E x F^T` 에 미생물이 들어갈 자리가 없는 구조 문제의 빠진 간선이다.

    **여기서도 방향을 믿을 수 있는 행만 남긴다.** 대조군이 무중재가 아니면
    증감이 "다른 식단 대비" 다. 실제로 식이 중재 메타행 147 중 **60 이
    다른 식단과의 대조**였다(저항전분 저 vs 고, 폴리덱스트로스 vs 옥수수섬유,
    저섬유/중지방 vs 저섬유/고지방 …). 그걸 섞으면 부호가 뒤집힌다.

    규칙: Condition1 에서 Condition2 에도 있는 항(동반질환·인구집단)을 뺀 것이
    **중재**다. 남은 Condition2 쪽 항이 없거나(동반질환만 적힌 대조군) 전부
    `No …`/`Placebo`/`Habitual diet` 류면 **무중재 대조**로 본다.
    Human · `InterventionType = Diet, Food, and Nutrition` 만 쓴다.

    열: intervention · taxid · organism · gmd_rank · alteration · pvalue
        · control · evidence · gmd_source
    """
    import requests
    S = session or requests.Session()
    rows = []
    for fn, msheet, asheet, txcol, evcol in GMD_FILES:
        blob = cached_bytes(fn, lambda fn=fn: S.get(GMD_URL + fn, timeout=300).content)
        meta = pd.read_excel(io.BytesIO(blob), sheet_name=msheet)
        assoc = pd.read_excel(io.BytesIO(blob), sheet_name=asheet)
        meta = meta[(meta.HumanOrMouse.astype(str).str.strip() == 'Human')
                    & (meta.ResearchType == GMD_INTERVENTION)
                    & (meta.InterventionType.astype(str)
                       .str.contains('Diet, Food', na=False))]
        keep = []
        for _, r in meta.iterrows():
            p1, p2 = _gmd_parts(r['Condition1']), _gmd_parts(r['Condition2'])
            iv = [x for x in p1 if x not in set(p2)]
            extra = [x for x in p2 if x not in set(p1)]
            if not iv:
                continue
            if extra and not all(GMD_NULL_CONTROL.match(x) for x in extra):
                continue                      # 다른 식단과의 대조 — 방향을 못 쓴다
            keep.append({'Index': r['Index'], 'intervention': ';'.join(iv),
                         'control': r['Condition2'], 'evidence': str(r[evcol])})
        if not keep:
            continue
        k = pd.DataFrame(keep)
        a = assoc.rename(columns={assoc.columns[0]: 'Index'}).merge(k, on='Index')
        for _, r in a.iterrows():
            if pd.isna(r[txcol]):
                continue
            alt = str(r['Alteration']).strip().lower()
            alt = {'increased': 'increase', 'decreased': 'decrease'}.get(alt, alt)
            rows.append({
                'intervention': r['intervention'], 'taxid': str(int(r[txcol])),
                'organism': r['GutMicrobe'],
                'gmd_rank': str(r['Classification']).strip().lower(),
                'alteration': alt, 'pvalue': r.get('PValue'),
                'control': r['control'], 'evidence': r['evidence'],
                'gmd_source': msheet})
    return pd.DataFrame(rows)


# 이 모듈을 처음 들일 때의 환경. `recommend_under` 가 여기로 되돌린다.
_ENV_BASE = dict(os.environ)


def adjusted_cosine(X, reported=None):
    """논문 식 (1) adjusted cosine similarity — **음식 × 음식** 유사도.

    `_recommend_one` 안에 8 줄로 있던 것을 떼어냈다. 이 8 줄에 **틀리기 쉬운
    선택이 네 개** 들어 있고, 그중 하나는 실제로 틀렸던 적이 있다 — 점수를
    재현하려고 임시로 쓴 코드가 **열 중심화**를 써서 파스타가 1 위로 나왔다.
    손계산과 맞출 수 있어야 그런 것이 바로 드러난다 (`tests.py`).

    네 선택
      ① **행 중심화** — 음식마다 자기 성분 평균을 뺀다(열이 아니다).
         adjusted cosine 의 정의이고, 논문 Fig.4(c) 의 "normalize the compounds
         in the two groups separately" 와는 **다른 축**이다.
      ② **공통 성분 마스크** — 분자는 두 음식이 **둘 다 값을 가진** 성분만
         더한다(공식 구현의 common 조건). 기본은 `M = (X != 0)` 이다.

         **여기에 숨은 혼동이 있다.** FDC 가 "측정했고 0 이다" 로 보고한 칸과
         "보고하지 않은" 칸이 `0` 으로 같아진다 — `food_compound_long` 779,094 행
         중 **229,759(29.5%)가 보고된 0** 이고 결측은 없다(`dropna` 로 빠진다).
         즉 기본 마스크는 **측정된 0 을 미측정으로 취급**한다. docstring 이 오래
         "둘 다 측정된 성분만" 이라고 적고 있었는데 구현은 그렇지 않았다 (§52).

         `reported` 에 **보고 여부 마스크**를 주면 그걸 쓴다. 바꿀 축이므로
         기본값은 논문 식 (1) 그대로 둔다 — 어느 쪽이 맞다고 단정하지 않고
         `SIM_MASK` 로 재 본다.
      ③ **분모는 전체 성분** — 식 (1) 그대로. 마스크를 분모에도 걸면 값이 달라진다.
      ④ **대각 0** — 자기 자신과의 유사도를 빼야 `P = D x S` 가 자기 점수를
         되먹이지 않는다.
    """
    import numpy as np
    Xc = X - X.mean(axis=1, keepdims=True)        # ① 행 중심화
    M = ((X != 0) if reported is None else reported).astype(float)   # ② 마스크
    num = (Xc * M) @ (Xc * M).T
    nrm = np.sqrt((Xc ** 2).sum(axis=1))          # ③ 분모는 전체 성분
    den = np.outer(nrm, nrm)
    S = np.divide(num, den, out=np.zeros_like(num), where=den > 0)
    np.fill_diagonal(S, 0.0)                      # ④ 대각 0
    return S


def apply_env(env, boot=None):
    """**최초 환경으로 되돌린 뒤** `env` 를 건다 (`recommend_under` 가 쓴다).

    `recommend_under` 안에 인라인으로 있던 것을 떼어냈다 — 이 되돌리기가
    빠졌을 때 쓸기 사이로 설정이 새어 `run_all.py` 가 죽었는데(RESULTS §40),
    그 동작을 **함수 단위로 시험할 수 있어야** 한다. `recommend` 를 돌리지
    않고 이 함수만 불러 확인한다 (`tests.py`).
    """
    for k in [k for k in os.environ if k not in _ENV_BASE]:
        del os.environ[k]
    for k, v in _ENV_BASE.items():
        if os.environ.get(k) != v:
            os.environ[k] = v
    os.environ.update(env or {})
    if boot:
        os.environ['BOOT_FRAC'], os.environ['BOOT_SEED'] = str(boot[0]), str(boot[1])


def recommend_under(env, quiet=True, boot=None):
    """환경변수를 걸고 `analyze.recommend` 를 한 번 돌려 결과를 돌려준다.

    `sweep` · `toperr` · `consensus` · `bootstrap` 네 곳이 같은 네 줄을
    각자 들고 있었다 —

        os.environ.update(env); import analyze
        importlib.reload(analyze); res = analyze.recommend(save=False)

    `reload` 가 필요한 이유는 `analyze` 가 모듈 적재 시점에 환경변수를 읽는
    자리가 있어서다. 그걸 잊으면 **앞 설정의 결과가 그대로 나온다** — 조용히
    틀리는 종류라 한 곳에 둔다.

    **먼저 처음 환경으로 되돌린다.** `update` 만 하면 설정에 적힌 키만 덮고
    앞 설정이 켠 키는 남는다. 한 프로세스에서 쓸기 15 종을 이어 돌리면 그게
    새어 `run_all.py` 가 마지막 단계에서 죽었다 — `simspace` 가 남긴
    `SIM_SPACE=effect` 와 `fcolumns` 의 `PCA_COMPONENTS=5` 가 겹쳐
    `(5916,5) x (66,)` broadcast 오류가 났다. 단독 실행은 되고 이어 돌리면
    깨지는 종류라 20 일 넘게 안 보였다 (§40).

    처음 환경으로 되돌리므로 **명령줄에서 준 값은 살고** 앞 쓸기가 남긴 것만
    지워진다 — 한 번의 호출 결과가 `env` 와 `boot` 로만 정해진다.

    `boot=(frac, seed)` 를 주면 부분표집 설정도 같이 건다(`consensus`·`bootstrap`).
    `quiet` 면 recommend 의 진행 출력을 삼킨다(반복이 수십 번이다).
    """
    import contextlib
    import importlib
    import io as _io
    apply_env(env, boot)
    import analyze
    importlib.reload(analyze)
    if not quiet:
        return analyze.recommend(save=False), analyze
    with contextlib.redirect_stdout(_io.StringIO()):
        return analyze.recommend(save=False), analyze


def sign_agree(a, b, n_perm=20000, seed=0):
    """부호일치 검정 — **귀무는 0.5 가 아니다.**

    두 부호 벡터의 일치율을 이항검정으로 0.5 에 대고 재고 있었다. **틀렸다.**
    양쪽이 치우쳐 있으면 무작위로 짝지어도 많이 맞는다 — `E_shrunk` 양수
    0.368 · `E_microbe` 양수 0.177 이면 독립 가정 기대 일치율이
    0.368·0.177 + 0.632·0.823 = **0.585** 다. 0.5 에 대고 재니 p=4.9e-5 가
    나왔는데 올바른 중심에서는 p=0.075 다(§48).

    한쪽을 섞어 귀무분포를 직접 만든다 — 주변분포 공식은 근사이고 순열이
    정확하다. 돌려주는 것: (일치율, 귀무평균, 순열 p, n).
    """
    import numpy as np
    a, b = np.sign(np.asarray(a)), np.sign(np.asarray(b))
    n = len(a)
    if n == 0:
        return float('nan'), float('nan'), float('nan'), 0
    obs = float((a == b).mean())
    rng = np.random.default_rng(seed)
    null = np.fromiter(((rng.permutation(a) == b).mean()
                        for _ in range(n_perm)), float, n_perm)
    return obs, float(null.mean()), float((null >= obs).mean()), n


def mdes(n, alpha, power=0.80, p0=0.5):
    """부호검정의 **최소검출효과** — n 과 유의수준에서 `power` 로 잡히는 부호일치.

    RESULTS §34 를 처음 쓸 때 "검정력 반론을 닫지 못했다" 로 끝냈다. **닫는
    방법을 데이터에서만 찾은 것이 잘못이었다** — 검정력은 계산할 수 있다.

    "효과가 없다" 를 증명할 수는 없지만 **"이 크기 이상은 없다"** 는 말할 수
    있다. 그게 열린 반론보다 훨씬 강한 진술이다.

    정규근사로 단측 검정력을 쓴다. `alpha` 에 BH 보정값을 넣으면 다중검정
    상황의 경계가 나온다.

    `p0` 는 **귀무 중심**이다. 0.5 를 박아 두고 있었는데 부호일치 검정의
    귀무는 주변분포에 따라 0.5 가 아니다(§48) — `sign_agree` 가 돌려주는
    귀무평균을 넣어야 경계가 올바른 중심에서 나온다.

    (`e_autism.py` 에 있었는데 §46 에서 주장 셋이 같이 쓰게 되어 올렸다.
    같은 식을 두 군데 두면 갈라진다 — `measured_links` 와 같은 이유다.)
    """
    from math import sqrt
    import numpy as np
    from scipy.stats import norm
    z = norm.isf(alpha)
    crit = p0 + z * sqrt(p0 * (1 - p0) / n)
    for p in np.arange(p0, 0.999, 0.001):
        if norm.sf((crit - p) / sqrt(p * (1 - p) / n)) >= power:
            return round(float(p), 3)
    return None


def mdes_auc(n1, n2, alpha, power=0.80):
    """Mann-Whitney **AUC** 의 최소검출효과 — 두 군 크기에서 잡히는 가장 작은 AUC.

    부호일치와 AUC 는 **둘 다 0.5 가 우연**이라 같은 자리에 놓고 읽을 수 있다.
    다만 분산이 다르다 — 귀무가설 아래 AUC 의 표준오차는 순위합 검정에서
    `sqrt((n1+n2+1)/(12·n1·n2))` 이고, 대립가설 아래에서는 Hanley-McNeil 의
    식을 써야 한다(AUC 가 0.5 에서 멀어지면 분산이 줄어든다).

    귀무 분산으로 임계값을 잡고 대립 분산으로 검정력을 재는 것은 `mdes` 와
    같은 구성이다.
    """
    from math import sqrt
    import numpy as np
    from scipy.stats import norm
    se0 = sqrt((n1 + n2 + 1) / (12 * n1 * n2))
    crit = 0.5 + norm.isf(alpha) * se0
    for a in np.arange(0.50, 0.999, 0.001):
        q1 = a / (2 - a)
        q2 = 2 * a * a / (1 + a)
        se = sqrt((a * (1 - a) + (n1 - 1) * (q1 - a * a)
                   + (n2 - 1) * (q2 - a * a)) / (n1 * n2))
        if se > 0 and norm.sf((crit - a) / se) >= power:
            return round(float(a), 3)
    return None


def depression_e(col=None):
    """ProMENDA 기반 `E` 표를 읽는다 (`out/compound_depression.csv`).

    같은 `read_csv(...).set_index('kegg')` 가 **11 곳**에 흩어져 있었다. 경로나
    인덱스 규약을 바꾸면 그만큼 고쳐야 하고, 한 곳을 놓치면 조용히 다른 것을
    본다 — `basis()` 가 점수와 다른 `E` 를 보여줬던 것이 그 계열이다.

    `col` 을 주면 그 열(Series)을, 안 주면 표 전체(DataFrame, index=kegg)를
    돌려준다. 없으면 만드는 법을 알려주고 멈춘다.
    """
    import sys
    import pandas as pd
    p = outp('compound_depression.csv')
    if not os.path.exists(p):
        sys.exit('compound_depression.csv 가 없다. '
                 'python3 ourkg/build.py promenda')
    d = pd.read_csv(p).set_index('kegg')
    return d[col] if col else d


def taxid_alias():
    """원 taxid → **정본(canonical) taxid** 표.

    외부 큐레이션은 폐기·병합된 NCBI taxid 를 들고 있다. NCBI 는 그런 id 로
    조회하면 현재 id 로 돌려주고 요청한 id 를 `AkaTaxIds` 에 넣는다
    (Disbiome 의 Klebsiella 160674, gutMDisorder 의 570 → 둘 다 570 이다).

    `build.microbe()` 가 요청 id 로도 키를 걸어 **더는 잃지 않는다**. 그런데
    요청 id 를 그대로 정체성으로 쓰면 두 가지가 틀어진다.
      ① 같은 균을 두 번 센다 — compound 링크 147 행이 중복이었다.
      ② 두 소스가 **서로 다른 균으로 보인다** — 그래서 방향 교차검사가 7 균을
         비교하지 못했다(공유 쌍 125 → 정규화하면 128).
    그래서 **정체성은 정본 id 로 모으고 원 id 는 별칭으로 남긴다.**
    """
    import pandas as pd
    p = outp('microbes.csv')
    if not os.path.exists(p):
        return {}
    m = pd.read_csv(p, dtype={'taxid': str, 'taxid_current': str})
    if 'taxid_current' not in m:
        return {}
    return {t: (c if isinstance(c, str) and c else t)
            for t, c in zip(m.taxid, m.taxid_current)}


def canon(series, alias=None):
    """taxid 열을 정본 id 로 바꾼다. 표에 없는 id 는 그대로 둔다."""
    a = alias if alias is not None else taxid_alias()
    return series.astype(str).map(lambda t: a.get(t, t))


def disease_key(name):
    """질환 이름을 **묶음 키**로 정규화한다 — 같은 질환이 둘로 세어지던 자리.

    §41 에서 `Parkinson Disease`(gutMDisorder)와 `Parkinson's Disease`
    (Disbiome)가 따로 들어와 **서로의 쌍**으로 검정에 올라온 것을 고쳤다.
    그때는 `mesh_id` 로 묶어서 해결했는데, MiKG 경로에는 `mesh_id` 가 없고
    (MiKG 자체 어휘다) 거기에 `Learning disorder` 와 `Learning disorders` 가
    **둘 다** 들어 있었다 — 질환 11 개 중 하나가 중복이라 쌍이 55 가 아니라
    45 여야 한다(§49).

    소유격·대소문자·기호를 지우고 단어 끝의 복수 `s` 를 접는다. 11 개 이름에
    적용했을 때 **의도한 하나만 합쳐지는지** 확인했다.
    """
    if not isinstance(name, str):
        return ''
    t = name.lower().replace("'s", '')
    t = re.sub(r'[^a-z0-9 ]', ' ', t)
    return ''.join(re.sub(r'(?<=[a-z]{3})s$', '', w) for w in t.split())


_GTDB_SUFFIX = re.compile(r'_[A-Z]+$')


def genus_key(name):
    """속 이름을 **조인 키**로 정규화한다 — 두 분류체계를 맞추는 자리.

    측정 상관 표(`compound_microbe_measured.csv`)의 속 이름은 분변 대사체
    모음(GMM)에서 오는데 그쪽은 **GTDB** 명명이고 우리 축은 **NCBI** 다.
    그냥 이름으로 조인하면 측정 쌍 39,574 중 **35,450(89.6%)이 버려졌다.**

    맞추는 것 둘:

    · **GTDB 접미사** `_A`·`_R`·`_B` 를 뗀다. GTDB 는 NCBI 속을 쪼개면서
      `Alistipes` -> `Alistipes_A`·`Alistipes_B` 로 쓴다. 떼면 측정 쌍이
      4,124 -> 6,255 로 **+53%** 붙는다. 다만 이것은 **근사**다 — 쪼개진
      조각을 더 넓은 NCBI 속에 되붙이는 셈이다. 우리 링크가 이미
      `match_rank=genus` 근사라 같은 수준이지만, 올려 읽으면 안 된다.
      (NCBI 속명에는 밑줄이 없어서 이 치환이 축 쪽을 건드릴 일은 없다 —
      확인했다: 축 791 행 중 밑줄 0.)

    · `Candidatus X`·`uncultured …` 는 **첫 토큰이 속이 아니다.**
      `Candidatus Soleaferrea` 의 속은 `Soleaferrea` 이고 측정 쪽에 그 이름이
      실제로 있다. `uncultured bacterium` 은 속이 없으므로 빈 키로 버린다.

    **대괄호는 떼지 않는다.** NCBI 의 `[Clostridium] innocuum` 은 "속 배치가
    의심스럽다" 는 표시이고 실제로 Clostridium 이 아니다(Erysipelotrichaceae).
    떼면 Clostridium 의 측정 상관이 그 균에 붙는다 — 커버리지는 늘지만
    **틀린 쪽으로** 늘어서 안 한다.
    """
    # NaN·None 은 빈 키다. `pd.Series.map` 으로 들어오면 float('nan') 이 와서
    # str() 을 거치면 'nan' 이라는 가짜 속이 생긴다.
    if name is None or not isinstance(name, str):
        return ''
    toks = name.split()
    if not toks:
        return ''
    g = toks[0]
    if g == 'uncultured':
        return ''
    if g == 'Candidatus':
        if len(toks) < 2:
            return ''
        g = toks[1]
    return _GTDB_SUFFIX.sub('', g)


VOTE_CONVENTIONS = ('pair', 'repeat', 'majority')


def direction_votes(dsel, convention=None):
    """`E_microbe` 투표의 **한 표 단위**를 정한다 — METHODS 의 사전 선언 참조.

    `dsel` 은 `taxid` · `outcome` 열을 가진 (균, 질환) 방향 표다. 돌려주는
    것은 투표에 쓸 행 집합이다.

    · `pair` (**주 규약**) — `(taxid, outcome)` 중복을 접는다. 한 균이 질환
      A 에서 Elevated, B 에서 Reduced 면 **양쪽에 한 표씩 들어가 상쇄된다.**
      근거는 통계가 아니라 이 KG 가 이미 선언한 정책이다 —
      `our:abundanceConflict` 는 "연관은 있고 방향은 모른다" 다(§32).
    · `repeat` (민감도) — 질환별 반복을 그대로 둔다. 이것은 **문헌 가중**
      양이다. 많이 연구된 균이 투표를 지배한다(한 균이 최대 12 표).
    · `majority` (민감도) — 균별 다수 방향 한 표. 동수면 버린다.
      `abundanceConflict` 정책과 충돌하므로 참고만 한다.

    `EMICROBE_VOTE` 로 바꾼다. 기본은 주 규약이다 — 두 모듈이 서로 다르게
    세고 있었고 그 차이로 결론이 갈렸다(§48).
    """
    import pandas as pd
    c = convention or os.environ.get('EMICROBE_VOTE', 'pair')
    if c not in VOTE_CONVENTIONS:
        raise ValueError(f'모르는 투표 규약 {c!r}. 가능: {VOTE_CONVENTIONS}')
    d = dsel[['taxid', 'outcome']]
    if c == 'repeat':
        return d.copy()
    if c == 'pair':
        return d.drop_duplicates()
    cnt = d.groupby(['taxid', 'outcome']).size().unstack(fill_value=0)
    out = []
    for tx, r in cnt.iterrows():
        top = r[r == r.max()]
        if len(top) == 1:                    # 동수는 버린다 (방향을 모른다)
            out.append((tx, top.index[0]))
    return pd.DataFrame(out, columns=['taxid', 'outcome'])


def measured_links():
    """측정 상관 링크(`metabolome_check.py build`)를 taxid 로 펼친다.

    원 표는 **속 수준**이다(분변 대사체 코호트가 속까지만 분해한다). 우리
    taxid 의 속명과 맞춰 펼친다. analyze.py 에만 있던 것을 두 모듈이 쓰게
    되면서 여기로 옮겼다 — compound_microbe 와 같은 자리에 둔다.

    조인 키는 `genus_key` 다 — 그냥 이름으로 붙이면 분류체계가 달라 90% 가
    떨어진다. 그 함수의 docstring 에 무엇을 맞추고 무엇을 **일부러 안
    맞추는지** 적어 뒀다.
    """
    import pandas as pd
    p = outp('compound_microbe_measured.csv')
    if not os.path.exists(p):
        return pd.DataFrame(columns=['taxid', 'kegg'])
    m = pd.read_csv(p)
    m['_gk'] = m['genus'].map(genus_key)
    mic = pd.read_csv(outp('microbes.csv'),
                      dtype={'taxid': str}).fillna('')
    mic['_gk'] = mic['name'].map(genus_key)
    m, mic = m[m._gk != ''], mic[mic._gk != '']
    out = m.merge(mic[['taxid', '_gk']], on='_gk')[['taxid', 'kegg']].copy()
    out['taxid'] = canon(out['taxid'])
    return out.drop_duplicates()


def mental_mesh():
    """KG 가 `ent:MentalDisorder` 하위로 올리는 MeSH descriptor 집합.

    `build.kg()` 는 `microbe_disease.csv` 의 `is_mental`(MeSH F03 판정) 에만
    `subClassOf MentalDisorder` 를 붙인다. Disbiome·gutMDisorder 블록은 중립
    `hasAssociation` 만 올린다. 그래서 "정신질환" 의 **정의는 MeSH 쪽**이고,
    어느 소스가 그 질환에 균을 붙였는지는 별개다. 이 둘을 섞으면 CSV 경로와
    KG 경로가 어긋난다 (§38).
    """
    import pandas as pd
    p = outp('microbe_disease.csv')
    if not os.path.exists(p):
        return set()
    md = pd.read_csv(p, dtype={'taxid': str})
    return set(md[md.is_mental.fillna(False).astype(bool)].mesh_id)


def mental_taxids(mesh=None):
    """정신질환 MeSH 에 연관된 미생물 taxid (**정본 기준**).

    `analyze.mental_taxids` 가 `microbe_disease.csv` + Disbiome 만 보고 있었다 —
    **gutMDisorder 가 빠져 있었다**(나중에 들어온 소스다). 그리고 정본 정규화를
    안 해서 같은 균을 두 id 로 셌다. 여기로 합친다.

    KG 질의(`?m hasMetabolites ?c ; hasAssociation ?d . ?d subClassOf
    MentalDisorder`)와 같은 뜻이 되도록 **세 소스 전부**에서 그 MeSH 에 붙은
    균을 모은다.
    """
    import pandas as pd
    mesh = mental_mesh() if mesh is None else mesh
    out = set()
    for fn in ('microbe_disease.csv', 'microbe_disease_disbiome.csv',
               'microbe_disease_gutmdisorder.csv'):
        p = outp(fn)
        if not os.path.exists(p):
            continue
        d = pd.read_csv(p, dtype={'taxid': str})
        out |= set(d[d.mesh_id.isin(mesh)].taxid)
    alias = taxid_alias()
    return {alias.get(t, t) for t in out}


def microbe_metabolites():
    """KG 의 `mpq:hasMetabolites` 와 **같은 범위**의 (taxid, kegg) 링크.

    `build.kg()` 는 KEGG 추론(종·속) · VMH/AGORA2 · 측정 상관을 모두 같은
    술어로 올린다. CSV 경로가 KEGG 만 보고 있어서 두 경로가 52 vs 71 로
    어긋났다 (§38).
    """
    import pandas as pd
    parts = [compound_microbe(), measured_links()]
    df = pd.concat([p[['taxid', 'kegg']] for p in parts if len(p)])
    df['taxid'] = canon(df['taxid'])
    return df.drop_duplicates()


def microbe_disease_direction():
    """(균, 질환) 쌍마다 **방향을 믿을 수 있는지** 판정해서 돌려준다.

    전에는 Disbiome 과 gutMDisorder 가 각자 `our:abundanceIn` 을 올렸다. 출처
    태그로만 갈라 두니 KG 를 쓰는 쪽이 모순을 직접 밟는다 — 두 소스가 공유하는
    **613 쌍 중 216(35%)이 방향이 반대**다(우연 50% 보다는 낫지만 3 쌍 중 1 쌍).
    각 소스는 자기 안에서도 어긋난다(Disbiome 7.1% · gutMDisorder 4.4%) —
    같은 균·질환을 다른 연구가 반대로 보고한 것이다.

    그래서 방향은 **쌍 단위로 먼저 합의를 보고** 올린다. 불일치 쌍을 버리지는
    않는다 — "연관은 있고 방향은 모른다" 가 실제로 우리가 아는 것이고, 버리면
    그 사실이 KG 에서 사라진다. `status` 로 구분해 담아 감사 가능하게 둔다.

    status:
      'agreed'    방향이 하나로 모인다. `direction` 이 Elevated/Reduced.
      'conflict'  Elevated 와 Reduced 가 같이 있다. `direction` 은 ''.
    열: taxid · mesh_id · disease · status · direction · n_sources · sources
        · n_elevated · n_reduced
    """
    import pandas as pd
    DIRECTIONAL = ('Elevated', 'Reduced')
    parts = []
    for fn, src in (('microbe_disease_disbiome.csv', 'Disbiome'),
                    ('microbe_disease_gutmdisorder.csv', 'gutMDisorder')):
        path = outp(fn)
        if not os.path.exists(path):
            continue
        d = pd.read_csv(path, dtype={'taxid': str})
        d = d[(d.get('is_mental', False) | d.get('is_neuro', False))
              & d.outcome.isin(DIRECTIONAL)]
        d = d[['taxid', 'mesh_id', 'disease', 'outcome']].copy()
        # 두 소스가 같은 균을 다른(병합 전/후) taxid 로 들고 있다 — 정본으로
        # 모아야 **같은 균으로 비교**된다. 안 모으면 7 균이 비교에서 빠진다.
        d['taxid'] = canon(d['taxid'])
        d['source'] = src
        parts.append(d)
    cols = ['taxid', 'mesh_id', 'disease', 'status', 'direction',
            'n_sources', 'sources', 'n_elevated', 'n_reduced']
    if not parts:
        return pd.DataFrame(columns=cols)
    a = pd.concat(parts).drop_duplicates(['taxid', 'mesh_id', 'outcome', 'source'])
    rows = []
    for (tx, mid), g in a.groupby(['taxid', 'mesh_id']):
        dirs = set(g.outcome)
        up = int((g.outcome == 'Elevated').sum())
        dn = int((g.outcome == 'Reduced').sum())
        rows.append({
            'taxid': tx, 'mesh_id': mid,
            # 라벨은 소스마다 표기가 달라 가장 긴 것을 쓴다(약어보다 정식 명칭).
            'disease': max(g.disease.astype(str), key=len),
            'status': 'agreed' if len(dirs) == 1 else 'conflict',
            'direction': dirs.pop() if len(dirs) == 1 else '',
            'n_sources': int(g.source.nunique()),
            'sources': '+'.join(sorted(set(g.source))),
            'n_elevated': up, 'n_reduced': dn})
    return pd.DataFrame(rows, columns=cols)


def kegg_map():
    """nutrient_id -> KEGG (논문/매핑표 ID 그대로).

    KEGG_ALIAS 는 **여기에 적용하지 않는다.** F 행렬의 ID 를 정식 ID 로 바꾸면
    ProMENDA 의 E 와 아미노산 13 개가 추가로 만나는데, 재 보니 A층이 엇갈린다 —
    비추천군 Bottom30 은 27 -> 30 으로 완벽해지지만 추천군 Top30 이 22 -> 15 로
    퇴행하고 상위가 마요네즈·버터로 바뀐다(아미노산이 E 에서 대부분 음(-)이라
    단백질이 많은 음식이 내려가고 지방·당이 올라간다). §18.9 적용 규칙 2 에 따라
    기각이다. 자세한 수치는 RESULTS.md 의 §3.2 절.

    KEGG_ALIAS 는 라벨·brite 분류·대사 경로를 **조회할 때만** 쓴다(build.kg()).
    """
    mp = pd.read_csv(os.path.join(BASE, 'setup', 'nutrient_kegg_map.csv'))
    mp = mp[mp['nutrient_kegg'].astype(str).str.startswith('C')]
    return mp


# 논문 §3.2 "we address overlaps in descriptions of food categories across
# different data resources through our self-defined mapping rules"
# branded_food 의 자유문자열 카테고리와 미분류 항목을 SR 28군으로 정규화한다.
# 순서대로 평가하고 먼저 맞는 규칙이 이긴다(구체 카테고리가 재료보다 앞).
CATEGORY_RULES = [
    (r'sausage|frankfurter|hot dog|luncheon|bologna|salami|bacon|ham\b|jerky',
     'Sausages and Luncheon Meats'),
    (r'restaurant|pizza|burger|sandwich|taco|burrito|fast food', 'Fast Foods'),
    (r'cheese|milk|yogurt|cream|dairy|butter|egg', 'Dairy and Egg Products'),
    (r'fish|salmon|tuna|shrimp|crab|shellfish|cod|tilapia|seafood|oyster',
     'Finfish and Shellfish Products'),
    (r'chicken|turkey|poultry|duck', 'Poultry Products'),
    (r'\bpork\b|sausage|pig', 'Pork Products'),
    (r'\bbeef\b|steak|veal|brisket', 'Beef Products'),
    (r'lamb|game|bison|venison', 'Lamb, Veal, and Game Products'),
    (r'bread|bakery|baked|cake|pie|cookie|muffin|roll|bun|cracker|pastry|tortilla',
     'Baked Products'),
    (r'candy|chocolate|sweet|dessert|syrup|sugar|ice cream|frozen novelt', 'Sweets'),
    (r'cereal|granola|oatmeal', 'Breakfast Cereals'),
    (r'grain|pasta|rice|noodle|flour|quinoa', 'Cereal Grains and Pasta'),
    (r'bean|lentil|legume|soy|tofu|chickpea|hummus|peanut butter',
     'Legumes and Legume Products'),
    (r'nut|seed|almond|cashew|walnut|pistachio', 'Nut and Seed Products'),
    (r'fruit|juice|berry|apple|banana|orange|grape', 'Fruits and Fruit Juices'),
    (r'vegetab|salad|potato|tomato|onion|carrot|broccoli|lettuce|mushroom',
     'Vegetables and Vegetable Products'),
    (r'\boil\b|\bfat\b|margarine|shortening|mayonnaise|dressing', 'Fats and Oils'),
    (r'soup|sauce|gravy|broth|salsa|condiment', 'Soups, Sauces, and Gravies'),
    (r'spice|herb|seasoning|pepper\b|\bsalt\b', 'Spices and Herbs'),
    (r'beer|wine|liquor|vodka|whisk|alcohol|rum\b', 'Alcoholic Beverages'),
    (r'drink|beverage|water|coffee|tea\b|soda|cola|smoothie|shake', 'Beverages'),
    (r'snack|chip|popcorn|pretzel|bar\b', 'Snacks'),
    (r'baby|infant|toddler', 'Baby Foods'),
    (r'meal|entree|side dish|dinner|bowl', 'Meals, Entrees, and Side Dishes'),
]
_CATEGORY_RE = [(re.compile(p), g) for p, g in CATEGORY_RULES]


def normalize_category(raw_category, food_name):
    """SR 28군 중 하나로. 숫자 id 로 이미 SR 군이면 그대로 둔다."""
    if raw_category in FDC_CATEGORY.values() and raw_category != 'Branded Food Products Database':
        return raw_category
    text = f'{raw_category} {food_name}'.lower()
    for rx, group in _CATEGORY_RE:
        if rx.search(text):
            return group
    return 'Unclassified'


# ------------------------------------------------------------------
# MENDA / ProMENDA 공통 극성 집계
#
# 두 데이터셋은 열 이름만 다르고 구조가 같다 (Up/Down + Study_type).
# 논문 §4.2.1 의 극성 규약과 Type1 반전은 PROBLEMS.md §7 에서 확정한 것을 쓴다.
# ------------------------------------------------------------------
UP_WORDS = {'up', 'upregulated', 'up-regulated', 'increased', 'increase', 'higher'}
DOWN_WORDS = {'down', 'downregulated', 'down-regulated', 'decreased', 'decrease', 'lower'}


def polarity(value):
    """원 표기 → 기본 해석. 우울증에서 증가 = 악화(-1), 감소 = +1."""
    v = str(value).lower().strip()
    if v in UP_WORDS:
        return -1
    if v in DOWN_WORDS:
        return 1
    return 0


def menda_consensus(df, kegg_col, reg_col, stype_col, name_col=None, study_col=None,
                    shrink_k=10):
    """MENDA 계열 테이블 → compound 별 극성 합의.

    논문 규약: Type1(우울증 vs 대조군)만 up = +1 로 뒤집는다.
    Type2~5 는 치료·반응 비교라 현재 해석(-1)이 이미 논문 규약과 같다.

    반환 열: kegg, name, pos, neg, n_study, n_record, direction, e_shrunk
      direction  다수결 +1 / -1 / 0
      e_shrunk   (pos-neg)/(pos+neg+K) — 근거가 얕으면 0 쪽으로 축소
    """
    d = df[df[kegg_col].astype(str).str.contains(r'C\d{5}', na=False)].copy()
    d['kegg'] = d[kegg_col].astype(str).str.extract(r'(C\d{5})')[0]
    d['incidence'] = d[reg_col].apply(polarity)
    if stype_col in d.columns:
        is_t1 = d[stype_col].astype(str) == 'Type1'
        d.loc[is_t1, 'incidence'] *= -1
    rows = []
    for kegg, sub in d.groupby('kegg'):
        pos = int((sub['incidence'] == 1).sum())
        neg = int((sub['incidence'] == -1).sum())
        rows.append({
            'kegg': kegg,
            'name': sub[name_col].iloc[0] if name_col else '',
            'pos': pos, 'neg': neg,
            'n_study': sub[study_col].nunique() if study_col else len(sub),
            'n_record': len(sub),
            'direction': 1 if pos > neg else (-1 if neg > pos else 0),
            'e_shrunk': (pos - neg) / (pos + neg + shrink_k),
        })
    return pd.DataFrame(rows), d
