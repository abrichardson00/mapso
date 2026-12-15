"""
Storage behaviour of the unified ParquetSource: it is parquet-only (no in-memory tables
survive construction), and its polygon-selection path reconstructs real geometry from the
stored GeoJSON text (points and polygons alike).
"""
from mapso.map import Map
from testutil import EUROPE_POLY, EUROPE_VIEW, EUROPE_WKT, SEA_POLY, SEA_WKT


def _exercise(df, layer="circle"):
    m = Map(render="geojson")  # counts the pushed GeoJSON features
    m.add_data("src", df, selected_by=["polygon", "bounds"])
    m.add_layer("src", layer)
    m.show()
    m._handle_update({"type": "change", "name": "view_state", "new": EUROPE_VIEW})
    return m, len(m.sources["src"].data_geojson["features"])


def _select(m, wkt, poly):
    m.current_zoom = 5
    m.bounds_wkt = wkt
    m._handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": poly}]})
    return len(m._get_data_in_polygon("src", "p1").pl())


def test_renders_and_selects(ports_df):
    m, feats = _exercise(ports_df)
    assert feats > 0
    assert _select(m, EUROPE_WKT, EUROPE_POLY) > 0


def test_polygon_geometry_roundtrip(country_polygons_df):
    # polygons must survive the GeoJSON-text -> geometry reconstruction on the selection path
    m = Map()
    m.add_data("src", country_polygons_df, selected_by=["polygon"])
    m.add_layer("src", "fill")
    m.current_zoom = 12
    m.bounds_wkt = SEA_WKT
    m._handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": SEA_POLY}]})
    assert len(m._get_data_in_polygon("src", "p1").pl()) > 0


def test_frees_in_memory_tables(ports_df):
    def source_tables(m):
        rows = m.duckdb_con.sql("SELECT table_name FROM information_schema.tables").fetchall()
        return [t for (t,) in rows if t == "src" or t.startswith("src_")]

    m = Map()
    m.add_data("src", ports_df)
    assert not source_tables(m), "the parquet-only backend should drop its in-memory tables"
