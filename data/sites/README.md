# Site database exports

GeoJSON exports of the SinoN site database.

These files are derived from OpenStreetMap and are licensed under the
[Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
© OpenStreetMap contributors. Other sources and their attributions: see `../../DATA_SOURCES.md`.

Sites discovered automatically are flagged `verified: false` until checked by hand.

## reservoirs_es.geojson

359 Spanish reservoirs (MITECO names and capacities, OpenStreetMap outlines; Buendía and
La Serena extended to their JRC maximum extent), exported 2026-12-03 with

    sinon sites export data/sites/reservoirs_es.geojson --kind reservoir --country ES --simplify 10

Outlines are simplified to 10 m (4 MB instead of 27 MB; median area change 0.1 %), which is
fine for trends but not the reference geometry: `sinon sites import reservoirs-es` rebuilds
the full outlines from OpenStreetMap. Load the file with `sinon sites import
data/sites/reservoirs_es.geojson`. Six outlines are known to be wrong (far too small for the
capacity, probably a same-named pond): fresneda-es, los-molinos-es, santa-eulalia-es,
somiedo-lagos-es, torrejon-tajo-tietar-es, vellon-el-pedrezuela-es.
