"""Scan the USGS EPT hierarchy for RI_Statewide_1_D22 and count points in nodes intersecting the AOI, by depth."""
import json, urllib.request, sys, collections, time
from concurrent.futures import ThreadPoolExecutor
import geopandas as gpd
from shapely.geometry import box

BASE = "https://s3-us-west-2.amazonaws.com/usgs-lidar-public/RI_Statewide_1_D22/"

def getj(url, tries=5):
    for i in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                return json.loads(r.read())
        except Exception as e:
            time.sleep(2 * (i + 1))
    raise RuntimeError(url)

def node_bounds(key, root):
    d, x, y, z = map(int, key.split("-"))
    size = (root[3] - root[0]) / (2 ** d)
    return (root[0] + x * size, root[1] + y * size, root[0 + 3] if False else root[0] + (x + 1) * size, root[1] + (y + 1) * size)

def scan(aoi3857, max_depth=30):
    ept = getj(BASE + "ept.json")
    root = ept["bounds"]
    # load hierarchy pages lazily
    pages = {}
    def page(key):
        if key not in pages:
            pages[key] = getj(BASE + f"ept-hierarchy/{key}.json")
        return pages[key]
    counts = {}
    todo = ["0-0-0-0"]
    hier = dict(page("0-0-0-0"))
    xmin, ymin, xmax, ymax = aoi3857
    sel = []
    while todo:
        key = todo.pop()
        c = hier.get(key)
        if c is None:
            continue
        if c == -1:
            sub = page(key)
            hier.update(sub)
            c = hier[key]
            if c == -1:
                continue
        bx0, by0, bx1, by1 = node_bounds(key, root)
        if bx1 < xmin or bx0 > xmax or by1 < ymin or by0 > ymax:
            continue
        d, x, y, z = map(int, key.split("-"))
        sel.append((key, c))
        if d < max_depth:
            for dx in (0, 1):
                for dy in (0, 1):
                    for dz in (0, 1):
                        todo.append(f"{d+1}-{2*x+dx}-{2*y+dy}-{2*z+dz}")
    return ept, sel

if __name__ == "__main__":
    aoi = gpd.read_file("data/aoi.gpkg").to_crs(3857).total_bounds
    t = time.time()
    ept, sel = scan(tuple(aoi))
    byd = collections.defaultdict(lambda: [0, 0])
    for k, c in sel:
        d = int(k.split("-")[0])
        byd[d][0] += 1
        byd[d][1] += c
    cum = 0
    size0 = ept["bounds"][3] - ept["bounds"][0]
    for d in sorted(byd):
        cum += byd[d][1]
        print(f"depth {d:2d}: nodes {byd[d][0]:6d} points {byd[d][1]:12,d} cum {cum:13,d}  node size {size0/2**d:8.1f} m")
    json.dump(sel, open("data/ept_nodes.json", "w"))
    print("scan time", round(time.time() - t, 1), "s; data type:", ept.get("dataType"))
