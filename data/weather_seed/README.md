# Weather seed

The Open-Meteo responses a run at each of the six eval pins reads, gzipped JSON named by `core.http.cache_key`
(the full request): for each pin, the 30-year daily ERA5 history (precipitation and ET0, 1996–2025) and the
CMIP6 climate projection (three models, 1995–2050).

- **Why**: `data/cache/` is gitignored, so the deployed app starts with no weather. When Open-Meteo's free limit
  is used up (a 30-year request counts as about 780 calls), the page offers the locations whose weather needs no
  download (`ui/ready.py`). The cache reader (`core.http._read_cache`) falls back to this folder, read only, so
  the six pins are on offer on a fresh deploy and a click downloads nothing.
- **Pins**: Poznań, Słupsk, Valladolid, Oviedo, Toledo, Andalusia (`ui.ready.EVAL_PINS`, from `evals/cases.yaml`).
- **Rebuild**: `.venv/bin/python -m ui.ready seed` copies the responses from `data/cache/` and removes the others.
  It refuses, changing nothing, when a pin's weather is not cached.
- **Expiry**: the history window moves on 15 January (`core.weather.history_window`). From 15 January 2027 the
  history files here no longer match the request, so the pins drop out of the offer until an analysis at each pin
  has downloaded the new window and the seed is rebuilt. The climate request does not depend on the date.
- **Source and licence**: Open-Meteo (<https://open-meteo.com>), Historical Weather API (ERA5 reanalysis,
  Copernicus Climate Change Service) and Climate API (CMIP6 models EC_Earth3P_HR, MRI_AGCM3_2_S,
  MPI_ESM1_2_XR). Open-Meteo data is offered under CC BY 4.0; downloaded on 2026-12-02/03.
