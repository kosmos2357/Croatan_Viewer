# Croatan National Forest — Biodiversity & Habitat Connectivity Explorer

An interactive web-GIS application built with **Python, DuckDB Spatial, GeoPandas, Rasterio, and Streamlit** that integrates authoritative U.S. Forest Service (USFS) vector and raster datasets, USGS hydrography, and iNaturalist biodiversity records across Croatan National Forest in eastern North Carolina.

---

## Run instrucions
1. uv run prep_trees.py
2. uv run streamlit run app.py

---
## Link to Demo Site
**[Live Interactive App] (https://croatanviewer-9hzhbkaqwtqxw8hzpjrlff.streamlit.app/)**
---

## Cartographic & Analytical Layers

| FIA Forest Type Zones | Canopy Stand Height (`STANDHT`) | 300m Habitat Connectivity Web |
| :---: | :---: | :---: |
| ![FIA Forest Type Zones](data/processed/treemap_zones.png) | ![Canopy Stand Height](data/processed/canopy_height.png) | ![300m Habitat Connectivity Web](data/processed/habitat_network.png) |
| *USFS TreeMap forest type classification clipped to Croatan's proclamation boundary.* | *Reprojected 30m `STANDHT` raster gradient (`0–100+ ft`) used for stand-level zonal means.* | *Graph-based structural connectivity modeling stand-to-stand links within 300 meters.* |

---

## Architecture & ETL Pipeline

```text
data/raw/ (USFS GeoPackage, TreeMap GeoTIFFs) + ArcGIS REST / USGS NHD / iNaturalist APIs
   │
   ├── build_db.py        ──► Ingests USFS & USGS layers, clips & simplifies coastal polygons
   ├── build_network.py   ──► Explodes stands, builds 300m connectivity graph in EPSG:32119
   └── process_canopy.py  ──► Computes STANDHT & CANOPYPCT zonal means, exports canopy_height.png
          │
          ▼
data/processed/croatan.duckdb  (Indexed tables: forest_stands, stand_connectivity, stand_structure, observations)
          │
          ▼
app.py (Streamlit + Folium)    ──► Cached vector/raster layers, custom z-index panes, live click inspector

```
---
## Full Size Screenshots
![Treemap](data/processed/treemap_zones.png)
![Connectivity](data/processed/habitat_network.png)
![Height_Map](data/processed/canopy_height.png)


