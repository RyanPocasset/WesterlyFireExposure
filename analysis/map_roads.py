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

import glob, json, math, os, sys
def rcoords(o, nd=5):
    if isinstance(o, (list, tuple)):
        if o and isinstance(o[0], (int, float)):
            return [round(o[0], nd), round(o[1], nd)]
        return [rcoords(x, nd) for x in o]
    return o
# ---------------------------------------------------------------- roads (E-911 centerlines) and hydrants
bb4 = gpd.GeoSeries([ext], crs=26919).to_crs(4326).total_bounds
rd = fetch_layer(f"{A}/TRANS_RoadCenterLines_E911_2026_spf/FeatureServer/8", bb4, "fullname,roadclass")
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
