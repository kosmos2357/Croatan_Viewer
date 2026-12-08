import json
from pathlib import Path

import duckdb
import geopandas as gpd
import matplotlib.pyplot as plt
import networkx as nx
from shapely.geometry import LineString

PROJECT_ROOT = Path(__file__).resolve().parent
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"

DB_PATH = PROCESSED_DIR / "croatan.duckdb"
NET_PNG_PATH = PROCESSED_DIR / "habitat_network.png"
NET_BOUNDS_PATH = PROCESSED_DIR / "habitat_network_bounds.json"

MIN_ACRES = 5.0          # Ignore tiny 1-2 pixel raster slivers
DISPERSAL_METERS = 300.0  # Max gap wildlife can cross between matching stands

PALETTE = [
    "#22c55e", "#3b82f6", "#f59e0b", "#ec4899",
    "#14b8a6", "#a855f7", "#ef4444", "#84cc16",
]


def main():
    # 1. Load stands from DuckDB and project to NC State Plane meters (EPSG:32119)
    con = duckdb.connect(str(DB_PATH))
    con.execute("INSTALL spatial; LOAD spatial;")

    df = con.execute("""
        SELECT stand_id, fia_code, forest_type, acres, ST_AsText(geom) AS wkt
        FROM forest_stands
        WHERE acres >= ?;
    """, [MIN_ACRES]).df()

    stands = gpd.GeoDataFrame(
        df.drop(columns=["wkt"]),
        geometry=gpd.GeoSeries.from_wkt(df["wkt"]),
        crs="EPSG:4326",
    ).to_crs(epsg=32119)

    stands = gpd.GeoDataFrame(
            df.drop(columns=["wkt"]),
            geometry=gpd.GeoSeries.from_wkt(df["wkt"]),
            crs="EPSG:4326",
        ).to_crs(epsg=32119)

    # Split MultiPolygons into individual contiguous forest patches
    stands = stands.explode(index_parts=False).reset_index(drop=True)
    stands["acres"] = (stands.geometry.area / 4046.86).round(2)
    stands = stands[stands["acres"] >= MIN_ACRES].reset_index(drop=True)
    stands["stand_id"] = stands.index + 1
    stands["centroid"] = stands.geometry.centroid
    # 2. Build the spatial graph in NetworkX
    G = nx.Graph()
    for _, row in stands.iterrows():
        G.add_node(
            int(row["stand_id"]),
            fia_code=int(row["fia_code"]),
            forest_type=row["forest_type"],
            acres=float(row["acres"]),
            centroid=row["centroid"],
        )

    # Spatial index query: find all stand pairs within 300 m edge-to-edge
    left_idx, right_idx = stands.sindex.query(
        stands.geometry, predicate="dwithin", distance=DISPERSAL_METERS
    )

    edge_geoms = []
    edge_colors = []
    forest_types = sorted(stands["forest_type"].unique())
    color_map = {ft: PALETTE[i % len(PALETTE)] for i, ft in enumerate(forest_types)}

    for i, j in zip(left_idx, right_idx):
        if i >= j:
            continue  # Avoid self-loops and duplicate undirected pairs
        row_a = stands.iloc[i]
        row_b = stands.iloc[j]

        # Only link homogeneous stands (matching FIA forest type)
        if row_a["fia_code"] != row_b["fia_code"]:
            continue

        gap_m = float(row_a.geometry.distance(row_b.geometry))
        G.add_edge(int(row_a["stand_id"]), int(row_b["stand_id"]), gap_m=round(gap_m, 1))
        edge_geoms.append(LineString([row_a["centroid"], row_b["centroid"]]))
        edge_colors.append(color_map[row_a["forest_type"]])

    # 3. Compute graph metrics: corridors (connected components) & stepping stones
    betweenness = nx.betweenness_centrality(G)
    node_records = []
    for comp_id, comp_nodes in enumerate(
        sorted(nx.connected_components(G), key=len, reverse=True), start=1
    ):
        for nid in comp_nodes:
            node_records.append({
                "stand_id": nid,
                "corridor_id": comp_id,
                "corridor_size": len(comp_nodes),
                "connections": G.degree(nid),
                "bridge_score": round(betweenness[nid], 5),
            })

    metrics_df = gpd.pd.DataFrame(node_records)
    con.execute("CREATE OR REPLACE TABLE stand_connectivity AS SELECT * FROM metrics_df;")

    # Print summary per forest type
    summary = con.execute("""
        SELECT
            s.forest_type,
            COUNT(*) AS stands,
            SUM(CASE WHEN c.connections = 0 THEN 1 ELSE 0 END) AS isolated_islands,
            MAX(c.corridor_size) AS largest_corridor_stands
        FROM forest_stands s
        JOIN stand_connectivity c USING (stand_id)
        GROUP BY 1
        ORDER BY 2 DESC;
    """).df()


    # Account for Id Drift
    """

    Both tables store the exact same exploded patches with matching stand_id numbers (1 matches 1, 452 matches 452), 
    clicking any patch on the map pulls its true individual acreage and true corridor size.

    """
    stands_save = stands[["stand_id", "fia_code", "forest_type", "acres"]].copy()
    stands_save["wkt"] = stands.to_crs(epsg=4326).geometry.to_wkt()
    con.execute("CREATE OR REPLACE TABLE forest_stands AS SELECT * EXCLUDE (wkt), ST_GeomFromText(wkt) AS geom FROM stands_save;")
    con.execute("CREATE INDEX idx_stands_geom ON forest_stands USING RTREE (geom);")
    
    # Link Wildlift sightings
    con.execute("""
    CREATE OR REPLACE TABLE observations AS
    SELECT o.* EXCLUDE (stand_id, fia_code, forest_type),
           s.stand_id, s.fia_code,
           COALESCE(s.forest_type, 'Open Water / Non-Forested') AS forest_type
    FROM observations AS o
    LEFT JOIN forest_stands AS s ON ST_Contains(s.geom, o.geom);
    """)

    print(summary.to_string(index=False))
    con.close()

    # 4. Render transparent Web Mercator (EPSG:3857) PNG for Folium ImageOverlay
    nodes_gdf = gpd.GeoDataFrame(
        stands[["stand_id", "forest_type", "acres"]],
        geometry=stands["centroid"],
        crs="EPSG:32119",
    ).to_crs(epsg=3857)

    edges_gdf = gpd.GeoDataFrame(
        {"color": edge_colors},
        geometry=edge_geoms,
        crs="EPSG:32119",
    ).to_crs(epsg=3857)

    # Compute exact lat/lng bounds from the Web Mercator extent
    minx, miny, maxx, maxy = nodes_gdf.total_bounds
    pad_x = (maxx - minx) * 0.03
    pad_y = (maxy - miny) * 0.03
    bounds_3857 = gpd.GeoSeries.from_xy(
        [minx - pad_x, maxx + pad_x],
        [miny - pad_y, maxy + pad_y],
        crs="EPSG:3857",
    ).to_crs(epsg=4326)

    fol_bounds = [
        [float(bounds_3857.y.iloc[0]), float(bounds_3857.x.iloc[0])],
        [float(bounds_3857.y.iloc[1]), float(bounds_3857.x.iloc[1])],
    ]
    with open(NET_BOUNDS_PATH, "w", encoding="utf-8") as f:
        json.dump(fol_bounds, f)

    fig, ax = plt.subplots(figsize=(12, 12), dpi=220)
    fig.patch.set_alpha(0.0)
    ax.set_facecolor("none")

    if not edges_gdf.empty:
        edges_gdf.plot(ax=ax, color=edges_gdf["color"], linewidth=1.1, alpha=0.75)

    node_colors = nodes_gdf["forest_type"].map(color_map)
    node_sizes = (nodes_gdf["acres"].clip(upper=1500) ** 0.5) * 2.2
    nodes_gdf.plot(
        ax=ax, color=node_colors, markersize=node_sizes,
        edgecolor="#111827", linewidth=0.4, alpha=0.95,
    )

    ax.set_xlim(minx - pad_x, maxx + pad_x)
    ax.set_ylim(miny - pad_y, maxy + pad_y)
    ax.axis("off")
    plt.subplots_adjust(left=0, right=1, top=1, bottom=0)
    plt.savefig(NET_PNG_PATH, transparent=True, dpi=220)
    plt.close(fig)
    print(f"\nSaved {NET_PNG_PATH} and {NET_BOUNDS_PATH}")


if __name__ == "__main__":
    main()
