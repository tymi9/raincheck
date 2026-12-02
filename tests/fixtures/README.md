# Recorded data

`archive_poznan_2023_2024.json` was refreshed on 2026-12-02 from the explicit
`models=era5` request for Poznań in `data/era5-refresh-codex-fixes.json`. It is
an exact date slice (2023-01-01 through 2024-12-31) of that 30-year response;
response metadata and daily units are preserved. No best-match data is used.

The full responses for all five evaluation locations are in the gitignored
`data/cache/`. The manifest records URL, parameters, cache key and SHA-256 of
the decoded JSON serialized with sorted keys. Requests without `models=era5`
have different keys and cannot satisfy the corrected history client.
