# Data sources and attributions

SinoN only uses data that anyone can re-download or redistribute. Raw imagery is never committed to this repository.

| Source | Used for | Licence / terms | Required attribution |
| --- | --- | --- | --- |
| Copernicus Sentinel-1, -2, -5P | Oil tanks, ships, NO2, land change | Free, full and open access, commercial use included ([legal notice](https://sentinels.copernicus.eu/documents/247904/690755/Sentinel_Data_Legal_Notice)) | "Contains modified Copernicus Sentinel data [year]" |
| OpenStreetMap | Discovery of tanks, terminals, ports, industrial areas; outlines of reservoirs in the site database | [ODbL 1.0](https://www.openstreetmap.org/copyright) | "© OpenStreetMap contributors". Derived site databases published here stay under ODbL. |
| MITECO Boletín Hidrológico (Spain) | Ground truth: weekly stored volume of every reservoir > 5 hm³ since 1988; names and capacities of Spanish reservoirs in the site database | Public data, provisional and subject to revision ([MITECO](https://www.miteco.gob.es/es/agua/temas/evaluacion-de-los-recursos-hidricos/boletin-hidrologico.html)); downloaded at runtime, never committed | "Source: MITECO, Boletín Hidrológico" |
| ResOpsUS (Steyaert et al. 2022, [Scientific Data](https://doi.org/10.1038/s41597-022-01134-7)) | Ground truth: daily storage (hm³) or water elevation of 679 large US reservoirs, from their operators, to 2020 | CC BY 4.0 ([Zenodo](https://doi.org/10.5281/zenodo.5367383)); downloaded once at runtime, only rows from 2015 kept in the local cache, never committed | "ResOpsUS, Steyaert et al. 2022, CC BY 4.0" |
| Hydroweb (Theia/CNES, LEGOS, CLS; Crétaux et al. 2011, [doi](https://doi.org/10.24400/329360/HYDROWEB_WATER_LEVEL)) | Ground truth: water level by satellite altimetry of about 400 large lakes worldwide (only the level is used, not Hydroweb's derived area) | Etalab 2.0 / Licence Ouverte; needs a free hydroweb.next account (API key in `.env`); files cached locally, never committed | "Hydroweb, Theia/CNES - LEGOS - CLS, Etalab 2.0" |
| Bulletins de situation hydrologique Rhône-Méditerranée (DREAL, délégation de bassin; [site](https://www.rhone-mediterranee.eaufrance.fr/bsh)) | Ground truth: fill ratio on the 1st of the month of about 25 reservoirs (Serre-Ponçon, Sainte-Croix, Vouglans...), Sept. 2017 – Nov. 2022 (later tables are images) | No licence stated (French public information, reused citing the source); figures read from the PDFs at runtime, kept in the local cache, never committed | "DREAL, Délégation de bassin Rhône-Méditerranée, bulletin de situation hydrologique; data from the reservoir operators" |
| JRC Global Surface Water (European Commission Joint Research Centre / Google), via Microsoft Planetary Computer | Maximum water extent 1984–2020 (30 m, Landsat), used to outline lakes and reservoirs | Free of charge, attribution required ([JRC](https://global-surface-water.appspot.com/)) | "Source: EC JRC/Google"; Pekel et al. (2016), *Nature* 540, 418–422 |
| Global Dam Watch v1.0 (Lehner et al. 2024, [Scientific Data](https://doi.org/10.1038/s41597-024-03752-9)), successor of GRanD v1.3 | Worldwide reservoir inventory: polygon, capacity (hm³), country, river, main use, GRanD id; `sites import reservoirs-world` | CC BY 4.0 ([figshare](https://doi.org/10.6084/m9.figshare.25988293)); the authors ask not to redistribute it whole in its original format: downloaded on the user's machine, kept in the local cache, never committed | "Global Dam Watch v1.0 (Lehner et al. 2024), CC BY 4.0" |
| GeoDAR v1.1 (Wang et al. 2022, [ESSD](https://doi.org/10.5194/essd-14-1869-2022)) | Evaluated 2026-12-03, not used: reservoir polygons without names, capacity for one in three, 88 % of those ≥ 1 km² already in Global Dam Watch | CC BY 4.0 ([Zenodo](https://doi.org/10.5281/zenodo.6163413)) | — |
| Nominatim (OpenStreetMap geocoder) | Finding an area by name | [Usage policy](https://operations.osmfoundation.org/policies/nominatim/): 1 request/s max, cached, no bulk | "© OpenStreetMap contributors" |
| Global Energy Monitor trackers | Oil, gas, steel infrastructure | CC BY 4.0 unless noted ([GEM](https://globalenergymonitor.org/)) | Tracker name, "Global Energy Monitor", release date |
| OGIM (Environmental Defense Fund) | Oil and gas infrastructure | CC BY 4.0 | EDF OGIM, version |
| IMF PortWatch | Chokepoint and port transits (AIS) | Open data ([PortWatch](https://portwatch.imf.org/)) | "IMF PortWatch" |
| NASA Black Marble (VIIRS) | Night lights | Free and open access ([NASA](https://blackmarble.gsfc.nasa.gov)) | "NASA Black Marble" |
| Umbra Open Data | High-resolution SAR test samples | CC BY 4.0 ([Umbra](https://umbra.space/open-data)) | "SAR-derived data © [year] Umbra Lab, Inc." + changes noted |

Not used and not to be committed: Pléiades/SPOT imagery obtained through DINAMIS (institutional licence), any commercial imagery.

## Related work

Projects SinoN builds on or compares with. Any data or method taken from them will be credited
here and in the outputs that use it.

| Project | What it does | Link |
| --- | --- | --- |
| Global Water Watch (Deltares, WRI, WWF, supported by Google.org) | Surface area of about 71 000 small and medium reservoirs worldwide over nearly 35 years, from Landsat and Sentinel-2 | Donchyts et al. (2022), *Scientific Reports* 12, 13776, [doi:10.1038/s41598-022-17074-6](https://doi.org/10.1038/s41598-022-17074-6) |
| Reservoir gap filling | Hidden-pixel estimation from per-pixel water occurrence, used by `sinon series` | Zhao & Gao (2018); Mullen et al. (2021) |
