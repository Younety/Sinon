"""Timeline page: the satellite photo and the mask of each pass on a map, a slider to move
through the dates.

Mask frames are the images already computed by the series; under clouds, the pixels
estimated as wet are drawn paler. Photos are small true-colour previews read from the
files' reduced-resolution copies (a few hundred kB per pass). Everything goes in a folder
next to the page, so a long series stays light to open. Frames are shrunk to at most
MAX_FRAME_PX for display; the areas shown are the ones measured on the full grid.
"""

from __future__ import annotations

import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sinon.aoi import AOI
from sinon.report.maps import home_button_js

MAX_FRAME_PX = 1600
LEAFLET = "https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist"
ESRI_IMAGERY = ("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/"
                "tile/{z}/{y}/{x}")


def _shrink(src: Path, dst: Path) -> None:
    from PIL import Image

    with Image.open(src) as im:
        im = im.convert("RGBA")
        scale = MAX_FRAME_PX / max(im.size)
        if scale < 1:
            im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))),
                           Image.NEAREST)  # masks are categorical: no blending at the edges
        im.save(dst, optimize=True)


def _photos(points, backend, aoi, cache_dir, workers) -> dict:
    """Preview photo of each pass, downloaded in parallel; a pass without one is skipped."""
    from sinon.data.fetch import fetch_preview

    def one(p):
        try:
            return p.day, fetch_preview(p.scenes, backend, aoi, cache_dir)
        except (OSError, ValueError, KeyError, RuntimeError, NotImplementedError):
            # a missing photo must not cost the whole page
            return p.day, None

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        return dict(pool.map(one, [p for p in points if p.scenes]))


def make_timeline(points, mask: str, aoi: AOI, bounds: tuple[float, float, float, float],
                  out_dir: Path, stem: str, title: str, *, backend=None,
                  cache_dir: Path | None = None, workers: int = 4) -> Path:
    """Write <out_dir>/<stem>_timeline.html and its frames in <out_dir>/<stem>_frames/.
    `points` are SeriesPoint objects carrying the path of their mask image in `frames`.
    With a `backend` and a `cache_dir`, the photo of each pass is added."""
    frames_dir = out_dir / f"{stem}_frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    photos = _photos(points, backend, aoi, cache_dir, workers) if backend and cache_dir else {}
    rows = []
    for p in points:
        src = p.frames.get(f"{mask}_filled") or p.frames.get(mask)
        if src is None or not Path(src).exists():
            continue
        name = f"{p.day:%Y%m%d}_{mask}.png"
        _shrink(Path(src), frames_dir / name)
        photo = None
        if photos.get(p.day):
            photo = f"{frames_dir.name}/{p.day:%Y%m%d}_photo{Path(photos[p.day]).suffix}"
            shutil.copyfile(photos[p.day], out_dir / photo)
        rows.append({
            "date": p.day.isoformat(),
            "frame": f"{frames_dir.name}/{name}",
            "photo": photo,
            "filled": round(p.filled_km2.get(mask, p.areas_km2[mask]), 3),
            "observed": round(p.areas_km2[mask], 3),
            "visible": round(p.valid_fraction, 3),
            "outlier": bool(p.outlier.get(mask, False)),
        })
    if not rows:
        raise ValueError("no mask image to show")
    w, s, e, n = bounds
    page = (_TEMPLATE
            .replace("__TITLE__", title)
            .replace("__LEAFLET__", LEAFLET)
            .replace("__TILES__", ESRI_IMAGERY)
            .replace("__DATA__", json.dumps(rows))
            .replace("__AOI__", json.dumps(aoi.geometry))
            .replace("__BOUNDS__", json.dumps([[s, w], [n, e]]))
            .replace("__MASK__", mask)
            .replace("__HOME__", home_button_js("map", [[s, w], [n, e]])))
    path = out_dir / f"{stem}_timeline.html"
    path.write_text(page, encoding="utf-8")
    return path


