"""Per-building wildfire exposure scoring for the Westerly Fire District (PPLT-AGIKS).

Inputs (data/): chm.tif, dtm.tif, overhang.tif, ndvi2025.tif, footprints.gpkg, lulc2020.gpkg, wetlands.gpkg,
                fire_districts.gpkg, e911_sites.gpkg, hydrants.gpkg
Outputs (out/): buildings_scored.gpkg / .csv, wildland_fuel.gpkg (generalized), summary.json
"""
import json, math, time
import numpy as np
import pandas as pd
import geopandas as gpd
import rasterio
from rasterio import features
from rasterio.windows import Window
from scipy import ndimage
from shapely.geometry import box

FT = 0.3048
R0, R1, R2, R3 = 0.0, 5 * FT, 30 * FT, 100 * FT      # ring edges in metres (0-5, 5-30, 30-100 ft)
MIN_BLDG_M2 = 37.0                                     # ~400 sq ft; smaller = shed / outbuilding
PATCH_MIN_M2 = 20000                                    # 2 ha (~5 ac) of continuous wildland fuel
NDVI_VEG = 0.00        # NAIP 2025 (Aug, drought-browned grass): roofs/pavement p90 ~ -0.04, forest p10 ~ 0.10
NDVI_SHRUB = 0.05      # shrub layer must read green (rejects cars, walls, fences)
NDVI_TALL = -0.05      # tall canopy gate (keeps shaded crowns, rejects roofs/roads/poles over pavement)

FUEL = {1: "Conifer / mixed forest", 2: "Hardwood forest", 3: "Brush / old field", 4: "Grass / hay field",
        5: "Marsh / wet meadow", 6: "Wooded or shrub swamp", 7: "Wooded house lots (1+ ac)"}
FUEL_FACTOR = {1: 1.00, 2: 0.85, 3: 1.00, 4: 0.80, 5: 0.90, 6: 0.60, 7: 0.85}

t0 = time.time()
def log(*a):
    print(f"[{time.time()-t0:6.0f}s]", *a, flush=True)

# ---------------------------------------------------------------- grid + rasters
with rasterio.open("data/chm.tif") as src:
    prof = src.profile.copy(); T = src.transform; H, W = src.height, src.width
    chm = src.read(1)
with rasterio.open("data/ndvi2025.tif") as src:
    assert src.transform == T and src.shape == (H, W)
    ndvi = src.read(1)
log("grid", W, H)

def rasterize(gdf, values, dtype, fill=0):
    shapes = ((g, v) for g, v in zip(gdf.geometry, values) if g is not None and not g.is_empty)
    return features.rasterize(shapes, out_shape=(H, W), transform=T, fill=fill, dtype=dtype)

fp = gpd.read_file("data/footprints.gpkg")
fp = fp[fp.geometry.notna() & fp.geometry.is_valid].copy()
fp["area_m2"] = fp.geometry.area
bldg = rasterize(fp, np.ones(len(fp)), "uint8").astype(bool)
bldg_d1 = ndimage.binary_dilation(bldg, iterations=1)
bldg_d2 = ndimage.binary_dilation(bldg, iterations=2)
log("buildings rasterized", len(fp))

# ---------------------------------------------------------------- woody vegetation
nd = np.nan_to_num(ndvi, nan=-1.0)
tall_raw = (chm >= 3.0) & ~bldg_d1
lab, n = ndimage.label(tall_raw, structure=np.ones((3, 3)))
sizes = np.bincount(lab.ravel())
small = sizes < 5; small[0] = False
tall_raw[small[lab]] = False            # drop poles / wires / isolated spikes
del lab, sizes, small
tall = ndimage.binary_dilation(tall_raw, structure=np.ones((3, 3))) & ~bldg_d1 & (nd > NDVI_TALL)
del tall_raw
shrub = (chm >= 0.75) & (chm < 3.0) & ~bldg_d1 & (nd > NDVI_SHRUB)
woody = tall | shrub
veg = (nd > NDVI_VEG) | woody
log("woody fraction of grid", round(float(woody.mean()), 3))

