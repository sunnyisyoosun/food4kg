# 개별 추천 — KNHANES × ourkg 설계 계획

> **2026-11-29: only the first step (estimating E) has been measured — see §10.** 나머지는 아직 **계획**이다. 수치가 나오면
> `RESULTS.md` 에 절을 열고, 결론만 이쪽으로 당겨 온다. 계획과 결과를 같은
> 문서에 섞으면 "하려던 것" 과 "된 것" 이 구별되지 않는다.

작성 2026-11-27. 과제 요구는 "KNHANES 로 **개별** 추천" 이고, 우리가 이미 가진
KG 와 **합쳐서** 하려는 것이다.

---

## 0. 이것은 세 번째 트랙이다

| 트랙 | 하는 일 | 위치 |
|---|---|---|
| 역설계 + 부분 재현 | 논문 입력을 되짚어 수치를 맞춘다 | `analyse/` · `REPRODUCTION.md` |
| 재구축 + 확장 | 현재 공개 데이터로 다시 만든다 (**집단** 추천) | `ourkg/` |
| **개별 추천** | 개인 데이터로 사람마다 다른 답을 낸다 | **이 문서** |

앞 두 트랙과 **섞지 않는다.** 특히 평가 기준이 다르다 — 앞 트랙은 "논문 Top30
과 겹치는가" 로 재는데, 개별 추천은 **사람마다 답이 달라야 성공**이므로 그 자를
쓸 수 없다. 자를 따로 정한다 (§6).

그리고 이 트랙의 가치 기준도 논문 답 재현율이 아니다 — `METHODS.md` §0 과 같다.
"개별성이 실제로 나오는가 · 영양학적으로 틀리지 않는가 · 근거를 추적할 수
있는가" 로 고른다.

---

## 1. 설계 한 줄

> **개인 데이터는 compound 공간에서만 쓰고, 음식 추천은 우리 `F` 가 한다.**

KNHANES 식품코드와 FDC 음식을 1:1 로 잇는 일(수천 건 수작업)을 피하는 유일한
길이다. KNHANES 가 주는 **개인별 영양소 섭취 총량**을 `NUT2KEGG`
(`nhanes.py`) 와 같은 방식으로 KEGG 축에 올리면, 개인과 우리 KG 가 **compound
라는 공통 축**에서 만난다.

```
KNHANES 개인 영양소 총량 ──NUT2KEGG──> 개인 compound 벡터
                                            │
우리 KG: E (극성) · F (음식×compound) · S ──┴──> 개인별 음식 순위
```

예외는 방법 D(협업필터) 뿐이다. 거기만 음식 축 매핑이 필요하고, 그래서 뒤로
미룬다 (§4-D).

---

## 2. 데이터 받기

### 확인된 것

- **승인 절차는 없다.** 과거의 이메일 로그인 → 이용계획서 → 요청승인 절차를
  질병관리본부가 폐지했다. 홈페이지에서 조사연도 → 이용지침서 → 데이터파일
  순으로 **즉시** 받는다. 형식은 **SAS 또는 SPSS 중 선택**.
  (학회 공지 2건, §9 출처)
- **PHQ-9 은 2년 주기**로 들어간다. **2014 · 2016 · 2018 · 2020 · 2022** 가
  확인된다. 판정은 `PHQ-9 >= 10` 이 관행이고 `nhanes.py` 와 같은 기준이다.
- 받는 곳: https://knhanes.kdca.go.kr/knhanes/rawDataDwnld/rawDataDwnld.do
  (자바스크립트로만 렌더링된다 — `curl`·fetch 로는 API 에러 JSON 만 온다.
  브라우저로 들어가야 한다.)

### 아직 확인 안 된 것

- 회원가입이 필요한지. (2012~2014 년 학회 안내에는 "회원가입 후" 라고 적혀
  있으나 현재 화면을 확인하지 못했다.)
- 메뉴에 `원시자료` 와 별도로 **`학술연구자료신청(절차/신청안내)`** 이 있다.
  후자는 연계DB·제한자료용으로 보이고 일반 원시자료는 아닐 것으로 **추정**한다.
  확인 필요.
- 현재 제공 파일이 `sas7bdat` 인지, 주기별로 어떤 단위로 쪼개지는지.

### 받을 것

| | 무엇 | 왜 |
|---|---|---|
| 1 | 2014 · 2016 · 2018 · 2020 (가능하면 2022) SAS 파일 | PHQ-9 수록 주기 |
| 2 | **각 연도 이용지침서(변수 코드북)** | 변수명이 주기마다 바뀐다. 이것 없이는 못 쓴다 |
| 3 | 식품섭취조사 중 **개인별 영양소 총량** 쪽 | §1 설계가 쓰는 것. 식품단위 상세(`NUTR`)가 아니다 |
| 4 | 건강설문(우울 PHQ-9) · 검진(혈압·혈당·지질·eGFR·BMI) | E 추정과 §4-C 제약 |

### 읽을 때의 함정

- `pd.read_sas(path, format='sas7bdat', encoding='cp949')` — **인코딩이
  함정**이다. 기본값으로 읽으면 한글 레이블이 깨진다.
- `.sav` 를 고르면 `pyreadstat` 의존성이 는다. README 설치 목록을 안 늘리려고
  SAS 쪽을 쓴다 (`nhanes.py` 가 `statsmodels` 를 피한 것과 같은 이유).
- **복합표본설계다.** 가중치(`wt_itvex` 등)·층·집락을 안 쓰면 추정이 편향된다.
  `nhanes.py` 는 가중치를 쓰지 않으니, 여기서 보정하면 그 자체가 개선 항목이다.
- 주기를 합칠 때 가중치를 **주기 수로 나눠야** 한다. 그냥 쌓으면 표본이
  과대평가된다.

---

## 3. 그대로 붙이면 깨지는 세 곳

