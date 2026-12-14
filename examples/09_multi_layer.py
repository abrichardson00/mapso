import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo

    from example_data import dataset
    from mapso.simplification import NoSimplification
    from mapso.ui.marimo import MarimoMap

    # the Port of Rotterdam and its hinterland
    ROTTERDAM = (3.95, 51.8, 4.65, 52.05)
    return MarimoMap, NoSimplification, ROTTERDAM, dataset, mo


@app.cell
def _(mo):
    mo.md("""
    # Multiple layers on one map

    Two ways to combine geometry types on a single map, over the Port of Rotterdam.
    Uses the same Overture extracts as notebooks 05 and 06 (downloaded on first use).
    """)
    return


@app.cell
def _(mo):
    mo.md("""
    ## 1. Separate sources, one layer each

    Land use (fill) + the main road and rail network (line) + ports (circle). Each
    source is one geometry type, so each simplifies on its own terms: this is the way to
    combine large data. Every `add_data` input here is a SQL query over the extracts,
    cut to the area, so only those rows are built.

    The road filter and the port selection are independent: filter the roads by type,
    draw a polygon to list the ports inside it.
    """)
    return


@app.cell
def _(MarimoMap, ROTTERDAM, dataset):
    w, s, e, n = ROTTERDAM

    def clip(name, where="TRUE"):
        # a query over the GeoParquet file, cut to the box
        return f"""
            SELECT * FROM read_parquet('{dataset(name)}')
            WHERE ST_Intersects(geometry, ST_MakeEnvelope({w}, {s}, {e}, {n})) AND {where}
        """

    m = MarimoMap(height=600, bounds=ROTTERDAM)
    m.add_data("land_use", clip("land_use"), override_big_data_warning=True)
    m.add_data(
        "roads",
        clip("roads", "road_type IN ('motorway', 'main road', 'railway')"),
        selected_by="bounds",
    )
    m.add_data(
        "ports",
        f"SELECT * FROM read_parquet('{dataset('ports')}') "
        f"WHERE longitude BETWEEN {w} AND {e} AND latitude BETWEEN {s} AND {n}",
        selected_by=["bounds", "polygon"],
    )

    m.add_fill_layer("land_use", colormap="Antique", color_by="subtype", opacity=0.5)
    m.add_line_layer("roads", colormap="Bold", color_by="road_type", width=2, opacity=0.9)
    m.add_circle_layer("ports", color="#4e79a7", size=5, opacity=0.9)
    m.add_filter("roads", "road_type", filter_type="multiselect")
    filters_changed = m.filters_changed
    return filters_changed, m


@app.cell
def _(m, mo):
    mo.hstack([m.controls()[("roads", "road_type")], m], widths=[1, 3])
    return


@app.cell
def _(m, mo):
    # the map's view as (west, south, east, north), following every pan and zoom: an
    # entry in docs/gallery.toml takes it as `bounds` to picture this example in the docs
    mo.md(f"View bounds: `{m.view_bounds}`")
    return


@app.cell
def _(filters_changed, m):
    # km of (filtered) road and rail in view - re-runs on pan/zoom and on the road filter
    filters_changed()
    m.get_data_in_bounds("roads", full_resolution=True).aggregate(
        "road_type, round(sum(length_m) / 1000, 1) AS km", "road_type"
    ).order("km DESC").pl()
    return


@app.cell
def _(m, mo):
    # ports were made polygon-selectable above: draw a polygon to list the ports inside it
    mo.vstack([
        mo.md("**Ports in the drawn polygon(s)**" if len(m.drawn_polygons) else
              "_Draw a polygon on the map to list the ports inside it._"),
        m.get_data_in_polygons("ports").project("locode, name, connections, status").pl(),
    ])
    return


@app.cell
def _(m):
    # render debug (all three sources): what the last view update did and why
    m.debug_summary()
    return


@app.cell
def _(mo):
    mo.md("""
    ## 2. One mixed-geometry source, `add_geometry_layer`

    When a single source holds several geometry types, `add_geometry_layer` renders each
    correctly in one call: polygons → fill, lines → line, points → circles. The line
    sublayer also draws polygon outlines, so `width` is consistent for line features and
    polygon borders.

    This is rendered at full resolution (`NoSimplification`): aggregating a *mixed*
    source would union unlike geometries into geometry-collections, so keep such sources
    modest (here: the harbour area of the Maasvlakte), or split by type as in section 1
    for large data.
    """)
    return


@app.cell
def _(MarimoMap, NoSimplification, dataset):
    HARBOUR = (3.98, 51.93, 4.1, 51.99)  # Maasvlakte
    hw, hs, he, hn = HARBOUR
    box = f"ST_Intersects(geometry, ST_MakeEnvelope({hw}, {hs}, {he}, {hn}))"
    # three files, one source: a UNION ALL over the files themselves (no dataframes)
    mixed = f"""
        SELECT ST_Point(longitude, latitude) AS geom, 'port' AS kind, name
        FROM read_parquet('{dataset("ports")}')
        WHERE longitude BETWEEN {hw} AND {he} AND latitude BETWEEN {hs} AND {hn}
        UNION ALL
        SELECT geometry AS geom, road_type AS kind, name
        FROM read_parquet('{dataset("roads")}') WHERE {box} AND road_type <> 'path or track'
        UNION ALL
        SELECT geometry AS geom, 'land use: ' || subtype AS kind, name
        FROM read_parquet('{dataset("land_use")}') WHERE {box}
    """

    m_geo = MarimoMap(height=520, bounds=HARBOUR)
    m_geo.add_data("mixed", mixed, simplification=NoSimplification(), selected_by="polygon")
    m_geo.add_geometry_layer("mixed", colormap="Tiepolo", color_by="kind",
                             width=1.5, size=4, opacity=0.6)
    m_geo
    return (m_geo,)


@app.cell
def _(m_geo):
    # draw a polygon: what it contains, by kind and geometry type
    m_geo.get_data_in_polygons("mixed").aggregate(
        "kind, geom_type, count(*) AS features", "kind, geom_type"
    ).order("features DESC").pl()
    return


if __name__ == "__main__":
    app.run()
