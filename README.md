# Sinon

> *Sinon, the Greek spy who talked Troy into opening its gates — here, open satellite data talks about the economy.*

**Sinon** is an open-source tool that turns free Earth-observation data (Copernicus Sentinel-1, Sentinel-5P, Sentinel-2, VIIRS night lights, AIS ship tracking) into macro-economic indicators: crude oil storage levels, industrial activity, maritime chokepoint traffic.

You ask a question in plain language — *"How have crude stocks at the port of Rotterdam evolved since June?"* — and an LLM agent selects the relevant sites, delimits the areas of interest, runs deterministic analysis modules and writes a report with maps, time series and uncertainty.

> **Status: early development (v0.1 in progress).** Only the skeleton, the site database schema and the OpenStreetMap site discovery work today. See the [roadmap](#roadmap).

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
cp .env.example .env            # add your Copernicus Data Space credentials
docker compose up -d db         # PostGIS
pip install -e ".[dev]"
sinon sites discover --bbox 4.0 51.85 4.5 52.0 --kind oil_tank   # Rotterdam area
```

## Roadmap

| Version | Content | Done when |
| --- | --- | --- |
| v0.1 | Skeleton, CDSE auth, Sentinel download over an area | One command returns an image of a given area |
| v0.2 | Site database seeded from OSM + Global Energy Monitor | Main European oil terminals listed with their tanks |
| v0.3 | `oil_tanks` module (Sentinel-1) on 5–10 sites | Error vs. official statistic published here |
| v0.4 | `no2` module (Sentinel-5P, weather-adjusted) | Out-of-sample error below a PMI + autoregressive baseline |
| v0.5 | LLM agent, report generation, Streamlit UI | A French or English question yields a full, reproducible report |
| v1.0 | `ships` module, Docker, tests, docs, online demo | A third party installs it in under 10 minutes |

Car counting in parking lots is out of scope: it needs ~50 cm imagery that is neither free nor redistributable.

## Licences

- Code: [MIT](LICENSE).
- Site database exports in `data/sites/`: [ODbL](https://opendatacommons.org/licenses/odbl/) (derived from OpenStreetMap).
- Third-party data attributions: [DATA_SOURCES.md](DATA_SOURCES.md).

*Contains modified Copernicus Sentinel data.*