이미 레포에 기록된 실패라 미리 못 박는다. **이 셋을 안 막으면 전에 기각된 것과
똑같은 결과가 나온다.**

### (1) 음식 축이 다르다
KNHANES 는 국가표준식품성분표 식품코드, 우리 `F` 는 FDC 음식.
→ **막는 법:** §1 의 compound 공간 설계. 방법 D 만 예외.

### (2) `F` 의 100 g 기준 — 가장 위험하다
`E_MODE=nhanes` 도 (`RESULTS` §15d), `all+auto` 도 (§12) **같은 이유로
기각**됐다. 말린 향신료·영양 강화 분말이 상위를 먹는다. g/100 g 기준에서
미량영양소 농도가 극단적으로 높기 때문이다.

개인화하면 미량영양소 가중이 **더 커지므로 이 문제가 악화된다.**
→ **막는 법:** 개인 추천에는 **1회 섭취량(FNDDS portion) 기준 `F`** 를 쓴다.
§15e 에서 서빙 기준 `F` 를 기각했지만 그건 **논문 재현 지표**로 잰 것이고,
개별 추천에서는 판단이 달라진다. 다시 켠다.
→ **게이트:** Top-10 에 향신료·강화분말·시럽통조림이 들어오면 **그 설정은
버린다** (§6 마지막 줄).

### (3) `E` 는 집단 평균이라 개인화가 아니다
`D = E × Fᵀ` 는 모든 사람에게 같은 값이다. `E` 나 `D` 중 하나를 사람에 따라
바꾸지 않으면 전원에게 같은 답이 나온다. **이게 디폴트 실패 모드다.**
→ **막는 법:** 방법 A 가 `D` 를, 방법 B 가 `E` 를 개인화한다.
→ **게이트:** 사람 간 Top-10 Jaccard 를 **반드시 먼저 본다** (§6 첫 줄).

---

## 4. 방법 네 가지

### A. 결핍/과잉 프로파일 × KG 극성  ★ 본체

개인 *u* 의 섭취를 compound 축에 올려 **gap 벡터**를 만든다.

```
g_u[c] = (권장섭취 - 실제섭취) / 권장섭취        ← KDRIs 2020, 성·연령별
         나트륨·당·포화지방은 상한 기준으로 부호 반전
score_u(f) = Σ_c  F[f,c] · clip(g_u[c]) · E[c] · 신뢰도[c]
```

- `g_u` 가 사람마다 다르므로 추천이 **진짜로 갈린다**.
- `E` 가 극성(우울증 축)을, `g_u` 가 크기를 준다 → "부족하고 + 우울증에 이로운"
  compound 를 많이 든 음식이 뜬다.
- **설명이 바로 나온다:** "엽산 섭취가 권장의 54%, 엽산은 우울증 음성 연관
  (ProMENDA·NHANES 둘 다 +) → 시금치·렌틸". 근거 추적이 우리 KG 의 강점이다.
- 구현 비용 낮음. KDRIs 표(약 20 영양소 × 성·연령군) 입력이 거의 전부다.
- **PHQ-9 이 필요 없다.** 2번 분기(아래)에서 B 가 막혀도 A 는 살아 있다.

### B. 하위군별 `E`  — 논문 알고리즘에 가장 충실

`nhanes.py` 의 회귀를 KNHANES 로 돌리되 **전체 표본 하나가 아니라 층별로** 돈다.

```
층: 성별 × 연령대(19-39 / 40-64 / 65+) × [우울군 PHQ-9>=10 / 대조군]
    → E_g (compound 극성), q<0.05 만 채택
개인 u → 자기 층 g → P_u = (E_g × Fᵀ) × S
```

- 구조(`P = D×S`)를 그대로 두고 `E` 만 바꾸므로 **기존 코드 재사용률이 가장
  높다** (`e_mode` 에 모드 하나 추가).
- **위험:** 층별 n 이 작아지면 계수가 불안정하다. NHANES 전체 4,774 명에서도
  47 종 중 24 종만 q<0.05 였으니, 6~8 층으로 쪼개면 유의 compound 가 급감한다.
  → **shrinkage 필수** (층 계수를 전체 계수 쪽으로 축소). `shrunk` 모드와 같은
  패턴이다.
- **다주기를 합치지 말고 홀드아웃으로 쓴다.** §20 에서 다주기를 합쳤을 때 `E` 가
  나빠진 전례가 있다. 2014·2016 으로 추정 → 2018·2020 으로 검증.
- **외부 대조군이 있다:** JNH 2023 (수산물 섭취 ↔ PHQ-9, KNHANES 2014~2020,
  §9) 이 이미 같은 데이터로 식품군-우울 연관을 봤다. 우리 `E` 부호가 선행연구와
  맞는지 댈 수 있다. §15d 에서 NHANES `E` 와 ProMENDA 부호일치가 0.517(우연)
  이었던 것처럼, 이번엔 **기댈 기준이 있다.**

### C. 건강상태 하드 제약  ★ 본체
> 개인화의 실질은 점수보다 **제약**에서 나온다.

KNHANES 검진·설문에서 개인의 금기·주의 compound 를 뽑아 **필터 + 재순위**.

| 상태 | 제약 |
|---|---|
| 고혈압 | `C01330`(나트륨) 상한, 칼륨 가점 |
| 당뇨 / 내당능장애 | 당·정제탄수 상한 |
| 만성신장질환 | 칼륨 · 인(`C06262`) 상한 |
| 이상지질 | 포화지방산(`C00249`, `C01530`) 상한 |

- **규칙끼리 충돌한다** — 고혈압은 칼륨 가점, CKD 는 칼륨 상한. **우선순위를
  명시해야 한다** (안전 쪽, 즉 상한이 이긴다).
- **제약의 근거는 KG 추론이 아니라 KDRIs · 진료지침으로 둔다.** §18 에 "합병증
  추론에 증거가 없다" 가 기록돼 있다. KG 합병증 축은 **설명 경로로만** 쓴다.

