-- SinoN site database (SQLite). One file, no server: see sinon.db for where it lives.
-- Geometries are GeoJSON text in EPSG:4326; each site also keeps its bounding box so that
-- "sites in this area" is a plain indexed query, without a spatial extension.

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Anything that can be measured from space: a reservoir, an oil terminal, a data centre,
-- a farming area, a mine... `kind` comes from sinon.db.kinds.KINDS; what differs between
-- kinds (capacity, operator, commodity, status...) goes in `attributes` (JSON).
CREATE TABLE IF NOT EXISTS sites (
    id              INTEGER PRIMARY KEY,
    slug            TEXT NOT NULL UNIQUE,       -- stable identifier used on the command line
    name            TEXT NOT NULL,
    kind            TEXT NOT NULL,
    country         TEXT,                       -- ISO 3166-1 alpha-2, e.g. ES
    region          TEXT,
    lon             REAL NOT NULL,              -- representative point (inside the outline)
    lat             REAL NOT NULL,
    west            REAL NOT NULL,
    south           REAL NOT NULL,
    east            REAL NOT NULL,
    north           REAL NOT NULL,
    geometry        TEXT NOT NULL,              -- GeoJSON Polygon or MultiPolygon
    outline_source  TEXT NOT NULL,              -- osm, jrc_gsw_max_extent, user, bbox...
    -- The outline as imported or drawn, before any automatic extension: extensions always
    -- start again from it, so running one twice does not grow the outline twice.
    base_geometry   TEXT,
    -- Water bodies: every pixel seen as water 1984-2020 (JRC), touching the lake, before
    -- any margin. Tells a record level from false water at the outline's edge.
    max_extent_geometry TEXT,
    area_km2        REAL,
    attributes      TEXT NOT NULL DEFAULT '{}', -- JSON, keys documented in sinon.db.kinds
    -- Sites found automatically stay unverified until checked by hand, so one wrong
    -- OpenStreetMap object cannot silently pollute later reports.
    verified        INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sites_kind_idx ON sites (kind);
CREATE INDEX IF NOT EXISTS sites_country_idx ON sites (country);
CREATE INDEX IF NOT EXISTS sites_bbox_idx ON sites (west, east, south, north);

-- Where a site comes from; one site can be known to several sources (OSM way, MITECO
-- reservoir name, Global Energy Monitor id...). The pair (source, source_ref) is unique,
-- which keeps imports idempotent: importing twice updates instead of duplicating.
CREATE TABLE IF NOT EXISTS site_sources (
    site_id      INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    source       TEXT NOT NULL,
    source_ref   TEXT NOT NULL,
    licence      TEXT,
    url          TEXT,
    retrieved_at TEXT NOT NULL,
    PRIMARY KEY (source, source_ref)
);
CREATE INDEX IF NOT EXISTS site_sources_site_idx ON site_sources (site_id);

-- Free labels used to pick sites for a scenario: water, energy, finance, agriculture...
CREATE TABLE IF NOT EXISTS site_tags (
    site_id INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    tag     TEXT NOT NULL,
    PRIMARY KEY (site_id, tag)
);

-- Individual objects inside a site: each tank of a terminal with its diameter, each
-- building of a data centre campus...
CREATE TABLE IF NOT EXISTS site_objects (
    id         INTEGER PRIMARY KEY,
    site_id    INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL,
    geometry   TEXT NOT NULL,
    attributes TEXT NOT NULL DEFAULT '{}',
    source_ref TEXT
);
CREATE INDEX IF NOT EXISTS site_objects_site_idx ON site_objects (site_id);

-- Measured values: one row per site, metric, date, source and algorithm version. A new
-- version of a method adds rows instead of overwriting, so old and new series are never
-- mixed silently. Official reference values (e.g. MITECO volumes) use the same table with
-- their own `source`.
CREATE TABLE IF NOT EXISTS observations (
    id                INTEGER PRIMARY KEY,
    site_id           INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    metric            TEXT NOT NULL,            -- water_area, volume, built_up_area...
    observed_on       TEXT NOT NULL,            -- YYYY-MM-DD
    value             REAL NOT NULL,
    unit              TEXT NOT NULL,            -- km2, hm3...
    uncertainty       REAL,
    quality           TEXT NOT NULL DEFAULT 'ok',  -- ok, outlier...
    source            TEXT NOT NULL,            -- sinon, miteco...
    algorithm_version TEXT NOT NULL,            -- SinoN version, or the source's own
    method            TEXT NOT NULL DEFAULT '{}',  -- JSON: mask, pixel size, outline...
    scene_ids         TEXT,
    valid_fraction    REAL,
    created_at        TEXT NOT NULL,
    UNIQUE (site_id, metric, observed_on, source, algorithm_version)
);
CREATE INDEX IF NOT EXISTS observations_series_idx ON observations (site_id, metric, observed_on);
