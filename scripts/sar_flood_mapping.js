/* ===========================================================================
   SAR-FLOOD MAPPING — Earth Engine Code Editor (cleaned, runnable)
   Source: UN-SPIDER 2019 SAR change-detection workflow.
   Cleaned of copy-paste link artefacts.

   Pipeline:
     1. Filter Sentinel-1 GRD by polarization/pass/AOI.
     2. Mosaic before- and after-flood collections.
     3. Speckle smoothing.
     4. Change detection: after / before > threshold.
     5. Refinements: JRC GSW seasonality mask, connected-pixel cleanup,
        slope mask via HydroSHEDS DEM.
     6. Damage estimation: GHSL pop exposure, MODIS LC affected
        cropland and urban.

   Workflow for the sister Python pipeline:
     - Use this in Code Editor to pick AOI + dates interactively.
     - Then drop the same parameters into bangladesh_flood_signal_pipeline.py
       to automate the full flood + social/news fan-out.
   =========================================================================== */

// ----------------------- USER CONFIG -----------------------
// AOI: replace with your polygon. The block below is the
// Beira, Mozambique cyclone-2019 demo from UN-SPIDER.
var geometry = ee.Geometry.Polygon([[
  [35.53377589953368, -19.6674648789114],
  [34.50106105578368, -18.952058786515526],
  [33.63314113390868, -19.87423907259203],
  [34.74825343859618, -20.61123742951084]
]]);

// Bangladesh 2025 monsoon NE+SE example (uncomment to use):
// var geometry = ee.Geometry.Polygon([[
//   [89.50, 25.20], [92.70, 25.20], [92.70, 21.00],
//   [89.50, 21.00], [89.50, 25.20]
// ]]);

var before_start = '2025-04-15';
var before_end   = '2025-04-30';
var after_start  = '2025-05-29';
var after_end    = '2025-06-05';

var polarization = 'VH';            // or 'VV'
var pass_direction = 'DESCENDING';  // or 'ASCENDING'
var difference_threshold = 1.25;

// ------------------- DO NOT EDIT BELOW ---------------------
var aoi = ee.FeatureCollection(geometry);

var collection = ee.ImageCollection('COPERNICUS/S1_GRD')
  .filter(ee.Filter.eq('instrumentMode', 'IW'))
  .filter(ee.Filter.listContains('transmitterReceiverPolarisation', polarization))
  .filter(ee.Filter.eq('orbitProperties_pass', pass_direction))
  .filter(ee.Filter.eq('resolution_meters', 10))
  .filterBounds(aoi)
  .select(polarization);

var before_collection = collection.filterDate(before_start, before_end);
var after_collection  = collection.filterDate(after_start, after_end);

function dates(imgcol) {
  var range = imgcol.reduceColumns(ee.Reducer.minMax(), ['system:time_start']);
  return ee.String('from ')
    .cat(ee.Date(range.get('min')).format('YYYY-MM-dd'))
    .cat(' to ')
    .cat(ee.Date(range.get('max')).format('YYYY-MM-dd'));
}

print(ee.String('Tiles selected: Before Flood (')
        .cat(before_collection.size()).cat(')'),
      dates(before_collection), before_collection);
print(ee.String('Tiles selected: After Flood (')
        .cat(after_collection.size()).cat(')'),
      dates(after_collection), after_collection);

var before = before_collection.mosaic().clip(aoi);
var after  = after_collection.mosaic().clip(aoi);

var smoothing_radius = 50;
var before_filtered = before.focal_mean(smoothing_radius, 'circle', 'meters');
var after_filtered  = after.focal_mean(smoothing_radius, 'circle', 'meters');

var difference = after_filtered.divide(before_filtered);
var difference_binary = difference.gt(difference_threshold);

var swater = ee.Image('JRC/GSW1_0/GlobalSurfaceWater').select('seasonality');
var swater_mask = swater.gte(10).updateMask(swater.gte(10));
var flooded_mask = difference_binary.where(swater_mask, 0);
var flooded = flooded_mask.updateMask(flooded_mask);
var connections = flooded.connectedPixelCount();
flooded = flooded.updateMask(connections.gte(8));

var DEM = ee.Image('WWF/HydroSHEDS/03VFDEM');
var slope = ee.Algorithms.Terrain(DEM).select('slope');
flooded = flooded.updateMask(slope.lt(5));

var flood_pixelarea = flooded.select(polarization).multiply(ee.Image.pixelArea());
var flood_stats = flood_pixelarea.reduceRegion({
  reducer: ee.Reducer.sum(),
  geometry: aoi,
  scale: 10,
  bestEffort: true
});
var flood_area_ha = flood_stats.getNumber(polarization).divide(10000).round();

var population_count = ee.Image('JRC/GHSL/P2016/POP_GPW_GLOBE_V1/2015').clip(aoi);
var flooded_res1 = flooded.reproject({crs: population_count.projection()});
var population_exposed = population_count
  .updateMask(flooded_res1).updateMask(population_count);
