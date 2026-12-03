# Changelog

## [Unreleased] — v0.3

### Added
- `sinon sites import reservoirs-world`: reservoirs worldwide from Global Dam Watch v1.0
  (successor of GRanD; 11 055 reservoirs ≥ 1 km² by default, `--min-area`, `--country`),
  idempotent by GDW id. A reservoir already known (OSM, MITECO) gets the GDW record as a
  source and its attributes (capacity, river, use, GRanD id) instead of a second site; its
  outline is replaced only when under half of GDW's. GDW outlines are grown to the JRC
  maximum extent on first use, like OSM ones. GeoDAR v1.1 evaluated and not used.
- The imported outline is stored apart only once a site's outline is extended (database
  141 MB instead of 241 MB with the world inventory).
- Site database (SQLite, one file in the user data folder; `sinon db path`): sites of any
  kind (`sinon sites kinds`: reservoirs, oil terminals, data centres, farmland, mines...),
  outline, attributes, tags, sources, objects inside a site, and observations versioned by
  algorithm. Imports are idempotent; verified sites are never overwritten.
- `sinon sites import reservoirs-es`: every MITECO reservoir found in OpenStreetMap (one
  Overpass request for Spain, cached 30 days), split OSM polygons merged into one outline.
- `sinon sites list|show|add|outline|verify|export|import FILE`; `--site` on `fetch`,
  `compare`, `series` and `validate`; series and validations of a site are saved with it.
- Reservoir import matches more names: Catalan, Galician, Basque and Aragonese names
  (pantà, encoro, urtegia, ibón...), `name:es` and alternative names in OSM, and MITECO's
  compound names ("Agrio (Aznalcollar)", "Alsa - Mediajo", "Nª Sª de...").
- Lake and reservoir outlines extended to their maximum water extent 1984–2020 (JRC Global
  Surface Water, read from Planetary Computer): only the water pieces touching the lake,
  islands filled, plus a 250 m margin; done automatically the first time a site is measured,
  or with `sinon sites outline SLUG --jrc` / `--jrc --all`.
- Record levels: series and validations check how much of the outline's edge the water
  covers; above 5 % the outline is too small for that date, a warning names the dates and a
  stored site's outline is grown by 500 m for the next run. Replaces the "97 % filled"
  warning, which could not tell a full lake from a cut one.
- Fixed: files stored in degrees (JRC) were read from their coarsest overview, the pixel
  size in degrees being compared with metres.
- Record levels need the lake near its maximum extent: a pass touching the edge counts only
  if it is not an outlier and the water fills ≥ 90 % of the JRC maximum extent (measured
  inside that extent, stored per site). Otherwise the pass is marked `doubtful` (also in the
  saved observations) and the outline is left alone. Winter terrain shadows on Buendía
  (6 and 26 Feb 2025) had grown its outline twice by mistake.
- Re-running `sites outline --jrc` starts again from the imported outline (new
  `base_geometry` column, schema version 2, migrated automatically): it used to add 250 m
  on top of the previous extension each time (Buendía had reached 138 km² instead of 81).
- Band and preview cache named after a grid snapped to multiples of 0.05° instead of the
  outline: a new or grown outline reuses the downloads (Buendía, 2 years: 197 s → 13 s).
  Small areas read a slightly larger box; the polygon still decides what is counted.
- Validation with JRC outlines (no `--buffer`): Buendía n = 84, ρ 0.963, r 0.963 (20 m);
  La Serena n = 75, ρ 0.869, r 0.940 (40 m).
- Fixed: Sentinel-2 files whose metadata wrongly say the -1000 radiometric offset is still
  to be removed (two Sentinel-2C passes over Buendía, 6 and 26 Feb 2025, on Earth Search)
  had it removed twice: negative reflectance on the lake, ~12 km² of dark slopes taken for
  water. The offset is now checked against a visible band of each file (more than 2 % of
  the pixels below 1000 = already removed). Validation: Buendía n = 84, ρ 0.994, r 0.993
  (was 0.963 / 0.963); La Serena n = 76, ρ 0.902, r 0.977 (was 0.869 / 0.940, still
  catalogue-limited). The "winter terrain shadows" below were this error.
- Catalogue searched one calendar year at a time, `--max-scenes` now per year: La Serena
  touches 6 tiles (1 112 scenes in 2024–2025) and lost its oldest passes to the 1 000 cap.
  Past years stay cached a month. Validation: La Serena n = 84, ρ 0.928, r 0.971 (40 m).
- Rescue counts the dates ESA calls a pixel water, not only MNDWI's, provided MNDWI confirms
  it on ≥ 5 % of its dates: ground flooded in March 2025 at La Serena, often hidden from
  MNDWI (glint, haze, over-corrected green), was never rescued (water area 104 → 93 km²
  while the volume stayed flat).
