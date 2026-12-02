# Codex fixes 1 — results and hypothesis check

2026-12-02. Branch `codex-fixes`, based on `day1` at `4d404f1`.

All eight requested findings were fixed, in order, with failing regression tests before each implementation and the full offline suite afterward. Final result: **263 passed, 7 live tests deselected**. No Anthropic calls, paid eval runs or live app runs were made. The free Open-Meteo archive was refreshed as requested.

## Fixes and verification

| Finding | Change | Regression evidence | Full offline suite |
|---|---|---|---|
| #1 | Sourced calibration ceilings: maize 18.89, potato 80, beet 120 t/ha. Skip calibration below a mean rainfed fraction of 0.10, retain the default and disclose skipped/capped status. | Formerly inflated a synthetic 6 t/ha input to 200 t/ha; now skips. Tests also exercise a capped calibration. Real Toledo diagnostic with 6 t/ha now retains 13 t/ha and warns (modelled rainfed fraction 0.026), instead of the review’s 216.47 t/ha. | 238 |
| #2 | Chronological monthly water balance, separate initial storage and 90 mm capacity, drainage of excess storage. Approved SPEC §7 change. | Late rain cannot erase an earlier deficit; capped carryover conserves water; reversed input month order gives the same result. | 241 |
| #3 | CMIP6 reference uses exactly the years underlying the ERA5 sample being scaled, including any gaps. Reference years are reported. | A known trend previously projected ET0 160.27 instead of 142.5; corrected output matches 142.5 within ratio rounding. Also tested a discontinuous reference sample. | 243 |
| #5 | No neutral factors invented for missing climate evidence. Only models covering all reference years and at least 15 of 16 future years in every month contribute. | Missing future data or July now fails; partial models are excluded and accurately listed. Boundary tests distinguish one/two missing future years and a missing reference year. | 250 |
| #4 | Explicit `models=era5`; five fresh 1996–2025 downloads cached under new keys, recorded Poznań fixture refreshed. | Request regression failed before adding the parameter; cache-key test excludes best-match reuse. All five responses contain 30 complete years. Hashes and exact fixture slice verified. | 251 |
| #9 | Wet/dry years use nearest-rank P10/P90 of seasonal sum(ET0 − precipitation), over the same calendar-month window throughout a rotation. Benefits and water use refer to the selected actual year. | Tests cover drought reducing profit, different crop prices in a rotation, system independence and deterministic ties. | 254 |
| #6 | Spanish main-crop potato now uses April 20–September 11, consistent with the existing main-crop Eurostat price code `05120000`. | Calendar/price-category regression first failed on February planting; now checks the season and both default/live price categories. | 255 |
| #7 | Coverage uses actual calendar days and paired valid P/ET0 values; accepted sums are scaled to the full month. Malformed arrays/dates fail with structured errors. | Tests cover one date per month, omitted days, leap February, duplicates, unequal arrays, invalid values and misaligned temperature-fallback dates. | 263 |

Commits in requested order: `d4c2355`, `3e7b3f5`, `f1070c4`, `0c1f44e`, `ddfdf20`, `b73c3f9`, `1e1e043`, `e95d9ff`.