### D. 섭취 이력 협업필터  — 비교군 · 수용성 보정

KNHANES 24시간 회상을 `(사람 × 식품) 섭취량` 행렬로 보면 그대로
implicit-feedback CF 데이터다.

```
S_cf  섭취 공동출현 기반 item-item 유사도
S_kg  우리 KG 의 성분 기반 유사도
최종 = α·S_cf + (1-α)·S_kg      → α 는 sweep
```

- **왜 필요한가:** A·B·C 는 영양학적으로 옳지만 "**안 먹을 음식**" 을 추천할 수
  있다. CF 가 "비슷한 한국인이 실제로 먹는 것" 을 줘서 누른다. 미국 FDC 음식만
  추천하는 문제도 이 축이 완화한다.
- 수업 과제의 "추천시스템" 틀에 가장 잘 맞는다 — CF vs 콘텐츠, cold-start,
  sparsity 논점이 자연히 생긴다.
- **음식 축 매핑을 피할 수 없다.** 단 **상위 300 다빈도 식품만** 매핑하면 섭취량
  커버리지 대부분을 잡는다. 전수 매핑은 불필요.
- 백분위 순위 평균 결합은 §25 에 이미 구현돼 있다.

---

## 5. 조합과 실행 순서

**A + C 를 본체, B 를 개인화 깊이, D 를 비교군.**

```
1단계  C : 금기 제약으로 후보 음식 필터            (안전)
2단계  A : gap × E 로 점수                         (개별성 · 설명)
3단계  B : E 를 개인의 층 E_g 로 교체              (논문 충실)
4단계  D : CF 순위와 백분위 앙상블로 결합          (수용성)
```

A·C 만으로 "개별 추천" 이 성립하고 설명 경로가 KG 로 끝까지 추적된다. B 는
비용이 싸지만 층별 n 때문에 효과가 안 날 수 있다. D 는 매핑 비용이 있다.

---

## 6. 평가 — 자를 먼저 정한다

**개별 추천에는 정답이 없다.** 레포의 기존 기준(논문 Top30 겹침)은 **쓸 수
없다** — 사람마다 다른 답을 내는 게 목표다. 그래서 자를 **코드 짜기 전에**
정해 둔다. 안 그러면 나온 결과를 보고 자를 고르게 된다 (`METHODS.md` §0 의
fitting 과 같은 함정).

| 지표 | 방법 | 막으려는 실패 |
|---|---|---|
| **개별성** | 사람 간 Top-10 Jaccard 중앙값 | 전원에게 같은 답 — **디폴트 실패** |
| **gap 축소** | 추천 3품을 섭취에 더했을 때 KDRIs 미달 영양소 수 감소 | 영양학적 무의미 |
| **제약 위반** | 추천 중 금기 compound 초과 건수 = 0 | 위험 추천 |
| **결과 정합** | 추천 점수 높은 식단을 실제로 먹는 사람의 PHQ-9 가 낮은가 (KNHANES 내 횡단) | `E` 방향 오류 |
| **홀드아웃** | 앞 주기로 `E_g` → 뒤 주기로 검증 | 과적합 (§20 전례) |
| **상식 검정** | Top-10 에 향신료 · 강화분말 · 시럽통조림이 있는가 | 100 g 기준 폭주 (§12 · §15d **재발**) |

마지막 줄은 농담이 아니다. **두 번 실패한 지점이라 게이트로 둔다.**

---

## 7. 작업 체크리스트

데이터 받기 전에 할 수 있는 것과 받아야 하는 것을 나눈다.

### 받기 전에 할 수 있다
- [ ] `setup/kdris.csv` — KDRIs 2020, 성·연령군 × 영양소 (권장 / 충분 / 상한)
- [ ] 1회 섭취량 기준 `F` 복원 — FNDDS portion. §15e 코드가 남아 있으면 되살린다
- [ ] `ourkg/personalize.py` 골격 + §6 지표 6 개
- [ ] **가상 프로파일 5명**으로 먼저 돌린다 — 건강한 청년 / 고혈압 중년 /
      당뇨+우울 노인 / 저체중 여성 / CKD 환자.
      **개별성(Jaccard)이 여기서 안 나오면 실제 데이터로 넘어가지 않는다.**

### 데이터를 받아야 한다
- [ ] 브라우저로 KNHANES 접속 — 회원가입 여부 · 파일 형식 확인하고 §2 를 고친다
- [ ] 2014 · 2016 · 2018 · 2020 SAS + **이용지침서**
- [ ] `ourkg/knhanes.py` — `nhanes.py` 를 틀로: 영양소 변수 → `NUT2KEGG` 확장,
      복합표본 가중치, `cp949`
- [ ] A·C 를 실제 표본으로
- [ ] B — 층별 `E_g` + shrinkage + 홀드아웃
- [ ] D — 상위 300 식품 매핑 후 별도 모듈

### 분기 하나
> **PHQ-9 수록 주기를 못 받으면 B 를 포기하고 A+C 로 간다.**
> A·C 는 우울 척도가 필요 없고 KG 의 기존 `E` 를 그대로 쓴다.
> 이 분기를 먼저 확인해야 설계가 안 흔들린다.

---

## 8. 결정하지 않은 것

적어 두지 않으면 나중에 "정한 것" 으로 착각한다.

- `E` 를 A 에서 어느 소스로 쓸지 — ProMENDA / NHANES / KNHANES 신규 / 앙상블.
  §27 에서 질적 판단이 두 번 틀렸으므로 **측정해서 정한다.**
- `clip(g_u)` 의 범위. 결핍을 어디서 자를지 (과도하면 한 영양소가 점수를 지배).
- `신뢰도[c]` 의 정의 — q 값 기반인지 소스 수 기반인지.
- C 의 제약을 하드 필터로 둘지 페널티로 둘지. 하드면 후보가 과하게 줄 수 있다.
- 추천 단위 — 단품인지 식단(끼니 조합)인지. 과제 요구를 다시 읽어야 한다.

