# CLAUDE.md — working on SinoN

Read this first. It holds what the code does not say: the goal, the rules, the decisions
already taken and why, where the project stands, and how to work on it.
Keep it up to date: when a decision is taken or a milestone moves, edit this file in the
same commit.

## 1. The project in one paragraph

SinoN (spelled with a capital N, to avoid confusion with the French word « sinon »; the
repo, Python package and command stay lowercase `sinon`; PyPI name `sinon-eo`) is an
open-source Python tool that measures what happens on the ground from free satellite
imagery (Copernicus Sentinel-2 today; Sentinel-1, Sentinel-5P later): reservoir water
area, change between two periods, snow, vegetation, burnt or built-up land in any area.
Every figure comes with a map, a chart and the raw numbers, and methods are validated
against official data. The long-term goal is an AI agent that answers a plain-language
question with a reproducible report, then indicators useful to finance (oil storage,
industrial activity) and many other fields. Repo: github.com/Younety/sinon (public).

**Precision target (author, 2026-12-03): the trend, not the exact volume.** The aim is to
know whether a region is going to be affected (reservoirs filling or emptying, macro), not
the volume of one lake to the litre. Prefer robust, comparable trends over many sites to
fine-tuning one site's absolute area.

## 2. Personal instructions

The author's working preferences and personal context live in `CLAUDE.local.md`
(not committed, loaded automatically by Claude Code next to this file). Apply them.

## 3. Rules of the project (non-negotiable)

1. **Be polite to free servers.** Every remote call goes through `sinon.cache`:
   `JsonCache` (TTL), `Throttle` (one request every 0.5 s for catalogues, 2 s for
   Overpass, 1 s for Nominatim), `polite_request` (backoff on 429/5xx, honours
   Retry-After). One big request beats hundreds of small ones (see the Spain reservoir
   import). Read only the pixels of the area (COG range reads, overviews), never tiles.
2. **Validate before claiming.** A method is presented as working only with a score
   against official data, published in the README with n, period, range and settings.