var stats = population_exposed.reduceRegion({
  reducer: ee.Reducer.sum(),
  geometry: aoi,
  scale: 250,
  maxPixels: 1e9
});
var number_pp_exposed = stats.getNumber('population_count').round();

var LC = ee.ImageCollection('MODIS/006/MCD12Q1')
  .filterDate('2014-01-01', after_end)
  .sort('system:index', false)
  .select('LC_Type1')
  .first()
  .clip(aoi);
var cropmask = LC.eq(12).or(LC.eq(14));
var cropland = LC.updateMask(cropmask);
var flooded_res = flooded.reproject({crs: LC.projection()});
var cropland_affected = flooded_res.updateMask(cropland);
var crop_pixelarea = cropland_affected.multiply(ee.Image.pixelArea());
var crop_stats = crop_pixelarea.reduceRegion({
  reducer: ee.Reducer.sum(), geometry: aoi, scale: 500, maxPixels: 1e9
});
var crop_area_ha = crop_stats.getNumber(polarization).divide(10000).round();

var urban = LC.updateMask(LC.eq(13));
var urban_affected = urban.mask(flooded_res).updateMask(urban);
var urban_pixelarea = urban_affected.multiply(ee.Image.pixelArea());
var urban_stats = urban_pixelarea.reduceRegion({
  reducer: ee.Reducer.sum(), geometry: aoi, scale: 500, bestEffort: true
});
var urban_area_ha = urban_stats.getNumber('LC_Type1').divide(10000).round();

// ---- Map layers ----
Map.centerObject(aoi, 8);
Map.addLayer(before_filtered, {min: -25, max: 0}, 'Before Flood', 0);
Map.addLayer(after_filtered,  {min: -25, max: 0}, 'After Flood',  1);
Map.addLayer(difference, {min: 0, max: 2}, 'Difference Layer', 0);
Map.addLayer(flooded, {palette: '0000FF'}, 'Flooded areas');

// ---- Exports ----
Export.image.toDrive({
  image: flooded,
  description: 'Flood_extent_raster',
  fileNamePrefix: 'flooded',
  region: aoi,
  maxPixels: 1e10
});
var flooded_vec = flooded.reduceToVectors({
  scale: 10, geometryType: 'polygon', geometry: aoi,
  eightConnected: false, bestEffort: true, tileScale: 2
});
Export.table.toDrive({
  collection: flooded_vec,
  description: 'Flood_extent_vector',
  fileFormat: 'SHP',
  fileNamePrefix: 'flooded_vec'
});
Export.image.toDrive({
  image: population_exposed,
  description: 'Exposed_Population',
  scale: 250,
  fileNamePrefix: 'population_exposed',
  region: aoi,
  maxPixels: 1e10
});

// ---- Result panel ----
var titleVis = {margin: '0 0 15px 0', fontSize: '18px', color: '3333ff'};
var textVis  = {margin: '0 8px 2px 0', fontWeight: 'bold'};
var subTextVis = {margin: '0 0 2px 0', fontSize: '12px', color: 'grey'};
var numberVis = {margin: '0 0 15px 0', color: 'bf0f19', fontWeight: 'bold'};

var panel = ui.Panel({style: {position: 'bottom-left', padding: '8px 15px', width: '350px'}});
panel.add(ui.Label('Results', titleVis));
panel.add(ui.Label('Flood window:', textVis));
panel.add(ui.Label(after_start + ' to ' + after_end, numberVis));
var areaLbl = ui.Label('Please wait...', numberVis);
flood_area_ha.evaluate(function (v) { areaLbl.setValue(v + ' ha'); });
panel.add(ui.Label('Estimated flood extent:', textVis));
panel.add(areaLbl);
var popLbl = ui.Label('Please wait...', numberVis);
number_pp_exposed.evaluate(function (v) { popLbl.setValue(String(v)); });
panel.add(ui.Label('Exposed population (GHSL 2015, 250m):', textVis));
panel.add(popLbl);
var cropLbl = ui.Label('Please wait...', numberVis);
crop_area_ha.evaluate(function (v) { cropLbl.setValue(v + ' ha'); });
panel.add(ui.Label('Affected cropland (MODIS LC, 500m):', textVis));
panel.add(cropLbl);
var urbanLbl = ui.Label('Please wait...', numberVis);
urban_area_ha.evaluate(function (v) { urbanLbl.setValue(v + ' ha'); });
panel.add(ui.Label('Affected urban (MODIS LC, 500m):', textVis));
panel.add(urbanLbl);
panel.add(ui.Label(
  'Disclaimer: derived automatically without validation. ' +
  'Do not use for operational response without ground-truthing.',
  subTextVis
));
panel.add(ui.Label('Adapted from UN-SPIDER (Dec 2019).', subTextVis));
Map.add(panel);
