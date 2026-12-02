# SinoN

> *Sinon, the Greek spy who talked Troy into opening its gates — here, open satellite data talks about the economy.*

*Spelled **SinoN** to avoid confusion with the French word « sinon ». The repository, the Python package and the command stay lowercase: `sinon`.*

**SinoN** is an open-source tool that turns free Earth-observation data (Copernicus Sentinel-1, Sentinel-5P, Sentinel-2, VIIRS night lights, AIS ship tracking) into macro-economic indicators: crude oil storage levels, industrial activity, maritime chokepoint traffic.

You ask a question in plain language — *"How have crude stocks at the port of Rotterdam evolved since June?"* — and an LLM agent selects the relevant sites, delimits the areas of interest, runs deterministic analysis modules and writes a report with maps, time series and uncertainty.

> **Status: v0.2 in progress.** Scene search, clips, masks, two-period comparison, maps, place search, time series and validation against official reservoir data work; no site database or agent yet. See the [roadmap](#roadmap).

## Design principles

1. **The LLM plans and writes; it never measures.** Measurements come from deterministic, tested modules. The agent only comments on numbers the tools returned.
2. **Every number is validated.** Each analysis module ships with a notebook comparing its output with an official statistic (EIA weekly stocks, Eurostat industrial production) and reports out-of-sample error.
3. **Nothing is computed twice.** A spatial database stores sites of interest, processed scenes and computed observations; a query only processes missing dates.
4. **Open data only.** Every input can be redistributed or re-downloaded by anyone. See [DATA_SOURCES.md](DATA_SOURCES.md).

## Architecture

| Component | Role | Tech |
| --- | --- | --- |
| `sinon.agent` | Turns a question into a plan, calls tools, writes the report | LLM with tool calling (Claude, Mistral, or local via Ollama) |
| `sinon.data` | Data access | openEO on Copernicus Data Space Ecosystem, Overpass (OSM), IMF PortWatch |
| `sinon.modules` | One module per signal, common interface | `oil_tanks` (S1), `no2` (S5P), `ships` (S1 + AIS), `change` (S2), `night_lights` (VIIRS) |
| `sinon.db` | Sites, scenes, observations, reports | PostgreSQL + PostGIS |
| `sinon.report` | Maps, charts, Markdown/HTML/PDF export | Jinja2, Folium, WeasyPrint |
| `sinon.api` / `app/` | API and UI | FastAPI, Streamlit |

## Quick start

```bash
git clone https://github.com/Younety/sinon.git && cd sinon
cp .env.example .env            # optional: Copernicus credentials, only for --allow-account
docker compose up -d db         # PostGIS
pip install -e ".[dev]"
sinon sites discover --bbox 4.0 51.85 4.5 52.0 --kind oil_tank   # Rotterdam area
sinon scenes search --collection sentinel-2-l2a --bbox 4.0 51.85 4.5 52.0 \
  --start 2026-11-01 --end 2026-11-30 --max-cloud 30   # no account needed
sinon fetch --bbox 4.0 51.85 4.5 52.0 --start 2026-10-01 --end 2026-11-30   # clip + interactive map
sinon fetch --aoi examples/rotterdam_port.geojson --start 2026-10-01 --end 2026-11-30 \
  --mask water --mask vegetation                                           # polygon AOI + masks
```

Search an area by name instead of coordinates, and measure it over time:

```bash
sinon place "Lac de Serre-Ponçon"                        # list matches (OpenStreetMap)
sinon series --place "Lac de Serre-Ponçon" --start 2025-01-01 --end 2026-11-30 --mask water
```

`sinon series` measures the masks on every usable pass (scene covering the whole area, at least
70 % of it visible: no cloud, and for water no snow or ice), lists rejected passes with the
reason, estimates the hidden part of each pass from per-pixel water frequency over the series,
flags outliers, and writes a CSV, a chart and a JSON file. Place lookups use [Nominatim](https://nominatim.org/) and follow its
[usage policy](https://operations.osmfoundation.org/policies/nominatim/): at most one request
per second, an identifying User-Agent, results cached for a year, no autocomplete and no bulk
geocoding. `--place` also works with `fetch` and `compare`.

### Validation against official data

```bash
sinon reference search "Buendía"            # official weekly storage of Spanish reservoirs
sinon validate --reservoir "Buendía" --start 2024-01-01 --end 2025-12-31
```

`sinon validate` downloads the Spanish ministry's reservoir database by itself (MITECO
Boletín Hidrológico, every reservoir above 5 hm³, weekly since 1988; at most once a week, and
not at all if the server says it has not changed), finds the reservoir outline on
OpenStreetMap, builds the satellite series, pairs each pass with the closest weekly reading and
reports Spearman and Pearson correlations with an overlay chart and a scatter plot. Area and
volume are not linearly related (reservoirs are wider at the top), hence Spearman as the main
score. The database is never committed to the repository.

Compare two periods on a single HTML file (synchronised maps side by side, change layer,
areas in km²):

```bash
sinon compare --bbox 6.25 44.47 6.40 44.56 \
  --a-start 2026-04-01 --a-end 2026-05-31 --b-start 2026-08-01 --b-end 2026-09-30 --mask water
sinon masks                       # list every mask; --use-case reservoirs to filter
```

An area of interest can be a rectangle (`--bbox`) or any polygon in a GeoJSON file (`--aoi`,
draw it on [geojson.io](https://geojson.io)): pixels and OSM sites outside it are ignored.
`--mask` computes masks from the catalogue (water, snow, vegetation, sparse vegetation,
built-up, bare soil, burnt area, moisture, clouds) on cloud-free pixels only and reports their
area in km²; the numbers are saved next to the map in a JSON file. Each mask is tagged with the
scenarios it suits, so the agent can highlight the relevant ones.

`sinon fetch` picks the least cloudy Sentinel-2 scene, downloads only the area of interest
(a few MB thanks to Cloud-Optimized GeoTIFFs), saves a GeoTIFF in `cache/`, a PNG preview and a
self-contained HTML map in `outputs/` (image overlay, area of interest, OpenStreetMap sites), and
opens the map in your browser.

## Beyond finance

The same building blocks (open imagery, a site database, masks, time series, an agent that
writes the report) serve many other uses:

| Domain | What SinoN would measure | Data |
| --- | --- | --- |
| Water resources | Reservoir water area over time, drought monitoring | Sentinel-2 (MNDWI), Sentinel-1 |
| Wildfires | Burnt area and severity (dNBR), recovery | Sentinel-2 |
| Climate and emissions | Methane plumes from oil and gas sites, NO2 hotspots | Sentinel-2 SWIR, Sentinel-5P |
| Agriculture | Crop vigour, harvest timing, irrigation | Sentinel-2 (NDVI) |
| Snow and hydropower | Snow cover in catchments feeding dams | Sentinel-2 (NDSI) |
| Disaster response | Flood extent through clouds | Sentinel-1 |
| Urban planning | New construction, land take, industrial expansion | Sentinel-2, Sentinel-1 |
| Maritime | Port congestion, ships not broadcasting AIS | Sentinel-1 + AIS |
| Journalism and NGOs | Independent checks of official figures | All of the above |

## Being a good citizen of free services

Copernicus mirrors, Overpass and basemap servers are free services run by others. SinoN:

- caches every catalogue search (6 h for recent periods, 30 days for older ones), every
  OpenStreetMap query (30 days) and every clipped image (forever) in `cache/`, so the same
  request is never sent twice;
- spaces its requests (one every 2 s for Overpass, 0.5 s for catalogues) and backs off on
  `429 Too Many Requests` or `503`, honouring `Retry-After`;
- downloads only the pixels of the area of interest, never full tiles.

Use `--refresh` to force fresh queries.

## Roadmap

| Version | Content | Done when |
| --- | --- | --- |
| v0.1 ✅ | Scene search over several catalogues, clips, polygon areas, masks, two-period comparison, maps | One command returns a map of a given area |
| v0.2 (in progress) | Search by place name, time series with gap filling, validation against official data | Satellite series correlated with an official statistic on at least two reservoirs, scores published here |
| v0.3 | Site database in PostGIS, OSM + Global Energy Monitor | Main European oil terminals and reservoirs listed with their outlines |
| v0.4 | LLM agent: multi-year reports from a question | A French or English question yields a full, reproducible report |
| v0.5 | Oil tanks (Sentinel-1) and NO₂ (Sentinel-5P) modules | Error vs. official statistics published here |
| v0.6 | Web interface: draw or search an area on a map | Same results as the CLI from a browser |
| v1.0 | Docker, online demo, full technical documentation | A third party installs it in under 10 minutes; every method documented (what is measured, how, filters, algorithms, sensitivity, validation on real data with figures) |

Car counting in parking lots is out of scope: it needs ~50 cm imagery that is neither free nor redistributable.

## Licences

- Code: [MIT](LICENSE).
- Site database exports in `data/sites/`: [ODbL](https://opendatacommons.org/licenses/odbl/) (derived from OpenStreetMap).
- Third-party data attributions: [DATA_SOURCES.md](DATA_SOURCES.md).

*Contains modified Copernicus Sentinel data.*
