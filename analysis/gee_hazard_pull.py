"""Refresh the wildfire hazard layer on the Westerly Fire exposure map from PPLT's RI Wildfire Hazard Map
(Google Earth Engine app).

What it does:
  1. Opens the app headlessly (Playwright + Chrome) and reads its weather day, phenology and SPEI dates.
  2. Finds the app's "hazard class (fixed breaks)" tile layer (the app makes new tile IDs every session).
  3. Downloads zoom-15 tiles (about 3.6 m per pixel) over the map extent and saves img/hazard.png.
  4. Rewrites hazard.json (the dates the page shows) and adds each building's highest (hz) and dominant (hm)
     hazard class within 100 ft to buildings.json. Building scores are not touched.

Run from the repository root:   python analysis/gee_hazard_pull.py
Quick check without downloading: python analysis/gee_hazard_pull.py --detect-only
Earth Engine computes each tile on request, so the full run takes about 15 minutes.
Needs: playwright, numpy, pillow, geopandas, rasterio, pyproj, and Google Chrome at /usr/bin/google-chrome
(or set CHROME). Uses HTTPS_PROXY if set.
"""
import asyncio, datetime, io, json, math, os, re, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from PIL import Image

APP = "https://projectloxia.projects.earthengine.app/view/ri-wildfire-hazard-map"
PAL = ["1a9850", "91cf60", "d9ef8b", "fee08b", "fc8d59", "d73027"]   # Very Low .. Very High
PAL_RGB = np.array([[int(h[i:i + 2], 16) for i in (0, 2, 4)] for h in PAL])
Z = 15

# repository layout (site files at the root, data/ GeoPackage) or the build workspace (site/ and out/)
SITE = "site" if os.path.exists("site/chunks.json") else "."
if os.path.exists("out/buildings_scored.gpkg"):
    BLD, LAYER = "out/buildings_scored.gpkg", "buildings"
else:
    BLD, LAYER = "data/Westerly_FD_Building_Exposure_Dec2026.gpkg", "buildings_scored"

def tile_xy(lon, lat, z):
    r = math.radians(lat)
    return (lon + 180) / 360 * 2 ** z, (1 - math.log(math.tan(r) + 1 / math.cos(r)) / math.pi) / 2 * 2 ** z

async def capture():
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        kw = {"executable_path": os.environ.get("CHROME", "/usr/bin/google-chrome")}
        if os.environ.get("HTTPS_PROXY"):
            kw["proxy"] = {"server": os.environ["HTTPS_PROXY"], "bypass": "localhost,127.0.0.1"}
        br = await p.chromium.launch(**kw)
        pg = await br.new_page(viewport={"width": 1400, "height": 900})
        reqs = []
        pg.on("request", lambda r: reqs.append(r.url))
        await pg.goto(APP, wait_until="domcontentloaded", timeout=120000)
        await pg.wait_for_timeout(45000)
        text = await pg.evaluate("document.body.innerText")
        await br.close()
    return sorted(set(u.split("/tiles/")[0] for u in reqs if "/tiles/" in u)), text

def iso_to_long(s):
    d = datetime.date.fromisoformat(s)
    return f"{d.day} {d.strftime('%B %Y')}"

def app_dates(text):
    m = re.search(r"Weather day:\s*(\d{1,2}) (\w+) (\d{4})\s*\(([^)]*)\)", text)
    if not m:
        raise SystemExit("could not read the weather day from the app panel")
    day = f"{int(m.group(1))} {m.group(2)} {m.group(3)}"
    out = {"weather_day": day, "weather_short": f"{int(m.group(1))} {m.group(2)[:3]} {m.group(3)}", "weather_source": m.group(4).strip()}
    p = re.search(r"Phenology:.*?(\d{4}-\d{2}-\d{2})", text)
    s = re.search(r"SPEI-90d:\s*(\d{4}-\d{2}-\d{2})", text)
    out["phenology"] = iso_to_long(p.group(1)) if p else ""
    out["spei"] = iso_to_long(s.group(1)) if s else ""
    t = datetime.date.today()
    out["pulled"] = f"{t.day} {t.strftime('%B %Y')}"
    return out

def fetch(url, tries=5):
    for i in range(tries):
        try:
            return urllib.request.urlopen(url, timeout=180).read()
        except Exception:
            time.sleep(3 * (i + 1))
    return None

def classify(rgba):
    rgb = rgba[..., :3].reshape(-1, 3).astype(int)
    d = ((rgb[:, None, :] - PAL_RGB[None]) ** 2).sum(-1)
    cls = d.argmin(1).reshape(rgba.shape[:2]).astype(np.uint8)
    opaque = rgba[..., 3] > 0
    cls[~opaque] = 255
    exact = float((d.min(1) == 0).reshape(rgba.shape[:2])[opaque].mean()) if opaque.any() else 0.0
    return cls, float(opaque.mean()), exact

