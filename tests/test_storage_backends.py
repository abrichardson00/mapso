from conftest import EUROPE_POLY, EUROPE_VIEW, EUROPE_WKT, SEA_POLY, SEA_WKT


def _exercise(df, storage, layer="circle"):
    """Build a ports/fields map, render a viewport, and select a polygon.
    Returns (map, render_feature_count, selection_row_count)."""
    from map import Map

    m = Map()
    m.add_data("src", df, selected_by=["polygon", "bounds"], storage=storage)
    m.add_layer("src", layer)
    m.show()

    m.handle_update({"type": "change", "name": "view_state", "new": EUROPE_VIEW})
    render_features = len(m.sources["src"].data_geojson["features"])
    return m, render_features


def _select(m, wkt, poly):
    m.current_zoom = 5
    m.bounds_wkt = wkt
    m.handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": poly}]})
    return len(m.get_data_in_polygon("src", "p1"))


def test_duckdb_and_parquet_render_agree(ports_df):
    _, feats_duckdb = _exercise(ports_df, "duckdb")
    _, feats_parquet = _exercise(ports_df, "parquet")
    assert feats_duckdb == feats_parquet


def test_duckdb_and_parquet_selection_agree(ports_df):
    m_duckdb, _ = _exercise(ports_df, "duckdb")
    m_parquet, _ = _exercise(ports_df, "parquet")
    n_duckdb = _select(m_duckdb, EUROPE_WKT, EUROPE_POLY)
    n_parquet = _select(m_parquet, EUROPE_WKT, EUROPE_POLY)
    assert n_duckdb == n_parquet > 0


def test_parquet_polygon_geometry_roundtrip(fields_df):
    # polygons must survive the GeoJSON-text -> geometry reconstruction on the parquet path
    from map import Map

    counts = {}
    for storage in ("duckdb", "parquet"):
        m = Map()
        m.add_data("src", fields_df, selected_by=["polygon"], storage=storage)
        m.add_layer("src", "fill")
        m.current_zoom = 12
        m.bounds_wkt = SEA_WKT
        m.handle_update({"type": "change", "name": "draw_features_created",
                         "new": [{"id": "p1", "geometry": SEA_POLY}]})
        counts[storage] = len(m.get_data_in_polygon("src", "p1"))

    assert counts["duckdb"] == counts["parquet"] > 0


def test_parquet_frees_in_memory_tables(ports_df):
    from map import Map

    def source_tables(m):
        rows = m.duckdb_con.sql("SELECT table_name FROM information_schema.tables").fetchall()
        return [t for (t,) in rows if t == "src" or t.startswith("src_")]

    m_duckdb = Map()
    m_duckdb.add_data("src", ports_df, storage="duckdb")
    assert source_tables(m_duckdb), "duckdb backend should keep its in-memory tables"

    m_parquet = Map()
    m_parquet.add_data("src", ports_df, storage="parquet")
    assert not source_tables(m_parquet), "parquet backend should drop its in-memory tables"
