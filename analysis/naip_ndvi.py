"""NAIP 2025 (leaf-on, 0.6 m, Aug 2025) -> NDVI on the 1 m analysis grid (EPSG:26919).
One warped pass per tile (all bands together), area-averaged to 1 m, processed in row strips."""
import math
import numpy as np
import geopandas as gpd
import rasterio
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from rasterio.windows import Window
from rasterio.enums import Resampling
import planetary_computer, pystac_client

RES = 1.0
aoi = gpd.read_file("data/aoi.gpkg")
xmin, ymin, xmax, ymax = aoi.geometry.iloc[0].bounds
xmin, ymin, xmax, ymax = math.floor(xmin), math.floor(ymin), math.ceil(xmax), math.ceil(ymax)
W, H = int((xmax - xmin) / RES), int((ymax - ymin) / RES)
T = from_origin(xmin, ymax, RES, RES)
bb = aoi.to_crs(4326).total_bounds

import glob, os
class _It:  # local tiles downloaded from Planetary Computer (RI quarter-quads only)
    def __init__(self, p): self.id = os.path.basename(p)[:-4]; self.assets = {"image": type("A", (), {"href": p})()}
items = [_It(p) for p in sorted(glob.glob("data/naip/ri_*.tif"))]
print("tiles:", [i.id for i in items], flush=True)

red = np.full((H, W), np.nan, np.float32); nir = np.full((H, W), np.nan, np.float32); bri = np.full((H, W), np.nan, np.float32)
STRIP = 1024
with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MERGE_CONSECUTIVE_RANGES="YES",
                  GDAL_CACHEMAX=1024, GDAL_HTTP_MAX_RETRY=5, GDAL_HTTP_RETRY_DELAY=2):
    for it in items:
        href = it.assets["image"].href
        with rasterio.open(href) as src:
            l, b, r, t = src.bounds
            c0 = max(int(math.ceil(l - xmin)), 0); c1 = min(int(math.floor(r - xmin)), W)
            r0 = max(int(math.ceil(ymax - t)), 0); r1 = min(int(math.floor(ymax - b)), H)
            if c1 <= c0 or r1 <= r0:
                continue
            with WarpedVRT(src, crs="EPSG:26919", transform=T, width=W, height=H,
                           resampling=Resampling.average, src_nodata=0, nodata=0) as vrt:
                for rs in range(r0, r1, STRIP):
                    re = min(rs + STRIP, r1)
                    a = vrt.read(indexes=[1, 2, 4], window=Window(c0, rs, c1 - c0, re - rs)).astype(np.float32)
                    ok = (a[2] > 0) & np.isnan(nir[rs:re, c0:c1])
                    red[rs:re, c0:c1][ok] = a[0][ok]
                    nir[rs:re, c0:c1][ok] = a[2][ok]
                    bri[rs:re, c0:c1][ok] = ((a[0] + a[1] + a[2]) / 3)[ok]
        print("done", it.id, "coverage", round(float((~np.isnan(nir)).mean()), 3), flush=True)

ndvi = np.where(np.isnan(nir), np.nan, (nir - red) / np.maximum(nir + red, 1e-3)).astype(np.float32)
prof = dict(driver="GTiff", width=W, height=H, count=1, dtype="float32", crs="EPSG:26919", transform=T,
            nodata=np.nan, compress="deflate", tiled=True, blockxsize=512, blockysize=512)
with rasterio.open("data/ndvi2025.tif", "w", **prof) as dst:
    dst.write(ndvi, 1)
with rasterio.open("data/bright2025.tif", "w", **prof) as dst:
    dst.write(bri, 1)
v = ndvi[~np.isnan(ndvi)]
print("NDVI percentiles 5/25/50/75/95:", np.percentile(v, [5, 25, 50, 75, 95]).round(3), flush=True)
