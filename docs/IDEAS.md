# Ideas

Scenarios to explore later. None is implemented; each would need its own validation before
being presented as a result. Any scenario can also be run on a user's request once the agent
exists (v0.4).

| Scenario | What could be measured | Data | Feasibility notes |
| --- | --- | --- | --- |
| Conflict zones | New earthworks, roads, camps and fortifications; destroyed or damaged buildings; burnt areas; large changes in activity | Sentinel-2 (change between dates), Sentinel-1 radar (works through clouds; change in the radar signal is a common damage indicator), VIIRS night lights | 10 m pixels show structures tens of metres across, not individual vehicles: troop movements are visible only through their footprint (camps, tracks, cleared ground). Sensitive use: publish only aggregated, delayed analyses, never anything that could help target people. |
| Data centres | Construction progress (bare soil → large flat roofs), land take, new substations and power lines, effect on surrounding land (vegetation loss, water bodies, local heat) | Sentinel-2 (built-up and bare-soil masks), Landsat thermal band (100 m) for surface heat, OSM for known sites | Large sites (tens of hectares) are easy to follow; heat and water effects need careful comparison with nearby reference areas. |
| Agriculture | Crop vigour over the season, sowing and harvest dates, irrigated vs. rain-fed fields, fallow land, drought impact | Sentinel-2 (vegetation masks, NDVI time series), Sentinel-1 for cloudy regions | Well-established methods; needs field boundaries (e.g. the EU's public parcel registers) and official yield statistics for validation. |

## Interface ideas

Seen on other Earth-observation viewers, to consider for the web interface (v0.6):

- Distance measurement by clicking points on the map, measured along great circles (the
  shortest path on the globe), with the length of each segment and the total.
- Area measurement the same way.
- A single copy of the world (done in 0.3 for SinoN's maps): no repeated continents when
  zooming out.
