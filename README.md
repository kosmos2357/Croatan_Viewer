# Croatan National Forest — Biodiversity & Habitat Connectivity Explorer

An interactive web-GIS application built with **Python, DuckDB Spatial, GeoPandas, Rasterio, and Streamlit** that integrates authoritative U.S. Forest Service (USFS) vector and raster datasets, USGS hydrography, and iNaturalist biodiversity records across Croatan National Forest in eastern North Carolina.

---
## Requirements
1. python 3.12.3
2. uv 0.11.21

---
## Setup & Build Instructions

### 1. Quick Start (Run with Pre-Built Spatial Artifacts)
The repository includes the pre-indexed `data/processed/croatan.duckdb` database and reprojected raster overlays so the app launches immediately without downloading raw GIS datasets:

```bash
# Clone the repository
git clone https://github.com/kosmos2357/Croatan_Viewer.git
cd croatan_viewer
```
## Install dependencies into an isolated virtual environment via uv
uv sync

## Launch the interactive Streamlit viewer
uv run streamlit run app.py
---
## Link to Demo Site
**[Live Interactive App] (https://croatanviewer-9hzhbkaqwtqxw8hzpjrlff.streamlit.app/)**
---

## Manual build instructions 
## Stage 1: Ingest USFS vector layers, USGS NHD hydrography, and iNaturalist records
uv run python build_db.py

## Stage 2: Explode forest stands, compute 300 m connectivity graph (EPSG:32119), and export zone/network PNGs
uv run python build_network.py

## Stage 3: Compute STANDHT & CANOPYPCT zonal statistics per stand and export canopy_height.png
uv run python process_canopy.py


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


