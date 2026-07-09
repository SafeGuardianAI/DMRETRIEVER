"""
sar_flood_mapping_geemap.py

geemap port of the UN-SPIDER (December 2019) SAR change-detection flood-mapping
workflow. Designed for Jupyter / Colab. Pairs the Earth Engine Python API with
geemap (ipyleaflet) for the interactive map and ipywidgets for the result
panel.

The logic is identical to the original Code Editor script in
`sar_flood_mapping.js`:

  1. Filter Sentinel-1 GRD by polarization / pass / AOI.
  2. Mosaic before- and after-flood collections.
  3. 50 m focal-mean speckle smoothing.
  4. Change detection: after / before > threshold (default 1.25).
  5. Refinements: JRC GSW seasonality mask, connected-pixel cleanup,
     HydroSHEDS slope mask.
  6. Damage stats: flood area, exposed population (GHSL), affected
     cropland & urban (MODIS LC).
  7. Map layers, categorical legend, exposed-population colourbar,
     HTML result panel.
  8. Drive exports (raster + vector + exposed-pop raster).

Usage (Jupyter / Colab):

    %run sar_flood_mapping_geemap.py

The variable `Map` at module scope is the geemap.Map instance — display it as
the last expression in a notebook cell.

Setup once:

    pip install earthengine-api geemap ipywidgets ipyleaflet
    earthengine authenticate

Original credit: UN-SPIDER, December 2019.
"""

from __future__ import annotations

import ee
import geemap
import ipywidgets as widgets
from ipyleaflet import WidgetControl

# ============================================================================
# USER CONFIG
# ============================================================================

# Default: Beira, Mozambique (March 2019 cyclone). Replace for your AOI.
GEOMETRY = ee.Geometry.Polygon([[
    [35.53377589953368, -19.6674648789114],
    [34.50106105578368, -18.952058786515526],
    [33.63314113390868, -19.87423907259203],
    [34.74825343859618, -20.61123742951084],
]])

# Bangladesh 2025 monsoon NE+SE example (uncomment to use):
# GEOMETRY = ee.Geometry.Polygon([[
#     [89.50, 25.20], [92.70, 25.20], [92.70, 21.00],
#     [89.50, 21.00], [89.50, 25.20],
# ]])

# Date windows
BEFORE_START = "2025-06-01"
BEFORE_END = "2025-06-10"
AFTER_START = "2025-09-10"
AFTER_END = "2025-09-23"

# SAR parameters
POLARIZATION = "VH"             # 'VH' typical for flood; 'VV' fallback
PASS_DIRECTION = "DESCENDING"   # or 'ASCENDING'
DIFFERENCE_THRESHOLD = 1.25
# RELATIVE_ORBIT = 79

# ============================================================================
# INIT
# ============================================================================

try:
    ee.Initialize()
except Exception:
    ee.Authenticate()
    ee.Initialize()

aoi = GEOMETRY  # ee.Geometry; works as both clip target and reduceRegion geo

# ============================================================================
# DATA SELECTION & PREPROCESSING
# ============================================================================

collection = (
    ee.ImageCollection("COPERNICUS/S1_GRD")
    .filter(ee.Filter.eq("instrumentMode", "IW"))
    .filter(ee.Filter.listContains("transmitterReceiverPolarisation",
                                    POLARIZATION))
    .filter(ee.Filter.eq("orbitProperties_pass", PASS_DIRECTION))
    .filter(ee.Filter.eq("resolution_meters", 10))
    # .filter(ee.Filter.eq("relativeOrbitNumber_start", RELATIVE_ORBIT))
    .filterBounds(aoi)
    .select(POLARIZATION)
)

before_collection = collection.filterDate(BEFORE_START, BEFORE_END)
after_collection = collection.filterDate(AFTER_START, AFTER_END)


def date_range(imgcol: ee.ImageCollection) -> ee.String:
    """Return a 'from YYYY-MM-DD to YYYY-MM-DD' description for an image collection."""
    rng = imgcol.reduceColumns(ee.Reducer.minMax(), ["system:time_start"])
    return (
        ee.String("from ")
        .cat(ee.Date(rng.get("min")).format("YYYY-MM-dd"))
        .cat(" to ")
        .cat(ee.Date(rng.get("max")).format("YYYY-MM-dd"))
    )


print(
    f"Tiles selected: Before Flood ({before_collection.size().getInfo()}) "
    f"{date_range(before_collection).getInfo()}"
)
print(
    f"Tiles selected: After Flood ({after_collection.size().getInfo()}) "
    f"{date_range(after_collection).getInfo()}"
)

# Mosaic + clip
before = before_collection.mosaic().clip(aoi)
after = after_collection.mosaic().clip(aoi)

# Speckle smoothing
SMOOTHING_RADIUS = 50
before_filtered = before.focal_mean(SMOOTHING_RADIUS, "circle", "meters")
after_filtered = after.focal_mean(SMOOTHING_RADIUS, "circle", "meters")

# ============================================================================
# FLOOD EXTENT CALCULATION
# ============================================================================

