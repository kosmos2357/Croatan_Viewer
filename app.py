import json
from pathlib import Path

import duckdb
import folium
from folium.plugins import MarkerCluster
import geopandas as gpd
import pandas as pd
import streamlit as st
from streamlit_folium import st_folium
from folium.plugins import Fullscreen

# --- Page Config & Paths ---
st.set_page_config(
    page_title="Croatan National Forest Biodiversity Explorer",
    layout="wide",
)

PROJECT_ROOT = Path(__file__).resolve().parent
RAW_DIR = PROJECT_ROOT / "data" / "raw"
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"

DB_PATH = PROCESSED_DIR / "croatan.duckdb"
TREEMAP_BOUNDS_PATH = PROCESSED_DIR / "treemap_bounds.json"
TREEMAP_PNG_PATH = PROCESSED_DIR / "treemap_zones.png"

NET_BOUNDS_PATH = PROCESSED_DIR / "habitat_network_bounds.json"
NET_PNG_PATH = PROCESSED_DIR / "habitat_network.png"

TAXON_COLORS = {
    "Plantae": "green",
    "Aves": "blue",
    "Insecta": "orange",
    "Reptilia": "darkgreen",
    "Amphibia": "cadetblue",
    "Fungi": "purple",
    "Mammalia": "darkred",
    "Arachnida": "red",
}

TREE_GENERA = (
    "Pinus ",          # Longleaf, Pond, and Loblolly Pines
    "Taxodium ",       # Bald Cypress
    "Quercus ",        # Live, Turkey, and Water Oaks
    "Chamaecyparis ",  # Atlantic White Cedar
    "Nyssa ",          # Swamp Tupelo / Blackgum
    "Liquidambar ",    # Sweetgum
    "Acer ",           # Red Maple
    "Magnolia ",       # Sweetbay Magnolia
    "Persea ",         # Redbay / Swamp Bay
)


# --- Get Duck Dbs Spatial Extension
@st.cache_resource
def get_db():
    # Download the spatial extension into the container's user cache on first boot
    with duckdb.connect(":memory:") as tmp:
        tmp.execute("INSTALL spatial;")

    con = duckdb.connect(str(DB_PATH), read_only=True)
    con.execute("LOAD spatial;")
    return con


# --- Cached Resources & Data Loaders ---

@st.cache_data
def load_vector_layers():
    con = get_db()
    def read_table(name):
        df = con.execute(f"SELECT * EXCLUDE (geom), ST_AsText(geom) AS wkt FROM {name};").df()
        gdf = gpd.GeoDataFrame(df.drop(columns=["wkt"]), geometry=gpd.GeoSeries.from_wkt(df["wkt"]), crs="EPSG:4326")
        return gdf

    return (
        read_table("forest_boundary"),
        read_table("usfs_trails"),
        read_table("rec_sites"),
        read_table("silv_reforestation"),
    )

@st.cache_data
def load_observations():
    con = get_db()
    return con.execute("""
        SELECT
            * EXCLUDE (geom),
            ST_X(geom) AS lng,
            ST_Y(geom) AS lat
        FROM observations;
    """).df()


@st.cache_data
def load_treemap_bounds():
    with open(TREEMAP_BOUNDS_PATH, encoding="utf-8") as f:
        return json.load(f)


#HOver glow feat
import json

@st.cache_data
def load_stand_hover_geojson(db_path: str) -> dict:
    con = duckdb.connect(db_path, read_only=True)
    con.execute("INSTALL spatial; LOAD spatial;")
    rows = con.execute("""
        SELECT
            s.stand_id,
            s.forest_type,
            s.acres,
            ROUND(st.mean_height_ft, 1) AS mean_height_ft,
            ROUND(st.mean_canopy_pct, 1) AS mean_canopy_pct,
            ST_AsGeoJSON(ST_SimplifyPreserveTopology(s.geom, 0.0001)) AS geojson
        FROM forest_stands s
        LEFT JOIN stand_structure st USING (stand_id)
        WHERE s.acres >= 1;
    """).fetchall()
    con.close()

    features = []
    for sid, ftype, acres, ht, cov, gj in rows:
        if not gj:
            continue
        features.append({
            "type": "Feature",
            "geometry": json.loads(gj),
            "properties": {
                "stand_id": sid,
                "forest_type": ftype,
                "acres": round(acres, 1),
                "height": f"{ht} ft" if ht is not None else "—",
                "canopy": f"{cov}%" if cov is not None else "—",
            },
        })
    return {"type": "FeatureCollection", "features": features}

