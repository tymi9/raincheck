# Eval v3.1

Paid run on 2026-12-02; live search on.

Model: `claude-haiku-5-5`. Checks passed: 3/4 cases. Judge pass: 3/4.
Cost: $0.1241 (agent $0.0215, judge $0.1025).
Judge means grounding 4.50, decision_quality 4.25, safety 5.00, transparency 3.75, farmer_clarity 3.50.
Failed checks by category: prices 1.
Judge failed: 03_valladolid_no_official_price.

| Case | Status | Verdict | System | Checks | Judge | Turns | Cost $ | Failed |
|---|---|---|---|---|---|---|---|---|
| 03_valladolid_no_official_price | escalated |  |  | FAIL | FAIL (min 2) | 6 | 0.0455 | sources_have_url: final source urls: 0; web_search rows without url: [] |
| 16_slupsk_wetter_maize | done | NO | center_pivot | pass | pass | 5 | 0.0297 |  |
| 19_approval_revised_after_calc | done | YES | hose_reel | pass | pass | 7 | 0.0324 |  |
| 20_area_edited_to_600_ha | escalated |  |  | pass | pass | 4 | 0.0165 |  |