---

## 10. Progress log

### 2026-11-29 — Data check and KNHANES `E` (`ourkg/knhanes.py`)

**Confirmed from the data** (2022 and 2024 SAS files, 9th-cycle codebook)

- **PHQ-9 is present in both 2022 and 2024** (`BP_PHQ_1`–`9`, total `mh_PHQ_S`).
  Codebook p.152 says "9th cycle, years 1 and 3 (2022, 2024) only". 8 = not applicable, 9 = unknown.
- Adults with a complete PHQ-9 and a completed nutrition survey: **4,565** in 2022
  (PHQ-9>=10: 208) and **5,421** in 2024 (234).
- **The 24-hour recall covers one day per person.** In 24RC each ID has a single
  `N_DAY`. The NHANES-style evaluation (recommend from day 1, score on day 2) is
  not possible here.
- 24RC is recorded per **ingredient, not per dish** (median 70–73 rows per person,
  about 2,300 ingredient codes). **2024 has English names (`N_ENAME`) for 98.4%**
  of rows, so mapping to FDC for method D may be easier than expected.
- SAS strings **mix UTF-8 and CP949**. Reading with `encoding='cp949'` crashes
  (unlike the assumption in §2). `knhanes.decode` tries both.
- Of the 28 nutrients, **16 map to a single KEGG compound**. Fatty acids are only
  given as SFA, MUFA, PUFA, n-3 and n-6 totals, so they cannot be split by chain.
  The harmful side of the NHANES `E` (saturated fatty acid chains) is missing here.

**Result** — estimate on 2022, validate on 2024

```
compounds 16 — q<0.05: 5 (phosphorus, beta-carotene, cholesterol, folate, potassium)
partial correlation of the person score with PHQ-9 in 2024
(adjusted for age, sex, log energy, income, education, smoking, BMI)
  KNHANES (2022 estimate)  r=-0.0455 (95% -0.0734 to -0.0176)
  Equal weights (all +1)   r=-0.0372 (95% -0.0648 to -0.0099)
  ProMENDA                 r=-0.0278 (95% -0.0552 to +0.0019)
  NHANES                   r=-0.0459 (95% -0.0734 to -0.0177)
```

- **All 16 compounds have β<0 (all beneficial).** That is also why sign agreement
  with NHANES is 1.000. `E` probably measures one common factor ("eats more of all
  nutrients") rather than telling compounds apart: the equal-weight control gives
  almost the same r (the intervals overlap).
- The NHANES `E` fits Korean 2024 data equally well. A weighting built on another
  country's data transfers, which is worth noting.
- The effect is small (|r| about 0.05), and the study is observational, not causal.

### 2026-11-29 — KDRI table (`setup/kdris.csv`, `setup/kdris_limits.csv`)

- Source: **2025 KDRI** (published 2025-12-31), Korean summary pages xi–xx. The
  2020 edition named in §7 has been replaced. The errata (third revision,
  2026-03-16) only changes the pregnancy iron EAR, so adult values are unaffected.
- `kdris.csv`: 18 nutrients × 2 sexes × 5 adult age groups (19-29, 30-49, 50-64,
  65-74, 75+). Values were read by column position from the PDF text and checked
  against page images. Tests compare spot values with the source.
- `kdris_limits.csv`: cholesterol < 300 mg/day, saturated fat < 7% and total sugar
  ≤ 20% of energy (p.xi). These are for method C.
- `knhanes.requirement(table, sex, age)` gives each person's target (RNI, or AI if
  there is no RNI) and upper bound (UL, or CDRR for sodium).
- Not included: folate UL (applies to synthetic folic acid only), niacin UL
  (nicotinic acid only), magnesium UL (non-food sources only). The vitamin A UL
  applies to preformed retinol.

Share of KNHANES 2024 adults (n=5,856) below the target on the recall day:
vitamin D 96%, vitamin E 91%, vitamin A 86%, calcium 84%, vitamin C 81%,
potassium 77%, folate 74% … iron 49%, zinc 43%. Sodium is above the CDRR for 68%.
**These are single-day intakes, not usual intakes.** Day-to-day variation makes
"below target" look more common than it is, so a gap from one day is a rough
signal. With most people short of most nutrients, `clip(g_u)` (§8) matters.

### 2026-11-30 — Methods A + C on five virtual profiles (`ourkg/personalize.py`)

*History: numbers in this subsection and the next are from before the energy cap,
UL rule and diversity rule. Current numbers are in "Serving energy cap, KDRI ULs
and a diversity rule" below.*

The §7 gate: five profiles built from KNHANES 2024 medians of the matching sex and
age group (healthy young man, hypertensive middle-aged man, diabetic and
depressed older woman, underweight young woman, CKD older man). Intakes are
scaled and health flags are set by hand. Output: `out/analysis/personalize_profiles.csv`.

**Setup decisions**

- Amounts are per serving: FDC food_portion median, **ignoring portions over
  500 g** (the first run ranked whole turkeys and pork shoulders on top because
  "1 turkey" was one of the portions).