difference = after_filtered.divide(before_filtered)
difference_binary = difference.gt(DIFFERENCE_THRESHOLD)

# Mask permanent / seasonal water (>= 10 mo/yr) using JRC GSW seasonality
swater = ee.Image("JRC/GSW1_0/GlobalSurfaceWater").select("seasonality")
swater_mask = swater.gte(10).updateMask(swater.gte(10))

flooded_mask = difference_binary.where(swater_mask, 0)
flooded = flooded_mask.updateMask(flooded_mask)

# Drop small connected components
connections = flooded.connectedPixelCount()
flooded = flooded.updateMask(connections.gte(8))

# Mask steep terrain via HydroSHEDS DEM
DEM = ee.Image("WWF/HydroSHEDS/03VFDEM")
terrain = ee.Algorithms.Terrain(DEM)
slope = terrain.select("slope")
flooded = flooded.updateMask(slope.lt(5))

# ============================================================================
# AREA + DAMAGE STATISTICS
# ============================================================================

# Flood area (ha)
flood_pixelarea = flooded.select(POLARIZATION).multiply(ee.Image.pixelArea())
flood_stats = flood_pixelarea.reduceRegion(
    reducer=ee.Reducer.sum(),
    geometry=aoi,
    scale=10,
    bestEffort=True,
)
flood_area_ha = flood_stats.getNumber(POLARIZATION).divide(10000).round()

# Exposed population (JRC GHSL 2015, 250 m)
population_count = ee.Image("JRC/GHSL/P2016/POP_GPW_GLOBE_V1/2015").clip(aoi)
GHSLprojection = population_count.projection()
flooded_res1 = flooded.reproject(crs=GHSLprojection)
population_exposed = (
    population_count.updateMask(flooded_res1).updateMask(population_count)
)
pop_stats = population_exposed.reduceRegion(
    reducer=ee.Reducer.sum(),
    geometry=aoi,
    scale=250,
    maxPixels=int(1e9),
)
number_pp_exposed = pop_stats.getNumber("population_count").round()

# Affected cropland & urban via MODIS MCD12Q1 LC_Type1
LC = (
    ee.ImageCollection("MODIS/006/MCD12Q1")
    .filterDate("2014-01-01", AFTER_END)
    .sort("system:index", False)
    .select("LC_Type1")
    .first()
    .clip(aoi)
)

# Note: in Python, `or` is a keyword — use `.Or()` (capital O) on ee.Image.
cropmask = LC.eq(12).Or(LC.eq(14))
cropland = LC.updateMask(cropmask)

MODISprojection = LC.projection()
flooded_res = flooded.reproject(crs=MODISprojection)

cropland_affected = flooded_res.updateMask(cropland)
crop_pixelarea = cropland_affected.multiply(ee.Image.pixelArea())
crop_stats = crop_pixelarea.reduceRegion(
    reducer=ee.Reducer.sum(),
    geometry=aoi,
    scale=500,
    maxPixels=int(1e9),
)
crop_area_ha = crop_stats.getNumber(POLARIZATION).divide(10000).round()

urbanmask = LC.eq(13)
urban = LC.updateMask(urbanmask)
urban_affected = urban.mask(flooded_res).updateMask(urban)
urban_pixelarea = urban_affected.multiply(ee.Image.pixelArea())
urban_stats = urban_pixelarea.reduceRegion(
    reducer=ee.Reducer.sum(),
    geometry=aoi,
    scale=500,
    bestEffort=True,
)
urban_area_ha = urban_stats.getNumber("LC_Type1").divide(10000).round()

# ============================================================================
# MAP DISPLAY
# ============================================================================

Map = geemap.Map()
Map.centerObject(aoi, 8)

Map.addLayer(before_filtered, {"min": -25, "max": 0}, "Before Flood", False)
Map.addLayer(after_filtered, {"min": -25, "max": 0}, "After Flood", True)
Map.addLayer(difference, {"min": 0, "max": 2}, "Difference Layer", False)
Map.addLayer(flooded, {"palette": "0000FF"}, "Flooded areas")

population_count_vis = {
    "min": 0,
    "max": 200.0,
    "palette": ["060606", "337663", "337663", "ffffff"],
}
Map.addLayer(population_count, population_count_vis, "Population Density", False)

population_exposed_vis = {
    "min": 0,
    "max": 200.0,
    "palette": ["yellow", "orange", "red"],
}
Map.addLayer(population_exposed, population_exposed_vis, "Exposed Population")

LC_vis = {
    "min": 1.0,
    "max": 17.0,
    "palette": [
        "05450a", "086a10", "54a708", "78d203", "009900", "c6b044", "dcd159",
        "dade48", "fbff13", "b6ff05", "27ff87", "c24f44", "a5a5a5", "ff6d4c",
        "69fff8", "f9ffa4", "1c0dff",
    ],
}
Map.addLayer(LC, LC_vis, "Land Cover", False)

