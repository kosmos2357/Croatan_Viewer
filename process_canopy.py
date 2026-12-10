import json
from pathlib import Path

import duckdb
import geopandas as gpd
import matplotlib.pyplot as plt
import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.warp import Resampling, calculate_default_transform, reproject

RAW_DIR = Path("data/raw")
PROCESSED_DIR = Path("data/processed")
DB_PATH = PROCESSED_DIR / "croatan.duckdb"
BOUNDS_PATH = PROCESSED_DIR / "treemap_bounds.json"
OUT_PNG = PROCESSED_DIR / "canopy_height.png"

# Match the exact filenames printed in Step 1
STANDHT_SRC = next(RAW_DIR.glob("*STANDHT*.tif*"))
CANOPY_SRC = next(RAW_DIR.glob("*CANOPY*.tif*"))

con = duckdb.connect(str(DB_PATH))
con.execute("INSTALL spatial; LOAD spatial;")

stands_df = con.execute("""
    SELECT stand_id, ST_AsText(geom) AS wkt
    FROM forest_stands;
""").df()
stands_gdf = gpd.GeoDataFrame(
    stands_df[["stand_id"]],
    geometry=gpd.GeoSeries.from_wkt(stands_df["wkt"]),
    crs="EPSG:4326",
)

def zonal_mean(raster_path: Path, gdf: gpd.GeoDataFrame) -> dict[int, float]:
    with rasterio.open(raster_path) as src:
        band = src.read(1).astype("float32")
        nodata = src.nodata
        if nodata is not None:
            band[band == nodata] = np.nan
        band[band < 0] = np.nan

        gdf_proj = gdf.to_crs(src.crs)
        results = {}
        for row in gdf_proj.itertuples():
            if row.geometry is None or row.geometry.is_empty:
                results[row.stand_id] = None
                continue
            minx, miny, maxx, maxy = row.geometry.bounds
            win = rasterio.windows.from_bounds(minx, miny, maxx, maxy, src.transform)
            win = win.round_offsets().round_lengths()
            r0, r1 = max(0, int(win.row_off)), min(src.height, int(win.row_off + win.height))
            c0, c1 = max(0, int(win.col_off)), min(src.width, int(win.col_off + win.width))
            if r1 <= r0 or c1 <= c0:
                results[row.stand_id] = None
                continue

            sub = band[r0:r1, c0:c1]
            win_transform = rasterio.windows.transform(
                rasterio.windows.Window(c0, r0, c1 - c0, r1 - r0), src.transform
            )
            inside = ~geometry_mask(
                [row.geometry], out_shape=sub.shape, transform=win_transform, invert=False, all_touched=True
            )
            vals = sub[inside]
            valid = vals[~np.isnan(vals)]
            results[row.stand_id] = round(float(valid.mean()), 1) if valid.size > 0 else None
    return results

ht_map = zonal_mean(STANDHT_SRC, stands_gdf)
cov_map = zonal_mean(CANOPY_SRC, stands_gdf)

stats_df = gpd.pd.DataFrame({
    "stand_id": stands_gdf["stand_id"],
    "mean_height_ft": stands_gdf["stand_id"].map(ht_map),
    "mean_canopy_pct": stands_gdf["stand_id"].map(cov_map),
})

con.execute("""
    CREATE OR REPLACE TABLE stand_structure AS
    SELECT * FROM stats_df;
""")
con.close()
print(f"Saved zonal stats for {len(stats_df)} stands into stand_structure.")

# Export WGS84 canopy_height.png aligned to treemap_bounds.json
with open(BOUNDS_PATH, encoding="utf-8") as f:
    (miny, minx), (maxy, maxx) = json.load(f)

with rasterio.open(STANDHT_SRC) as src:
    dst_crs = "EPSG:4326"
    transform, width, height = calculate_default_transform(
        src.crs, dst_crs, src.width, src.height, *src.bounds
    )
    # Clip reprojected grid to exact treemap_bounds
    res_x, res_y = transform.a, abs(transform.e)
    out_w = max(1, int(round((maxx - minx) / res_x)))
    out_h = max(1, int(round((maxy - miny) / res_y)))
    dst_transform = rasterio.transform.from_bounds(minx, miny, maxx, maxy, out_w, out_h)

    dst_arr = np.full((out_h, out_w), np.nan, dtype="float32")
    reproject(
        source=rasterio.band(src, 1),
        destination=dst_arr,
        src_transform=src.transform,
        src_crs=src.crs,
        src_nodata=src.nodata,
        dst_transform=dst_transform,
        dst_crs=dst_crs,
        dst_nodata=np.nan,
        resampling=Resampling.bilinear,
    )

dst_arr[dst_arr <= 0] = np.nan
norm = np.clip(dst_arr / 100.0, 0.0, 1.0)
rgba = plt.cm.YlGn(norm)
rgba[..., 3] = np.where(np.isnan(dst_arr), 0.0, 0.85)
plt.imsave(OUT_PNG, rgba)
print(f"Exported {OUT_PNG} ({OUT_PNG.stat().st_size / 1e6:.2f} MB)")