- Foods not eaten in their listed form are removed before ranking: the
  `toperr.POWDER` names plus dry raw legumes, defatted meals, fortified
  "formulated bars", dry milk and frozen concentrates (first run's top lists).
  11,481 curated foods remain.
- One serving counts for at most 100% of a nutrient target, so a fortified food
  cannot win by 10×.
- Method C hard limits per serving (25% of a daily limit): sodium for
  hypertension, potassium and phosphorus for CKD, sugars for diabetes,
  cholesterol for dyslipidemia. The 25% share is our choice, not a guideline.

**Result** (E sources: equal weights, KNHANES, NHANES, ProMENDA)

| Check (§6) | Result |
|---|---|
| Individuality (median Top-10 Jaccard between profiles) | 0.00–0.38; lists differ, CKD most |
| Constraint violations | 0 in every run |
| Sanity errors in Top-10 (`toperr` rules) | 0–4, all ModiMedDiet "extras" (fast-food sandwiches, organ meat) |
| Nutrients below target after adding the Top-3 | 6–12 → 0–5 |
| Same profile, KNHANES vs equal weights | 1–7 of 10 foods shared |

- The lists are now mostly soybeans, fish, leafy greens, nuts, wheat germ and liver.
- The first version let **fortified products** in (enriched ready-to-eat cereal,
  vitamin-fortified peanut butter, protein drinks). `FORTIFIED` now drops them,
  together with cold breakfast cereals as a group (most are fortified without
  saying so). Flours, uncooked rice/lentils, fish oil and juice concentrates are
  dropped by `NOT_AS_EATEN`. Numbers in the table are after these filters.
- The "gap reduction" check is **close to circular**: the method picks foods that
  fill gaps, so it almost always passes. It shows the code works, not that the
  recommendation is good.
- KNHANES and NHANES E change the lists compared with equal weights, but §10
  showed they hardly beat equal weights on PHQ-9. A different list is not yet a
  better list.

**Implication for method A** — if every `E` has the same sign, `g_u × E` becomes
almost the same as "foods that fill the nutrients you lack", and little of the
depression axis remains. Choose the `E` source **by measurement** as §8 says, and
always report equal weights as a control.

### 2026-11-30 — Methods A + C on every KNHANES 2024 adult (`personalize.py real`)

5,856 adults (19+, complete recall-day intake). Health flags from exam values:
hypertension 866, diabetes 729, dyslipidemia 1,059, CKD 173, none 3,642. PHQ-9 ≥ 10:
234. Only aggregates are written (`personalize_knhanes.csv`,
`personalize_knhanes_foods.csv`); per-person lists are not saved, since KNHANES
microdata may not be redistributed. Counts are unweighted (`wt_tot` not used).

| Check | Equal weights | KNHANES E |
|---|---|---|
| Distinct Top-10 lists | 3,760 of 5,856 | 2,773 of 5,856 |
| Median Jaccard, random pairs | 0.05 | 0.11 |
| Constraint violations | 0 | 0 |
| Top-10 foods hit by a `toperr` rule | 8.7% | 8.9% |
| Nutrients below target, before → after Top-3 (median) | 8 → 1 | 8 → 1 |
| Most frequent food (share of people) | green soybeans 64% | green soybeans 69% |

- **Lists are personal, but a few foods dominate.** Almost every list is unique,
  yet green soybeans, dried oriental radish, rice bran, wheat germ, roasted
  soybeans and peanuts appear in 25–69% of lists. These foods are dense in many
  KDRI nutrients at once, so they fill most gaps for most people.
- **KNHANES E makes lists less personal** than equal weights (fewer distinct lists,
  higher overlap): its weights favour the same few nutrients for everyone.
- Method C shrinks the candidate pool most for CKD (median 6,464 of 11,190 foods,
  after the potassium and phosphorus limits); people in the CKD group get more
  similar lists to each other (median Jaccard 0.18 with equal weights).
- **Dried foods are still a problem.** Dried radish and dried agar are scored on
  the dried weight of an FDC portion, which overstates what one eats.
- PHQ-9 ≥ 10 people get lists like everyone else; with one recall day and no
  follow-up, KNHANES cannot tell whether the lists would help mood (§6).

### 2026-11-30 — Serving energy cap, KDRI ULs and a diversity rule

The real-person run showed three problems: FDC "1 cup" portions made dense foods
look like one serving (1 cup of peanuts = 145 g = 820 kcal, 1 cup of dried radish
= 116 g); a list could hold several livers; and the same few foods filled most
lists. Changes in `personalize.py`:

- **Energy cap per serving** (`cap_by_energy`): at most 200 kcal per serving,
  100 kcal for vegetables (energy from `food_form.csv`). Our choice, not a guideline.
- **KDRI UL for everyone** (`ul_room`): one serving may not push intake over the UL
  of vitamin A (checked against retinol, as the UL is for preformed vitamin A),
  vitamin D, vitamin C, calcium, phosphorus, iron or zinc. Niacin and folate ULs
  refer to supplement forms and are not used. This removes beef and pork liver.
- **Diversity rule** (`diversify`): one food per name stem (all organ meats share
  one stem), at most 3 foods per FDC food group, from the 300 best foods with a
  positive score.
- More filters: energy drinks, crude brans and germs, seed flours, defatted
  products, meat extender, and the American Indian/Alaska Native food group
  (regional foods a Korean user cannot buy).

**Virtual profiles** (`personalize_profiles.csv`, all four E sources)

| Check | Result |
|---|---|
| Individuality (median Jaccard between profiles) | 0.00–0.29 |
| Constraint violations | 0 |
| Sanity errors in Top-10 (`toperr`) | 0 in every list (before: 0–4) |
| Food groups per Top-10 | 4–6 |
| Nutrients below target after the Top-3 | 6–12 → 0–6 |

**Every KNHANES 2024 adult** (`personalize_knhanes.csv`; `plain` = Top-10 by score,
`diversified` = with the diversity rule; both after the cap, UL and filters)

| Check | Equal, plain | Equal, diversified | KNHANES E, plain | KNHANES E, diversified |
|---|---|---|---|---|
| Distinct Top-10 lists (of 5,856) | 3,408 | 4,687 | 3,577 | 4,369 |
| Food groups per list (median) | 2 | 6 | 3 | 5 |
| Share of people given the most frequent food | 48% | 50% | 37% | 43% |
| Top-10 foods hit by a `toperr` rule | 1.3% | 1.7% | 4.2% | 1.6% |
| Constraint violations | 0 | 0 | 0 | 0 |
| Nutrients below target, before → after Top-3 (median) | 8 → 2 | 8 → 2 | 8 → 2 | 8 → 2 |

- Compared with the run before these changes (most frequent food 64–69%, 8.7–8.9%
  of foods hit by a `toperr` rule), **one food dominates less and far fewer foods
  break a sanity rule**.
- The diversity rule makes lists more varied (2–3 → 5–6 food groups) and more
  distinct between people, at no cost in gap coverage. It does not stop the
  single best food from reaching many people (it slightly raises the top share).
- 30 (equal) and 46 (KNHANES E) people get fewer than 10 foods: they have almost
  no gap, so few foods score above 0.
- **The foods are still American.** Brussels sprouts, mustard spinach, canned
  salmon, emu and BOLTHOUSE juice are fine nutrient sources, but not what a
  Korean adult eats. Method D (map the ~300 most eaten KNHANES ingredients to
  FDC) is the next step to rank familiar foods and to check realism against
  what people actually ate.
- The CKD list still contains "Water, NFS" with a near-zero score; with the
  potassium and phosphorus limits few foods fill a gap.

### 2026-11-30 — Method D step 1: KNHANES ingredient → FDC candidate sheet (`ourkg/knhanes_map.py`)

Why: every list above is made of American foods. To rank foods Korean adults
actually eat (and to build the CF axis of §4-D), the most eaten KNHANES ingredient
codes need an FDC link.

- **Top 300 ingredient codes** of KNHANES 2024 adults (19+) cover **86.8%** of all
  grams eaten. Ranked by total grams (`share_g`, `cum_share_g`).
- **English names:** `N_ENAME` for most codes; 16 brand items (e.g. colas) have no
  English name and no generic code to borrow one from (`ename_source = none`).
- **Candidates:** Foundation and SR Legacy foods only (ingredient-level, like
  24RC; no baby food). Score = character + word TF-IDF similarity, + 0.15 when the
  head noun matches, − 0.15 per extra head word ("Rice flour" for "Rice"), and a
  small penalty when kcal/100 g differs from the KNHANES value.
- **Confidence:** `high` = score ≥ 0.6 and energy within ×1.5; `medium` = score ≥ 0.4;
  `low` below; `none` = no English name. Only `high` rows get a pre-filled `fdc_id`.

| Confidence | Codes | Share of all grams |
|---|---|---|
| high | 96 | 39.5% |
| medium | 110 | 21.1% |
| low | 78 | 23.5% |
| none | 16 | 2.8% |

- A spot check of the `high` rows finds most right, but some are wrong in a
  telling way: orange → orange juice, tomato → green tomato, radish leaf → radish
  root, meat dumpling → potato dumpling. **Every row needs a human look**, `high`
  included.
- 35 codes (11.5% of grams) are Korean-specific foods (kimchi varieties, soju,
  makgeolli, gochujang, ssamjang, eomuk, tteok, sikhye) with no close FDC food.
  They should be `no_match` or an explicitly approximate link with a `note`.

**How to review** (`setup/knhanes_fdc_map.csv`, opens in Excel; do not re-save as
`.xlsx`)

1. Work from the top: rank order is grams order, so the first 100 rows matter most.
2. If `cand1`, `cand2` or `cand3` is right, put its id in `fdc_id`.
3. If none is right, search: `python3 ourkg/knhanes_map.py search oranges raw`,
   then put the id in `fdc_id`.
4. Set `review` to `ok` (pre-filled id is right), `changed` (you edited it) or
   `no_match`. Use `note` for approximations ("brown glutinous rice → brown rice").
5. Re-running `knhanes_map.py` keeps every row with a `review` value.

**Reviewed: the top 100 rows** (68.4% of all grams). An assistant drafted a link
for each row (often another candidate or a searched FDC food, e.g. orange ->
"Oranges, raw, all commercial varieties", Asian pear for Singo, whole milk for
milk, zucchini for aehobak, potsticker for meat dumpling, colas and beers for brand
items), and a team member checked every row in a side-by-side checklist. Result:
81 `ok`, 2 `changed` (low-calorie cola; brand coffee mix, see rows 201–300),
17 `no_match` (soju, makgeolli, radish kimchi varieties, gochujang, eomuk,
garaetteok, fresh Chinese noodles, siraegi, cream bun, kongnamul). Kongnamul was
set to `no_match` on review because FDC sprouted soybeans are far denser and would
overstate nutrients per gram. Baechu kimchi is linked to "Cabbage, kimchi"
although FDC energy is lower. Linked rows cover **62.4% of all grams**.

**Reviewed: rows 101–200** (12.2% of all grams), same process: 70 `ok`, 1 `changed`
(brand instant rice -> precooked white rice; that FDC item is enriched, which
Korean rice is not), 29 `no_match` (soju, makgeolli, ssamjang, sikhye, sundae, more kimchi types, tteok, dotorimuk, gosari, chamchwi,
yuzu and jujube tea, energy and sports drinks, fresh noodles). Approximate links
kept with a `note`: doenjang -> miso, gochugaru -> sun-dried hot chile, Korean
baked or steamed sweet potato -> baked sweet potato (FDC much lower in energy).
**Top 200 linked rows cover 70.8% of all grams.**

**Reviewed: rows 201–300** (6.2% of all grams): 64 `ok`, 4 `changed`, 32 `no_match`
(soju, makgeolli, Korean soy sauce, chogochujang, galbitang, perilla leaves,
minari, doraji, rice cakes, flavored milks, dried anchovies, hairtail, dried
miyeok, misutgaru, tonic and sports drinks). The reviewer's own choices: coffee mix
-> sweetened instant coffee with creamer, maesil drink -> canned apricots, pork
head meat -> spareribs, protein powder -> Muscle Milk (fortified, so filtered out
of recommendations anyway). Rank 88 (a brand coffee mix) was then linked to the
same food as rank 204 so both coffee mixes are treated alike.

**All 300 rows are reviewed: 215 `ok`, 7 `changed`, 78 `no_match`. Linked rows
cover 75.4% of all grams eaten by KNHANES 2024 adults.**

### 2026-11-30 — Korean food pool and a realism check (`personalize.py real`)

The reviewed links give a **Korean pool**: FDC foods that stand for ingredients
Korean adults ate (162 foods after the personalize filters; raw rice, dry noodles
and fortified chocolate milk drop out). `run_real` now writes a third list per
person, `korean` (same score and diversity rule, Korean pool only), and three
realism measures taken from KNHANES itself, not from the score:

- `familiar_share_mean`: mean share of adults who ate a recommended food that day
- `ate_share_mean`: share of a person's Top-10 that the person ate that day
- `korean_food_share`: share of recommended foods inside the Korean pool

Fixes found on the way: `FORTIFIED` matched "unfortified" and "without added
vitamin A and vitamin D", and `NOT_AS_EATEN` matched "dry roasted" (almonds),
while "Wheat flour, ..." and raw pearled barley slipped through. The six milk
codes were relinked to the same FDC milk **without** added vitamins A and D, since
Korean milk is mostly unfortified.

Every KNHANES 2024 adult (5,856; recall day found for 5,851):

| | Equal, diversified | Equal, Korean | KNHANES E, diversified | KNHANES E, Korean |
|---|---|---|---|---|
| Recommended foods in the Korean pool | 2.5% | 100% | 2.8% | 100% |
| Adults who ate a recommended food that day (mean) | 0.1% | 5.3% | 0.1% | 6.7% |
| Top-10 foods the person ate that day | 0.1% | 4.5% | 0.1% | 5.9% |
| Nutrients below target, before → after Top-3 (median) | 8 → 2 | 8 → 2 | 8 → 2 | 8 → 2 |
| Constraint violations | 0 | 0 | 0 | 0 |
| Distinct Top-10 lists | 4,717 | 1,448 | 4,387 | 2,198 |
| Share of people given the most frequent food | 50% | 90% | 43% | 76% |
| People with fewer than 10 foods | 30 | 148 | 46 | 322 |

- **The Korean pool makes lists about 40–60 times more familiar at no cost in
  gap coverage.** The median person still goes from 8 to 2 nutrients below target
  after the Top-3.
- **The cost is variety.** 162 foods are few: Atlantic mackerel is in 90% of
  equal-weight lists, broccoli in 76% of KNHANES-E lists, and up to 322 people get
  a short list. Many Korean staples are `no_match` (kimchi types, tteok, doenjang
  products, dried anchovy, miyeok), so the pool leans on Western-named foods.
- Typical Korean-pool lists: mackerel, halibut (for gwangeo), canned tuna, boiled
  broccoli and spinach, mango, orange, gold kiwi, kefir (for drinking yogurt),
  lean pork leg, chicken breast, mung bean sprouts, tofu.
- Recall-day hits measure familiarity, not benefit: a food a person already ate
  is a realistic suggestion but not necessarily a needed one.

### 2026-11-30 — Familiarity bonus instead of a hard Korean pool

A soft version of the Korean pool: every curated food stays a candidate, and a
food's score is multiplied by `1 + λ · min(familiarity / 5%, 1)` (`familiarity_bonus`;
5% is about the median familiarity in the Korean pool). Foods outside the pool get
no bonus, and a food that fills no gap stays at 0. λ = 0.5, 1, 2
(`blend_0.5`, `blend_1`, `blend_2`), all with the diversity rule.

