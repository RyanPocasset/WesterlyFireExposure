"""Build static assets for the web map (site/): imagery chunks in EPSG:3857, compact JSON layers in EPSG:4326."""
import glob, json, math, os, sys
import numpy as np
import geopandas as gpd
import rasterio
from rasterio.merge import merge
from rasterio.warp import reproject, Resampling, transform_bounds
from rasterio.transform import from_origin
from shapely.geometry import box, mapping
from PIL import Image
sys.path.insert(0, "src")
from fetch_vectors import fetch_layer

os.makedirs("site/img", exist_ok=True)
A = "https://services2.arcgis.com/S8zZg9pg23JUEexQ/ArcGIS/rest/services"
dist = gpd.read_file("data/fire_districts.gpkg")
wfd = dist[dist.FIREDIST == "Westerly Fire"]
ext = wfd.buffer(300).union_all()                     # 26919
ext3857 = gpd.GeoSeries([ext], crs=26919).to_crs(3857).iloc[0]
X0, Y0, X1, Y1 = ext3857.bounds

# ---------------------------------------------------------------- imagery
tiles = [rasterio.open(p) for p in sorted(glob.glob("data/naip/ri_*.tif"))]
# global stretch from a sample
smp, _ = merge(tiles, bounds=tuple(float(v) for v in wfd.total_bounds), res=6.0, indexes=[1, 2, 3])
lo = [np.percentile(smp[b][smp[b] > 0], 1.5) for b in range(3)]
hi = [np.percentile(smp[b][smp[b] > 0], 99.0) for b in range(3)]
print("stretch", lo, hi)
def stretch(a):
    out = np.empty_like(a, dtype=np.uint8)
    for b in range(3):
        v = (a[b].astype(np.float32) - lo[b]) / (hi[b] - lo[b])
        out[b] = (np.clip(v, 0, 1) ** 0.9 * 255).astype(np.uint8)
    return out

def render(bounds3857, px_w, px_h, path, q):
    x0, y0, x1, y1 = bounds3857
    b26919 = transform_bounds(3857, 26919, x0, y0, x1, y1, densify_pts=21)
    pad = 20
    src, stf = merge(tiles, bounds=(b26919[0] - pad, b26919[1] - pad, b26919[2] + pad, b26919[3] + pad), indexes=[1, 2, 3])
    dst = np.zeros((3, px_h, px_w), np.uint8)
    dtf = from_origin(x0, y1, (x1 - x0) / px_w, (y1 - y0) / px_h)
    for b in range(3):
        reproject(src[b], dst[b], src_transform=stf, src_crs="EPSG:26919", dst_transform=dtf, dst_crs="EPSG:3857",
                  resampling=Resampling.average, src_nodata=0, dst_nodata=0)
    Image.fromarray(np.moveaxis(stretch(dst), 0, -1)).save(path, "JPEG", quality=q, optimize=True, progressive=True)

def ll(x0, y0, x1, y1):
    w, s, e, n = transform_bounds(3857, 4326, x0, y0, x1, y1)
    return [[round(s, 6), round(w, 6)], [round(n, 6), round(e, 6)]]

# overview
ov_res = 6.0
ow, oh = int((X1 - X0) / ov_res), int((Y1 - Y0) / ov_res)
render((X0, Y0, X0 + ow * ov_res, Y0 + oh * ov_res), ow, oh, "site/img/ov.jpg", 70)
chunks = {"ov": ll(X0, Y0, X0 + ow * ov_res, Y0 + oh * ov_res), "c": []}
# detail chunks
RES, N = 1.35, 1024
step = RES * N
ix = 0
for j, y in enumerate(np.arange(Y1, Y0, -step)):
    for i, x in enumerate(np.arange(X0, X1, step)):
        bb = (x, y - step, x + step, y)
        if not box(*bb).intersects(ext3857):
            continue
        fn = f"c{j:02d}_{i:02d}.jpg"
        render(bb, N, N, "site/img/" + fn, 58)
        chunks["c"].append([fn, ll(*bb)])
        ix += 1
json.dump(chunks, open("site/chunks.json", "w"))
print("imagery chunks:", ix, "MB:", round(sum(os.path.getsize(p) for p in glob.glob("site/img/*.jpg")) / 1e6, 1))

# ---------------------------------------------------------------- buildings
b = gpd.read_file("out/buildings_scored.gpkg")
FUEL = ["", "Conifer / mixed forest", "Hardwood forest", "Brush / old field", "Grass / hay field", "Marsh / wet meadow",
        "Wooded or shrub swamp", "Wooded house lots (1+ ac)"]
fcode = {n: i for i, n in enumerate(FUEL)}
RCODE = {"Low": 0, "Moderate": 1, "High": 2, "Very High": 3}
b["geometry"] = b.geometry.simplify(0.25)
b4 = b.to_crs(4326)
def rnd(geom, nd=6):
    m = mapping(geom)
    def r(c):
        return [round(c[0], nd), round(c[1], nd)]
    if m["type"] == "Polygon":
        return [[r(c) for c in ring] for ring in m["coordinates"]][:1]
    if m["type"] == "MultiPolygon":
        big = max(geom.geoms, key=lambda g: g.area)
        return rnd(big, nd)
    return []