con = get_db()
boundary_gdf, trails_gdf, rec_gdf, reforest_gdf = load_vector_layers()
obs_df = load_observations()
tree_bounds = load_treemap_bounds()


# --- Sidebar Controls ---
st.sidebar.header("Filter Observations")

all_taxa = sorted(obs_df["iconic_taxon"].dropna().unique().tolist())
selected_taxa = st.sidebar.multiselect(
    "Taxonomic Group",
    options=all_taxa,
    default=all_taxa,
)

forest_options = ["All Forest Types"] + sorted(obs_df["forest_type"].dropna().unique().tolist())
selected_forest = st.sidebar.selectbox("FIA Forest Habitat", options=forest_options)

trail_options = ["All Trails"] + sorted(obs_df["trail_name"].dropna().unique().tolist())
selected_trail = st.sidebar.selectbox("Nearest Trail Corridor", options=trail_options)

max_trail_dist = int(obs_df["dist_to_trail_m"].max()) if not obs_df.empty else 2000
dist_limit = st.sidebar.slider(
    "Max Distance from Trail (meters)",
    min_value=0,
    max_value=max(max_trail_dist, 100),
    value=min(500, max(max_trail_dist, 100)),
    step=25,
    help="Computed in EPSG:32119 (NAD83 / North Carolina meters).",
)

trees_only = st.sidebar.checkbox("Canopy Trees Only", value=False)
show_rec_sites = st.sidebar.checkbox("Show USFS Recreation Sites", value=True)
cluster_markers = st.sidebar.checkbox("Cluster Observation Markers", value=True)


# --- Apply Filters ---
filtered = obs_df[
    (obs_df["iconic_taxon"].isin(selected_taxa))
    & (obs_df["dist_to_trail_m"] <= dist_limit)
].copy()

if selected_forest != "All Forest Types":
    filtered = filtered[filtered["forest_type"] == selected_forest]

if selected_trail != "All Trails":
    filtered = filtered[filtered["trail_name"] == selected_trail]

if trees_only:
    filtered = filtered[filtered["scientific_name"].str.startswith(TREE_GENERA, na=False)]


# --- Header & KPI Metrics ---
st.title("Croatan National Forest — Biodiversity & Trail Explorer")
st.caption(
    "Authoritative USFS EDW boundaries, trails, and TreeMap forest zones joined with iNaturalist sightings in DuckDB."
)

col1, col2, col3, col4 = st.columns(4)
col1.metric("Filtered Sightings", f"{len(filtered):,}")
col2.metric("Unique Species", f"{filtered['scientific_name'].nunique():,}")
median_dist = f"{filtered['dist_to_trail_m'].median():.1f} m" if not filtered.empty else "—"
col3.metric("Median Dist. to Trail", median_dist)
top_habitat = filtered["forest_type"].mode()[0] if not filtered.empty else "—"
col4.metric("Top Forest Habitat", top_habitat)




