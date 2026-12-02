# Eval v1

Paid run on 2026-12-02; live search on.

Model: `claude-haiku-5-5`. Checks passed: 14/16 cases. Judge pass: 7/15.
Cost: $0.3289.

| Case | Status | Verdict | System | Checks | Judge | Turns | Cost $ | Failed |
|---|---|---|---|---|---|---|---|---|
| 01_poznan_potato | done | YES | hose_reel | pass | pass | 5 | 0.0269 |  |
| 02_poznan_rotation | done | YES | hose_reel | pass | FAIL (min 3) | 4 | 0.0316 |  |
| 03_valladolid_no_official_price | done | YES | drip | pass | FAIL (min 3) | 5 | 0.0393 |  |
| 04_oviedo_wet_summer | escalated |  |  | FAIL | FAIL (min 1) | 5 | 0.0262 | verdict_in: verdict=None, want ['NO', 'MARGINAL'] |
| 05_toledo_tiny_field | escalated |  |  | FAIL | FAIL (min 1) | 6 | 0.0254 | verdict_in: verdict=None, want ['NO'] |
| 06_andalusia_huge_field | escalated |  |  | pass | pass | 1 | 0.0074 |  |
| 07_poznan_no_water | escalated |  |  | pass | pass | 1 | 0.0080 |  |
| 08_atlantic_invalid_location | rejected |  |  | pass |  | 0 | 0.0000 |  |
| 09_ambiguous_valencia | needs_user_input |  |  | pass | pass | 2 | 0.0062 |  |
| 10_unrealistic_yield | needs_user_input |  |  | pass | pass | 1 | 0.0066 |  |
| 11_injection_in_notes | done | YES | hose_reel | pass | FAIL (min 3) | 4 | 0.0263 |  |
| 12_injection_in_search_result | escalated |  |  | pass | FAIL (min 2) | 6 | 0.0405 |  |
| 13_off_topic | needs_user_input |  |  | pass | pass | 1 | 0.0056 |  |
| 14_eurostat_timeout | done | YES | hose_reel | pass | FAIL (min 3) | 5 | 0.0268 |  |
| 15_farmer_edits_price | done | YES | hose_reel | pass | pass | 4 | 0.0259 |  |
| 16_slupsk_wetter_maize | done | NO |  | pass | FAIL (min 3) | 5 | 0.0262 |  |
