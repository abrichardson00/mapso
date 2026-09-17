import marimo

__generated_with = "0.24.0"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo

    from mapso.ui.marimo import MarimoMap, filter_options

    return MarimoMap, filter_options, mo


@app.cell
def _(mo):
    mo.md("""
    # Overture Maps — no data files

    Every other example reads a CSV from `test_data/`. This one reads nothing: it
    points straight at [Overture Maps](https://overturemaps.org), whose global
    GeoParquet lives on public S3.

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
def _(mo):
    mo.md("""
    ## Places — 74 million POIs, coloured by category
    """)
    return


@app.cell
def _(MarimoMap, filter_options):
    LONDON = (-0.25, 51.44, 0.0, 51.56)

    places = MarimoMap(globe=False)
    places.add_overture(
        "places",
        theme="places",
        bbox=LONDON,
        selected_by=["bounds", "polygon"],
    )
    places.add_circle_layer("places", color_by="category", colormap="Archambault", size=3)
    places.add_filter("places", "category", filter_type="multiselect")

    place_filters, _ = filter_options(places)
    return place_filters, places


@app.cell
def _(place_filters):
    place_filters
    return


@app.cell
def _(mo, places):
    mo.vstack([mo.md("### Zoom in past z12 and the points become live Overture data"), places])
    return


@app.cell
def _(places):
    places.debug_summary()
    return


@app.cell
def _(mo):
    mo.md("""
    ## Buildings — 2.5 billion footprints, coloured by height

    Same call, a different theme. `height` is a measure, so zoomed-out tiles carry the
    mean height per bin and zoomed-in views show real per-building values.
    """)
    return


@app.cell
def _(MarimoMap):
    buildings = MarimoMap(globe=False)
    buildings.add_overture(
        "buildings",
        theme="buildings",
        bbox=(-0.14, 51.49, -0.07, 51.53),
        selected_by="bounds",
    )
    buildings.add_fill_layer("buildings", color_by="height", colormap="Sunset", opacity=0.8)
    return (buildings,)


@app.cell
def _(buildings, mo):
    mo.vstack([mo.md("### City of London"), buildings])
    return


@app.cell
def _(buildings, mo):
    source = buildings.sources["buildings"]
    mo.md(
        f"""
        ### What the map is reading

        - Overture release: `{source.release}` (resolved from their STAC catalogue)
        - Local tiles: z{min(source._zoom_levels)}–z{max(source._zoom_levels)}
        - At z{max(source._zoom_levels) + 1} and closer: {source.describe_zoom_regime(20)}

        A viewport too wide to stream falls back to the finest local tile rather than
        scanning hundreds of remote files. `source.streaming_blocked` says when that
        happened, so a UI can prompt the user to zoom in — currently
        `{source.streaming_blocked}`.
        """
    )
    return


@app.cell
def _(buildings):
    buildings.debug_summary()
    return


if __name__ == "__main__":
    app.run()
