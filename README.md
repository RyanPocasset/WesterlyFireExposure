# Westerly Fire District: Building Wildfire Exposure

**PPLT · AGIKS**, December 2026

An interactive map that scores every building over 400 sq ft in the Westerly Fire District (Westerly, RI) from 0 to 100 for wildfire exposure. It's built for pre-incident planning and homeowner outreach. Tap a building to see its score and what drives it, work down the ranked list, or copy a filtered address list as CSV.

## Opening the map

The repository root is the website. Turn on GitHub Pages under **Settings → Pages → Deploy from a branch → `main` / `(root)`**. The map is then served at `https://<account>.github.io/<repo-name>/`. To run it locally, serve the folder with any static web server, for example `python -m http.server`, and open `index.html`.

## What's scored

| Factor | What is measured | Points |
|---|---|---|
| Nearest continuous wildland | Distance from the walls to the nearest stand (5 ac or more) of woods, brush, field, marsh or swamp, or of wooded house lots of 1 ac or more. Points by distance: 35 within 10 ft, 30 within 30 ft, 22 within 100 ft, 12 within 200 ft, 5 within 400 ft. Scaled by fuel type (conifer and brush 1.0; marsh 0.9; hardwood and wooded lots 0.85; grass 0.8; swamp 0.6) and by stand size (50 ac or more 1.0; 12–50 ac 0.9; 5–12 ac 0.8). | up to 35 |
| Woody fuel 5–30 ft | Share of the ring 5–30 ft from the walls covered by trees or shrubs | 25 at 60% or more |
| Woody fuel 30–100 ft | Same, for the ring 30–100 ft out | 15 at 70% or more |
| Trees over the roof | Share of the roof with canopy above it, from LiDAR pulses that hit branches before the roof. The first 5% is ignored as edge noise. | 15 at 30% or more |
| Above the fuel | House sits 1.5 m or more above woody fuel 30–100 ft out on an 8% slope (5 points), or 3 m or more above it on a 15% slope (10 points) | 5 or 10 |

**Ratings:** Low 0–19, Moderate 20–39, High 40–59, Very High 60 and up. The weights are starting values to tune against where fires have actually run.

**December 2026 run:** 7,289 buildings scored.

| Rating | Buildings |
|---|---|
| Very High | 350 |
| High | 1,368 |
| Moderate | 2,754 |
| Low | 2,817 |

Of these, 2,104 are within 100 ft of continuous wildland, and 318 are within 10 ft.

## What it does not see

- **The first 5 ft around the house.** Mulch, decks, woodpiles, gutters, vents and building materials need eyes on site.
- **Change since the data was captured.** Tree height is from spring 2022 LiDAR, greenness from August 2025 imagery, land cover from 2020 and wetland types from 1988. Wetland types were corrected with LiDAR canopy height where the two disagree. The August 2025 imagery showed drought-browned grass, so the vegetation thresholds were set against known roofs and forest.
- **Outbuildings under 400 sq ft.** These aren't scored, but they count as exposure next to a house. 849 scored buildings have no E-911 address; most are garages and barns and show the nearest address instead.
- **The exact district line.** The boundary is RIDEM's forest-fire layer for Westerly Fire (11.4 sq mi). Check it against the department's own response map.

## Handling

The scores are tied to street addresses. They are a screening tool for department planning and outreach, not an inspection or an insurance rating.

## Data sources

- USGS 3DEP Rhode Island Statewide 2022 LiDAR (`RI_Statewide_1_D22`), read from the public EPT to octree depth 10, about 8 points per m² median
- USDA NAIP, August 2025 (0.6 m, 4-band), via Microsoft Planetary Computer
- RIGIS: 2022 building footprints, E-911 sites, road centerlines, hydrants, 2020 land use and land cover, wetlands
- RIDEM Forest Fire Program: Municipal Fire Districts

## Repository layout

- `index.html`, `leaflet.css`, `*.json`, `img/`: the web map (Leaflet 1.9.4 loads from cdnjs; imagery is pre-cut NAIP 2025 in `img/`)
- `data/Westerly_FD_Building_Exposure_Dec2026.gpkg`: in EPSG:26919, with three layers:
  - `buildings_scored`: every score component
  - `wildland_fuel_5ac_plus`
  - `westerly_fire_district_RIDEM`
- `data/Westerly_FD_Building_Exposure_Dec2026.csv`: the same scores with lat/lon
- `analysis/`: the Python that produced it. Run order:
  1. `fetch_vectors.py`
  2. `ept_scan.py`
  3. `lidar_grid.py 10`
  4. `naip_download.py`
  5. `naip_ndvi.py`
  6. `score.py`
  7. `map_assets.py` and `map_roads.py`

  `qa_chips.py` renders imagery check panels. The raw LiDAR and NAIP downloads (about 3.3 GB) are not included; the scripts fetch them again.

## License

Copyright © 2026 Pocasset Pokanoket Land Trust (PPLT · AGIKS). All rights reserved.
