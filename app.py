from pathlib import Path
import folium
from folium.plugins import MarkerCluster
import geopandas as gpd
import pandas as pd
import streamlit as st
from streamlit_folium import st_folium
import json

PROJECT_ROOT = Path(__file__).resolve().parent
GPKG_PATH = PROJECT_ROOT / "data" / "raw" / "croatan_clean.gpkg"
PARQUET_PATH = PROJECT_ROOT / "data" / "processed" / "croatan_obs.parquet"

st.set_page_config(
    page_title="Croatan National Forest Biodiversity Explorer",
    layout="wide",
)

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

FIA_FOREST_TYPES = {
    141: ("Longleaf Pine", "#e69f00"),
    161: ("Loblolly Pine", "#56b4e9"),
    166: ("Pond Pine (Pocosin)", "#009e73"),
    403: ("Longleaf Pine / Oak", "#f0e442"),
    406: ("Loblolly Pine / Hardwood", "#cc79a7"),
    606: ("Atlantic White-Cedar", "#66c2a5"),
    607: ("Baldcypress / Water Tupelo", "#0072b2"),
    608: ("Sweetbay / Swamp Tupelo / Red Maple", "#2b5c8f"),
}


@st.cache_data
def load_spatial_data():
    boundary = gpd.read_file(GPKG_PATH, layer="forest_boundary").to_crs(epsg=4326)
    trails = gpd.read_file(GPKG_PATH, layer="usfs_trails").to_crs(epsg=4326)
    rec_sites = gpd.read_file(GPKG_PATH, layer="rec_sites").to_crs(epsg=4326)
    obs = gpd.read_parquet(PARQUET_PATH).to_crs(epsg=4326)
    #Added
    reforest = gpd.read_file(GPKG_PATH, layer="silv_reforestation").to_crs(epsg=32119)
    reforest["geometry"] = reforest.geometry.simplify(tolerance=5.0)
    reforest = reforest.to_crs(epsg=4326)
    return boundary, trails, rec_sites, obs, reforest

boundary_gdf, trails_gdf, rec_gdf, obs_gdf, reforest_gdf = load_spatial_data()
# --- Sidebar Controls ---
st.sidebar.header("Filter Observations")

all_taxa = sorted(obs_gdf["iconic_taxon"].dropna().unique().tolist())
selected_taxa = st.sidebar.multiselect(
    "Taxonomic Group",
    options=all_taxa,
    default=all_taxa,
)

trail_options = ["All Trails"] + sorted(obs_gdf["trail_name"].dropna().unique().tolist())
selected_trail = st.sidebar.selectbox("Nearest Trail Corridor", options=trail_options)

max_trail_dist = int(obs_gdf["dist_to_trail_m"].max()) if not obs_gdf.empty else 2000
dist_limit = st.sidebar.slider(
    "Max Distance from Trail (meters)",
    min_value=0,
    max_value=max(max_trail_dist, 100),
    value=min(500, max(max_trail_dist, 100)),
    step=25,
    help="Computed in EPSG:32119 (NAD83 / North Carolina meters).",
)

show_rec_sites = st.sidebar.checkbox("Show USFS Recreation Sites", value=True)
cluster_markers = st.sidebar.checkbox("Cluster Observation Markers", value=True)

# --- Apply Filters ---
filtered = obs_gdf[
    (obs_gdf["iconic_taxon"].isin(selected_taxa))
    & (obs_gdf["dist_to_trail_m"] <= dist_limit)
].copy()

if selected_trail != "All Trails":
    filtered = filtered[filtered["trail_name"] == selected_trail]

#Tree
trees_only = st.sidebar.checkbox("Canopy Trees Only", value=False)

if trees_only:
    filtered = filtered[
        filtered["scientific_name"].str.startswith(TREE_GENERA, na=False)
    ]

#Tree

# --- Header & KPI Metrics ---
st.title("Croatan National Forest — Biodiversity & Trail Explorer")
st.caption(
    "Authoritative USFS EDW boundaries, trails, and recreation sites joined with research-grade iNaturalist sightings."
)

col1, col2, col3, col4 = st.columns(4)
col1.metric("Filtered Sightings", f"{len(filtered):,}")
col2.metric("Unique Species", f"{filtered['scientific_name'].nunique():,}")
median_dist = f"{filtered['dist_to_trail_m'].median():.1f} m" if not filtered.empty else "—"
col3.metric("Median Dist. to Trail", median_dist)
top_trail = filtered["trail_name"].mode()[0] if not filtered.empty else "—"
col4.metric("Top Trail in View", top_trail)

# --- Build Folium Map ---
minx, miny, maxx, maxy = boundary_gdf.total_bounds
center_lat = (miny + maxy) / 2
center_lon = (minx + maxx) / 2

# Initialize map with no default tiles so we control exact layer order and zoom caps
m = folium.Map(
    location=[center_lat, center_lon],
    zoom_start=11,
    max_zoom=17,
    tiles=None,
)
m.fit_bounds([[miny, minx], [maxy, maxx]])

# Secondary optional basemaps first (inactive by default)
folium.TileLayer(
    tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    attr="Esri",
    name="Satellite Imagery",
    max_native_zoom=17,
    max_zoom=17,
    show=False,
).add_to(m)