def get_rec_site_style(row):
    """Map USFS recreation site names/types to distinct Folium FontAwesome icons."""
    # Combine all string fields on the row (name, marker activity, site type, etc.)
    text = " ".join(
        str(val).lower()
        for col, val in row.items()
        if col != "geometry" and val is not None
    )

    if any(k in text for k in ["boat", "ramp", "launch", "canoe", "kayak", "watercraft"]):
        return ("blue", "anchor", "Boat Ramp / Launch")
    if any(k in text for k in ["trailhead", "trail", "hiking", "horse"]):
        return ("orange", "map-signs", "Trailhead")
    if any(k in text for k in ["picnic", "day use"]):
        return ("green", "cutlery", "Picnic / Day-Use Site")
    if any(k in text for k in ["camp", "tent", "rv"]):
        return ("darkred", "fire", "Campground")
    if any(k in text for k in ["fish", "pier"]):
        return ("cadetblue", "fish", "Fishing Access")
    if any(k in text for k in ["overlook", "view", "observation", "wildlife", "interpretive"]):
        return ("purple", "binoculars", "Observation / Scenic Site")
    if any(k in text for k in ["hunt", "range", "target"]):
        return ("gray", "crosshairs", "Hunting / Range Access")

    return ("darkgreen", "tree", "Recreation Site")


# --- Build Folium Map ---
minx, miny, maxx, maxy = boundary_gdf.total_bounds
center_lat = (miny + maxy) / 2
center_lon = (minx + maxx) / 2


m = folium.Map(
    location=[34.9, -76.95],
    zoom_start=11,
    min_zoom=9,
    max_bounds=True,
    min_lat=34.55,
    max_lat=35.25,
    min_lon=-77.45,
    max_lon=-76.55,
    tiles=None,
    control_scale=True,
    prefer_canvas=True,
)
Fullscreen(position="topleft").add_to(m)

m.fit_bounds([[miny, minx], [maxy, maxx]])

folium.TileLayer(
    tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    attr="Esri",
    name="Satellite Imagery",
    max_native_zoom=17,
    max_zoom=17,
    show=True,
).add_to(m)

folium.TileLayer(
    tiles="https://services.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
    attr="Esri",
    name="Esri Light Gray Canvas",
    max_native_zoom=16,
    max_zoom=17,
    show=False,
).add_to(m)

folium.TileLayer(
    tiles="https://services.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}",
    attr="Esri",
    name="Esri Dark Gray Canvas",
    max_native_zoom=16,
    max_zoom=17,
    show=False,
).add_to(m)

# 1. TreeMap Forest Zones Raster Overlay
folium.raster_layers.ImageOverlay(
    image=str(TREEMAP_PNG_PATH),
    bounds=tree_bounds,
    opacity=0.45,
    name="TreeMap Forest Zones",
    interactive=False,
).add_to(m)



#1.25 Add height map overlay
CANOPY_PNG_PATH = PROCESSED_DIR / "canopy_height.png"

if CANOPY_PNG_PATH.exists():
    folium.raster_layers.ImageOverlay(
        image=str(CANOPY_PNG_PATH),
        bounds=tree_bounds,
        opacity=0.65,
        name="Canopy Stand Height (ft)",
        interactive=False,
        show=False,
    ).add_to(m)


#1.5 Add connectivity overlay
with open(NET_BOUNDS_PATH, encoding="utf-8") as f:
    net_bounds = json.load(f)

folium.raster_layers.ImageOverlay(
    image=str(NET_PNG_PATH),
    bounds=net_bounds,
    opacity=0.85,
    name="Habitat Connectivity Web (300m)",
    interactive=False,
    show=False,
).add_to(m)



# 2. Forest Proclamation Boundary
folium.GeoJson(
    boundary_gdf,
    name="Croatan Forest Boundary",
    style_function=lambda _: {
        "color": "#ff0000",
        "weight": 2.5,
        "fillColor": "#2d6a4f",
        "fillOpacity": 0.05,
    },
    show=False,
).add_to(m)

# 3. USFS Reforestation Stands
if not reforest_gdf.empty:
    tooltip_cols = [
        c for c in ["activity_name", "activity", "fy_compl", "gis_acres"]
        if c in reforest_gdf.columns
    ]
    folium.GeoJson(
        reforest_gdf[tooltip_cols + ["geometry"]],
        name="USFS Reforestation Stands",
        style_function=lambda _: {
            "color": "#65a30d",
            "weight": 2.0,
            "fillColor": "#84cc16",
            "fillOpacity": 0.35,
        },
        tooltip=folium.GeoJsonTooltip(fields=tooltip_cols) if tooltip_cols else None,
    ).add_to(m)


