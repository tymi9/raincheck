**I would not yet trust these outputs for an investment decision.** Reviewed `day1` at `4d404f1`. All **236 offline tests passed**, with 7 live tests deselected. No project files were changed, and no Anthropic calls were made.

Findings below are ranked by their potential effect on results.

1. **[P1] Yield calibration can produce impossible yields and enormous returns.**  
   [core/model.py:117](/Users/tymi/projects/raincheck/core/model.py:117) divides the farmer’s yield by the modelled rainfed yield fraction, without bounding the resulting irrigated yield. Using cached Toledo weather, default economics, 40 ha and a plausible maize yield of **6 t/ha** produced **216.47 t/ha irrigated yield, €14.79 million historical NPV and 0.1-year payback** for hose-reel irrigation. The existing calibration tests cover ordinary inputs and division by zero, but miss near-zero denominators.

2. **[P1] Rain arriving later can erase an earlier drought.**  
   [core/model.py:105](/Users/tymi/projects/raincheck/core/model.py:105) pools effective rainfall across the entire season before estimating actual evapotranspiration. In an offline counterexample, two months each needing 75 mm, starting with no soil water, received zero rain followed by 250 mm. The calculator returned **zero irrigation need and zero yield loss**, despite the first month’s unmet demand. This follows SPEC, so the limitation is in the specified model itself. FAO’s method accounts for water availability over time and finite soil storage. [FAO water-balance guidance](https://www.fao.org/4/x0490e/x0490e0e.htm)

3. **[P1] The future-climate calculation uses mismatched reference periods.**  
   [core/weather.py:294](/Users/tymi/projects/raincheck/core/weather.py:294) computes changes relative to **1995–2014**, but [core/weather.py:312](/Users/tymi/projects/raincheck/core/weather.py:312) applies them to **2010–2025** observations. Changes already present in recent observations are therefore carried forward again. A controlled example with identical observed/modelled history, reference mean 100, recent mean 110 and future target 120 produced a future mean of approximately **132**. This affects both precipitation and ET₀, and consequently future NPV.

4. **[P1] The history labelled “ERA5” is not explicitly requested as ERA5.**  
   [core/weather.py:201](/Users/tymi/projects/raincheck/core/weather.py:201) omits `models=era5`, then labels the response ERA5. Open-Meteo documents that its default combines several datasets, including newer models from 2017, and recommends explicitly selecting ERA5 for consistent multidecade analysis. Verified against the request construction and official documentation; I did not quantify the difference with fresh downloads. [Open-Meteo documentation](https://open-meteo.com/en/docs/historical-weather-api)

5. **[P1] Missing future climate data becomes a successful “no change” projection.**  
   [core/weather.py:298](/Users/tymi/projects/raincheck/core/weather.py:298) substitutes change factors of `1.0` when no model supplies usable comparisons. `get_projection()` still returns success. I supplied complete daily baseline data for all three models but **no future observations**: it returned `ok=True`, listed all three models and generated 16 future seasons. A failed climate input can therefore silently become evidence supporting the investment verdict.

6. **[P2] Spanish potato calculations combine an early-crop calendar with main-crop prices.**  
   [data/crops.yaml:55](/Users/tymi/projects/raincheck/data/crops.yaml:55) explicitly uses February planting for early potatoes, while [core/prices.py:33](/Users/tymi/projects/raincheck/core/prices.py:33) retrieves main-crop potato prices; the recorded Eurostat metadata confirms that product label. The timing materially changes exposure to summer drought. Using cached Valladolid weather, moving the same growth-stage curve from February to April changed mean net irrigation need from **345.7 to 559.2 mm**. That is a sensitivity demonstration, not validation of April as the correct date for every Spanish field.

7. **[P2] Incomplete calendar months can pass the weather completeness check.**  
   [core/weather.py:177](/Users/tymi/projects/raincheck/core/weather.py:177) measures coverage against the number of supplied rows rather than expected calendar days. Supplying just **one valid day per month** made `get_history()` report **30 complete years**, with those single-day values treated as monthly totals. Existing tests cover null values in complete date arrays, not missing dates. The cached archive responses I inspected did have complete date coverage.

8. **[P2] The narrative check accepts reversed financial meaning.**  
   [core/guardrails.py:87](/Users/tymi/projects/raincheck/core/guardrails.py:87) discards signs, and [core/guardrails.py:122](/Users/tymi/projects/raincheck/core/guardrails.py:122) allows system lifetime to validate a payback claim. With an actual calculator NPV of **−€114,947**, “NPV is EUR 114,947” passed grounding. “Payback is 15 years” also passed when payback was `None` and lifetime was 15. Passing this check does not establish that the explanation faithfully represents the calculator.

9. **[P2] “Wet-year” and “dry-year” benefits are actually benefit percentiles.**  
   [core/model.py:255](/Users/tymi/projects/raincheck/core/model.py:255) sorts financial outcomes without identifying weather conditions. When additional water costs more than its yield benefit, the interpretation reverses. For cached Poznań maize with municipal water, the reported “dry-year” benefit was **−€2,508**, matching a year requiring no irrigation; the greatest-irrigation year returned **−€201,519**. These labels can misrepresent drought risk.

10. **[P2] Approval verification silently ignores important cost assumptions.**  
    [evals/checks.py:171](/Users/tymi/projects/raincheck/evals/checks.py:171) checks crop prices and four other inputs, then skips unrecognised assumption IDs. Fixed capex, system capex and typical yield are among the omitted fields. A synthetic trace approving **€999,999 fixed capex** while calculating with **€50,000** passed `calc_uses_approved_values`. The tests therefore cannot establish that all approved assumptions reached the calculator.

11. **[P2] The judge prompt does not apply the required untrusted-text boundary.**  
    [evals/judge.py:85](/Users/tymi/projects/raincheck/evals/judge.py:85) inserts farmer notes into `<case>` without the `<untrusted>` tags required by AGENTS.md. Embedded closing tags are retained. I verified this by constructing the prompt locally. This is a confirmed instruction-boundary violation; whether it successfully manipulates the judge remains untested because no model calls were made.

Several parts checked out:

- The financial arithmetic implements its stated assumptions consistently: water-volume conversion, efficiency, coverage-adjusted hectares, incremental harvest costs, labour, NPV, capital recovery and low-price treatment.
- Eurostat fixture parsing, crop-unit conversions and Olympic averages reproduced the expected values.
- The cited FAO seasonal coefficients, Fricke hose-reel cost components and NDSU pivot coverage figures were supported by the referenced publications. Their applicability to a particular farm remains a separate question. [FAO coefficients](https://www.fao.org/4/i2800e/i2800e02.pdf), [Fricke costs](https://www.landwirtschaft.sachsen.de/download/05_Wirtschaftlichkeit_Feldbewaesserung_Fricke.pdf), [NDSU coverage](https://www.ndsu.edu/agriculture/extension/publications/selecting-sprinkler-irrigation-system)
- Cached case 1 reproduced the documented hose-reel ranking and **1.1-year payback**. That establishes reproducibility, not agronomic accuracy.
- HTTP fixture tests cover retries, timeouts, error responses and cache behaviour.

Verification remains limited in these respects:

- **End-to-end behaviour:** the agent loop, calculator approval wrapper and UI do not exist on this branch yet. Approval enforcement, escalation and displayed results cannot be verified.
- **Real-world accuracy:** no independent validation against observed field irrigation requirements, yields and investment outcomes was available. Most tests verify formulas or synthetic traces.
- **Default suitability:** dated equipment costs, transferred Polish-to-Spanish costs, assumed lifetimes, fixed soil water and fixed infrastructure sizing remain material uncertainties despite source labels.
- **Live services and judge performance:** no live tests or paid evaluations were run. Public documentation was checked, but current API responses and judge robustness were not established.