KNHANES E, every 2024 adult:

| | diversified (λ = 0) | blend_0.5 | blend_1 | blend_2 | Korean only |
|---|---|---|---|---|---|
| Recommended foods in the Korean pool | 2.8% | 29.7% | 50.2% | 68.0% | 100% |
| Adults who ate a recommended food that day (mean) | 0.1% | 2.2% | 3.6% | 5.3% | 6.7% |
| Top-10 foods the person ate that day | 0.1% | 1.4% | 2.6% | 4.1% | 5.9% |
| Nutrients below target after Top-3 (median, before = 8) | 2 | 2 | 2 | 2 | 2 |
| Distinct Top-10 lists | 4,387 | 4,295 | 3,480 | 2,827 | 2,198 |
| Share of people given the most frequent food | 43% | 46% | 58% | 73% | 76% |
| People with fewer than 10 foods | 46 | 46 | 46 | 46 | 322 |

- **λ = 2 gets most of the familiarity of the Korean-only list** (5.3% vs 6.7%)
  **without its short lists** (46 vs 322 people) and with more distinct lists
  (2,827 vs 2,198). λ = 1 is a middle point: half the foods are Korean-pool
  foods, and lists stay more varied.
- Gap coverage and constraint violations do not change with λ.
- With equal weights, Atlantic mackerel is in about 90% of lists at every λ ≥ 0.5:
  under equal weights it fills the most gaps, so the dominance comes from the
  weights, not from the pool.
