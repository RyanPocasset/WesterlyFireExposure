"""Fetch vector layers for the Westerly Fire District analysis area from RIGIS / RIDEM ArcGIS REST services."""
import json, time, urllib.request, urllib.parse, sys
import geopandas as gpd
from shapely.geometry import box

WORK = "EPSG:26919"  # NAD83 / UTM 19N
A = "https://services2.arcgis.com/S8zZg9pg23JUEexQ/ArcGIS/rest/services"

def get(url, params, tries=5):
    q = url + "?" + urllib.parse.urlencode(params)
    for i in range(tries):
        try:
            with urllib.request.urlopen(q, timeout=180) as r:
                return json.loads(r.read())
        except Exception as e:
            print("  retry", i + 1, e, file=sys.stderr)
            time.sleep(3 * (i + 1))
    raise RuntimeError("failed " + url)

def fetch_layer(layer_url, bbox4326, out_fields="*", where="1=1", page=2000):
    feats, offset = [], 0
    env = ",".join(str(v) for v in bbox4326)
    while True:
        r = get(layer_url + "/query", {
            "where": where, "outFields": out_fields, "geometry": env,
            "geometryType": "esriGeometryEnvelope", "inSR": 4326,
            "spatialRel": "esriSpatialRelIntersects", "outSR": 4326,
            "f": "geojson", "resultOffset": offset, "resultRecordCount": page,
        })
        fs = r.get("features", [])
        feats += fs
        if len(fs) < page and not r.get("properties", {}).get("exceededTransferLimit"):
            break
        offset += len(fs)
        if not fs:
            break
    gdf = gpd.GeoDataFrame.from_features(feats, crs="EPSG:4326")
    return gdf

if __name__ == "__main__":
    d = gpd.read_file("data/westerly_fire_districts_dem.geojson").to_crs(WORK)
    d.to_file("data/fire_districts.gpkg", driver="GPKG")
    wfd = d[d.FIREDIST == "Westerly Fire"].copy()
    print("Westerly Fire district area (sq mi):", round(wfd.area.sum() / 2.58999e6, 2))
    aoi = wfd.buffer(500).union_all()
    bb = gpd.GeoSeries([box(*aoi.bounds)], crs=WORK).to_crs(4326).total_bounds
    print("AOI bbox 4326:", bb)
    layers = {
        "footprints": (f"{A}/FACILITY_Building_Footprints_2022/FeatureServer/1", "*"),
        "e911_sites": (f"{A}/FACILITY_Sites_E911_24r1/FeatureServer/0", "Add_Full,MSAGComm,SiteType,Post_Code"),
        "lulc2020": (f"{A}/PLAN_Land_Cover_Use_2020_spf/FeatureServer/1", "LULC_2020,Descr_2020"),
        "wetlands": (f"{A}/Wetlands/FeatureServer/0", "CODE,DESCRIPTION,WET_CHAR"),
        "landuse2025": (f"{A}/PLAN_Land_Use_2025_spf/FeatureServer/0", "Map_Legend"),
        "hydrants": (f"{A}/UTILITY_Hydrants_E911_24r1/FeatureServer/0", "Full_Addre,SiteType"),
    }
    for name, (url, flds) in layers.items():
        t = time.time()
        g = fetch_layer(url, bb, flds)
        g = g.to_crs(WORK)
        g.to_file(f"data/{name}.gpkg", driver="GPKG")
        print(f"{name}: {len(g)} features ({time.time()-t:.0f}s)")
    gpd.GeoDataFrame(geometry=[aoi], crs=WORK).to_file("data/aoi.gpkg", driver="GPKG")
