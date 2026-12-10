"""Stream USGS 3DEP EPT (RI_Statewide_1_D22, 2022) for the AOI to depth <= MAXD and grid to 1 m rasters in EPSG:26919.

Outputs (data/):
  dsm.tif      max Z of all non-noise returns (m)
  dtm.tif      mean ground (class 2) Z, gaps filled by nearest + light smoothing (m)
  chm.tif      dsm - dtm, clipped 0..60 (m)
  overhang.tif 1 where a multi-return pulse shows >= 2 m between first and last return (canopy over something)
  density.tif  non-noise points per cell
"""
import io, json, math, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
import numpy as np
import laspy
import geopandas as gpd
from shapely.geometry import box
from shapely import prepared
from pyproj import Transformer
import rasterio
from rasterio.transform import from_origin
from scipy import ndimage

BASE = "https://s3-us-west-2.amazonaws.com/usgs-lidar-public/RI_Statewide_1_D22/"
RES = 1.0
MAXD = int(sys.argv[1]) if len(sys.argv) > 1 else 10

def getb(url, tries=6):
    for i in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=180) as r:
                return r.read()
        except Exception as e:
            time.sleep(2 * (i + 1))
    raise RuntimeError(url)

def main():
    aoi = gpd.read_file("data/aoi.gpkg")
    g = aoi.geometry.iloc[0]
    xmin, ymin, xmax, ymax = g.bounds
    xmin, ymin = math.floor(xmin), math.floor(ymin)
    xmax, ymax = math.ceil(xmax), math.ceil(ymax)
    W, H = int((xmax - xmin) / RES), int((ymax - ymin) / RES)
    N = W * H
    print(f"grid {W} x {H} = {N/1e6:.1f} M cells", flush=True)
    a3857 = prepared.prep(aoi.to_crs(3857).geometry.iloc[0])
    ept = json.loads(getb(BASE + "ept.json"))
    root = ept["bounds"]
    s0 = root[3] - root[0]
    sel = json.load(open("data/ept_nodes.json"))
    keys = []
    for k, c in sel:
        d, x, y, z = map(int, k.split("-"))
        if d > MAXD or c <= 0:
            continue
        s = s0 / 2 ** d
        if a3857.intersects(box(root[0] + x * s, root[1] + y * s, root[0] + (x + 1) * s, root[1] + (y + 1) * s)):
            keys.append((k, c))
    tot = sum(c for _, c in keys)
    print(f"{len(keys)} nodes, {tot/1e6:.1f} M points (depth <= {MAXD})", flush=True)

    dsm = np.full(N, -np.inf, np.float32)
    gsum = np.zeros(N, np.float32)
    gcnt = np.zeros(N, np.uint16)
    vtop = np.full(N, -np.inf, np.float32)
    vlast = np.full(N, np.inf, np.float32)
    acnt = np.zeros(N, np.uint16)
    tr = Transformer.from_crs(3857, 26919, always_xy=True)

    import os
    os.makedirs("data/ept", exist_ok=True)

    def fetch(k):
        p = f"data/ept/{k}.laz"
        if os.path.exists(p):
            with open(p, "rb") as fh:
                return k, fh.read()
        raw = getb(BASE + f"ept-data/{k}.laz")
        with open(p + ".tmp", "wb") as fh:
            fh.write(raw)
        os.replace(p + ".tmp", p)
        return k, raw

    t0 = time.time(); done = 0; npts = 0
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(fetch, k) for k, _ in keys]
        for f in as_completed(futs):
            k, raw = f.result()
            las = laspy.read(io.BytesIO(raw))
            cls = np.asarray(las.classification)
            keep = (cls == 1) | (cls == 2)
            if not keep.any():
                done += 1
                continue
            x, y = tr.transform(np.asarray(las.x)[keep], np.asarray(las.y)[keep])
            z = np.asarray(las.z)[keep].astype(np.float32)
            cls = cls[keep]
            rn = np.asarray(las.return_number)[keep]
            nr = np.asarray(las.number_of_returns)[keep]
            col = np.floor((x - xmin) / RES).astype(np.int64)
            row = np.floor((ymax - y) / RES).astype(np.int64)
            inb = (col >= 0) & (col < W) & (row >= 0) & (row < H)
            if not inb.any():
                done += 1
                continue
            idx = (row * W + col)[inb]
            z, cls, rn, nr = z[inb], cls[inb], rn[inb], nr[inb]
            np.maximum.at(dsm, idx, z)
            gm = cls == 2
            np.add.at(gsum, idx[gm], z[gm])
            np.add.at(gcnt, idx[gm], 1)
            m1 = (nr >= 2) & (rn == 1)
            np.maximum.at(vtop, idx[m1], z[m1])
            ml = (nr >= 2) & (rn == nr)
            np.minimum.at(vlast, idx[ml], z[ml])
            np.add.at(acnt, idx, 1)
            done += 1; npts += idx.size
            if done % 250 == 0:
                el = time.time() - t0
                print(f"  {done}/{len(keys)} nodes, {npts/1e6:.0f} M pts in grid, {el:.0f}s, eta {el/done*(len(keys)-done):.0f}s", flush=True)
    print(f"streamed in {time.time()-t0:.0f}s; {npts/1e6:.0f} M points gridded", flush=True)

    transform = from_origin(xmin, ymax, RES, RES)
    prof = dict(driver="GTiff", width=W, height=H, count=1, crs="EPSG:26919", transform=transform,
                compress="deflate", tiled=True, blockxsize=512, blockysize=512, BIGTIFF="IF_SAFER")
    dsm = dsm.reshape(H, W); gsum = gsum.reshape(H, W); gcnt = gcnt.reshape(H, W)
    vtop = vtop.reshape(H, W); vlast = vlast.reshape(H, W); acnt = acnt.reshape(H, W)

    # DTM: mean ground, fill gaps with nearest valid, then light smoothing
    dtm = np.where(gcnt > 0, gsum / np.maximum(gcnt, 1), np.nan).astype(np.float32)
    del gsum
    valid = gcnt > 0
    print("ground coverage", round(valid.mean(), 3), flush=True)
    inds = ndimage.distance_transform_edt(~valid, return_distances=False, return_indices=True)
    dtm = dtm[inds[0], inds[1]]
    del inds
    dtm = ndimage.gaussian_filter(dtm, 1.5).astype(np.float32)

    # DSM gaps: fill with dtm (no return = likely water or dropout)
    dsm = np.where(np.isfinite(dsm), dsm, dtm).astype(np.float32)
    chm = np.clip(dsm - dtm, 0, 60).astype(np.float32)
    ovh = (np.isfinite(vtop) & np.isfinite(vlast) & ((vtop - vlast) >= 2.0)).astype(np.uint8)

    for name, arr, dt, nod in [("dsm", dsm, "float32", -9999), ("dtm", dtm, "float32", -9999), ("chm", chm, "float32", -9999),
                               ("overhang", ovh, "uint8", 255), ("density", np.minimum(acnt, 255).astype(np.uint8), "uint8", None)]:
        p = dict(prof, dtype=dt)
        if nod is not None:
            p["nodata"] = nod
        with rasterio.open(f"data/{name}.tif", "w", **p) as dst:
            dst.write(arr, 1)
        print("wrote", name, flush=True)
    print("density (pts/m2) median over AOI cells with data:", float(np.median(acnt[acnt > 0])), flush=True)

if __name__ == "__main__":
    main()
