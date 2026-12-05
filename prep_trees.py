import geopandas as gpd
import matplotlib.pyplot as plt
import json
from pyproj import Transformer

FIA_FOREST_TYPES = {
    # Southern Yellow Pines & Cedar (100s)
    141: ("Longleaf Pine", "#e69f00"),
    142: ("Slash Pine", "#d55e00"),
    161: ("Loblolly Pine", "#56b4e9"),
    162: ("Shortleaf Pine", "#729ece"),
    163: ("Virginia Pine", "#8da0cb"),
    164: ("Sand Pine", "#f4a582"),
    166: ("Pond Pine (Pocosin)", "#009e73"),
    167: ("Pitch Pine", "#66c2a5"),
    168: ("Spruce Pine", "#41ae76"),
    171: ("Eastern Redcedar", "#8c6d31"),
    181: ("Eastern Redcedar", "#8c6d31"),

    # Oak / Pine Mixes (400s)
    402: ("Eastern Redcedar / Hardwood", "#b2df8a"),
    403: ("Longleaf Pine / Oak", "#f0e442"),
    404: ("Shortleaf Pine / Oak", "#fed976"),
    405: ("Virginia Pine / Southern Red Oak", "#feb24c"),
    406: ("Loblolly Pine / Hardwood", "#cc79a7"),
    407: ("Slash Pine / Hardwood", "#df65b0"),
    409: ("Other Pine / Hardwood", "#c994c7"),

    # Upland Oak / Hickory (500s)
    501: ("Post Oak / Blackjack Oak", "#d95f02"),
    503: ("White Oak / Red Oak / Hickory", "#a6761d"),
    504: ("White Oak", "#bf812d"),
    505: ("Northern Red Oak", "#8c510a"),
    506: ("Yellow-Poplar / White Oak / N. Red Oak", "#dfc27d"),
    507: ("Sassafras / Persimmon", "#f6e8c3"),
    508: ("Sweetgum / Yellow-Poplar", "#e78ac3"),
    510: ("Scarlet Oak", "#b35806"),
    511: ("Yellow-Poplar", "#e08214"),
    514: ("Southern Scrub Oak", "#fdb863"),
    519: ("Red Maple / Oak", "#de77ae"),
    520: ("Mixed Upland Hardwoods", "#c51b7d"),

    # Bottomland Oak / Gum / Cypress Swamps (600s)
    601: ("Swamp Chestnut Oak / Cherrybark Oak", "#35978f"),
    602: ("Sweetgum / Nuttall Oak / Willow Oak", "#4393c3"),
    605: ("Overcup Oak / Water Hickory", "#2166ac"),
    606: ("Atlantic White-Cedar", "#1b7837"),
    607: ("Baldcypress / Water Tupelo", "#0072b2"),
    608: ("Sweetbay / Swamp Tupelo / Red Maple", "#2b5c8f"),
    609: ("Baldcypress / Pondcypress", "#053061"),

    # Lowland Elm / Ash / Cottonwood (700s)
    701: ("Black Ash / American Elm / Red Maple", "#5aae61"),
    702: ("River Birch / Sycamore", "#7fbc41"),
    703: ("Cottonwood", "#a6dba0"),
    704: ("Willow", "#b8e186"),
    705: ("Sycamore / Pecan / American Elm", "#80cdc1"),
    706: ("Sugarberry / Hackberry / Elm / Green Ash", "#92c5de"),
    708: ("Red Maple / Lowland", "#4d9221"),

    # Exotic / Nonstocked (900s)
    995: ("Other Exotic Hardwoods", "#bababa"),
    999: ("Nonstocked / Recent Clearcut", "#636363"),
}
# 1. Load your exported QGIS layer
zones = gpd.read_file("data/raw/croatan_clean.gpkg", layer="tree_map_zones").to_crs(epsg=32119)

dn_col = next(c for c in zones.columns if c.lower() in ("dn", "fldtypcd", "value"))
zones = zones[[dn_col, "geometry"]].dropna(subset=[dn_col]).copy()
zones["DN"] = zones[dn_col].astype(int)
zones = zones[zones["DN"] > 0]

# 2. Sweep away tiny 1-3 pixel crumbs (< 3,000 sq meters) and fix pixel corners
zones["geometry"] = zones.geometry.make_valid()
zones = zones.explode(index_parts=False)
zones = zones[zones.geometry.area >= 3000]

# 3. Merge matching tree types into big shapes and smooth jagged edges
zones = zones.dissolve(by="DN", as_index=False)
zones["geometry"] = zones.geometry.simplify(tolerance=35.0, preserve_topology=True)
zones = zones[~zones.geometry.is_empty].to_crs(epsg=4326)
zones["geometry"] = zones.geometry.set_precision(grid_size=0.00001)

# 4. Add readable names and colors
zones["forest_type"] = zones["DN"].map(
    lambda c: FIA_FOREST_TYPES.get(c, (f"Other FIA Type ({c})", "#999999"))[0]
)
zones["fill_color"] = zones["DN"].map(
    lambda c: FIA_FOREST_TYPES.get(c, (f"Other FIA Type ({c})", "#999999"))[1]
)

# 5. Save the lightweight file for app.py
out_path = "data/processed/treemap_zones_web.geojson"
zones[["DN", "forest_type", "fill_color", "geometry"]].to_file(out_path, driver="GeoJSON")
print(f"Done! Saved {len(zones)} smooth forest layers to {out_path}")


# 1. Project to Web Mercator (EPSG:3857) so the PNG matches Leaflet's map tiles
zones_merc = zones.to_crs(epsg=3857)
minx, miny, maxx, maxy = zones_merc.total_bounds

# 2. Match the figure's aspect ratio to the exact bounding box (no letterboxing)
width_in = 12.0
height_in = width_in * ((maxy - miny) / (maxx - minx))

fig = plt.figure(figsize=(width_in, height_in), dpi=300)
ax = fig.add_axes([0, 0, 1, 1])  # Fill 100% of the canvas edge-to-edge
zones_merc.plot(ax=ax, color=zones_merc["fill_color"], edgecolor="none", antialiased=False)
ax.set_xlim(minx, maxx)
ax.set_ylim(miny, maxy)
ax.set_axis_off()

fig.savefig("data/processed/treemap_zones.png", transparent=True, dpi=300)
plt.close(fig)

# 3. Convert the exact same Mercator corner box to lat/lon for Folium
transformer = Transformer.from_crs("EPSG:3857", "EPSG:4326", always_xy=True)
west, south = transformer.transform(minx, miny)
east, north = transformer.transform(maxx, maxy)

with open("data/processed/treemap_bounds.json", "w") as f:
    json.dump([[south, west], [north, east]], f)

print("Baked Web Mercator PNG and updated bounds!")
