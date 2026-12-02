"""Interactive HTML maps (Leaflet through folium): area of interest, image overlays, sites."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from pathlib import Path

from sinon.aoi import AOI
from sinon.data.overpass import BBox, Candidate

# OpenStreetMap's own tile servers refuse pages opened from a local file (no Referer header,
# see https://operations.osmfoundation.org/policies/tiles/), and CARTO now needs an API key.
# Esri's basemaps need neither; keep usage light (a personal map, not a high-traffic site).
BASEMAPS = (
    ("Esri.WorldGrayCanvas", "Basemap (Esri light grey)"),
    ("Esri.WorldImagery", "High-resolution imagery (Esri)"),
)


@dataclass(frozen=True)
class Overlay:
    png: Path
    label: str
    bounds: tuple[float, float, float, float]  # west, south, east, north
    show: bool = True
    attribution: str = "Contains modified Copernicus Sentinel data"


def make_map(
    area: AOI | BBox,
    out_path: Path,
    *,
    overlays: list[Overlay] | None = None,
    sites: list[Candidate] | None = None,
    legend: list[str] | None = None,
    title: str = "SinoN",
) -> Path:
    try:
        import folium
        import xyzservices.providers as xyz
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError('install the "eo" extra: pip install -e ".[eo]"') from exc

    aoi = area if isinstance(area, AOI) else AOI.from_bbox(area)
    b = aoi.bbox
    m = folium.Map(location=((b.south + b.north) / 2, (b.west + b.east) / 2), tiles=None,
                   control_scale=True)
    for i, (provider, label) in enumerate(BASEMAPS):
        folium.TileLayer(tiles=xyz.query_name(provider), name=label, show=(i == 0)).add_to(m)

    for ov in overlays or []:
        # Embedded as base64 so the HTML file is self-contained and can be shared alone.
        encoded = base64.b64encode(ov.png.read_bytes()).decode()
        w, s, e, n = ov.bounds
        folium.raster_layers.ImageOverlay(
            image=f"data:image/png;base64,{encoded}", bounds=[[s, w], [n, e]],
            name=ov.label, show=ov.show, attr=ov.attribution,
        ).add_to(m)

    folium.GeoJson(
        aoi.geometry, name=aoi.name, tooltip=aoi.name,
        style_function=lambda _: {"color": "#e63946", "weight": 2.5, "fill": False},
    ).add_to(m)

    if sites:
        layer = folium.FeatureGroup(name=f"OSM sites ({len(sites)})")
        for s in sites:
            content = s.tags.get("content", "")
            folium.CircleMarker(
                location=(s.lat, s.lon), radius=4, color="#ffb703", fill=True,
                fill_opacity=0.9,
                tooltip=f"{s.name}{' — ' + content if content else ''} ({s.source_ref})",
            ).add_to(layer)
        layer.add_to(m)

    folium.LayerControl(collapsed=False).add_to(m)
    m.fit_bounds([[b.south, b.west], [b.north, b.east]])
    lines = "".join(f"<div>{line}</div>" for line in (legend or []))
    m.get_root().html.add_child(folium.Element(
        f'<div style="position:fixed;top:10px;left:50px;z-index:9999;background:white;'
        f'padding:6px 10px;border-radius:4px;font:13px sans-serif;box-shadow:0 1px 4px #0003">'
        f'<div style="font-weight:600">{title}</div>{lines}</div>'
    ))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    m.save(str(out_path))
    return out_path