# ---------------------------------------------------------------- wildland fuel type
lulc_g = gpd.read_file("data/lulc2020.gpkg")
lulc = rasterize(lulc_g, lulc_g["LULC_2020"].astype(int).values, "int16")
wet_g = gpd.read_file("data/wetlands.gpkg")
def wet_code(d):
    d = (d or "").lower()
    if "open water" in d or "unconsolidated" in d or "rocky shore" in d or d == "upland":
        return 0
    if "forested wetland: coniferous" in d: return 2
    if "forested wetland" in d: return 1
    if "scrub-shrub" in d or "shrub fen" in d: return 3
    if "emergent" in d: return 4
    return 0
wet_g["wc"] = wet_g["DESCRIPTION"].map(wet_code)
wet = rasterize(wet_g[wet_g.wc > 0], wet_g.loc[wet_g.wc > 0, "wc"].values, "uint8")

fuel = np.zeros((H, W), np.uint8)
fuel[np.isin(lulc, [420, 430])] = 1
fuel[lulc == 410] = 2
fuel[np.isin(lulc, [300, 250, 162, 750, 146])] = 3
fuel[np.isin(lulc, [210, 220, 230])] = 4
fuel[np.isin(lulc, [114, 115]) & tall] = 7     # continuous canopy on 1+ acre house lots = intermix wildland
lw = lulc == 600
fuel[lw & (chm >= 3)] = 6
fuel[lw & (chm < 3)] = 5
natural = (fuel > 0)
fuel[natural & (wet == 2)] = 1
fuel[natural & np.isin(wet, [1, 3])] = 6
fuel[natural & (wet == 4) & (chm < 3)] = 5      # 1988 emergent polygons now under tall canopy -> swamp
fuel[natural & (wet == 4) & (chm >= 3)] = 6
del lulc, wet, lw, natural
wild = (fuel > 0) & ((nd > -0.05) | (chm >= 0.75)) & ~bldg_d2
fuel[~wild] = 0
del veg
lab, n = ndimage.label(wild, structure=np.ones((3, 3)))
psize = np.bincount(lab.ravel()).astype(np.int32); psize[0] = 0
patch_area = psize[lab]                      # m2 of the patch each cell belongs to
patch = patch_area >= PATCH_MIN_M2
del lab, psize, wild
log("wildland patch cells (ha):", round(float(patch.sum()) / 1e4, 1))

# ---------------------------------------------------------------- coarse (2 m) distance to continuous wildland
H2, W2 = H // 2, W // 2
pf2 = np.where(patch, fuel, 0)[: H2 * 2, : W2 * 2].reshape(H2, 2, W2, 2).max(axis=(1, 3))
pa2 = np.where(patch, patch_area, 0)[: H2 * 2, : W2 * 2].reshape(H2, 2, W2, 2).max(axis=(1, 3))
dist2, inds2 = ndimage.distance_transform_edt(pf2 == 0, sampling=2.0, return_indices=True)
dist2 = dist2.astype(np.float32)
log("coarse EDT done")

# ---------------------------------------------------------------- per-building loop
dist_g = gpd.read_file("data/fire_districts.gpkg")
wfd = dist_g[dist_g.FIREDIST == "Westerly Fire"].geometry.union_all()
fp["in_wfd"] = fp.geometry.representative_point().within(wfd)
cand = fp[fp.in_wfd & (fp.area_m2 >= MIN_BLDG_M2)].copy()
log("buildings to score:", len(cand))

with rasterio.open("data/dtm.tif") as src:
    dtm = src.read(1)
with rasterio.open("data/overhang.tif") as src:
    ovh = src.read(1) == 1
ovh = ndimage.binary_opening(ovh, structure=np.ones((2, 2)))   # drop 1-cell lines (wires, roof steps)