_TEMPLATE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>__TITLE__</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="__LEAFLET__/leaflet.css">
<script src="__LEAFLET__/leaflet.js"></script>
<style>
  body { margin: 0; font: 14px system-ui, sans-serif; display: flex; flex-direction: column;
         height: 100vh; }
  header { padding: 8px 14px; display: flex; gap: 16px; align-items: baseline; flex-wrap: wrap; }
  header h1 { font-size: 16px; margin: 0; font-weight: 600; }
  #readout { font-variant-numeric: tabular-nums; }
  #readout b { font-size: 18px; }
  #map { flex: 1; }
  #controls { padding: 8px 14px; display: flex; gap: 12px; align-items: center; }
  #slider { flex: 1; }
  button { font: inherit; padding: 4px 12px; cursor: pointer; }
  #chart { height: 120px; padding: 0 14px 6px; }
  #chart svg { width: 100%; height: 100%; }
  .flag { color: #c0392b; }
  footer { font-size: 11px; color: #777; padding: 0 14px 6px; }
</style></head><body>
<header><h1>__TITLE__</h1><div id="readout"></div></header>
<div id="map"></div>
<div id="controls">
  <button id="play" title="Space">▶ Play</button>
  <input id="slider" type="range" min="0" value="0" step="1">
  <label><input id="showPhoto" type="checkbox" checked> Photo of the day</label>
  <label><input id="showMask" type="checkbox" checked> Mask</label>
  <label>Mask opacity <input id="opacity" type="range" min="0" max="1" step="0.05" value="0.6"></label>
</div>
<div id="chart"></div>
<footer>Mask: __MASK__. Bright colour = seen by the satellite; pale colour = hidden by clouds,
estimated from how often each pixel was wet over the series (islands stay dry).
Arrow keys step through the dates. Contains modified Copernicus Sentinel data.
Imagery basemap: Esri, Maxar, Earthstar Geographics.</footer>
<script>
const DATA = __DATA__, AOI = __AOI__, BOUNDS = __BOUNDS__;
// One copy of the world: no repeated continents, no panning past the poles or date line.
const map = L.map("map", { minZoom: 2, worldCopyJump: false,
  maxBounds: [[-90, -180], [90, 180]], maxBoundsViscosity: 1.0 });
L.tileLayer("__TILES__", { maxZoom: 18, noWrap: true,
  attribution: "Esri, Maxar, Earthstar Geographics" })
  .addTo(map);
L.geoJSON(AOI, { style: { color: "#ffd400", weight: 2, fill: false } }).addTo(map);
map.fitBounds(BOUNDS);
__HOME__
DATA.forEach(d => [d.frame, d.photo].forEach(src => {
  if (src) { const img = new Image(); img.src = src; }  // preload
}));
const BLANK = "data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==";
// Fixed stacking: the photo always under the mask, whatever order the boxes are ticked in.
map.createPane("photo").style.zIndex = 350;
map.createPane("mask").style.zIndex = 450;
const photo = L.imageOverlay(DATA[0].photo || BLANK, BOUNDS, { pane: "photo" }).addTo(map);
const overlay = L.imageOverlay(DATA[0].frame, BOUNDS, { opacity: 0.6, pane: "mask" }).addTo(map);
const showPhoto = document.getElementById("showPhoto"), showMask = document.getElementById("showMask");
if (!DATA.some(d => d.photo)) { showPhoto.checked = false; showPhoto.disabled = true; }
function layers() {
  showPhoto.checked ? photo.addTo(map) : photo.remove();
  showMask.checked ? overlay.addTo(map) : overlay.remove();
}
showPhoto.addEventListener("change", layers);
showMask.addEventListener("change", layers);
const slider = document.getElementById("slider"), readout = document.getElementById("readout");
slider.max = DATA.length - 1;

// Small line chart of the series with a cursor on the current date.
const W = 1000, H = 100, pad = 6;
const t = DATA.map(d => Date.parse(d.date)), v = DATA.map(d => d.filled);
const t0 = Math.min(...t), t1 = Math.max(...t), v0 = Math.min(...v), v1 = Math.max(...v);
const x = i => pad + (W - 2 * pad) * (t1 > t0 ? (t[i] - t0) / (t1 - t0) : 0.5);
const y = i => H - pad - (H - 2 * pad) * (v1 > v0 ? (v[i] - v0) / (v1 - v0) : 0.5);
const path = DATA.map((d, i) => (i ? "L" : "M") + x(i).toFixed(1) + "," + y(i).toFixed(1)).join("");
const dots = DATA.map((d, i) => `<circle cx="${x(i)}" cy="${y(i)}" r="3" data-i="${i}"
  fill="${d.outlier ? "#c0392b" : "#1f77b4"}" style="cursor:pointer"/>`).join("");
document.getElementById("chart").innerHTML =
  `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
   <path d="${path}" fill="none" stroke="#1f77b4" stroke-width="1.5"/>${dots}
   <line id="cursor" y1="0" y2="${H}" stroke="#333" stroke-dasharray="3 3"/></svg>`;
document.querySelectorAll("#chart circle").forEach(c =>
  c.addEventListener("click", () => show(+c.dataset.i)));
const cursor = document.getElementById("cursor");

function show(i) {
  i = Math.max(0, Math.min(DATA.length - 1, i));
  const d = DATA[i];
  slider.value = i;
  overlay.setUrl(d.frame);
  photo.setUrl(d.photo || BLANK);
  cursor.setAttribute("x1", x(i)); cursor.setAttribute("x2", x(i));
  readout.innerHTML = `<b>${d.date}</b> &nbsp; <b>${d.filled.toFixed(2)} km²</b>
    &nbsp; observed ${d.observed.toFixed(2)} km², ${(100 * d.visible).toFixed(0)} % visible
    ${d.outlier ? '&nbsp; <span class="flag">flagged as outlier</span>' : ""}
    &nbsp; (${i + 1}/${DATA.length})`;
}
slider.addEventListener("input", () => show(+slider.value));
document.getElementById("opacity").addEventListener("input", e => overlay.setOpacity(+e.target.value));
let timer = null;
const play = document.getElementById("play");
function toggle() {
  if (timer) { clearInterval(timer); timer = null; play.textContent = "▶ Play"; return; }
  if (+slider.value >= DATA.length - 1) show(0);
  play.textContent = "❚❚ Pause";
  timer = setInterval(() => {
    if (+slider.value >= DATA.length - 1) return toggle();
    show(+slider.value + 1);
  }, 500);
}
play.addEventListener("click", toggle);
document.addEventListener("keydown", e => {
  if (e.key === "ArrowRight") show(+slider.value + 1);
  else if (e.key === "ArrowLeft") show(+slider.value - 1);
  else if (e.key === " ") { e.preventDefault(); toggle(); }
});
show(0);
</script></body></html>
"""
