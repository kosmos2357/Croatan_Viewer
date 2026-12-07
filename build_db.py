from pathlib import Path
import duckdb
import geopandas as gpd

PROJECT_ROOT = Path(__file__).resolve().parent
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"

ZONES_PATH = PROCESSED_DIR / "treemap_zones_web.geojson"
OBS_PATH = PROCESSED_DIR / "croatan_obs.parquet"
DB_PATH = PROCESSED_DIR / "croatan.duckdb"

def main():
    # 1. Load forest stands and compute acreage in NC meters (EPSG:32119)
    zones = gpd.read_file(ZONES_PATH).to_crs(epsg=32119)
    zones["acres"] = (zones.geometry.area / 4046.86).round(2)
    zones = zones.to_crs(epsg=4326)
    zones["wkt"] = zones.geometry.to_wkt()
    zones_df = zones[["DN", "forest_type", "acres", "wkt"]].copy()

    # 2. Load iNaturalist observations in WGS84 (EPSG:4326)
    obs = gpd.read_parquet(OBS_PATH).to_crs(epsg=4326)
    obs["wkt"] = obs.geometry.to_wkt()
    obs_df = obs.drop(columns=["geometry"]).copy()

    # 3. Connect to DuckDB and enable the spatial extension
    con = duckdb.connect(str(DB_PATH))
    con.execute("INSTALL spatial; LOAD spatial;")

    # 4. Build forest_stands table + spatial R-tree index for fast map clicks
    con.execute("""
        CREATE OR REPLACE TABLE forest_stands AS
        SELECT
            row_number() OVER () AS stand_id,
            DN AS fia_code,
            forest_type,
            acres,
            ST_GeomFromText(wkt) AS geom
        FROM zones_df;
    """)
    con.execute("CREATE INDEX idx_stands_geom ON forest_stands USING RTREE (geom);")

    # 5. Build observations table and pre-join each sighting to its forest stand
    con.execute("""
        CREATE OR REPLACE TABLE observations AS
        SELECT
            o.* EXCLUDE (wkt),
            s.stand_id,
            s.fia_code,
            COALESCE(s.forest_type, 'Open Water / Non-Forested') AS forest_type,
            ST_GeomFromText(o.wkt) AS geom
        FROM obs_df AS o
        LEFT JOIN forest_stands AS s
            ON ST_Contains(s.geom, ST_GeomFromText(o.wkt));
    """)

    con.close()
    print(f"Built {DB_PATH} successfully.")

if __name__ == "__main__":
    main()
