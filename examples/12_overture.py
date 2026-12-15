# /// script
# requires-python = ">=3.10,<3.15"
#
# [tool.marimo-studio]
# default = "dashboard"
#
# [tool.marimo-studio.cells]
# ///

import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium")


@app.cell
def imports():
    import marimo as mo
    import polars as pl

    from mapso.ui.marimo import MarimoMap

    return MarimoMap, mo, pl


@app.cell
def intro(mo):
    mo.md("""
    # Overture Maps — no data files

    The other examples build a local file first (notebooks 05 and 06 even extract theirs
    from Overture). This one reads nothing up front: it points straight at
    [Overture Maps](https://overturemaps.org), whose global GeoParquet lives on public S3.

    `add_overture` splits the work by resolution:

    - **Coarse zooms** render from a local tile pyramid, built once over `bbox` by the
      ordinary simplification pipeline and cached in `temp/{name}/`.
    - **Close zooms stream live from Overture.** Nothing full-resolution is stored
      locally, and each render reads only the part files the viewport intersects —
      Overture's STAC catalogue publishes a bbox per file, so a London viewport touches
      2 of the 512 buildings files instead of all of them.

    The first run downloads the bbox and builds the pyramid; later runs reuse it (a
    cached box that *contains* the one you ask for is reused as-is, so narrowing the
    area costs nothing).
    """)
    return


@app.cell
def places_heading(mo):
    mo.md("""
    ## Places — 88 million POIs, coloured by category

    The category control below is a mapso **synced control**: its state is the map's
    filter, so a click here shows the same in every view of this notebook (another tab,
    the Studio dashboard), and the coloured bars re-count for the current viewport.
    """)
    return


@app.cell
def build_places(MarimoMap):
    LONDON = (-0.25, 51.44, 0.0, 51.56)

    places = MarimoMap(globe=False, bounds=LONDON)  # open on the extract, not the globe
    places.add_overture(
        "places",
        theme="places",
        bbox=LONDON,
        selected_by=["bounds", "polygon"],
    )
    places.add_circle_layer("places", color_by="category", colormap="Hokusai1", size=3)
    places.add_filter("places", "category", filter_type="multiselect")
    return (places,)


@app.cell
def category_filter(places):
    # one synced control per filter; clicking a category filters the map everywhere
    category_control = places.controls()[("places", "category")]
    category_control
    return (category_control,)


@app.cell
def places_map(places):
    # zoom in past z12 and the points become live Overture data
    places
    return


@app.cell
def _(mo, places):
    # the map's view as (west, south, east, north), following every pan and zoom: an
    # entry in docs/gallery.toml takes it as `bounds` to picture this example in the docs
    mo.md(f"Places view bounds: `{places.view_bounds}`")
    return


@app.cell
def places_summary(category_control, pl, places):
    # JSON-friendly numbers for the view. Re-runs on pan/zoom (references places) and on a
    # category click in ANY view (references the control). The bounds relation is the
    # current-zoom render data, so a wide viewport counts the aggregated bins' weights
    # rather than streaming full resolution; the per-category breakdown comes from the
    # control's own crossfilter counts (exact: category is a tile dimension), restricted
    # to the selected categories.
    _df = places.get_data_in_bounds("places", full_resolution=False).pl()
    _weight = (
        _df["n_geoms_aggregated"].cast(pl.Float64)
        if "n_geoms_aggregated" in _df.columns
        else pl.Series([1.0] * len(_df))
    )
    _counts = category_control.widget.current or {}
    _selected = set(category_control.value)
    _source = places.sources["places"]
    places_summary = {
        "in_view": float(_weight.sum()),
        "selected_categories": len(_selected),
        "categories": len(category_control.widget.options),
        "streaming_blocked": bool(_source.streaming_blocked),
        "regime": _source.describe_zoom_regime(places.current_zoom or 0),
        "release": _source.release,
        "top": [
            {"category": c, "count": float(n)}
            for c, n in sorted(_counts.items(), key=lambda kv: -kv[1])
            if c in _selected
        ][:8],
    }
    places_summary
    return


@app.cell
def places_debug(places):
    places.debug_summary()
    return


@app.cell
def buildings_heading(mo):
    mo.md("""
    ## Buildings — 2.5 billion footprints, coloured by height

    Same call, a different theme. `height` is a measure, so zoomed-out tiles carry the
    mean height per bin and zoomed-in views show real per-building values.
    """)
    return


@app.cell
def build_buildings(MarimoMap):
    CITY = (-0.14, 51.49, -0.07, 51.53)
    buildings = MarimoMap(globe=False, bounds=CITY)
    buildings.add_overture(
        "buildings",
        theme="buildings",
        bbox=CITY,
        selected_by="bounds",
    )
    buildings.add_fill_layer("buildings", color_by="height", colormap="Sunset2", opacity=0.8)
    return (buildings,)


@app.cell
def buildings_map(buildings):
    buildings
    return


@app.cell
def _(buildings, mo):
    # the map's view as (west, south, east, north), following every pan and zoom: an
    # entry in docs/gallery.toml takes it as `bounds` to picture this example in the docs
    mo.md(f"Buildings view bounds: `{buildings.view_bounds}`")
    return


@app.cell
def buildings_info(buildings, mo):
    source = buildings.sources["buildings"]
    mo.md(
        f"""
        ### What the map is reading

        - Overture release: `{source.release}` (resolved from their STAC catalogue)
        - Local tiles: z{min(source.layout.zoom_levels)}–z{max(source.layout.zoom_levels)}
        - At z{max(source.layout.zoom_levels) + 1} and closer: {source.describe_zoom_regime(20)}

        A viewport too wide to stream falls back to the finest local tile rather than
        scanning hundreds of remote files. `source.streaming_blocked` says when that
        happened, so a UI can prompt the user to zoom in — currently
        `{source.streaming_blocked}`.
        """
    )
    return


@app.cell
def buildings_debug(buildings):
    buildings.debug_summary()
    return


if __name__ == "__main__":
    app.run()
