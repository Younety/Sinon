# SinoN

*Named after Sinon, the Greek spy who convinced Troy to let the wooden horse inside its walls. This one gathers its intelligence from free satellite images.*

SinoN measures what happens on the ground from free satellite imagery (Copernicus Sentinel-2):
the water area of a reservoir over time, the change between two periods, the extent of snow,
vegetation, burnt or built-up land in any area you choose. Every figure comes with a map, a chart
and the raw numbers.

The goal is an open tool that turns these measurements into economic and environmental
indicators (reservoir levels, oil storage, industrial activity), with an AI agent that answers a
question in plain language and writes a report. The agent is not built yet; see the
[roadmap](#roadmap).

> **Status: v0.2.** Works today: scene search, place search, maps, masks,
> two-period comparison, time series, validation against official reservoir data.

No account is needed: imagery is read from public catalogues (Earth Search on AWS, Microsoft
Planetary Computer).

## Installation

Python 3.10 or later.

```bash
git clone https://github.com/Younety/sinon.git && cd sinon
pip install -e ".[dev]"
```

## Usage

### Choose an area

Every command takes an area in one of three ways:

| Option | Example |
| --- | --- |
| `--place` | `--place "Lac de Serre-Ponçon"` (looked up on OpenStreetMap; `sinon place NAME` lists the matches) |
| `--bbox` | `--bbox 4.0 51.85 4.5 52.0` (west south east north, in degrees) |
| `--aoi` | `--aoi examples/rotterdam_port.geojson` (any polygon, e.g. drawn on [geojson.io](https://geojson.io)) |

Pixels outside the area are ignored.

### Map of an area

```bash
sinon fetch --place "Lac de Serre-Ponçon" --start 2026-08-01 --end 2026-09-30 --mask water
```

Picks the clearest scene of the period, downloads only the pixels of the area and opens an HTML
map in your browser. Outputs go to `outputs/` (map, PNG preview, areas in a JSON file).

### Masks

```bash
sinon masks                          # list all masks
sinon masks --use-case reservoirs    # masks suited to a scenario
```

Available masks: water, snow, vegetation, sparse vegetation, built-up, bare soil, burnt area,
moisture, clouds. They are computed on cloud-free pixels only, and their area is given in km².

### Compare two periods

```bash
sinon compare --place "Lac de Serre-Ponçon" --mask water \
  --a-start 2026-04-01 --a-end 2026-05-31 --b-start 2026-08-01 --b-end 2026-09-30
```

One HTML file with both maps side by side (synchronised), a layer showing what changed, and the
areas of each period.

### Time series

```bash
sinon series --place "Lac de Serre-Ponçon" --start 2025-01-01 --end 2026-11-30 --mask water
```

Measures the masks on every usable pass (at least 70 % of the area visible: no cloud and, for
water, no snow or ice), estimates the hidden part of each pass from how often each pixel was
water in the rest of the series, flags outliers, and writes a CSV, a chart and a JSON file. The
passes left out are listed with the reason.

It also writes a map with a date slider (`outputs/series_…_timeline.html`): drag it, or press
Play, to watch the area change pass after pass, on the satellite photo of each date, with the
measured area and the series below. Water hidden by clouds is drawn paler: it is estimated
from how often each pixel was wet over the series, so islands stay dry. The photos are small
previews (a few hundred kB per pass). `sinon validate` writes the same page. `--no-timeline` skips it.

Large areas are measured on a coarser grid (20 m above about 400 km² of bounding box, then
40 m, 80 m), read from the reduced-resolution copies stored in the Sentinel-2 files: four
times fewer bytes per step. `--resolution 10` forces full resolution; `--workers 8` downloads
more passes in parallel. An area that straddles two satellite tiles is handled:
the tiles of the same pass are merged.

### Validation against official data

```bash
sinon reference sources                      # reference sources, coverage, licence
sinon validate --site buendia-es --start 2024-01-01 --end 2025-12-31   # source picked from the site
sinon validate --reservoir "Buendía" --start 2024-01-01 --end 2025-12-31   # by name (MITECO)
```

Every reference source (national bulletin, altimetry...) goes through one interface and
gives volume, level, fill ratio or area readings; `--reference` forces a source. A site no
source covers gets a message saying so. Only MITECO (Spain) is available so far.

Worldwide benchmark: `sinon benchmark` validates every lake of
`data/benchmark/reservoirs.yaml` (30 lakes on six continents, both hemispheres, chosen for
their difficulties: snow and ice, haze, turbid water, relief shadows, several tiles, very
small and very large lakes, indented shores) and writes [docs/BENCHMARK.md](docs/BENCHMARK.md).
A change to the water mask, gap filling or outlines is adopted only after comparison on it
(`--compare-to` an earlier run). Today only the Spanish lakes can be scored; the others wait
for their reference source (Hydroweb, ResOpsUS, French bulletins...).

Compares the satellite water area of a Spanish reservoir with its official weekly stored volume
(MITECO Boletín Hidrológico, every reservoir above 5 hm³). The official database is downloaded
automatically. Output: an overlay chart, a scatter plot and three scores: Spearman (the main
score, because area and volume are not proportional), Pearson, and the gap to the monotone
curve, i.e. the mean distance in km² between each point and the best never-decreasing curve
area = f(volume) (isotonic regression). The third score exists because Spearman misleads on
a plateau: when the volume barely moves for months, ranks inside the plateau are noise, and
an area drifting wrongly along a slight volume drift scores better than a flat, correct one.

Results so far (2024–2025, satellite water area vs. official stored volume, one point per
usable pass matched to the closest weekly reading, at most 4 days apart):

| Reservoir | Capacity | Volume range | Outline | Pixel | Matched dates | Spearman ρ | Pearson r | Gap to monotone curve |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Buendía (Cuenca) | 1 705 hm³ | ≈ 340–930 hm³ | JRC max extent + 250 m (80.7 km²) | 20 m | 84 | 0.99 | 0.99 | 0.13 km² (0.3 %) |
| La Serena (Badajoz) | 3 219 hm³ | ≈ 460–2 080 hm³ | JRC max extent + 250 m (292.7 km²) | 40 m | 83 | 0.87 | 0.99 | 0.40 km² (0.5 %) |

Outline: the OpenStreetMap outline extended to every pixel seen as water in 1984–2020 (JRC
Global Surface Water), plus 250 m (see "Sites of interest"). With the v0.2 outline
(OpenStreetMap + 500 m) the scores were 0.96 / 0.97 (Buendía, n = 83, 10 m) and
0.86 / 0.93 (La Serena, n = 79): the new outline needs no hand-tuned buffer and gives the
same or slightly better scores. On Buendía, 10, 20 and 40 m pixels give the same Spearman
score; at 40 m the largest area is about 2.5 % lower (narrow arms are lost).
La Serena's Spearman score is lower because of its 2025 plateau (volume 2 000–2 080 hm³ from
April to December): ranks inside it are noise. Its gap to the monotone curve is 0.5 %.
The plateau used to read as a fall from about 104 to 93 km²: MNDWI misses water on many
La Serena dates (summer: short-wave and near infrared of water raised to 0.03–0.05, likely
sun glint or haze; November–December: green of water at 0.001–0.004, likely atmospheric
over-correction). ESA's classification still says water there, but the rescue required the
pixel to be water by MNDWI on 25 % of its dates, which ground flooded in March 2025 never
reached. The rescue now counts the dates ESA calls it water too, as long as MNDWI confirms it
on at least 5 % of them. Before: ρ 0.928, r 0.971, gap 1.08 km² (1.4 %), n = 84. Buendía
is unchanged. The absolute area of the plateau is not validated (the reference gives
volumes): without the 5 % condition it reads about 110 km² instead of 102.

Before the radiometric check described below, the same runs gave 0.96 / 0.96 (Buendía,
n = 84) and 0.87 / 0.94 (La Serena, n = 75, with passes missing: one two-year catalogue
query over its 6 tiles reached the 1 000-scene cap; the catalogue is now queried one year at
a time): two Sentinel-2C passes over Buendía (6 and
26 February 2025) are labelled "offset not applied" by Earth Search while their files are
already corrected; removing the offset again made the lake negative and dark slopes look
like water (about 12 km² too much, wrongly put down to terrain shadows at first). SinoN now
checks the label against the data: with the offset in the file, less than 2 % of the pixels
of a visible band can sit below it (0.15 % measured on a raw file); once removed, water and
shade put at least 10 % there (90 passes over Buendía).

Known limit: in steep terrain and low winter sun, shadowed slopes are dark like water and
can pass the water rule. On Buendía the relief is too gentle for this to matter (0.02 km²
of shadow in the outline on 6 Feb 2025, sun 32° high, Copernicus DEM); it is untested in
mountains. When the water reaches the outline's edge while the lake is far from its maximum
extent, the pass is marked *doubtful* and the outline is left alone (see below).

### Sites of interest

SinoN keeps a database of sites (reservoirs for now; oil terminals, data centres, farming
areas, mines... as they are added), each with its outline, its attributes (capacity,
operator, status...) and where it comes from. Measurements made on a site are saved with it.

```bash
sinon sites import reservoirs-es     # every Spanish reservoir: MITECO names, OSM outlines
sinon sites import reservoirs-world  # 11 000 reservoirs ≥ 1 km² worldwide (Global Dam Watch)
sinon sites list buendia             # search by name; --kind, --country, --tag, --bbox
sinon sites show buendia-es          # attributes, sources, saved measurements
sinon series --site buendia-es --start 2025-01-01 --end 2025-12-31   # any command takes --site
sinon sites kinds                    # kinds of sites and what can be measured on each
```

Add your own with `sinon sites add --name … --kind … --place …` (or `--aoi file.geojson`),
fix an outline with `sinon sites outline SLUG --aoi …` or `--buffer 300`, and share sites
with `sinon sites export` / `sinon sites import file.geojson`. `sinon validate` uses the
reservoir's stored outline when there is one.

The Spanish import finds 359 of MITECO's 402 reservoir names in OpenStreetMap: exact names
in Spanish, Catalan, Galician, Basque or Aragonese form, then spelling variants ("Riba-roja"
for "Ribarroja", "Ulibarri" for "Ullivarri") when they point to a single lake, then a
hand-checked list (`src/sinon/db/miteco_osm_es.csv`) for homonyms in two basins ("Castro",
Duero, and "Castro, El", Tajo) and partial names ("Castrelo" = "Castrelo de Miño"). A lake
never goes to two names: a dam replaced by a higher one ("Breña, La" until 2009, then
"Breña II, La") leaves the lake to the name still reported. Re-importing keeps an outline
extended since (JRC, record level) unless the OpenStreetMap outline changed.

Lakes and reservoirs get an outline that covers every level they have reached: the
first time one is measured, its OpenStreetMap outline is extended to the maximum water
extent seen by Landsat between 1984 and 2020 (JRC Global Surface Water), islands included,
plus a 250 m margin (`sinon sites outline SLUG --jrc`, or `--jrc --all` for every
reservoir at once); running it again starts from the OpenStreetMap outline, so it never
grows twice. If the water reaches the edge of the outline on a date when the lake also
fills at least 90 % of its maximum extent and the pass is not an outlier (a record level),
SinoN says so, grows the stored outline by 500 m and asks you to run the command again.
Otherwise (terrain shadows, flooded fields) the pass is only marked doubtful.

Downloaded bands are cached per satellite pass and per grid, not per outline: the grid is
the outline's bounding box widened to multiples of 0.05°, so a new or grown outline of the
same lake reuses them (Buendía, 2 years: 197 s the first time, 13 s with an outline grown
by 100 m).

The database is a single SQLite file in your user data folder (`sinon db path` shows where;
`SINON_DB_PATH` moves it). Sites found automatically are marked unverified until you check
them (`sinon sites verify SLUG`); a verified site is never changed by a later import.

`sinon sites discover --bbox 4.0 51.85 4.5 52.0 --kind oil_tank` lists candidate sites mapped
in OpenStreetMap inside an area; `fetch` draws them on the map.

## Cache and server usage

Catalogue searches, place lookups, OpenStreetMap queries and downloaded images are kept in
`cache/`, so the same request is never sent twice. Requests to the free services are spaced out
and slowed down when a server asks. Add `--refresh` to force fresh queries.

## Roadmap

| Version | Content |
| --- | --- |
| v0.1 ✅ | Scene search, maps, polygon areas, masks, two-period comparison |
| v0.2 ✅ | Place search, time series, validation against official data on two reservoirs |
| v0.3 (in progress) | Database of sites of interest with their outlines, attributes, sources and measurements; Spanish reservoirs first |
| v0.4 | AI agent: multi-year reports from a question in French or English |
| v0.5 | Oil tank levels (Sentinel-1 radar) and NO₂ pollution (Sentinel-5P) |
| v0.6 | Web interface: draw or search an area on a map |
| v1.0 | Docker, online demo, full technical documentation of every method and its validation |

Other scenarios under consideration (conflict zones, data centres, agriculture): [docs/IDEAS.md](docs/IDEAS.md).

## Licences

- Code: [MIT](LICENSE).
- Data sources and their attributions: [DATA_SOURCES.md](DATA_SOURCES.md).

*Contains modified Copernicus Sentinel data.*