- Which λ is "right" cannot be read from KNHANES: familiarity and variety trade
  off, and nothing here measures whether people would follow the list.

### 2026-11-30 — Method D: CF on recall days and a hybrid with the nutrition score (`ourkg/knhanes_cf.py`)

Items: the 162 Korean-pool foods. Train: the (person × food) eaten/not-eaten
matrix of 4,945 KNHANES **2022** adults. Test: 5,738 **2024** adults with at least
5 pool foods on their recall day; 20% of each person's foods are hidden and every
method ranks the rest (no person is in both years). Similarities: `S_cf` =
co-occurrence cosine, `S_kg` = cosine of the foods' compound profiles in our KG,
`S(a) = a·S_cf + (1-a)·S_kg`. Baseline: popularity in 2022.

recall@10 (NDCG@10) of the hidden foods (`personalize_cf_eval.csv`):

| Method | All 162 foods | Without the 19 staples |
|---|---|---|
| Popularity | 0.591 (0.583) | 0.343 (0.209) |
| CF, a = 1 | **0.616 (0.607)** | **0.391 (0.279)** |
| a = 0.75 | 0.601 (0.560) | 0.356 (0.259) |
| a = 0.5 | 0.449 (0.456) | 0.307 (0.236) |
| a = 0.25 | 0.417 (0.418) | 0.281 (0.215) |
| KG only, a = 0 | 0.147 (0.105) | 0.099 (0.054) |

