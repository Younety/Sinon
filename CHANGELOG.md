# Changelog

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
