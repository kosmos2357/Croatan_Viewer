import time
from pathlib import Path
import geopandas as gpd
import pandas as pd
import requests

GPKG_PATH = Path("data/raw/croatan_clean.gpkg")
OUT_PARQUET = Path("data/processed/croatan_obs.parquet")
TARGET_EPSG = 32119
INAT_API = "https://api.inaturalist.org/v1/observations"


def fetch_inat_observations(bbox_4326: tuple[float, float, float, float], max_pages: int = 10) -> pd.DataFrame:
    """Fetch research-grade iNaturalist observations within (minx, miny, maxx, maxy)."""
    minx, miny, maxx, maxy = bbox_4326
    records = []
    headers = {"User-Agent": "CroatanBiodiversityExplorer/1.0 (local-research-etl)"}

    for page in range(1, max_pages + 1):
        params = {
            "swlng": minx,
            "swlat": miny,
            "nelng": maxx,
            "nelat": maxy,
            "quality_grade": "research",
            "per_page": 200,
            "page": page,
            "order": "desc",
            "order_by": "observed_on",
        }
        resp = requests.get(INAT_API, params=params, headers=headers, timeout=30)
        resp.raise_for_status()
        results = resp.json().get("results", [])
        if not results:
            break

        for obs in results:
            geojson = obs.get("geojson")
            taxon = obs.get("taxon") or {}
            photos = obs.get("photos") or []
            if not geojson or "coordinates" not in geojson:
                continue

            lon, lat = geojson["coordinates"]
            records.append(
                {
                    "obs_id": obs["id"],
                    "observed_on": obs.get("observed_on"),
                    "iconic_taxon": taxon.get("iconic_taxon_name", "Unknown"),
                    "scientific_name": taxon.get("name", "Unknown"),
                    "common_name": taxon.get("preferred_common_name") or taxon.get("name", "Unknown"),
                    "observer": (obs.get("user") or {}).get("login", "unknown"),
                    "uri": obs.get("uri"),
                    "photo_url": photos[0]["url"].replace("square", "medium") if photos else None,
                    "lon": lon,
                    "lat": lat,
                }
            )

        print(f"Fetched page {page} ({len(records)} total raw observations)...")
        if len(results) < 200:
            break
        time.sleep(1.0)  # Respect iNaturalist 60 req/min guideline

    return pd.DataFrame(records).drop_duplicates(subset=["obs_id"])


def main() -> None:
    OUT_PARQUET.parent.mkdir(parents=True, exist_ok=True)

    # 1. Load local authoritative layers (already in EPSG:32119)
    boundary = gpd.read_file(GPKG_PATH, layer="forest_boundary").to_crs(epsg=TARGET_EPSG)
    trails = gpd.read_file(GPKG_PATH, layer="usfs_trails").to_crs(epsg=TARGET_EPSG)
    rec_sites = gpd.read_file(GPKG_PATH, layer="rec_sites").to_crs(epsg=TARGET_EPSG)

    # Detect recreation site name column dynamically
    rec_name_col = next(
        (c for c in ["sitename", "name", "recareaname"] if c in rec_sites.columns),
        rec_sites.columns[0],
    )

    # 2. Query iNaturalist using Croatan's WGS84 bounding box
    bbox_4326 = tuple(boundary.to_crs(epsg=4326).total_bounds)
    df_obs = fetch_inat_observations(bbox_4326, max_pages=10)
    if df_obs.empty:
        raise RuntimeError("No observations returned from iNaturalist API.")

    obs_gdf = gpd.GeoDataFrame(
        df_obs,
        geometry=gpd.points_from_xy(df_obs["lon"], df_obs["lat"]),
        crs="EPSG:4326",
    ).to_crs(epsg=TARGET_EPSG)

    # 3. Spatial fence: keep only sightings strictly inside the Croatan boundary
    obs_in_forest = gpd.sjoin(
        obs_gdf,
        boundary[["geometry"]],
        how="inner",
        predicate="within",
    ).drop(columns=["index_right"])

    # 4. Nearest trail join (exact distances in meters via EPSG:32119)
    trails_clean = trails[["trail_name", "geometry"]].dropna(subset=["trail_name"])
    obs_with_trails = (
        gpd.sjoin_nearest(
            obs_in_forest,
            trails_clean,
            how="left",
            distance_col="dist_to_trail_m",
        )
        .drop(columns=["index_right"])
        .drop_duplicates(subset=["obs_id"])
    )

    # 5. Nearest recreation site join
    rec_clean = rec_sites[[rec_name_col, "geometry"]].rename(columns={rec_name_col: "nearest_rec_site"})
    obs_enriched = (
        gpd.sjoin_nearest(
            obs_with_trails,
            rec_clean,
            how="left",
            distance_col="dist_to_rec_site_m",
        )
        .drop(columns=["index_right"])
        .drop_duplicates(subset=["obs_id"])
    )
    # 6. Spatial join against USFS reforestation stands
    reforest = gpd.read_file(GPKG_PATH, layer="silv_reforestation").to_crs(epsg=TARGET_EPSG)
    reforest.columns = [c.lower() for c in reforest.columns]

    act_col = next((c for c in ["activity_name", "activity", "act_name"] if c in reforest.columns), None)
    yr_col = next((c for c in ["fy_compl", "date_compl", "fy_plann"] if c in reforest.columns), None)

    keep_cols = ["geometry"] + [c for c in [act_col, yr_col] if c]
    obs_enriched = (
        gpd.sjoin(obs_enriched, reforest[keep_cols], how="left", predicate="within")
        .drop(columns=["index_right"])
        .drop_duplicates(subset=["obs_id"])
    )

    obs_enriched["stand_treatment"] = (
        obs_enriched[act_col].fillna("Untreated / Natural Stand")
        if act_col
        else "Untreated / Natural Stand"
    )
    obs_enriched["treatment_year"] = (
        obs_enriched[yr_col].astype(str).replace({"None": "—", "nan": "—"})
        if yr_col
        else "—"
    )
    # Round meter distances for clean analytical display
    obs_enriched["dist_to_trail_m"] = obs_enriched["dist_to_trail_m"].round(1)
    obs_enriched["dist_to_rec_site_m"] = obs_enriched["dist_to_rec_site_m"].round(1)
    

    # 6. Export to GeoParquet
    obs_enriched.to_parquet(OUT_PARQUET, index=False)
    print(f"\nSaved {len(obs_enriched)} Croatan observations to {OUT_PARQUET}")
    print("\nTop 5 closest trails by observation count:")
    print(obs_enriched["trail_name"].value_counts().head(5))


if __name__ == "__main__":
    main()