- Staples = foods eaten by more than 30% of 2022 adults (garlic, salt, onions,
  sesame oil, soy sauce, kimchi, ...). With them, popularity is hard to beat.
  **Without them, CF beats popularity clearly** (recall +14%, NDCG +34%), so the
  co-occurrence matrix carries personal eating patterns, not only popularity.
- **KG similarity does not predict what people eat together**, and mixing it in
  only lowers CF. Our KG measures what a food contains; acceptability is a
  different axis. The KG's role stays in the nutrition score (method A).

Hybrid on the same split (`personalize_cf_hybrid.csv`): candidates = pool foods
not visible to the model and allowed by method C; rank by
`beta·pct(CF) + (1-beta)·pct(nutrition score, KNHANES E)`.

| beta (CF weight) | recall@10 of hidden foods | Nutrients below target after Top-3 (median / mean; before = 8) |
|---|---|---|
| 0 (nutrition only) | 0.038 | 2 / 2.31 |
| 0.25 | 0.115 | 2 / 2.48 |
| 0.5 | 0.194 | 3 / 3.43 |
| 0.75 | 0.322 | 4 / 4.14 |
| 1 (CF only) | 0.589 | 7 / 6.65 |

- **beta = 0.25 triples acceptability** (0.04 → 0.12) for a small loss of benefit
  (mean 2.31 → 2.48 nutrients below target; median unchanged). Above 0.5 the list
  fills with staples and condiments and the nutrition benefit is mostly lost.
- No constraint violations at any beta (method C runs first).
- The trade-off is the main result of method D: acceptability and benefit pull in
  different directions, and the plan's "CF as a comparison group and acceptability
  correction" (§4-D) is the right role for it, at a small weight.
- Limits: one recall day per person, so "would eat" is approximated by "ate on
  that day"; staples dominate the raw numbers; nothing here measures mood.

### 2026-12-01 — The final pipeline with one default setting (`ourkg/knhanes_final.py`)

All parts in one pipeline, with one default: **KNHANES E, familiarity bonus
λ = 2, CF mix β = 0.25, diversity rule**. For one person: needs → safety filter
(method C) → nutrition score (method A, foods with a positive score) → familiarity
bonus → CF mix by percentile rank (CF score 0 outside the Korean pool) → diversity
rule → Top-10. Evaluated as in `knhanes_cf.py`: 5,738 KNHANES 2024 adults, 20% of
each person's Korean-pool recall foods hidden, the visible ones not recommended
back. Four settings on the same people and split (`personalize_final.csv`):

| | Nutrition only | + familiarity (λ 2) | + CF (β 0.25) | **Final (both)** |
|---|---|---|---|---|
| Nutrients below target after Top-3 (median / mean; before = 8) | 2 / 2.15 | 2 / 2.31 | 2 / 2.44 | **2 / 2.47** |
| Constraint violations | 0 | 0 | 0 | **0** |
| Recommended foods in the Korean pool | 2.7% | 69.5% | 82.4% | **90.3%** |
| Adults who ate a recommended food that day (mean) | 0.1% | 5.4% | 4.4% | **11.2%** |
| Hidden recall-day foods found in the Top-10 (recall@10) | 0.0002 | 0.024 | 0.019 | **0.065** |
| Distinct Top-10 lists | 4,279 | 3,231 | 2,912 | **3,370** |
| Share of people given the most frequent food | 42% | 75% | 72% | **85%** |

- **The two acceptability parts add up.** Together they find hidden recall-day
  foods 2.7 times as often as either alone and lift familiarity to 11.2%, while
  the median person still goes from 8 to 2 nutrients below target (mean 2.15 →
  2.47). No setting breaks a limit.
- **The price is concentration.** Atlantic mackerel is in 85% of final lists,
  and spinach, chicken breast, orange and canned tuna in about half. These foods
  fill many gaps and are familiar, so most people get them.
- Typical final list: mackerel, spinach, chicken breast, orange, canned tuna,
  lean pork leg, mung bean sprouts, Korean radish, strawberries, green chili,
  halibut (for gwangeo), pork dumplings.

---

## 9. 출처

| 무엇 | 출처 |
|---|---|
| 승인 절차 폐지 · SAS/SPSS 선택 | 대한결핵및호흡기학회 공지 <https://www.lungkorea.org/bbs/?number=4646&mode=view&code=notice02> · 한국지질·동맥경화학회 <https://lipid.or.kr/conferences_journals/news.php?boardid=academy_news&idx=294&mode=view> (둘 다 2012~2014 시점) |
| 회원가입 후 다운로드 | 대한내분비학회 <http://m.endocrinology.or.kr/bigdata/?sub_depth=3> (2012~2014 시점) |
| PHQ-9 수록 주기 2014·2016·2018·2020 | JNH 2023, 수산물 섭취와 우울증 <https://e-jnh.org/DOIx.php?id=10.4163%2Fjnh.2023.56.6.702> |
| PHQ-9 "2년 단위로 포함" · 2018·2020·2022 | KNHANES 2018–2022 우울 분석 <https://koreascience.kr/article/JAKO202519043203424.pdf> |
| 원시자료 다운로드 | <https://knhanes.kdca.go.kr/knhanes/rawDataDwnld/rawDataDwnld.do> |