# Add CartoDB positron LAST so it is the active default on load
folium.TileLayer(
    tiles="CartoDB positron",
    name="CartoDB Positron (Light)",
    max_zoom=17,
    show=True,
).add_to(m)

# 1. Forest Proclamation Boundary
folium.GeoJson(
    boundary_gdf,
    name="Croatan Forest Boundary",
    style_function=lambda _: {
        "color": "#1b4332",
        "weight": 2.5,
        "fillColor": "#2d6a4f",
        "fillOpacity": 0.05,
    },
).add_to(m)

# 2. USFS Trails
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

# reforest_Boundaries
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

# 3. USFS Recreation Sites
if show_rec_sites and not rec_gdf.empty:
    rec_layer = folium.FeatureGroup(name="USFS Recreation Sites")
    rec_name_col = next(
        (c for c in ["sitename", "name", "recareaname"] if c in rec_gdf.columns),
        rec_gdf.columns[0],
    )
    rec_type_col = "sitetype" if "sitetype" in rec_gdf.columns else None

    for _, row in rec_gdf.iterrows():
        if row.geometry is None:
            continue
        site_label = str(row.get(rec_name_col, "USFS Site"))
        site_type = str(row.get(rec_type_col, "Recreation Site")) if rec_type_col else "Recreation Site"
        folium.Marker(
            location=[row.geometry.y, row.geometry.x],
            tooltip=f"{site_label} ({site_type})",
            icon=folium.Icon(color="darkblue", icon="tree-conifer", prefix="glyphicon"),
        ).add_to(rec_layer)
    rec_layer.add_to(m)

# 4. iNaturalist Sightings
obs_target = MarkerCluster(name="iNaturalist Observations").add_to(m) if cluster_markers else folium.FeatureGroup(name="iNaturalist Observations").add_to(m)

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
        <b>Nearest Trail:</b> {row['trail_name']} ({row['dist_to_trail_m']} m)<br>
        <b>Nearest Rec Site:</b> {row['nearest_rec_site']} ({row['dist_to_rec_site_m']} m)<br>
        <b>Date:</b> {row['observed_on']}<br>
        {photo_html}
        {link_html}
    </div>
    """
    folium.CircleMarker(
        location=[row.geometry.y, row.geometry.x],
        radius=5,
        color=color,
        fill=True,
        fill_color=color,
        fill_opacity=0.8,
        popup=folium.Popup(popup_html, max_width=220),
        tooltip=f"{row['common_name']} ({row['dist_to_trail_m']} m from {row['trail_name']})",
    ).add_to(obs_target)

# tree_map_zones
with open("data/processed/treemap_bounds.json") as f:
    tree_bounds = json.load(f)


folium.raster_layers.ImageOverlay(
    image="data/processed/treemap_zones.png",
    bounds=tree_bounds,
    opacity=0.45,
    name="TreeMap Forest Zones",
    interactive=False,
).add_to(m)


import geopandas as gpd
from shapely.geometry import Point

@st.cache_data
def load_zone_lookup():
    # Uses the dissolved GeoJSON or GeoPackage layer in EPSG:4326 for instant point-in-polygon math
    return gpd.read_file("data/processed/treemap_zones_web.geojson")[["DN", "forest_type", "geometry"]]

zone_lookup = load_zone_lookup()

# 1. All map layers and filters added above this line
folium.LayerControl().add_to(m)

# 2. Single st_folium call fitted to the column width
map_data = st_folium(
    m,
    use_container_width=True,
    height=700,
    returned_objects=["last_clicked"],
)

# 3. Click lookup for the sidebar
if map_data and map_data.get("last_clicked"):
    lat = map_data["last_clicked"]["lat"]
    lng = map_data["last_clicked"]["lng"]
    match = zone_lookup[zone_lookup.contains(Point(lng, lat))]
    if not match.empty:
        row = match.iloc[0]
        st.sidebar.success(f"**Forest Type:** {row['forest_type']} (FIA {row['DN']})\n\nCoords: `{lat:.5f}, {lng:.5f}`")
    else:
        st.sidebar.info(f"Open water / non-forested area (`{lat:.5f}, {lng:.5f}`)")


# ... keep LayerControl() right before st_folium ...
#folium.LayerControl().add_to(m)

# Stop Streamlit from rerunning when you pan or zoom
#st_folium(m, width=1200, height=700, returned_objects=[])

#folium.LayerControl(collapsed=False).add_to(m)
#st_folium(m, width=None, height=560, returned_objects=[])


# --- Analytical Breakdown ---
left_col, right_col = st.columns(2)

with left_col:
    st.subheader("Sightings by Trail Corridor")
    if not filtered.empty:
        trail_counts = filtered["trail_name"].value_counts().head(10)
        st.bar_chart(trail_counts)

with right_col:
    st.subheader("Sightings by Taxonomic Group")
    if not filtered.empty:
        taxon_counts = filtered["iconic_taxon"].value_counts()
        st.bar_chart(taxon_counts)

st.subheader("Filtered Observation Records")
display_cols = [
    "observed_on",
    "common_name",
    "scientific_name",
    "iconic_taxon",
    "trail_name",
    "dist_to_trail_m",
    "nearest_rec_site",
    "dist_to_rec_site_m",
]
st.dataframe(
    filtered[display_cols].sort_values(by="observed_on", ascending=False),
    use_container_width=True,
    hide_index=True,
)


