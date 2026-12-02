-- Sinon site database and cache (PostgreSQL + PostGIS)
CREATE EXTENSION IF NOT EXISTS postgis;

CREATE TABLE IF NOT EXISTS sites (
    id            SERIAL PRIMARY KEY,
    name          TEXT NOT NULL,
    kind          TEXT NOT NULL,              -- oil_terminal, refinery, chokepoint, industrial_zone, port...
    country       CHAR(2),
    geom          GEOMETRY(MultiPolygon, 4326) NOT NULL,
    operator      TEXT,
    capacity      DOUBLE PRECISION,
    capacity_unit TEXT,
    source        TEXT NOT NULL,              -- osm, gem, ogim, manual
    source_ref    TEXT,                       -- e.g. OSM way id, GEM project id
    licence       TEXT NOT NULL,              -- ODbL-1.0, CC-BY-4.0...
    -- Sites found by the agent stay unverified until checked by hand,
    -- so one OSM mistake cannot silently pollute later reports.
    verified      BOOLEAN NOT NULL DEFAULT FALSE,
    added_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (source, source_ref)
);
CREATE INDEX IF NOT EXISTS sites_geom_idx ON sites USING GIST (geom);

-- Individual objects inside a site (each tank with its diameter), used by the SAR module.
CREATE TABLE IF NOT EXISTS site_objects (
    id         SERIAL PRIMARY KEY,
    site_id    INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL,                 -- storage_tank, berth...
    geom       GEOMETRY(Geometry, 4326) NOT NULL,
    attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
    source_ref TEXT
);
CREATE INDEX IF NOT EXISTS site_objects_geom_idx ON site_objects USING GIST (geom);

CREATE TABLE IF NOT EXISTS scenes (
    id           TEXT PRIMARY KEY,            -- Sentinel product id
    sensor       TEXT NOT NULL,               -- S1, S2, S5P, VIIRS
    acquired_at  TIMESTAMPTZ NOT NULL,
    footprint    GEOMETRY(Polygon, 4326),
    cloud_cover  DOUBLE PRECISION,
    status       TEXT NOT NULL DEFAULT 'pending'  -- pending, processed, failed
);

CREATE TABLE IF NOT EXISTS observations (
    id                SERIAL PRIMARY KEY,
    site_id           INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    signal            TEXT NOT NULL,          -- oil_fill_ratio, no2_column, vessel_count...
    observed_at       DATE NOT NULL,
    value             DOUBLE PRECISION NOT NULL,
    uncertainty       DOUBLE PRECISION,
    quality           TEXT,                   -- ok, partial_cover, cloudy...
    scene_id          TEXT REFERENCES scenes(id),
    -- Lets a series be recomputed when a module improves without mixing old and new values.
    algorithm_version TEXT NOT NULL,
    UNIQUE (site_id, signal, observed_at, algorithm_version)
);

CREATE TABLE IF NOT EXISTS reports (
    id          SERIAL PRIMARY KEY,
    query       TEXT NOT NULL,
    plan        JSONB NOT NULL,
    site_ids    INTEGER[] NOT NULL,
    path        TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
