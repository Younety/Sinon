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


# A single copy of the world: no repeated continents when zooming out, no panning past the
# poles or the date line.
ONE_WORLD = {"max_bounds": True, "world_copy_jump": False}

# A "back to the area" button under the zoom buttons, for when one gets lost on the world
# map. Plain Leaflet, shared by the folium maps and the timeline page.
HOME_BUTTON_JS = """
(function (map, bounds) {
  var Home = L.Control.extend({
    options: { position: "topleft" },
    onAdd: function () {
      var bar = L.DomUtil.create("div", "leaflet-bar leaflet-control");
      var a = L.DomUtil.create("a", "", bar);
      a.href = "#"; a.title = "Back to the area"; a.setAttribute("role", "button");
      a.setAttribute("aria-label", "Back to the area"); a.innerHTML = "&#8982;";
      a.style.fontSize = "18px";
      L.DomEvent.disableClickPropagation(bar);
      L.DomEvent.on(a, "click", function (e) { L.DomEvent.preventDefault(e); map.fitBounds(bounds); });
      return bar;
    }
  });
  new Home().addTo(map);
  // Never zoom out past one copy of the world, and stop firmly at its edges.
  map.setMinZoom(2);
  map.options.maxBoundsViscosity = 1.0;
})(__MAP__, __BOUNDS__);
"""


def home_button_js(map_var: str, bounds: list) -> str:
    """JavaScript adding the button to the Leaflet map `map_var`; bounds [[s, w], [n, e]]."""
    import json

    return HOME_BUTTON_JS.replace("__MAP__", map_var).replace("__BOUNDS__", json.dumps(bounds))


def _add_home_button(folium_map, bounds: list) -> None:
    from branca.element import MacroElement
    from jinja2 import Template

    el = MacroElement()
    el._name = "HomeButton"
    el._template = Template(
        "{% macro script(this, kwargs) %}"
        + HOME_BUTTON_JS.replace("__MAP__", "{{ this._parent.get_name() }}")
        .replace("__BOUNDS__", "{{ this.bounds|tojson }}")
        + "{% endmacro %}"
    )
    el.bounds = bounds
    folium_map.add_child(el)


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
                   control_scale=True, **ONE_WORLD)
    for i, (provider, label) in enumerate(BASEMAPS):
        folium.TileLayer(tiles=xyz.query_name(provider), name=label, show=(i == 0),
                         no_wrap=True).add_to(m)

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
    _add_home_button(m, [[b.south, b.west], [b.north, b.east]])
    lines = "".join(f"<div>{line}</div>" for line in (legend or []))
    m.get_root().html.add_child(folium.Element(
        f'<div style="position:fixed;top:10px;left:50px;z-index:9999;background:white;'
        f'padding:6px 10px;border-radius:4px;font:13px sans-serif;box-shadow:0 1px 4px #0003">'
        f'<div style="font-weight:600">{title}</div>{lines}</div>'
    ))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    m.save(str(out_path))
    return out_path


def make_compare_map(
    area: AOI | BBox,
    out_path: Path,
    *,
    left: list[Overlay],
    right: list[Overlay],
    shared: list[Overlay] | None = None,
    left_title: str = "Period A",
    right_title: str = "Period B",
    legend: list[str] | None = None,
    title: str = "SinoN — comparison",
) -> Path:
    """Two synchronised maps side by side in one self-contained HTML file: pan or zoom one,
    the other follows. `shared` overlays (e.g. the change layer) appear on both."""
    try:
        import folium
        import xyzservices.providers as xyz
        from folium.plugins import DualMap
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError('install the "eo" extra: pip install -e ".[eo]"') from exc

    aoi = area if isinstance(area, AOI) else AOI.from_bbox(area)
    b = aoi.bbox
    m = DualMap(location=((b.south + b.north) / 2, (b.west + b.east) / 2), tiles=None,
                control_scale=True, **ONE_WORLD)
    for i, (provider, label) in enumerate(BASEMAPS):
        folium.TileLayer(tiles=xyz.query_name(provider), name=label, show=(i == 0),
                         no_wrap=True).add_to(m)

    def add(ov: Overlay, target) -> None:
        encoded = base64.b64encode(ov.png.read_bytes()).decode()
        w, s, e, n = ov.bounds
        folium.raster_layers.ImageOverlay(
            image=f"data:image/png;base64,{encoded}", bounds=[[s, w], [n, e]],
            name=ov.label, show=ov.show, attr=ov.attribution,
        ).add_to(target)

    for ov in left:
        add(ov, m.m1)
    for ov in right:
        add(ov, m.m2)
    for ov in shared or []:
        add(ov, m)
    folium.GeoJson(
        aoi.geometry, name=aoi.name, tooltip=aoi.name,
        style_function=lambda _: {"color": "#e63946", "weight": 2.5, "fill": False},
    ).add_to(m)
    folium.LayerControl(collapsed=False).add_to(m)
    m.fit_bounds([[b.south, b.west], [b.north, b.east]])
    _add_home_button(m.m1, [[b.south, b.west], [b.north, b.east]])  # the other map follows

    lines = "".join(f"<div>{line}</div>" for line in (legend or []))
    box = ("position:fixed;z-index:9999;background:white;padding:6px 10px;border-radius:4px;"
           "font:13px sans-serif;box-shadow:0 1px 4px #0003")
    m.get_root().html.add_child(folium.Element(
        f'<div style="{box};top:10px;left:50px"><b>{title}</b>{lines}</div>'
        f'<div style="{box};bottom:30px;left:25%;transform:translateX(-50%)"><b>{left_title}</b></div>'
        f'<div style="{box};bottom:30px;left:75%;transform:translateX(-50%)"><b>{right_title}</b></div>'
    ))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    m.save(str(out_path))
    return out_path