def nz(v, d=0):
    return d if v is None or (isinstance(v, float) and math.isnan(v)) else v
recs = []
for k, (_, r) in enumerate(b4.iterrows()):
    c = r.geometry.representative_point()
    recs.append({
        "i": k, "a": nz(r.address, "") or "", "n": nz(r.near_address, "") or "", "ac": int(r.address_count), "s": int(r.score), "r": RCODE[r.rating],
        "pw": nz(r.pts_wildland), "p1": nz(r.pts_5_30ft), "p2": nz(r.pts_30_100ft), "pr": nz(r.pts_roof), "ps": int(nz(r.pts_slope)),
        "dw": int(nz(r.dist_wild_ft, 9999)), "f": fcode.get(r.nearest_fuel_type, 0), "pa": int(nz(r.patch_ac)),
        "fb": fcode.get(r.fuel_behind_type, 0), "wb": int(nz(r.wild_within_100ft)),
        "w1": int(nz(r.woody_5_30)), "w2": int(nz(r.woody_30_100)), "tt": int(nz(r.tallest_tree_30ft_ft)), "ro": int(nz(r.roof_overhang)),
        "sl": int(nz(r.slope_pct)), "nb": int(nz(r.nearest_bldg_ft, -1)), "n30": int(nz(r.bldgs_within_30ft)),
        "ob": int(nz(r.outbuildings_within_30ft)), "hy": int(nz(r.nearest_hydrant_ft, -1)), "sq": int(nz(r.sqft)),
        "c": [round(c.y, 6), round(c.x, 6)], "g": rnd(r.geometry)})
with open("site/buildings.json", "w") as fh:
    fh.write("[\n" + ",\n".join(json.dumps(x, separators=(",", ":")) for x in recs) + "\n]")
print("buildings.json MB:", round(os.path.getsize("site/buildings.json") / 1e6, 2))

# ---------------------------------------------------------------- district outlines
d4 = dist.to_crs(4326)
feats = []
for _, r in d4.iterrows():
    g = r.geometry.simplify(0.00003)
    feats.append({"type": "Feature", "properties": {"name": r.FIREDIST}, "geometry": json.loads(json.dumps(mapping(g)))})
def rcoords(o, nd=5):
    if isinstance(o, (list, tuple)):
        if o and isinstance(o[0], (int, float)):
            return [round(o[0], nd), round(o[1], nd)]
        return [rcoords(x, nd) for x in o]
    return o
for f in feats:
    f["geometry"]["coordinates"] = rcoords(f["geometry"]["coordinates"])
json.dump({"type": "FeatureCollection", "features": feats}, open("site/districts.json", "w"), separators=(",", ":"))

# ---------------------------------------------------------------- wildland fuel polygons (clip to district + 200 m)
fg = gpd.read_file("out/wildland_fuel.gpkg")
fg = gpd.clip(fg, wfd.buffer(200).union_all())
fg = fg[fg.geometry.area >= 600]
fg["geometry"] = fg.geometry.simplify(2.5)
fg4 = fg.to_crs(4326)
ff = [{"type": "Feature", "properties": {"f": fcode[r.fuel]}, "geometry": {"type": mapping(r.geometry)["type"], "coordinates": rcoords(mapping(r.geometry)["coordinates"])}} for _, r in fg4.iterrows() if not r.geometry.is_empty]
json.dump({"type": "FeatureCollection", "features": ff}, open("site/fuel.json", "w"), separators=(",", ":"))
print("fuel.json MB:", round(os.path.getsize("site/fuel.json") / 1e6, 2), len(ff))

# ---------------------------------------------------------------- roads (E-911 centerlines) and hydrants
bb4 = gpd.GeoSeries([ext], crs=26919).to_crs(4326).total_bounds
rd = fetch_layer(f"{A}/TRANS_RoadCenterLines_E911_2026_spf/FeatureServer/0", bb4)
namecol = next((c for c in ["fullname", "FullName", "St_Full", "ST_FULL", "Name", "NAME", "RD_NAME"] if c in rd.columns), None)
print("road fields:", list(rd.columns)[:25], "name col:", namecol)
rd = rd.to_crs(26919)
rd = gpd.clip(rd, ext)
rd["geometry"] = rd.geometry.simplify(1.5)
rd4 = rd.to_crs(4326)
rf = [{"type": "Feature", "properties": {"n": (r[namecol] if namecol else "") or ""},
       "geometry": {"type": mapping(r.geometry)["type"], "coordinates": rcoords(mapping(r.geometry)["coordinates"])}}
      for _, r in rd4.iterrows() if r.geometry is not None and not r.geometry.is_empty]
json.dump({"type": "FeatureCollection", "features": rf}, open("site/roads.json", "w"), separators=(",", ":"))
hy = gpd.read_file("data/hydrants.gpkg")
hy = hy[hy.within(ext)].to_crs(4326)
json.dump([[round(p.y, 6), round(p.x, 6)] for p in hy.geometry], open("site/hydrants.json", "w"))
print("roads:", len(rf), "hydrants:", len(hy))
for p in sorted(glob.glob("site/*.json")):
    print(p, round(os.path.getsize(p) / 1e6, 2), "MB")