3. **Open data only**, attributions in `DATA_SOURCES.md` and on every output ("Contains
   modified Copernicus Sentinel data"). OSM-derived data is ODbL. Never commit imagery,
   caches, outputs, `.env`, or the MITECO database.
4. **The LLM (future agent) plans and writes; it never measures.** Numbers come from
   deterministic, tested code.
5. **Credit others** (e.g. Global Water Watch in "Related work") when using or drawing on
   their data or methods.
6. Tests for every behaviour; `ruff check src tests` and `pytest -q` clean before commit.
   Tests must not touch the network or the user's real database (see `tests/conftest.py`).

## 4. Commands

```bash
pip install -e ".[dev]"          # after any dependency change
pytest -q && ruff check src tests
sinon --help                     # every command has --help
```

Main commands: `scenes search`, `fetch` (map of one date), `compare` (two periods),
`masks`, `place` (Nominatim search), `series` (time series + timeline page), `reference
update|search` (MITECO), `validate` (satellite vs official), `sites kinds|list|show|add|
import|export|verify|outline`, `db path`. Areas: `--place`, `--bbox`, `--aoi file.geojson`
or `--site SLUG`. Outputs go to `outputs/`, downloads to `cache/` (both ignored by git).

Useful real-world checks (need network):
```bash
sinon sites outline buendia-es --jrc
sinon validate --reservoir "Buendía" --start 2024-01-01 --end 2025-12-31
sinon validate --reservoir "La Serena" --start 2024-01-01 --end 2025-12-31 --workers 8
```

## 5. Code map (src/sinon)

| Module | Role |
| --- | --- |
| `cli.py` | Typer CLI; `_resolve_aoi` (area options), `_site`, `_auto_jrc`, `_check_edge`, `_store_series` |
| `config.py` | Settings from env `SINON_*` / `.env` (`cache_dir`, `db_path`, `overpass_url`…) |
| `cache.py` | `JsonCache`, `Throttle`, `polite_request`, `search_ttl` |
| `aoi.py` | `AOI` (GeoJSON polygon): `bbox`, `area_km2`, `buffered(m)` |
| `geocode.py` | Nominatim search → `Place.to_aoi()` |
| `data/backends/` | STAC backends: Earth Search (default, no account), Planetary Computer (SAS tokens; also serves JRC GSW), CDSE (account). Pagination follows `next` links |
| `data/fetch.py` | `Grid` (EPSG:4326, 10/20/40/80 m), `auto_resolution` (≤ 4 M pixels), `_read_on_grid` (WarpedVRT, overview choice, `nodata`), `_mosaic` (same-pass tiles merged), `fetch_masks`, `fetch_preview` (WebP), atomic cache writes |
| `analysis/indices.py` | Mask catalogue `MASKS` (`MaskSpec`: rule, unknown, maybe, use cases) |
| `analysis/series.py` | `build_series`, `passes_per_day`, `rescue`, `fill_gaps`, `_edge_contact`, `flag_outliers`, CSV, plot |
| `analysis/validate.py` | Pair passes with official readings (≤ 4 days), Spearman/Pearson, plot |
| `reference/base.py` | `ReferenceSource` interface (`update`, `find_sites`, `series` → `RefReading` day/value/unit/nature), `OutsideCoverage` |
| `reference/registry.py` | `SOURCES`, `get_source`, `source_for_site` (source picked from the site's links) |
| `reference/hydroweb.py` | Hydroweb operational lakes (399, worldwide, Etalab 2.0): STAC search once a month (station list without token: the API's tokens carry the account e-mail, never store raw answers), one text file per lake (3-day cache), level (m) only; needs `SINON_HYDROWEB_API_KEY` |
| `reference/rm_bulletin.py` | Rhône-Méditerranée monthly bulletins: walks `/bsh` and the archive index (pager), month pages, PDFs named retenue/barrage; `pypdf` text, regex per reservoir (accents may be lost in the text); 50 readings per lake 2017-09 → 2022-11; 2023+ tables are images (skipped) |
| `reference/resopsus.py` | US reservoirs (ResOpsUS, CC BY 4.0, to 2020): one Zenodo download, rows from 2015 kept in `cache/reference/resopsus.csv.gz`; storage (hm³) or else elevation (m); ref = GRanD DAM_ID |
| `reference/miteco.py` | Spanish reservoirs, weekly volumes, auto-download (weekly, ETag); `MitecoSource` |
| `benchmark.py` | Worldwide benchmark: `load_lakes` (data/benchmark/reservoirs.yaml), `RunStore` (outputs/benchmark/<run>/<lake>.json, resumable by settings key), `run`, `summary`, `write_report` → docs/BENCHMARK.md; CLI `sinon benchmark` does the validation |
| `report/maps.py`, `report/timeline.py` | Folium maps, timeline page (photo + mask, slider), home button, single world |
| `db/` | SQLite site database: `SiteDB`, `kinds.py` (20 kinds), `importers.py` (Spain reservoirs), `world.py` (Global Dam Watch import, matching with known sites), `countries.py` (English name → ISO2), `outlines.py` (JRC max extent) |
| `agent/`, `modules/`, `api/` | Placeholders for later milestones |

## 6. Decisions already taken (and why — do not reopen without a reason)

- **Sentinel-2 L2A from Earth Search** by default: no account, COGs, fast range reads.
- **Water mask = MNDWI > 0 and NIR < 0.15**, ESA scene classes for clouds (0,1,3,8,9,10
  invalid) and snow (11 = unknown, not dry). NIR ceiling removes snow/bright roofs.
- **Gap filling** under clouds from per-pixel water occurrence (Zhao & Gao 2018; Mullen
  et al. 2021); hidden water drawn paler on maps; numbers keep "observed" and "filled".
- **Rescue** of haze/glint water: ESA class "water" missed by MNDWI is accepted only where
  the pixel is water by MNDWI **or** ESA on ≥ 25 % of its dates **and** by MNDWI on ≥ 5 %
  (changed 2026-12-03, author's go: counting MNDWI alone lost ground flooded in March 2025
  on La Serena, 104 → 93 km² while the volume stayed flat; the 5 % keeps out dark land ESA
  calls water but MNDWI never does). Diagnosed first on La Serena, 19 Oct 2025.
- **Hampel filter** flags outliers (window 3, 3 scaled MAD); flagged, never deleted.
- **Validation is worldwide** (author, 2026-12-03): every reference goes through one
  interface (`reference/base.py`: volume, level, fill_ratio or area readings) and a
  registry; `validate --site` picks the source linked to the site, `--reference` forces
  one, a site outside every source's coverage gets a message, not an error. A method change
  (mask, gap filling, outline) is adopted only after comparison on the worldwide benchmark
  (`sinon benchmark`, `data/benchmark/reservoirs.yaml`, results in `docs/BENCHMARK.md`),
  not on one lake. National sources (MITECO, France…) are adapters among others.
- **Spearman is the main validation score**: area and volume are monotonic, not linear.
  Published with it (2026-12-03, author's go): the **gap to the monotone curve** (mean
  |area − isotonic fit of area on volume|, km² and % of median area), because Spearman
  rewards a wrong drift on a volume plateau (La Serena 2025).
- **Auto resolution** 10 → 20 → 40 → 80 m keeping ≤ 4 M pixels, read from overviews.
  Buendía test: same Spearman at 10/20/40 m, max area −2.5 % at 40 m.
- **Same-pass tiles are merged** (La Serena spans three tiles).
- **Catalogue searched per calendar year** (2026-12-03), `max_scenes` per year: La Serena's
  bbox touches 6 tiles (1 112 scenes in 2024–2025 > 1 000 cap); past years cache 30 days.
- **SQLite, not PostGIS** (decided 2026-12-03): one file in the user data folder
  (`platformdirs`; `%LOCALAPPDATA%\sinon\sinon.db` on Windows; `SINON_DB_PATH`
  overrides), no server, plain SQL + GeoJSON so a PostGIS port later only touches
  `sinon/db`. `docker-compose.yml` is kept for that future server only.
- **Site table is generic**: any kind (see `sinon sites kinds`), common attributes
  (capacity + unit, operator, status, start_year…) plus kind-specific ones in JSON;
  sources table makes imports idempotent; verified sites are never overwritten;
  observations versioned by algorithm (new version = new rows).
- **Imported outlines grown first**: `cli.IMPORTED_OUTLINES` = osm, gdw (2026-12-03); the
  label keeps the base (`jrc_gsw_max_extent+gdw+250m`).
- **Lake outlines = JRC max water extent pieces touching the OSM outline ∪ OSM, holes
  filled, + 250 m** (OSM outlines are traced at one level: Buendía 36 km² mapped vs
  82.6 km² full). **Record levels**: if water covers > 5 % of the outline's edge on a
  pass **and** the pass is not an outlier **and** water fills ≥ 90 % of the JRC max extent
  (measured inside it; `series.record_levels`), grow the stored outline by 500 m, ask to
  re-run; otherwise mark the pass `doubtful`, outline untouched (the 6 Feb 2025 false
  water on Buendía, 82–86 % filled vs 93–99 % for real high water, was the offset error
  below, not shadows; the rule stays as a guard).
- **Radiometric offset checked against the data** (2026-12-03): Earth Search labels some
  Sentinel-2C files `boa_offset_applied: False` while they are corrected (Buendía 6 and
  26 Feb 2025). `indices.boa_offset(props, sample)` cancels the −1000 when > 2 % of a
  visible band's pixels are below 1000 (raw file: 0.15 %; corrected: ≥ 10 %). Data can only
  cancel the offset, never add it. `--jrc` always restarts from
  `base_geometry` (the imported outline), so it is idempotent.
- **Cache keyed by grid, not outline** (2026-12-03): imagery grids are the AOI bbox snapped
  outwards to 0.05° (`Grid.snapped`, `SNAP_DEG`); band/preview files are named
  `{scene}_{grid.key}_{band}`; mask PNGs keep the AOI hash. Areas vs the old per-outline grid:
  −0.08 % on a synthetic test. Snapping can push auto resolution one step coarser
  (Buendía now 20 m).
- Maps: Esri basemaps (OSM tiles refuse `file://`, CARTO needs a key), one copy of the
  world, "back to area" button. Timeline opens in the browser (a PNG opened Windows Photos).
- **Name stays SinoN** (2026-12-03). Lynceus and Lynkeus were checked: Lynceus is taken on
  PyPI including a geospatial CLI `lynceus`; Lynkeus exists as an EO web app
  (lynkeus.nkua.cloud, University of Athens).
- Rust was considered for speed and rejected: the bottleneck is network I/O, solved by
  overviews, parallel workers and caching.

## 7. Where things stand (update at each milestone)

- **v0.1.0** released (scene search, maps, masks, comparison).
- **v0.2.0** released 2026-12-03: place search, time series, validation.
  Results (2024–2025, OSM outline + 500 m buffer): Buendía n = 83, ρ 0.96, r 0.97 (10 m);
  La Serena n = 79, ρ 0.86, r 0.93 (40 m).
- **v0.3 in progress** — site database. Done: SQLite DB, generic kinds, Spain import
  (359 of 402 MITECO reservoirs matched in OSM, see "Reservoir matching" below), `--site`
  everywhere, observations saved, JRC outlines, record-level edge check, single-world maps.
  JRC outlines checked (2026-12-03): Buendía max extent 40.5 km² → outline 80.7 km² (the
  "> 43 km²" expectation was wrong: JRC covers 1984–2020 and Buendía peaked at 891 hm³ in
  June 1998, below 2025's 930 hm³). Validation with JRC outlines, no `--buffer`, after the
  offset fix, per-year catalogue search and the new rescue, in README: Buendía n = 84,
  ρ 0.994, r 0.992, gap 0.13 km² (20 m); La Serena n = 83, ρ 0.869, r 0.986, gap 0.40 km²
  (40 m; ρ low only because of the 2025 volume plateau).
  The "winter terrain shadows" (+12 km² on Buendía 6 Feb 2025) were the offset error; the
  DEM shows 0.02 km² of shadow there. A DEM shadow mask (Copernicus GLO-30 + STAC sun
  angles, self + cast shadows) is drafted on local branch `terrain-shadows`, not wired in:
  only worth it in mountains, with validation data there. Ask the author before resuming.
  Exported `data/sites/reservoirs_es.geojson` (2026-12-03, 359 sites, `--simplify 10`,
  4 MB, ODbL; see data/sites/README.md). Stale site `la-brena-es` deleted; the 17 sites
  whose MITECO series stopped (2006-2017) are kept (real lakes, still measurable).
  **Worldwide validation programme** (author's plan, 2026-12-03; one commit per step):
  1. Done: common `ReferenceSource` interface, registry, MITECO adapter (behaviour and
     scores unchanged: Buendía ρ 0.994 by `--site` and by `--reservoir`), `validate --site`
     / `--reference`, `sinon reference sources`.
  2. Done (report given to the author 2026-12-03): Hydroweb = 399 operational lakes,
     Etalab 2.0, CSV, account + API key (`SINON_HYDROWEB_API_KEY` in `.env`); plan: publish
     an attributed monthly snapshot as a GitHub release asset so users need no account
     (read the platform's terms first). ResOpsUS = CC BY 4.0, Zenodo zip, ends 2020 (check
     the newer version). RM bulletins: tables with exact fill ratios 2015-2022 only
     (2026 bulletins: 4-class map + text); listing page 404. EDF data.gouv.fr layer = class
     Haut/Moyen/Bas/Inconnu, previous day only, big lakes "Inconnu": not usable.
     Original brief: short report first (licence, sign-up, format, useful series 2017–now) on
     Hydroweb (Theia/CNES, worldwide altimetry), ResOpsUS (Zenodo, 679 US reservoirs to
     2020), France Rhône-Méditerranée monthly bulletins (fill ratio on the 1st, PDF, match
     ±4 days); later only: BoM, CWC, ANA, DWS, Shen et al. China.
  3. Done: `sinon benchmark` on `data/benchmark/reservoirs.yaml` (30 lakes, 6 continents,
     21 N / 9 S; difficulty tags), resumable per run (`--run`, settings key = period +
     version + options), `--compare-to` adds Δρ, writes `docs/BENCHMARK.md`. Lakes whose
     source is not in SinoN are "pending" (no download). Only one "small" lake so far
     (Irabia): add small ResOpsUS/Hydroweb ones when those sources exist. Non-Spanish lakes
     become sites (source "benchmark") from OSM on first run.
     First run (2024-2025, v0.2.0): Buendía ρ 0.994 (n 84), La Serena 0.869 (n 83), both
     identical to `validate`; Irabia (0.4-0.66 km², 10 m) ρ 0.831, r 0.783, n 53, gap 3.2 %
     (MITECO gives whole hm³ for it, so many ties; 110 of 174 passes rejected, snow/cloud).
     27 lakes pending. A method change = a new `--run`, then `--compare-to` the old one.
  Author's follow-up list (2026-12-03), in order: (a) done: each lake's period = campaign
  (default 2017-01-01 → 2025-12-31) ∩ dates its reference covers (`benchmark.overlap`);
  (c) done: Hydroweb adapter; 18 benchmark lakes linked; not in Hydroweb and replaced:
  Alqueva → Montbel (FR, small), Al Massira → Gariep (ZA, "hendrik-verwoerd"), Tarbela →
  Srisailam, Atatürk → Mosul ("mossoul"), Danjiangkou → Hongze, Manicouagan → La Grande-3,
  Furnas → Três Marias; Theewaterskloof is in Hydroweb. Snapshot for users without account:
  not done, read the platform terms first. (b) done: ResOpsUS adapter; Mead 610, Powell 597, Oroville 148, Elephant Butte 657
  ("Dike" in GRanD) + three small lakes with storage to 0.01 hm³: Rifle Gap 507, Hyrum 431,
  Cottage Grove 99 (33 lakes, 4 small); (d) done: RM bulletins adapter (index found at
  `/bsh` + archive page; 50 monthly fill ratios per lake, 2017-09 → 2022-11); (e) more small lakes with a precise reference;
  (f) rerun the benchmark. Timeline chart now has date, area and reference axes.
  4. Done (code; real database not imported yet): `sites import reservoirs-world` from
     **Global Dam Watch v1.0** (successor of GRanD v1.3, CC BY 4.0, 35 295 reservoirs, names
     for 28 %: GOODD ones found on imagery have none, slug `reservoir-gdw-<id>`). GeoDAR
     v1.1 rejected: no names, capacity for 1 in 3, 7 280 of its 8 263 reservoirs ≥ 1 km² inside
     a GDW polygon, 16 of the rest with a capacity. Default ≥ 1 km² = 11 055 reservoirs, 1 min,
     DB 27 → 141 MB (polygons simplified ~10 m; base outline stored only once extended).
     Matching with known sites: on the *imported* outline (Alcántara's JRC outline swallowed
     Torrejón), overlap on the smaller of the two ≥ 50 %, one record per site, best first; a
     known outline under half of GDW's is replaced (vellon-el-pedrezuela, cuevas-de-almanzora).
     Spain trial: 206 linked, 25 new, of which MITECO names never found in OSM (La Loteta,
     Irueña, Villar del Rey, Villalba de los Barros...: link them to MITECO next) and duplicates
     of the broken fresneda-es, los-molinos-es, torrejon-tajo-tietar-es (0 km² outlines: delete
     them, move the MITECO link to the GDW site). Import the real DB after the benchmark run.
     OSM per country stays a later complement.
  5. Robustness tests (synthetic, offline): non-Latin names (slugify), southern hemisphere
     and high latitudes, antimeridian, UTM zone mixing, lakes above the pixel cap, no JRC
     coverage, reference coverage messages.
  6. Real validation: Hydroweb lakes on several continents, ResOpsUS reservoirs,
     Serre-Ponçon with the RM bulletin; results in docs/BENCHMARK.md and README (validated
     = n ≥ 20, kept apart from the rest).
  7. Look only: data.gouv.fr "Remplissage retenues EDF" (level, % or class? which lakes?).
  Earlier leftovers: six outlines far too small for their capacity (fresneda-es,
  los-molinos-es, santa-eulalia-es, somiedo-lagos-es, torrejon-tajo-tietar-es,
  vellon-el-pedrezuela-es; fix via the manual CSV); oil terminals; close v0.3.
- **Reservoir matching** (2026-12-03): manual list `src/sinon/db/miteco_osm_es.csv` first
  (hand-checked by place and basin), then exact keys, then `loose_key` for a single unused
  lake; one OSM lake never goes to two names (latest series wins; homonyms both reported =
  neither, add them to the CSV). 43 still unmatched: mostly absent from the Overpass answer
  (OSM name without "Embalse/Pantano…" prefix, e.g. La Loteta, Irueña, Villar del Rey,
  Villalba de los Barros, Búrdalo; run-of-river dams like Alcalá del Río; "Sistema …"
  groups of Pyrenean lakes), plus deliberate rejects: "Breña, La" (old dam under Breña II),
  "Carpio, El" (Guadalquivir, not Castrejón-El Carpio on the Tajo), Cañón/Puente de
  Santolea (two names, one OSM lake, unknown which). A targeted Overpass query for the big
  ones timed out (case-insensitive regex over Spain is too heavy): if resumed, query exact
  names.
- Known oddity: a one-off rasterio `NotGeoreferencedWarning`. Located (2026-12-03): raised in
  `rasterio.features.geometry_mask` (`fetch._inside`, via `aoi_cloud_free_fraction`) in a
  worker thread; reproduced by `test_timeline_page_lists_every_kept_pass`, not when called
  alone, masks verified correct. Probably GDAL thread-local error state from another call
  surfacing there; not fixed.
- `examples/serre_poncon.geojson` and `examples/etang_de_soulcem.geojson` are the author's,
  deliberately untracked.

## 8. Roadmap

| Version | Content |
| --- | --- |
| v0.3 | Site database (in progress, see above) |
| v0.4 | AI agent: multi-year report from a question (French/English); tools in `agent/tools.py` |
| v0.5 | Oil tank levels (Sentinel-1) and NO₂ (Sentinel-5P) |
| v0.6 | Web interface: draw or search an area, great-circle distance/area measuring |
| v1.0 | Docker, online demo, **full technical documentation** of every method (what is measured, how, filters, algorithms, sensitivity, validation figures on real data) |
| after 1.0 | Platform: globe UI, client-server, frequent requests pre-computed; financial layer (see `docs/IDEAS.md`) |

Scenario and feature ideas: `docs/IDEAS.md`. Related work and data licences:
`DATA_SOURCES.md`. History: `CHANGELOG.md`.

## 9. Git

The author pushes (`git push --follow-tags`). Commit with clear messages; tag releases
`vX.Y.Z` after updating `pyproject.toml`, `src/sinon/__init__.py`, CHANGELOG and README.
