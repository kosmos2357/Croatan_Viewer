# clip_rasters.py
from pathlib import Path
import duckdb
import geopandas as gpd
import rasterio
from rasterio.mask import mask

RAW_DIR = Path("data/raw")
PROCESSED_DIR = Path("data/processed")
DB_PATH = PROCESSED_DIR / "croatan.duckdb"

# Load Croatan proclamation boundary from DuckDB
con = duckdb.connect(str(DB_PATH), read_only=True)
con.execute("LOAD spatial;")
wkt = con.execute("SELECT ST_AsText(geom) FROM forest_boundary;").fetchone()[0]
con.close()

boundary = gpd.GeoSeries.from_wkt([wkt], crs="EPSG:4326").to_crs(epsg=32119).buffer(500)

# Update these two filenames to match what step 2 printed
rasters = {
    "standht_croatan.tif": RAW_DIR / "STANDHT.tiff",
    "canopypct_croatan.tif": RAW_DIR / "CANOPYCT.tiff",
}

for out_name, src_path in rasters.items():
    with rasterio.open(src_path) as src:
        clip_geom = boundary.to_crs(src.crs).geometry
        out_img, out_transform = mask(src, clip_geom, crop=True, filled=True)
        out_meta = src.meta.copy()
        out_meta.update({
            "driver": "GTiff",
            "height": out_img.shape[1],
            "width": out_img.shape[2],
            "transform": out_transform,
            "compress": "lzw",
        })

    out_path = PROCESSED_DIR / out_name
    with rasterio.open(out_path, "w", **out_meta) as dst:
        dst.write(out_img)
    print(f"Saved {out_path} ({out_path.stat().st_size / 1e6:.2f} MB)")
