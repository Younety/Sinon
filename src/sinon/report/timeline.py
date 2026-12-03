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
from datetime import timedelta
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
                  cache_dir: Path | None = None, workers: int = 4,
                  reference: list | None = None, reference_label: str = "Reference") -> Path:
    """Write <out_dir>/<stem>_timeline.html and its frames in <out_dir>/<stem>_frames/.
    `points` are SeriesPoint objects carrying the path of their mask image in `frames`.
    With a `backend` and a `cache_dir`, the photo of each pass is added. `reference`
    (readings with .day and .value, e.g. official volumes) is drawn on the chart against a
    second axis, labelled `reference_label`."""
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
    lo, hi = min(points, key=lambda p: p.day).day, max(points, key=lambda p: p.day).day
    ref_rows = [{"date": r.day.isoformat(), "value": float(r.value)} for r in reference or []
                if lo - timedelta(days=7) <= r.day <= hi + timedelta(days=7)]
    w, s, e, n = bounds
    page = (_TEMPLATE
            .replace("__TITLE__", title)
            .replace("__LEAFLET__", LEAFLET)
            .replace("__TILES__", ESRI_IMAGERY)
            .replace("__DATA__", json.dumps(rows))
            .replace("__REF__", json.dumps(ref_rows))
            .replace("__REFLABEL__", json.dumps(reference_label))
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
  #chart { height: 190px; padding: 0 6px 4px; }
  #chart svg { width: 100%; height: 100%; display: block; }
  #chart text { font: 11px system-ui, sans-serif; fill: #555; }
  #chart .grid { stroke: #e6e6e6; }
  #chart .axis { stroke: #999; }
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
const REF = __REF__, REF_LABEL = __REFLABEL__;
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

// Chart: water area (left axis, km²) and the reference, e.g. official volume (right axis),
// against the date (bottom axis); a dashed cursor marks the date shown on the map.
// Drawn in real pixels (not stretched) so the labels stay readable; redrawn on resize.
const t = DATA.map(d => Date.parse(d.date)), v = DATA.map(d => d.filled);
const rt = REF.map(r => Date.parse(r.date)), rv = REF.map(r => r.value);
const t0 = Math.min(...t, ...rt), t1 = Math.max(...t, ...rt);
function niceTicks(lo, hi, n) {
  if (!(hi > lo)) { lo -= 1; hi += 1; }
  const raw = (hi - lo) / n, mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw);
  const a = Math.floor(lo / step) * step, b = Math.ceil(hi / step) * step, out = [];
  for (let k = a; k <= b + step / 2; k += step) out.push(+k.toFixed(10));
  return out;
}
const fmt = x => Math.abs(x) >= 100 ? x.toFixed(0) : Math.abs(x) >= 10 ? x.toFixed(1) : x.toFixed(2);
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
let x = () => 0;
function drawChart() {
  const box = document.getElementById("chart");
  const W = box.clientWidth - 12, H = box.clientHeight - 4;
  const L = 58, R = REF.length ? 64 : 14, T = 10, B = 24;
  const yt = niceTicks(Math.min(...v), Math.max(...v), 4);
  const ya = yt[0], yb = yt[yt.length - 1];
  x = i => L + (W - L - R) * (t1 > t0 ? (t[i] - t0) / (t1 - t0) : 0.5);
  const xt = tt => L + (W - L - R) * (t1 > t0 ? (tt - t0) / (t1 - t0) : 0.5);
  const y = val => H - B - (H - T - B) * (val - ya) / (yb - ya);
  let svg = "";
  yt.forEach(k => svg += `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(k)}" y2="${y(k)}"/>
    <text x="${L - 6}" y="${y(k) + 4}" text-anchor="end">${fmt(k)}</text>`);
  svg += `<text transform="translate(12,${(H - B + T) / 2}) rotate(-90)" text-anchor="middle"
    style="fill:#1f77b4">Water area (km²)</text>`;
  // Date axis: one tick per month, or every 2, 3, 6 months when the period is long.
  const months = (t1 - t0) / (30.44 * 864e5), every = [1, 2, 3, 6, 12].find(m => months / m <= 12) || 12;
  const d0 = new Date(t0);
  for (let d = new Date(Date.UTC(d0.getUTCFullYear(), d0.getUTCMonth() + 1, 1)); +d <= t1;
       d = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + every, 1))) {
    if (d.getUTCMonth() % every) continue;
    const xx = xt(+d), m = d.getUTCMonth();
    svg += `<line class="${m === 0 ? "axis" : "grid"}" x1="${xx}" x2="${xx}" y1="${T}" y2="${H - B}"/>
      <text x="${xx}" y="${H - B + 15}" text-anchor="middle">${MONTHS[m]}${m === 0 || every >= 6 ? " " + d.getUTCFullYear() : ""}</text>`;
  }
  svg += `<line class="axis" x1="${L}" x2="${W - R}" y1="${H - B}" y2="${H - B}"/>
    <line class="axis" x1="${L}" x2="${L}" y1="${T}" y2="${H - B}"/>`;
  if (REF.length) {
    const rtk = niceTicks(Math.min(...rv), Math.max(...rv), 4), ra = rtk[0], rb = rtk[rtk.length - 1];
    const ry = val => H - B - (H - T - B) * (val - ra) / (rb - ra);
    rtk.forEach(k => svg += `<text x="${W - R + 6}" y="${ry(k) + 4}">${fmt(k)}</text>`);
    svg += `<line class="axis" x1="${W - R}" x2="${W - R}" y1="${T}" y2="${H - B}"/>
      <text transform="translate(${W - 8},${(H - B + T) / 2}) rotate(90)" text-anchor="middle"
      style="fill:#444">${REF_LABEL}</text>
      <path d="${REF.map((r, i) => (i ? "L" : "M") + xt(rt[i]).toFixed(1) + "," + ry(r.value).toFixed(1)).join("")}"
      fill="none" stroke="#777" stroke-width="1.3"/>`;
  }
  svg += `<path d="${DATA.map((d, i) => (i ? "L" : "M") + x(i).toFixed(1) + "," + y(v[i]).toFixed(1)).join("")}"
    fill="none" stroke="#1f77b4" stroke-width="1.6"/>`;
  svg += DATA.map((d, i) => `<circle cx="${x(i)}" cy="${y(v[i])}" r="3.2" data-i="${i}"
    fill="${d.outlier ? "#c0392b" : "#1f77b4"}" style="cursor:pointer"><title>${d.date}: ${d.filled.toFixed(2)} km²</title></circle>`).join("");
  svg += `<line id="cursor" y1="${T}" y2="${H - B}" stroke="#333" stroke-dasharray="3 3"/>`;
  box.innerHTML = `<svg viewBox="0 0 ${W} ${H}">${svg}</svg>`;
  box.querySelectorAll("circle").forEach(c => c.addEventListener("click", () => show(+c.dataset.i)));
  if (typeof slider !== "undefined" && slider.value !== "") moveCursor(+slider.value);
}
function moveCursor(i) {
  const c = document.getElementById("cursor");
  if (c) { c.setAttribute("x1", x(i)); c.setAttribute("x2", x(i)); }
}
// Reference value on (or nearest to) a date, for the readout.
function refAt(tt) {
  if (!REF.length) return null;
  let best = 0;
  rt.forEach((r, k) => { if (Math.abs(r - tt) < Math.abs(rt[best] - tt)) best = k; });
  return Math.abs(rt[best] - tt) <= 7 * 864e5 ? REF[best] : null;
}
drawChart();
window.addEventListener("resize", drawChart);

function show(i) {
  i = Math.max(0, Math.min(DATA.length - 1, i));
  const d = DATA[i];
  slider.value = i;
  overlay.setUrl(d.frame);
  photo.setUrl(d.photo || BLANK);
  moveCursor(i);
  const r = refAt(Date.parse(d.date));
  readout.innerHTML = `<b>${d.date}</b> &nbsp; <b>${d.filled.toFixed(2)} km²</b>
    ${r ? `&nbsp; ${REF_LABEL}: <b>${fmt(r.value)}</b> (${r.date})` : ""}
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