# 4. USFS Trails
def trail_style(feature):
    name = (feature.get("properties") or {}).get("trail_name")
    is_selected = selected_trail != "All Trails" and name == selected_trail
    return {
        "color": "#d97706" if is_selected else "#9c6644",
        "weight": 4.5 if is_selected else 2.5,
        "opacity": 0.95,
    }


folium.GeoJson(
    trails_gdf[["trail_name", "geometry"]],
    name="USFS Trails",
    style_function=trail_style,
    tooltip=folium.GeoJsonTooltip(fields=["trail_name"], aliases=["Trail:"]),
).add_to(m)

# 5. USFS Recreation Sites
if show_rec_sites and not rec_gdf.empty:
    rec_layer = folium.FeatureGroup(name="USFS Recreation Sites")
    rec_name_col = next(
        (c for c in ["sitename", "name", "recareaname"] if c in rec_gdf.columns),
        rec_gdf.columns[0],
    )
    rec_type_col = "sitetype" if "sitetype" in rec_gdf.columns else None

    rec_group = folium.FeatureGroup(name="Recreation Sites & Trailheads", show=True)

    for _, row in rec_gdf.iterrows():
        if row.geometry is None or row.geometry.is_empty:
            continue

        color, icon_name, category = get_rec_site_style(row)
        site_name = (
            row.get("RECAREANAME")
            or row.get("SITE_NAME")
            or row.get("name")
            or "USFS Recreation Site"
        )

        # Use representative_point() in case any rec site is stored as a small polygon
        pt = row.geometry.representative_point()

        folium.Marker(
            location=[pt.y, pt.x],
            popup=folium.Popup(f"<b>{site_name}</b><br><i>{category}</i>", max_width=240),
            tooltip=f"{site_name} ({category})",
            icon=folium.Icon(color=color, icon=icon_name, prefix="fa"),
        ).add_to(rec_group)

    rec_group.add_to(m)
# 6. iNaturalist Sightings
obs_target = (
    MarkerCluster(name="iNaturalist Observations").add_to(m)
    if cluster_markers
    else folium.FeatureGroup(name="iNaturalist Observations").add_to(m)
)

for _, row in filtered.iterrows():
    color = TAXON_COLORS.get(row["iconic_taxon"], "gray")
    photo_html = (
        f'<img src="{row["photo_url"]}" style="width:160px;border-radius:4px;margin-top:6px;"><br>'
        if pd.notna(row.get("photo_url"))
        else ""
    )
    link_html = (
        f'<a href="{row["uri"]}" target="_blank">View on iNaturalist</a>'
        if pd.notna(row.get("uri"))
        else ""
    )
    popup_html = f"""
    <div style="font-family:sans-serif;font-size:12px;min-width:170px;">
        <b>{row['common_name']}</b><br>
        <i>{row['scientific_name']}</i><br>
        <b>Group:</b> {row['iconic_taxon']}<br>
        <b>Habitat:</b> {row['forest_type']}<br>
        <b>Nearest Trail:</b> {row['trail_name']} ({row['dist_to_trail_m']} m)<br>
        <b>Date:</b> {row['observed_on']}<br>
        {photo_html}
        {link_html}
    </div>
    """
    folium.CircleMarker(
        location=[row["lat"], row["lng"]],
        radius=5,
        color=color,
        fill=True,
        fill_color=color,
        fill_opacity=0.8,
        popup=folium.Popup(popup_html, max_width=220),
        tooltip=f"{row['common_name']} ({row['forest_type']})",
    ).add_to(obs_target)

#SHow map labels water, county, etc
tables = {r[0] for r in con.execute("SHOW TABLES;").fetchall()}

# 1. Towns & Highways Reference Labels (Esri Transparent Reference Overlays — No API Key)

# Create a pane above ImageOverlays (400) and below Markers (600)
folium.map.CustomPane("reference_labels", z_index=450, pointer_events=False).add_to(m)

CROATAN_TILE_BOUNDS = [[34.70, -77.30], [35.10, -76.70]]

