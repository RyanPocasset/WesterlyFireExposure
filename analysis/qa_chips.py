"""QA: render imagery chips with the analysis overlays for a sample of scored buildings."""
import sys, glob, math
import numpy as np
import geopandas as gpd
import rasterio
from rasterio.merge import merge
from rasterio.windows import from_bounds
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy import ndimage

b = gpd.read_file("out/buildings_scored.gpkg")
picks = [int(x) for x in sys.argv[1].split(",")] if len(sys.argv) > 1 else None
sel = b.iloc[picks] if picks else b.iloc[[0, 5, 300, 1500, 3000, 6000]]
tiles = [rasterio.open(p) for p in sorted(glob.glob("data/naip/ri_*.tif"))]
chm_s = rasterio.open("data/chm.tif"); nd_s = rasterio.open("data/ndvi2025.tif"); ov_s = rasterio.open("data/overhang.tif")
fp = gpd.read_file("data/footprints.gpkg")
n = len(sel)
fig, axs = plt.subplots(n, 2, figsize=(11, 5.2 * n))
for i, (_, r) in enumerate(sel.iterrows()):
    g = r.geometry; cx, cy = g.centroid.x, g.centroid.y; R = 45
    bb = (cx - R, cy - R, cx + R, cy + R)
    rgb, tf = merge(tiles, bounds=bb, indexes=[1, 2, 3])
    ext = (bb[0], bb[2], bb[1], bb[3])
    w = from_bounds(*bb, chm_s.transform)
    chm = chm_s.read(1, window=w); nd = np.nan_to_num(nd_s.read(1, window=w), nan=-1); ov = ov_s.read(1, window=w) == 1
    ax = axs[i, 0]
    ax.imshow(np.moveaxis(rgb, 0, -1), extent=ext)
    loc = fp[fp.intersects(gpd.GeoSeries.from_xy([cx], [cy]).buffer(R).iloc[0])]
    loc.boundary.plot(ax=ax, color="white", lw=0.6)
    gpd.GeoSeries([g]).boundary.plot(ax=ax, color="red", lw=1.5)
    for dft, col in ((30, "yellow"), (100, "cyan")):
        gpd.GeoSeries([g.buffer(dft * 0.3048)]).boundary.plot(ax=ax, color=col, lw=1)
    ax.set_xlim(bb[0], bb[2]); ax.set_ylim(bb[1], bb[3]); ax.set_xticks([]); ax.set_yticks([])
    ax.set_title(f"#{r.name} {r.address or '(no address)'} | score {r.score} {r.rating}", fontsize=9)
    ax2 = axs[i, 1]
    tall = (chm >= 3) & (nd > -0.05); shrub = (chm >= 0.75) & (chm < 3) & (nd > 0.05)
    img = np.ones(chm.shape + (3,)) * 0.92
    img[shrub] = (0.6, 0.85, 0.45); img[tall] = (0.1, 0.5, 0.2); img[ov] = (0.9, 0.1, 0.1)
    ax2.imshow(img, extent=ext)
    loc.boundary.plot(ax=ax2, color="k", lw=0.6)
    gpd.GeoSeries([g]).boundary.plot(ax=ax2, color="blue", lw=1.5)
    ax2.set_xlim(bb[0], bb[2]); ax2.set_ylim(bb[1], bb[3]); ax2.set_xticks([]); ax2.set_yticks([])
    ax2.set_title(f"wild {r.pts_wildland} ({r.dist_wild_ft:.0f} ft, {r.nearest_fuel_type}) | 5-30 {r.woody_5_30:.0f}% | 30-100 {r.woody_30_100:.0f}% | roof {r.roof_overhang:.0f}% | slope {r.pts_slope}", fontsize=8)
plt.tight_layout()
out = sys.argv[2] if len(sys.argv) > 2 else "out/qa_chips.png"
plt.savefig(out, dpi=72)
print("saved", out)
