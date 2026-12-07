from pathlib import Path
import duckdb
import geopandas as gpd

PROJECT_ROOT = Path(__file__).resolve().parent
RAW_DIR = PROJECT_ROOT / "data" / "raw"
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"

GPKG_PATH = RAW_DIR / "croatan_clean.gpkg"
ZONES_PATH = PROCESSED_DIR / "treemap_zones_web.geojson"
OBS_PATH = PROCESSED_DIR / "croatan_obs.parquet"
DB_PATH = PROCESSED_DIR / "croatan.duckdb"

def main():
    # 1. Forest stands + acreage
    zones = gpd.read_file(ZONES_PATH).to_crs(epsg=32119)
    zones["acres"] = (zones.geometry.area / 4046.86).round(2)
    zones = zones.to_crs(epsg=4326)
    zones["wkt"] = zones.geometry.to_wkt()
    zones_df = zones[["DN", "forest_type", "acres", "wkt"]].copy()

    # 2. iNaturalist observations
    obs = gpd.read_parquet(OBS_PATH).to_crs(epsg=4326)
    obs["wkt"] = obs.geometry.to_wkt()
    obs_df = obs.drop(columns=["geometry"]).copy()

    # 3. Remaining static vector layers from croatan_clean.gpkg
    boundary = gpd.read_file(GPKG_PATH, layer="forest_boundary").to_crs(epsg=4326)
    boundary["wkt"] = boundary.geometry.to_wkt()
    boundary_df = boundary.drop(columns=["geometry"])

    trails = gpd.read_file(GPKG_PATH, layer="usfs_trails").to_crs(epsg=4326)
    trails["wkt"] = trails.geometry.to_wkt()
    trails_df = trails[["trail_name", "wkt"]].copy()

    rec_sites = gpd.read_file(GPKG_PATH, layer="rec_sites").to_crs(epsg=4326)
    rec_sites["wkt"] = rec_sites.geometry.to_wkt()
    rec_df = rec_sites.drop(columns=["geometry"])

    reforest = gpd.read_file(GPKG_PATH, layer="silv_reforestation").to_crs(epsg=32119)
    reforest["geometry"] = reforest.geometry.simplify(tolerance=5.0)
    reforest = reforest.to_crs(epsg=4326)
    reforest["wkt"] = reforest.geometry.to_wkt()
    reforest_df = reforest.drop(columns=["geometry"])

    # 4. Write everything into croatan.duckdb
    con = duckdb.connect(str(DB_PATH))
    con.execute("INSTALL spatial; LOAD spatial;")

    con.execute("""
        CREATE OR REPLACE TABLE forest_stands AS
        SELECT row_number() OVER () AS stand_id, DN AS fia_code, forest_type, acres, ST_GeomFromText(wkt) AS geom
        FROM zones_df;
    """)
    con.execute("CREATE INDEX idx_stands_geom ON forest_stands USING RTREE (geom);")

    con.execute("""
        CREATE OR REPLACE TABLE observations AS
        SELECT o.* EXCLUDE (wkt), s.stand_id, s.fia_code,
               COALESCE(s.forest_type, 'Open Water / Non-Forested') AS forest_type,
               ST_GeomFromText(o.wkt) AS geom
        FROM obs_df AS o
        LEFT JOIN forest_stands AS s ON ST_Contains(s.geom, ST_GeomFromText(o.wkt));
    """)

    for tbl, df_name in [
        ("forest_boundary", "boundary_df"),
        ("usfs_trails", "trails_df"),
        ("rec_sites", "rec_df"),
        ("silv_reforestation", "reforest_df"),
    ]:
        con.execute(f"CREATE OR REPLACE TABLE {tbl} AS SELECT * EXCLUDE (wkt), ST_GeomFromText(wkt) AS geom FROM {df_name};")

    con.close()
    print(f"Built {DB_PATH} ({DB_PATH.stat().st_size / 1e6:.1f} MB)")

if __name__ == "__main__":
    main()
