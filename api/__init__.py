"""HTTP API for the Flood Dashboard React front-end.

A thin FastAPI layer over the existing pipeline + GeoPackage: it reuses
``pipeline.sources.google_flood`` for live Flood Hub data and reads the per-event
skill tables (hydrology, weather, GDELT) and event polygons straight out of the
``Bangladesh_Floods.gpkg`` that the Streamlit app writes to. No new data store —
same backend, new transport.
"""