pad = int(math.ceil(R3)) + 2
inv = ~T
rows = []
for i, (idx, r) in enumerate(cand.iterrows()):
    g = r.geometry
    x0, y0, x1, y1 = g.bounds
    c0, r0_ = inv * (x0, y1); c1, r1_ = inv * (x1, y0)
    c0 = max(int(math.floor(c0)) - pad, 0); r0_ = max(int(math.floor(r0_)) - pad, 0)
    c1 = min(int(math.ceil(c1)) + pad, W); r1_ = min(int(math.ceil(r1_)) + pad, H)
    wt = rasterio.windows.transform(Window(c0, r0_, c1 - c0, r1_ - r0_), T)
    sh = (r1_ - r0_, c1 - c0)
    m = features.rasterize([(g, 1)], out_shape=sh, transform=wt, fill=0, dtype="uint8", all_touched=False).astype(bool)
    if m.sum() < 5:
        m = features.rasterize([(g, 1)], out_shape=sh, transform=wt, fill=0, dtype="uint8", all_touched=True).astype(bool)
    d_out = ndimage.distance_transform_edt(~m)            # metres from footprint
    d_in = ndimage.distance_transform_edt(m)              # metres inside footprint
    ring2 = (d_out > R1) & (d_out <= R2)
    ring3 = (d_out > R2) & (d_out <= R3)
    ring23 = (d_out > 0) & (d_out <= R3)
    sl = (slice(r0_, r1_), slice(c0, c1))
    wd = woody[sl]; tl = tall[sl]; fu = fuel[sl]; pa = patch[sl]; ch = chm[sl]; dt = dtm[sl]
    core = m & (d_in >= 1.0)
    if core.sum() < 4:
        core = m
    ov = float(ovh[sl][core].mean()) if core.any() else 0.0
    w2 = float(wd[ring2].mean()) if ring2.any() else 0.0
    w3 = float(wd[ring3].mean()) if ring3.any() else 0.0
    t2 = float(tl[ring2].mean()) if ring2.any() else 0.0
    tallest30 = float(ch[ring2 & tl].max()) if (ring2 & tl).any() else 0.0
    # distance to continuous wildland & its fuel type / size: exact (1 m) within 100 ft, coarse (2 m grid) beyond
    dmin, ftype, parea = np.inf, 0, 0
    if pa.any():
        dd = np.where(pa, d_out, np.inf)
        k = int(np.argmin(dd)); dl = float(dd.flat[k])
        if dl <= R3:
            dmin, ftype, parea = dl, int(fu.flat[k]), int(patch_area[sl].flat[k])
    if not np.isfinite(dmin):
        rr, cc = np.nonzero(m)
        rr2 = np.clip((rr + r0_) // 2, 0, H2 - 1); cc2 = np.clip((cc + c0) // 2, 0, W2 - 1)
        dv = dist2[rr2, cc2]; j = int(np.argmin(dv))
        if np.isfinite(dv[j]) and dv[j] < 1e6:
            nr2, nc2 = inds2[0][rr2[j], cc2[j]], inds2[1][rr2[j], cc2[j]]
            dmin, ftype, parea = float(dv[j]), int(pf2[nr2, nc2]), int(pa2[nr2, nc2])
    # fuel behind: dominant continuous-wildland fuel type within 100 ft
    fb = fu[ring23 & pa]
    behind = int(np.bincount(fb, minlength=8)[1:].argmax() + 1) if fb.size else 0
    behind_pct = float((ring23 & pa).sum() / max(ring23.sum(), 1))
    # slope position: house base vs woody fuel 30-100 ft out
    base = float(np.median(dt[m])) if m.any() else np.nan
    fuel_cells = ring3 & wd
    fuel_elev = float(dt[fuel_cells].mean()) if fuel_cells.sum() >= 20 else np.nan
    gy, gx = np.gradient(dt)
    slope_pct = float(np.hypot(gx, gy)[ring23].mean() * 100)
    rows.append(dict(idx=idx, woody_5_30=w2, woody_30_100=w3, trees_5_30=t2, tallest_tree_30ft_m=tallest30,
                     roof_overhang=ov, dist_wild_m=dmin, nearest_fuel=ftype, patch_ha=parea / 1e4,
                     fuel_behind=behind, wild_within_100ft=behind_pct, base_elev=base, fuel_elev=fuel_elev,
                     slope_pct=slope_pct))
    if (i + 1) % 2000 == 0:
        log(f"  {i+1}/{len(cand)}")
del dist2, inds2
log("loop done")
M = pd.DataFrame(rows).set_index("idx")
cand = cand.join(M)

# ---------------------------------------------------------------- vector context: neighbours, sheds, hydrants, addresses
big = fp[fp.area_m2 >= MIN_BLDG_M2]
small_b = fp[fp.area_m2 < MIN_BLDG_M2]
tree = big.sindex
nn, n30 = [], []
for idx, g in zip(cand.index, cand.geometry):
    hits = tree.query(g.buffer(R2 + 50))
    ds = [g.distance(big.geometry.iloc[j]) for j in hits if big.index[j] != idx]
    nn.append(min(ds) / FT if ds else np.nan)
    n30.append(sum(d <= R2 for d in ds))
cand["nearest_bldg_ft"] = nn
cand["bldgs_within_30ft"] = n30
st = small_b.sindex
cand["outbuildings_within_30ft"] = [len(st.query(g.buffer(R2), predicate="intersects")) for g in cand.geometry]
hyd = gpd.read_file("data/hydrants.gpkg")
hj = gpd.sjoin_nearest(cand[["geometry"]], hyd[["geometry"]], distance_col="hyd_m", how="left")
cand["nearest_hydrant_ft"] = hj.groupby(level=0)["hyd_m"].min() / FT
e9 = gpd.read_file("data/e911_sites.gpkg")
inside = gpd.sjoin(e9[["Add_Full", "geometry"]], cand[["geometry"]], predicate="within", how="inner")
addr = inside.groupby("index_right")["Add_Full"].apply(lambda s: sorted(set(s)))
free_pts = e9[~e9.index.isin(gpd.sjoin(e9[["geometry"]], fp[["geometry"]], predicate="within").index)]
need = cand[~cand.index.isin(addr.index)]
nj = gpd.sjoin_nearest(need[["geometry"]], free_pts[["Add_Full", "geometry"]], max_distance=20, distance_col="d", how="inner")
addr2 = nj.sort_values("d").groupby(level=0)["Add_Full"].first().map(lambda a: [a])
addr = pd.concat([addr, addr2])
cand["address"] = addr.map(lambda l: "; ".join(l[:3]) + (f" (+{len(l)-3} more)" if len(l) > 3 else "")).reindex(cand.index)
cand["address_count"] = addr.map(len).reindex(cand.index).fillna(0).astype(int)
noaddr = cand[cand.address.isna()]
nn2 = gpd.sjoin_nearest(noaddr[["geometry"]], e9[["Add_Full", "geometry"]], max_distance=60, distance_col="d", how="inner")
cand["near_address"] = nn2.sort_values("d").groupby(level=0)["Add_Full"].first().reindex(cand.index)
log("context joins done")

# ---------------------------------------------------------------- score
def prox_points(d):
    if d <= 3.0: return 35          # wildland cells stop 2 m short of walls, so <= 3 m = touching
    if d <= R2: return 30
    if d <= R3: return 22
    if d <= 200 * FT: return 12
    if d <= 400 * FT: return 5
    return 0
def size_factor(ha):
    return 1.0 if ha >= 20 else (0.9 if ha >= 5 else 0.8)
c = cand
c["pts_wildland"] = [round(prox_points(d) * FUEL_FACTOR.get(f, 0.8) * size_factor(h), 1) if f else 0.0
                     for d, f, h in zip(c.dist_wild_m, c.nearest_fuel, c.patch_ha)]
c["pts_5_30ft"] = (25 * np.minimum(1, c.woody_5_30 / 0.60)).round(1)
c["pts_30_100ft"] = (15 * np.minimum(1, c.woody_30_100 / 0.70)).round(1)
c["pts_roof"] = (15 * np.clip((c.roof_overhang - 0.05) / 0.25, 0, 1)).round(1)   # 5% edge-noise floor
drop = c.base_elev - c.fuel_elev
c["pts_slope"] = np.where((drop >= 3) & (c.slope_pct >= 15) & (c.woody_30_100 >= 0.2), 10,
                  np.where((drop >= 1.5) & (c.slope_pct >= 8) & (c.woody_30_100 >= 0.2), 5, 0))
c["score"] = (c.pts_wildland + c.pts_5_30ft + c.pts_30_100ft + c.pts_roof + c.pts_slope).clip(0, 100).round(0).astype(int)
c["rating"] = pd.cut(c.score, [-1, 19, 39, 59, 101], labels=["Low", "Moderate", "High", "Very High"]).astype(str)
c["nearest_fuel_type"] = c.nearest_fuel.map(FUEL).fillna("—")
c["fuel_behind_type"] = c.fuel_behind.map(FUEL).fillna("None within 100 ft")
c["dist_wild_ft"] = (c.dist_wild_m / FT).round(0)
c["uphill_of_fuel"] = np.where(c.pts_slope > 0, "Yes", "No")

out = c[["bID", "address", "near_address", "address_count", "area_m2", "score", "rating", "pts_wildland", "pts_5_30ft", "pts_30_100ft",
         "pts_roof", "pts_slope", "dist_wild_ft", "nearest_fuel_type", "patch_ha", "fuel_behind_type", "wild_within_100ft",
         "woody_5_30", "woody_30_100", "trees_5_30", "tallest_tree_30ft_m", "roof_overhang", "slope_pct", "uphill_of_fuel",
         "nearest_bldg_ft", "bldgs_within_30ft", "outbuildings_within_30ft", "nearest_hydrant_ft", "geometry"]].copy()
out["sqft"] = (out.pop("area_m2") / FT ** 2).round(0)
for col in ["woody_5_30", "woody_30_100", "trees_5_30", "roof_overhang", "wild_within_100ft"]:
    out[col] = (out[col] * 100).round(0)
out["tallest_tree_30ft_ft"] = (out.pop("tallest_tree_30ft_m") / FT).round(0)
out["patch_ac"] = (out.pop("patch_ha") * 2.471).round(0)
out["slope_pct"] = out.slope_pct.round(0)
out["nearest_bldg_ft"] = out.nearest_bldg_ft.round(0)
out["nearest_hydrant_ft"] = out.nearest_hydrant_ft.round(0)
out = out.sort_values("score", ascending=False)
import os; os.makedirs("out", exist_ok=True)
out.to_file("out/buildings_scored.gpkg", driver="GPKG", layer="buildings")
out.drop(columns="geometry").assign(
    lon=out.geometry.to_crs(4326).representative_point().x.round(6),
    lat=out.geometry.to_crs(4326).representative_point().y.round(6)).to_csv("out/buildings_scored.csv", index=False)

# ---------------------------------------------------------------- generalized wildland fuel polygons for the map (5 m)
f5 = fuel.copy(); f5[~patch] = 0
f5 = f5[: H - H % 5, : W - W % 5].reshape(H // 5, 5, W // 5, 5)
# majority-ish: take the most common nonzero class if >= 50% of block is wildland
blk = f5.transpose(0, 2, 1, 3).reshape(H // 5, W // 5, 25)
cnt = np.stack([(blk == k).sum(-1) for k in range(1, 8)], -1)
major = cnt.argmax(-1) + 1
major[cnt.sum(-1) < 13] = 0
T5 = T * rasterio.Affine.scale(5)
geoms = [(json.loads(json.dumps(g)), int(v)) for g, v in features.shapes(major.astype(np.uint8), mask=major > 0, transform=T5)]
fg = gpd.GeoDataFrame({"fuel": [FUEL[v] for _, v in geoms]},
                      geometry=[__import__("shapely.geometry", fromlist=["shape"]).shape(g) for g, _ in geoms], crs="EPSG:26919")
fg = fg.dissolve("fuel").reset_index()
fg["geometry"] = fg.geometry.simplify(3)
fg = fg.explode(index_parts=False)
fg = fg[fg.geometry.area >= 400]
fg.to_file("out/wildland_fuel.gpkg", driver="GPKG", layer="wildland_fuel")

summ = {"buildings_scored": int(len(out)), "rating_counts": out.rating.value_counts().to_dict(),
        "score_pct": out.score.quantile([.1, .25, .5, .75, .9]).round(0).to_dict(),
        "within_100ft_of_wildland": int((out.dist_wild_ft <= 100).sum()),
        "touching_wildland": int((out.dist_wild_ft <= 10).sum()),
        "fuel_types_nearest": out[out.dist_wild_ft <= 100].nearest_fuel_type.value_counts().to_dict()}
json.dump(summ, open("out/summary.json", "w"), indent=1, default=str)
log(json.dumps(summ, indent=1, default=str))