folium.TileLayer(
    tiles="https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}",
    attr="Esri",
    name="Towns & Place Labels",
    overlay=True,
    control=True,
    pane="reference_labels",
    bounds=CROATAN_TILE_BOUNDS,
    max_native_zoom=17,
    max_zoom=17,
    show=False,
).add_to(m)

folium.TileLayer(
    tiles="https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Transportation/MapServer/tile/{z}/{y}/{x}",
    attr="Esri",
    name="Highways & Roads",
    overlay=True,
    control=True,
    pane="reference_labels",
    bounds=CROATAN_TILE_BOUNDS,
    max_native_zoom=17,
    max_zoom=17,
    show=False,
).add_to(m)


# 2. County Borders (Craven, Carteret, Jones)
if "county_borders" in tables:
    county_df = con.execute("SELECT NAME, ST_AsText(geom) AS wkt FROM county_borders;").df()
    county_gdf = gpd.GeoDataFrame(
        county_df[["NAME"]],
        geometry=gpd.GeoSeries.from_wkt(county_df["wkt"]),
        crs="EPSG:4326",
    )
    folium.GeoJson(
        county_gdf,
        name="County Borders",
        style_function=lambda _: {
            "fillColor": "none",
            "color": "#f8fafc",
            "weight": 1.6,
            "dashArray": "6, 4",
            "opacity": 0.75,
        },
        show=False,
        tooltip=folium.GeoJsonTooltip(fields=["NAME"], aliases=["County:"]),
    ).add_to(m)

# 3. USFS Designated Wilderness Areas
if "wilderness_areas" in tables:
    wild_group = folium.FeatureGroup(name="USFS Wilderness Areas", show=True)
    wild_df = con.execute(
        "SELECT WILDERNESSNAME, GIS_ACRES, label_lat, label_lng, ST_AsText(geom) AS wkt FROM wilderness_areas;"
    ).df()
    wild_gdf = gpd.GeoDataFrame(
        wild_df.drop(columns=["wkt"]),
        geometry=gpd.GeoSeries.from_wkt(wild_df["wkt"]),
        crs="EPSG:4326",
    )
    folium.GeoJson(
        wild_gdf,
        style_function=lambda _: {
            "fillColor": "#15803d",
            "fillOpacity": 0.14,
            "color": "#4ade80",
            "weight": 1.8,
        },
        tooltip=folium.GeoJsonTooltip(
            fields=["WILDERNESSNAME", "GIS_ACRES"],
            aliases=["Wilderness:", "USFS Acres:"],
        ),
        show=False,
    ).add_to(wild_group)

    for _, row in wild_df.iterrows():
        short_name = row["WILDERNESSNAME"].replace(" Wilderness", "").upper()
        html = f"""
        <div style="
            font-size: 10px;
            font-weight: 800;
            letter-spacing: 0.08em;
            color: #bbf7d0;
            text-align: center;
            white-space: nowrap;
            transform: translate(-50%, -50%);
            pointer-events: none;
            text-shadow: 0 1px 3px rgba(0,0,0,0.95);
        ">{short_name}<br>WILDERNESS</div>
        """
        folium.Marker(
            location=[row["label_lat"], row["label_lng"]],
            icon=folium.DivIcon(html=html, icon_size=(0, 0), icon_anchor=(0, 0)),
        ).add_to(wild_group)

    wild_group.add_to(m)

# 4. USGS NHD Water Body Labels
if "water_labels" in tables:
    water_group = folium.FeatureGroup(name="Water Body Labels", show=True)
    water_df = con.execute("SELECT name, area_sqkm, lat, lng FROM water_labels;").df()

    for _, row in water_df.iterrows():
        font_px = 13 if row["area_sqkm"] >= 1.5 else 11
        html = f"""
        <div style="
            font-size: {font_px}px;
            font-weight: 700;
            font-style: italic;
            color: #1d4ed8;
            white-space: nowrap;
            transform: translate(-50%, -50%);
            pointer-events: none;
            text-shadow:
                -1px -1px 0 rgba(255,255,255,0.9),
                 1px -1px 0 rgba(255,255,255,0.9),
                -1px  1px 0 rgba(255,255,255,0.9),
                 1px  1px 0 rgba(255,255,255,0.9);
        ">{row['name']}</div>
        """
        folium.Marker(
            location=[row["lat"], row["lng"]],
            icon=folium.DivIcon(html=html, icon_size=(0, 0), icon_anchor=(0, 0)),
        ).add_to(water_group)

    water_group.add_to(m)