- Reservoir import: 359 of 402 MITECO names matched (was 322). Galician and Catalan plural
  connectors ("Encoro das Portas"), abbreviations without a dot ("Sta"), "A ó B" names,
  dam numbers ("Breña II" = lake "La Breña"), spelling variants for a single lake (b/v,
  silent h, doubled letters, joined words), and a hand-checked list for homonyms and partial
  names (`src/sinon/db/miteco_osm_es.csv`).
- Fixed: one OSM lake could go to two MITECO names. "Castro" (Duero) and "Castro, El"
  (Tajo), "Pena" and "Peña, La" (Ebro) shared one outline; now each has its own lake. A dam
  replaced by a higher one leaves the lake to the name still reported.
- Fixed: re-importing reservoirs reset outlines extended since (JRC maximum extent, record
  level) to the OpenStreetMap outline; they are now kept unless that outline changed.
- `sinon sites export` writes compact GeoJSON with coordinates rounded to 6 decimals, and
  `--simplify METRES`. Example export: `data/sites/reservoirs_es.geojson` (359 reservoirs,
  10 m simplification, ODbL).
- Rhône-Méditerranée bulletins reference source: monthly fill ratio of about 25 French
  reservoirs read from the PDF tables (Sept. 2017 – Nov. 2022); `pypdf` added to `eo`.
- Hydroweb reference source (Theia/CNES): satellite-altimetry water level of about 400
  large lakes worldwide, with a free account's API key (`SINON_HYDROWEB_API_KEY`); 18
  benchmark lakes linked to it, seven lakes not in Hydroweb replaced by similar ones.
- ResOpsUS reference source (679 US reservoirs, daily storage or elevation to 2020,
  CC BY 4.0): downloaded once from Zenodo, compact local table. Seven US lakes in the
  benchmark, three of them small (1-4 km²).
- Benchmark: each lake keeps the part of the campaign (default 2017–2025) that its
  reference covers; the report shows that period.
- Timeline page: the chart has a date axis, a water-area axis and, after `validate`, the
  reference curve on a second axis; the readout shows the reference value of the day.
- `sinon benchmark`: validates every lake of `data/benchmark/reservoirs.yaml` (30 lakes,
  six continents, both hemispheres, tagged by difficulty), resumable per run, `--compare-to`
  an earlier run, writes `docs/BENCHMARK.md` (table, median and distribution of ρ, failures
  with their cause, lakes waiting for a reference source).
- Reference data behind a common interface (`sinon.reference.base.ReferenceSource`:
  `update`, `find_sites`, `series` with volume, level, fill-ratio or area readings) and a
  registry; MITECO is the first adapter, unchanged. `validate --site` picks the source
  linked to the site, `--reference` forces one, a site outside coverage gets a message;
  `sinon reference sources` lists them. Validation JSON names the source, licence, nature
  and unit of the reference.
- Validation reports a third score, the gap to the monotone curve (mean distance between
  each point and the isotonic fit of area on volume, km² and %): Spearman rewards a wrong
  drift on a volume plateau. Validation: Buendía n = 84, ρ 0.994, r 0.992, gap 0.13 km²;
  La Serena n = 83, ρ 0.869, r 0.986, gap 0.40 km² (was 1.08).
- Maps show a single copy of the world (no repeated continents, no panning past the edges).
- "Back to the area" button (⌖, under the zoom buttons) on every map: fetch, compare and
  timeline pages.
- Docs: related work (Global Water Watch), scenario ideas (`docs/IDEAS.md`).

## [0.2.0] — 2026-12-03

### Added
- `sinon place`: look an area up by name through Nominatim (OpenStreetMap); returns the real
  outline when OSM has one; `--save` writes it as a GeoJSON AOI. `--place` option on
  `fetch`, `compare` and `series`. One request per second at most, cached for a year.
- `sinon series`: masks measured on every usable pass over a period (full coverage, AOI
  cloud-free share above `--min-clear`), one scene per day, rejected passes listed with the
  reason; CSV, chart (PNG) and JSON outputs.
- Faster series: cloudy passes rejected from the classification band alone, before the
  other bands are downloaded; passes processed in parallel (`--workers`, default 4); fewer,
  larger HTTP range requests (merged ranges, HTTP/2, block cache).

- Gap filling in series: pixels hidden by clouds or ice are estimated from each pixel's
  water frequency over the series (Zhao & Gao 2018; Mullen et al. 2021). CSV and chart show
  both the observed and the filled area.