cropland_vis = {"min": 0, "max": 14.0, "palette": ["30b21c"]}
Map.addLayer(cropland, cropland_vis, "Cropland", False)
Map.addLayer(cropland_affected, cropland_vis, "Affected Cropland")

urban_vis = {"min": 0, "max": 13.0, "palette": ["grey"]}
Map.addLayer(urban, urban_vis, "Urban", False)
Map.addLayer(urban_affected, urban_vis, "Affected Urban")

# ============================================================================
# LEGENDS
# ============================================================================

# Categorical legend — flooded / cropland / urban
Map.add_legend(
    title="Legend",
    legend_dict={
        "potentially flooded areas": "0000FF",
        "affected cropland": "30b21c",
        "affected urban": "808080",
    },
    position="bottomright",
)

# Continuous colourbar — exposed population density
Map.add_colorbar(
    vis_params=population_exposed_vis,
    label="Exposed population density",
    layer_name="Exposed Population",
    position="bottomright",
)

# ============================================================================
# RESULTS PANEL (HTML widget pinned bottom-left)
# ============================================================================

# Materialise computed values via getInfo (synchronous; small numbers).
flood_area_ha_v = flood_area_ha.getInfo()
n_pp_exposed_v = number_pp_exposed.getInfo()
crop_area_ha_v = crop_area_ha.getInfo()
urban_area_ha_v = urban_area_ha.getInfo()
modis_year_v = ee.String(LC.get("system:index")).slice(0, 4).getInfo()
after_dates_v = date_range(after_collection).getInfo()

results_html = f"""
<div style="font-family: sans-serif; padding: 8px 15px; width: 360px;
           background: white; border: 1px solid #ccc; border-radius: 4px;
           box-shadow: 0 2px 6px rgba(0,0,0,0.15);">
  <h3 style="color: #3333ff; margin: 0 0 15px 0;">Results</h3>

  <div style="font-weight: bold;">Flood status between:</div>
  <div style="color: #bf0f19; font-weight: bold; margin-bottom: 15px;">
    {AFTER_START} and {AFTER_END}
  </div>

  <div style="font-weight: bold;">Estimated flood extent:</div>
  <div style="color: #777; font-size: 12px;">based on Sentinel-1 imagery {after_dates_v}</div>
  <div style="color: #bf0f19; font-weight: bold; margin-bottom: 15px;">
    {flood_area_ha_v} hectares
  </div>

  <div style="font-weight: bold;">Estimated exposed population:</div>
  <div style="color: #777; font-size: 12px;">based on GHSL 2015 (250m)</div>
  <div style="color: #bf0f19; font-weight: bold; margin-bottom: 15px;">
    {n_pp_exposed_v}
  </div>

  <div style="font-weight: bold;">Estimated affected cropland:</div>
  <div style="color: #777; font-size: 12px;">based on MODIS Land Cover {modis_year_v} (500m)</div>
  <div style="color: #bf0f19; font-weight: bold; margin-bottom: 15px;">
    {crop_area_ha_v} hectares
  </div>

  <div style="font-weight: bold;">Estimated affected urban:</div>
  <div style="color: #777; font-size: 12px;">based on MODIS Land Cover {modis_year_v} (500m)</div>
  <div style="color: #bf0f19; font-weight: bold; margin-bottom: 15px;">
    {urban_area_ha_v} hectares
  </div>

  <div style="color: #777; font-size: 11px; margin-top: 8px;">
    Disclaimer: derived automatically without validation. All geographic
    information has limitations due to the scale, resolution, date and
    interpretation of the original source materials. No liability is assumed.
  </div>
  <div style="color: #777; font-size: 11px;">
    Adapted from UN-SPIDER (December 2019) — geemap port.
  </div>
</div>
"""

results_widget = widgets.HTML(value=results_html)
Map.add_control(WidgetControl(widget=results_widget, position="bottomleft"))

# ============================================================================
# EXPORTS — fire and forget; check ee.batch.Task.list() for status
# ============================================================================

ee.batch.Export.image.toDrive(
    image=flooded,
    description="Flood_extent_raster",
    fileNamePrefix="flooded",
    region=aoi,
    maxPixels=int(1e10),
).start()

flooded_vec = flooded.reduceToVectors(
    scale=10,
    geometryType="polygon",
    geometry=aoi,
    eightConnected=False,
    bestEffort=True,
    tileScale=2,
)
ee.batch.Export.table.toDrive(
    collection=flooded_vec,
    description="Flood_extent_vector",
    fileFormat="SHP",
    fileNamePrefix="flooded_vec",
).start()

ee.batch.Export.image.toDrive(
    image=population_exposed,
    description="Exposed_Population",
    scale=250,
    fileNamePrefix="population_exposed",
    region=aoi,
    maxPixels=int(1e10),
).start()

print("Exports submitted. Track via `ee.batch.Task.list()`.")

# ============================================================================
# DISPLAY
# ============================================================================
# In Jupyter / Colab, evaluate `Map` as the last expression in a cell
# (or call `Map.to_html('out.html')` to export a standalone HTML map).