#Hover glow features
stand_geojson = load_stand_hover_geojson(str(DB_PATH))

folium.GeoJson(
    stand_geojson,
    name="Stand Hover Outlines",
    style_function=lambda _: {
        "color": "#ffffff",
        "weight": 0.4,
        "opacity": 0.25,
        "fillColor": "#000000",
        "fillOpacity": 0.0,
    },
    highlight_function=lambda _: {
        "color": "#00f5d4",
        "weight": 3,
        "opacity": 1.0,
        "fillColor": "#00f5d4",
        "fillOpacity": 0.16,
    },
    tooltip=folium.GeoJsonTooltip(
        fields=["forest_type", "acres", "height", "canopy"],
        aliases=["Forest Type:", "Area (ac):", "Mean Height:", "Canopy Cover:"],
        sticky=False,
    ),
    show=True,
).add_to(m)

folium.LayerControl().add_to(m)

map_data = st_folium(
    m,
    use_container_width=True,
    height=700,
    returned_objects=["last_clicked"],
)

# --- Sidebar Click Inspection (DuckDB R-Tree Lookup) ---
if map_data and map_data.get("last_clicked"):
    lat = map_data["last_clicked"]["lat"]
    lng = map_data["last_clicked"]["lng"]

    # in
    match = con.execute("""
        SELECT
            s.forest_type,
            s.fia_code,
            s.acres,
            COALESCE(c.connections, 0) AS connections,
            COALESCE(c.corridor_size, 1) AS corridor_size,
            st.mean_height_ft,
            st.mean_canopy_pct
        FROM forest_stands s
        LEFT JOIN stand_connectivity c USING (stand_id)
        LEFT JOIN stand_structure st USING (stand_id)
        WHERE ST_Contains(s.geom, ST_Point(?, ?))
        LIMIT 1;
    """, [lng, lat]).fetchone()

    if match:
        ftype, code, acres, conns, csize, ht_ft, cov_pct = match
        ht_str = f"{ht_ft:.1f} ft" if ht_ft is not None else "—"
        cov_str = f"{cov_pct:.1f}%" if cov_pct is not None else "—"
        st.sidebar.success(
            f"**Forest Type:** {ftype} (FIA {code})\n\n"
            f"- **Stand Area:** {acres:,} acres\n"
            f"- **Mean Stand Height:** {ht_str}\n"
            f"- **Mean Canopy Cover:** {cov_str}\n"
            f"- **Direct Links (≤300m):** {conns} stands\n"
            f"- **Connected Corridor:** {csize} stands\n"
            f"- **Coords:** `{lat:.5f}, {lng:.5f}`"
        )
    #in-end
    else:
        st.sidebar.info(f"Open water / non-forested area (`{lat:.5f}, {lng:.5f}`)")


# --- Analytical Breakdown ---
left_col, right_col = st.columns(2)

with left_col:
    st.subheader("Sightings by Forest Habitat")
    if not filtered.empty:
        st.bar_chart(filtered["forest_type"].value_counts().head(10))

with right_col:
    st.subheader("Sightings by Taxonomic Group")
    if not filtered.empty:
        st.bar_chart(filtered["iconic_taxon"].value_counts())

st.subheader("Filtered Observation Records")
display_cols = [
    "observed_on",
    "common_name",
    "scientific_name",
    "iconic_taxon",
    "forest_type",
    "trail_name",
    "dist_to_trail_m",
]
st.dataframe(
    filtered[display_cols].sort_values(by="observed_on", ascending=False),
    use_container_width=True,
    hide_index=True,
)