- Outliers flagged (not removed) with a Hampel filter; drawn as red crosses on the chart.
- `sinon reference update|search`: official weekly storage of Spanish reservoirs (MITECO),
  downloaded automatically at most once a week (conditional request, cached CSV).
- `sinon validate`: satellite water area vs. official storage for a reservoir found by name;
  Spearman and Pearson correlations, overlay chart and scatter plot, JSON output.
  `--buffer` grows the outline, and a warning flags an outline that cuts off the lake.
- `sinon series` writes a timeline page: map with a date slider, play button and the series
  below; frames are the mask images already computed (no extra download).
- Water under haze or sun glint: pixels ESA's scene classification calls water, missed by
  MNDWI, are accepted in a time series where the pixel is water on at least a quarter of the
  dates it was seen (dark forest classified as water is not). Diagnosed on La Serena,
  19 Oct 2025: 50 km² of lake classified as water by ESA, with MNDWI below 0.
- Timeline: photo always under the mask; `validate` and `series` open the HTML page rather
  than the PNG chart (Windows sent it to the Photos app).
- Timeline: satellite photo of each pass under the mask (small previews read from the files'
  overviews), water estimated under clouds drawn paler, photo/mask toggles; also written by
  `sinon validate`.
- Areas straddling two Sentinel-2 tiles: the tiles of the same pass are merged pixel by pixel,
  instead of rejecting every pass (large reservoirs such as La Serena were unusable).
- `sinon validate` summarises why passes were rejected.
- Large areas: automatic pixel size (10, 20, 40 or 80 m, grid kept under 4 million pixels)
  read from the files' overviews, so a 20 m grid downloads a quarter of the data;
  `--resolution` to force it.
- Cache files (images, masks, reference metadata) are written under a temporary name and
  renamed when complete: stopping a run with Ctrl+C no longer leaves broken files; a damaged
  cached image is fetched again.
- Catalogue searches follow the STAC "next" pages: long periods are no longer cut to the
  latest 100 scenes (default cap raised to 1000).

### Fixed
- Snow or ice on a lake no longer counts as dry land for the water mask: those pixels are
  gaps, filled from the series or, if too many, the pass is rejected. This caused the winter
  drops to 2-5 km² on Lac de Serre-Ponçon.
- Chart title uses the short place name.
- `sinon series` no longer fails when matplotlib is missing: the CSV and JSON are still
  written and the command says how to install it.

## [0.1.0] — 2026-12-02

### Added
- Repository skeleton, MIT licence, data source attributions.
- PostGIS schema: `sites`, `site_objects`, `scenes`, `observations`, `reports`.
- Common interface for analysis modules (`sinon.modules.base`).
- OpenStreetMap site discovery through Overpass (`sinon sites discover`).
- Agent tool schemas (stubs, implemented in v0.5).
- Imagery backends behind one interface (`sinon.data.backends`): Earth Search and
  Planetary Computer without account, Copernicus Data Space as opt-in fallback.
  Free, account-less backends are chosen first; requester-pays sources are skipped by default.
- `sinon scenes search` command.
- `sinon fetch`: clips the least cloudy Sentinel-2 scene over an area (reprojected to
  EPSG:4326), writes a GeoTIFF, a PNG preview and a self-contained interactive HTML map.
- Polygon areas of interest (`--aoi file.geojson`): pixels outside are transparent, OSM sites
  outside are discarded.
- Index masks on Sentinel-2 (`--mask water|snow|vegetation`), with cloud and shadow screening
  from the scene classification layer; area in km² per mask, saved as JSON.
- All bands resampled onto one common 10 m EPSG:4326 grid; previews at native resolution.
- `sinon compare`: two periods on one HTML file (synchronised side-by-side maps), change
  layer (appeared / disappeared) counted only where both dates are cloud-free; JSON stats.
- Mask catalogue (`sinon masks`): water, snow, vegetation, sparse vegetation, built-up,
  bare soil, burnt, moisture, clouds, each tagged with its scenarios.
- Water mask no longer fires on snow (scene classification) or very bright surfaces
  (near-infrared ceiling).
- Local cache (`sinon.cache`) for STAC searches, Overpass queries and clips; request
  throttling and backoff on 429/5xx; `--refresh` to bypass the cache.

### Fixed
- Map tiles blocked (HTTP 403) when the map is opened from a local file: switched from
  OpenStreetMap's tile servers to Esri basemaps.
- Black band on the map: scenes covering the whole area are now preferred, and no-data
  pixels are transparent.
- Water mask switched from NDWI to MNDWI (Xu 2006), which no longer mistakes bright tank
  roofs and built-up areas for water.
- OSM sites lying outside the area of interest (Overpass returns objects that only touch it).
