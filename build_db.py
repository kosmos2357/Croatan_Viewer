from pathlib import Path
import duckdb
import geopandas as gpd
import requests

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

    #FOrest stuff
    NHD_WATERBODY_URL = "https://hydro.nationalmap.gov/arcgis/rest/services/nhd/MapServer/12/query"
    WILDERNESS_URL = "https://apps.fs.usda.gov/arcx/rest/services/EDW/EDW_Wilderness_01/MapServer/0/query"
    COUNTIES_URL = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/State_County/MapServer/1/query"
    CROATAN_BBOX = "-77.22,34.77,-76.77,35.02"


    def fetch_arcgis_geojson(url: str, extra_params: dict) -> gpd.GeoDataFrame:
        params = {
            "geometry": CROATAN_BBOX,
            "geometryType": "esriGeometryEnvelope",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "returnGeometry": "true",
            "outSR": "4326",
            "f": "geojson",
            **extra_params,
        }
        resp = requests.get(url, params=params, timeout=30)
        resp.raise_for_status()
        payload = resp.json()
        if "error" in payload:
            raise RuntimeError(f"ArcGIS REST error from {url}: {payload['error']}")
        features = payload.get("features", [])
        if not features:
            raise RuntimeError(f"0 features returned from {url}")
        gdf = gpd.GeoDataFrame.from_features(features, crs="EPSG:4326")
        gdf.columns = [c.upper() if c != "geometry" else c for c in gdf.columns]
        return gdf

    def load_reference_layers(con):
        layers = [
            ("water_labels", NHD_WATERBODY_URL, {"where": "GNIS_NAME IS NOT NULL AND AREASQKM >= 0.05", "outFields": "GNIS_NAME,AREASQKM"}),
            ("wilderness_areas", WILDERNESS_URL, {"where": "1=1", "outFields": "WILDERNESSNAME,GIS_ACRES"}),
            ("county_borders", COUNTIES_URL, {"where": "1=1", "outFields": "NAME"}),
        ]
        for table_name, url, extra in layers:
            try:
                gdf = fetch_arcgis_geojson(url, extra)
                if table_name == "water_labels":
                    gdf = gdf.dissolve(by="GNIS_NAME", aggfunc={"AREASQKM": "sum"}).reset_index()
                    gdf = gdf.sort_values("AREASQKM", ascending=False).head(30)
                    pts = gdf.to_crs(epsg=32119).geometry.representative_point().to_crs(epsg=4326)
                    df = gpd.pd.DataFrame({"name": gdf["GNIS_NAME"], "area_sqkm": gdf["AREASQKM"].round(2), "lat": pts.y, "lng": pts.x})
                    con.execute("CREATE OR REPLACE TABLE water_labels AS SELECT * FROM df;")
                elif table_name == "wilderness_areas":
                    pts = gdf.to_crs(epsg=32119).geometry.representative_point().to_crs(epsg=4326)
                    gdf["label_lat"], gdf["label_lng"], gdf["wkt"] = pts.y, pts.x, gdf.geometry.to_wkt()
                    df = gdf[["WILDERNESSNAME", "GIS_ACRES", "label_lat", "label_lng", "wkt"]].copy()
                    con.execute("""
                        CREATE OR REPLACE TABLE wilderness_areas AS
                        SELECT * EXCLUDE (wkt),
                               ST_SimplifyPreserveTopology(ST_GeomFromText(wkt), 0.0003) AS geom
                        FROM df;
                    """)
                elif table_name == "county_borders":
                    gdf["wkt"] = gdf.geometry.to_wkt()
                    df = gdf[["NAME", "wkt"]].copy()
                    con.execute("""
                        CREATE OR REPLACE TABLE county_borders AS
                        SELECT NAME,
                               ST_SimplifyPreserveTopology(
                                   ST_Intersection(
                                       ST_GeomFromText(wkt),
                                       ST_MakeEnvelope(-77.22, 34.77, -76.77, 35.02)
                                   ),
                                   0.00005
                               ) AS geom
                        FROM df;
                    """)

                print(f"OK -> {table_name}: {len(df)} rows")
            except Exception as e:
                print(f"FAILED -> {table_name}: {e}")   

    # Call load_reference_layers
    load_reference_layers(con)
    con.close()
    print(f"Built {DB_PATH} ({DB_PATH.stat().st_size / 1e6:.1f} MB)")

if __name__ == "__main__":
    main()