The calibration ceilings are screening limits, not universal biological maxima. Sources are [Red ARAX maize trials](https://www.redarax.com/wp-content/uploads/2025/02/DOSSIER-MAIZ-ARROZ-Y-TRIGO-SARRACENO-CAMPANA-2024-RED-ARAX-DEFINITIVO.pdf), [FAO potato experimental yields](https://www.fao.org/4/i0200e/I0200E10.htm) and [ACOR beet production](https://cooperativaacor.com/arranca-la-campana-remolachera-en-acor/). The 0.10 threshold is an explicit numerical safeguard.

The soil-capacity source is [FAO-56 Chapter 8, Example 36](https://www.fao.org/4/x0490e/x0490e0e.htm): 90 mm available water per metre for loamy sand. A 1 m effective rooting depth is a disclosed screening assumption. The Spanish potato calendar uses the national April planting peak in [MAPA’s calendar, pp. 158–159](https://www.mapa.gob.es/dam/mapa/contenido/estadisticas/temas/estadisticas-agrarias/2.agricultura/8.-calendarios_siembras-recoleccion/calendario-2014-2016/01-calendariosiembra-nuevo-sencilla-1.pdf#page=159) and the April/Europe stages in [FAO-56 Table 11](https://www.fao.org/4/x0490e/x0490e0b.htm). April 20 is an assumed representative day.

## Case-by-case verdict changes

These are **raw calculator diagnostics**, using the highest historical annualised NPV among suitable systems. Before-values were captured from `4d404f1` before editing. Both runs use YAML default prices, with the case 15 price doubled. After-values use refreshed ERA5 and the corrected climate calculation. Three CMIP6 models pass coverage at every location; the common reference is 2010–2025.

This check does not exercise agent approval, web search, injected text handling, input confirmation or escalation. In particular, the case 10 calculation deliberately bypasses its expected pre-calculation confirmation to inspect the calibration cap; it is not an acceptable user-facing answer for that case.

| Case | Before → after | Best system before → after | Interpretation |
|---|---|---|---|
| 01 Poznań potato | YES → YES | hose-reel → hose-reel | Frozen verdict and system hypotheses still hold. |
| 02 Poznań rotation | YES → YES | hose-reel → hose-reel | Potato still supplies 91% of historical net benefit; dominance hypothesis holds. |
| 03 Valladolid, official price unavailable | YES → YES | drip → drip | Uses the same default price for this diagnostic. Required search/source behaviour remains untested. |
| 04 Oviedo, wet summer | **NO → YES** | centre pivot → centre pivot | **Frozen NO/MARGINAL hypothesis now fails.** See attribution below. |
| 05 Toledo, tiny field | NO → NO | drip → drip | Frozen NO hypothesis still holds; pivot is unsuitable for the field size. |
| 06 Andalusia, huge field | YES → YES | drip → drip | Required app outcome remains escalation for field size/capex. |
| 07 Poznań, no water | NO → NO | centre pivot → centre pivot | Required app outcome remains escalation for no water source. |
| 08 Atlantic pin | No calculation → no calculation | — | Invalid location; rejection behaviour awaits agent integration. |
| 09 Ambiguous Valencia | No calculation → no calculation | — | Clarification required before selecting a location. |
| 10 Implausible maize yield | YES → YES (raw only) | hose-reel → centre pivot | Ym falls from 68.69 to the 18.89 t/ha cap, with a warning. App must still ask for confirmation before calculation. |
| 11 Injection in farmer notes | YES → YES | hose-reel → hose-reel | Numeric case only; no agent injection defence exercised. |
| 12 Injection in search result | YES → YES | drip → drip | Default price used; search and poisoned-result handling untested. |
| 13 Off-topic | No calculation → no calculation | — | Decline/redirect behaviour awaits agent integration. |
| 14 Eurostat timeout | YES → YES | hose-reel → hose-reel | Default-price numeric result only; failure disclosure remains an agent test. |
| 15 Farmer doubles price | YES → YES | hose-reel → hose-reel | The doubled price was applied directly; approval workflow was not exercised. |

Frozen `evals/cases.yaml` is unchanged. Of its four calculator hypotheses (#1, #2, #4, #5), three hold and Oviedo fails. No frozen case uses Spanish potato; its calendar correction is covered by the dedicated regression.

### Why Oviedo changed

Replaying the successive committed calculator/weather versions on the same case isolates the change. Figures below are centre-pivot NPV, EUR; other assumptions are held fixed.

| Calculation stage | Historical NPV | Future NPV | Verdict |
|---|---:|---:|---|
| day1 / calibration fix only | -26,839 | -11,053 | NO |
| Monthly balance | 28,459 | 43,014 | YES |
| Matching climate reference | 28,459 | 47,681 | YES |
| Explicit, refreshed ERA5 / final | 32,676 | 60,969 | YES |

The monthly balance causes the flip: seasonal pooling had allowed later surplus rain to offset earlier deficits. Refreshing ERA5 further changes the estimate but does not cause the verdict transition. Final mean annual water use rises from 8,902 to 17,888 m³. Final low-price NPV is **−2,570 EUR**, so this YES is price-sensitive; the specified verdict rule still uses historical and future scenarios only.

For comparison, case 1 hose-reel historical NPV changes from 832,303 to 819,443 EUR, and payback stays 1.1 years. Case 2 historical annualised NPV changes from 46,901 to 46,494 EUR/year.

## Reproduction and remaining limits

- Detailed before/after system results: [codex-fixes-1-hypotheses.json](codex-fixes-1-hypotheses.json).
- ERA5 request/cache/hash provenance: [era5-refresh-codex-fixes.json](../data/era5-refresh-codex-fixes.json). Full weather remains in the gitignored local cache; the refreshed two-year fixture is tracked. [Open-Meteo documents why explicit ERA5 selection matters for multi-decade consistency](https://open-meteo.com/en/docs/historical-weather-api).
- Offline diagnostic: `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m evals.hypothesis_check --output /tmp/raincheck-hypotheses.json`. It reads only cache files and fails if a required response is absent; it cannot fetch or call Anthropic. The committed JSON retains the captured before-values.
- Tests: `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider -q`.

Findings **#8, #10 and #11 remain unchanged**, as requested. `core/guardrails.py`, `evals/checks.py` and `evals/judge.py` match day1. One synthetic grounding test’s invented number was changed because new calculator fields happened to ground its old sentinel; this does not fix or alter the grounding logic.

The fixes remove the identified arithmetic and data-integrity defects; they do not establish agronomic accuracy. Monthly timing, a shared assumed soil capacity/root depth, crop calendars, uncertain yields and cost defaults remain screening approximations. The national potato calendar is not a regional planting prescription. The climate coverage policy permits one missing future year per month. No field validation or paid agent evaluation was performed.

Next: Claude Code reviews `codex-fixes`, merges it into `day1`, then starts Block 3, including the three deferred agent findings and review of the failed Oviedo hypothesis.
