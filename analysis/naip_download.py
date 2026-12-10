"""Download the Rhode Island NAIP 2025 quarter-quads covering the analysis area from Microsoft Planetary Computer
into data/naip/ (about 446 MB each). naip_ndvi.py reads them from there."""
import os, subprocess
import geopandas as gpd
import planetary_computer, pystac_client

os.makedirs("data/naip", exist_ok=True)
bb = gpd.read_file("data/aoi.gpkg").to_crs(4326).total_bounds
cat = pystac_client.Client.open("https://planetarycomputer.microsoft.com/api/stac/v1", modifier=planetary_computer.sign_inplace)
items = [i for i in cat.search(collections=["naip"], bbox=list(bb), datetime="2025-01-01/2025-12-31").items()
         if i.id.startswith("ri_")]   # CT tiles skipped: land cover stops at the state line
procs = []
for it in items:
    out = f"data/naip/{it.id}.tif"
    if not os.path.exists(out):
        procs.append(subprocess.Popen(["curl", "-s", "--retry", "5", "--retry-delay", "3", "-o", out, it.assets["image"].href]))
for p in procs:
    p.wait()
print("tiles:", sorted(os.listdir("data/naip")))