def find_hazard_layer(bases, bounds):
    (s, w), (n, e) = bounds
    x, y = tile_xy((w + e) / 2, (s + n) / 2, 13)       # a tile in the middle of the map extent
    for b in bases:
        raw = fetch(f"{b}/tiles/13/{int(x)}/{int(y)}")
        if not raw:
            continue
        _, opaque, exact = classify(np.array(Image.open(io.BytesIO(raw)).convert("RGBA")))
        if opaque > 0.2 and exact > 0.99:
            return b
    return None

def mosaic(base, bounds):
    (s, w), (n, e) = bounds
    fx0, fy0 = tile_xy(w, n, Z); fx1, fy1 = tile_xy(e, s, Z)
    x0, y0, x1, y1 = int(fx0), int(fy0), int(fx1), int(fy1)
    xy = [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]
    mos = Image.new("RGBA", ((x1 - x0 + 1) * 256, (y1 - y0 + 1) * 256), (0, 0, 0, 0))
    with ThreadPoolExecutor(6) as ex:
        for (x, y), b in zip(xy, ex.map(lambda t: fetch(f"{base}/tiles/{Z}/{t[0]}/{t[1]}"), xy)):
            if b is None:
                raise SystemExit(f"tile {x},{y} failed; run again")
            mos.paste(Image.open(io.BytesIO(b)).convert("RGBA"), ((x - x0) * 256, (y - y0) * 256))
    box = tuple(round(v) for v in ((fx0 - x0) * 256, (fy0 - y0) * 256, (fx1 - x0) * 256, (fy1 - y0) * 256))
    return np.array(mos.crop(box))

def sample_buildings(cls, bounds):
    import geopandas as gpd, rasterio
    from rasterio import features
    from rasterio.transform import from_bounds
    from rasterio.windows import Window
    from pyproj import Transformer
    (s, w), (n, e) = bounds
    t = Transformer.from_crs(4326, 3857, always_xy=True)
    X0, Y1 = t.transform(w, n); X1, Y0 = t.transform(e, s)
    H, W = cls.shape
    T = from_bounds(X0, Y0, X1, Y1, W, H); inv = ~T
    bld = gpd.read_file(BLD, layer=LAYER)
    recs = json.load(open(f"{SITE}/buildings.json"))
    if len(recs) != len(bld):
        raise SystemExit("buildings.json and the GeoPackage disagree on building count")
    for r, g in zip(recs, gpd.GeoSeries(bld.geometry.buffer(100 * 0.3048), crs=bld.crs).to_crs(3857)):
        a, b = inv * (g.bounds[0], g.bounds[3]), inv * (g.bounds[2], g.bounds[1])
        c0, r0 = max(int(math.floor(a[0])), 0), max(int(math.floor(a[1])), 0)
        c1, r1 = min(int(math.ceil(b[0])) + 1, W), min(int(math.ceil(b[1])) + 1, H)
        v = np.array([], dtype=np.uint8)
        if c1 > c0 and r1 > r0:
            m = features.rasterize([(g, 1)], out_shape=(r1 - r0, c1 - c0), all_touched=True, dtype="uint8",
                                   transform=rasterio.windows.transform(Window(c0, r0, c1 - c0, r1 - r0), T)).astype(bool)
            v = cls[r0:r1, c0:c1][m]; v = v[v != 255]
        r["hz"] = int(v.max()) if v.size else -1
        r["hm"] = int(np.bincount(v, minlength=6).argmax()) if v.size else -1
    with open(f"{SITE}/buildings.json", "w") as fh:
        fh.write("[\n" + ",\n".join(json.dumps(x, separators=(",", ":")) for x in recs) + "\n]")
    return sum(r["hz"] >= 4 for r in recs)

def main():
    detect_only = "--detect-only" in sys.argv
    bounds = json.load(open(f"{SITE}/chunks.json"))["ov"]
    bases, text = asyncio.run(capture())
    dates = app_dates(text)
    print("app weather day:", dates["weather_day"], "|", dates["weather_source"], "| phenology", dates["phenology"], "| SPEI", dates["spei"])
    base = find_hazard_layer(bases, bounds)
    if not base:
        raise SystemExit("hazard class layer not found among the app's tile layers")
    print("hazard layer:", base.rsplit("/", 1)[-1][:16], "...")
    if detect_only:
        return
    cls, opaque, exact = classify(mosaic(base, bounds))
    print(f"mosaic {cls.shape[1]}x{cls.shape[0]}, palette match {exact:.4f}, classes",
          {PAL[i]: int((cls == i).sum()) for i in range(6)})
    img = Image.fromarray(np.where(cls == 255, 6, cls).astype(np.uint8), mode="P")
    img.putpalette(sum((list(c) for c in PAL_RGB.tolist()), []) + [0, 0, 0] * 250)
    img.save(f"{SITE}/img/hazard.png", optimize=True, transparency=6)
    json.dump(dates, open(f"{SITE}/hazard.json", "w"))
    print("buildings with High or Very High within 100 ft:", sample_buildings(cls, bounds))

if __name__ == "__main__":
    main()
