import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo

    from example_data import BENELUX, dataset
    from mapso.ui.marimo import MarimoMap

    return BENELUX, MarimoMap, dataset, mo


@app.cell
def _(mo):
    mo.md("""
    # Polygon layer — land use across the Benelux

    **1.4 million** land-use polygons in the Netherlands, Belgium and Luxembourg, from
    [Overture Maps](https://overturemaps.org)' base theme: farmland, housing, parks,
    industry, golf courses... (Overture's grass verges are left out of the extract). The
    first run downloads it to `data/large/`.

    Zoomed out, polygons of the same `subtype` are merged and simplified per screen bin,
    with their areas summed (`area_ha`); zoom in for the real polygons. Filter by
    `subtype` with the control: exact at every zoom, since it is a group key of the
    aggregation.
    """)
    return


@app.cell
def _(BENELUX, MarimoMap, dataset):
    m = MarimoMap(height=600, bounds=BENELUX)
    m.add_data(
        "land_use",
        dataset("land_use"),
        selected_by=["bounds", "polygon"],
        override_big_data_warning=True,  # vector tiles send only the tiles in view
        persist_parquet_files=True,  # reuse the built pyramid next run (temp/land_use/)
    )
    m.add_fill_layer("land_use", colormap="Tiepolo", color_by="subtype", opacity=0.7)
    m.add_filter("land_use", "subtype", filter_type="multiselect")
    filters_changed = m.filters_changed
    return filters_changed, m


@app.cell
def _(m, mo):
    mo.hstack([m.controls()[("land_use", "subtype")], m], widths=[1, 3])
    return


@app.cell
def _(m, mo):
    # the map's view as (west, south, east, north), following every pan and zoom: an
    # entry in docs/gallery.toml takes it as `bounds` to picture this example in the docs
    mo.md(f"View bounds: `{m.view_bounds}`")
    return


@app.cell
def _(filters_changed, m, mo):
    # land use in view, by subtype: an exact aggregate over the real polygons in the
    # viewport, under the active filters. Re-runs on every pan/zoom and filter change.
    filters_changed()
    _by_subtype = (
        m.get_data_in_bounds("land_use", full_resolution=True)
        .aggregate("subtype, count(*) AS polygons, round(sum(area_ha)) AS hectares", "subtype")
        .order("hectares DESC")
        .pl()
    )
    mo.vstack([
        mo.md(f"**{_by_subtype['polygons'].sum():,} polygons** in view. Designations overlap "
              "(a nature reserve over farmland), so the hectares don't add up to the land area."),
        _by_subtype,
    ])
    return


@app.cell
def _(m, mo):
    # Draw a polygon: what the land inside it is used for. The selection clips each
    # polygon to the drawn shape, so the area is measured on the clipped geometry.
    _selected = m.get_data_in_polygons("land_use")
    _mix = (
        _selected.aggregate(
            "subtype, class, count(*) AS polygons, "
            "round(sum(ST_Area_Spheroid(ST_FlipCoordinates(ST_GeomFromText(geom)))) / 1e4, 1) AS hectares_inside",
            "subtype, class",
        )
        .order("hectares_inside DESC")
        .limit(25)
        .pl()
    )
    mo.vstack([
        mo.md("**Land use inside the drawn polygon(s)**" if len(m.drawn_polygons) else
              "_Draw a polygon on the map to break down the land use inside it._"),
        _mix,
    ])
    return


@app.cell
def _(m):
    # render debug: what the last view update did, per source
    m.debug_summary()
    return


if __name__ == "__main__":
    app.run()
