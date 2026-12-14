import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium")


@app.cell
def setup():
    import marimo as mo

    from example_data import dataset
    from mapso.ui.marimo import MarimoMap

    return MarimoMap, dataset, mo


@app.cell
def intro(mo):
    mo.md("""
    # A mapso map on any website, with no Python

    `Map.export_html` writes the map as a static page: its vector tiles in ONE
    [PMTiles](https://docs.protomaps.com/pmtiles/) file, plus an `index.html` that draws
    them with plain MapLibre GL JS and the pmtiles protocol, styled like the layers on
    this map. Copy the folder to any static host that answers HTTP Range requests
    (GitHub Pages, S3, Netlify, nginx), or put it in an `<iframe>`.

    The page has no Python behind it, so it has no filters, controls or selections. For
    those, see the other ways to embed a map in the user guide ("Embedding").
    """)
    return


@app.cell
def build_map(MarimoMap, dataset):
    m = MarimoMap()
    m.add_data("quakes", str(dataset("earthquakes")))
    # the page draws these layers as they are styled here. The tiles carry only the
    # columns the layers and tooltips read, so a short tooltip keeps the file small.
    m.add_circle_layer(
        "quakes", colormap=["#adb8b7", "#2c877e"], color_by="Depth", size=2, size_by="Magnitude",
        opacity=0.5, tooltip=["Place", "DateTime", "Magnitude", "Depth"],
    )
    return (m,)


@app.cell
def show_map(m):
    m
    return


@app.cell
def _(m, mo):
    # the map's view as (west, south, east, north), following every pan and zoom: an
    # entry in docs/gallery.toml takes it as `bounds` to picture this example in the docs
    mo.md(f"View bounds: `{m.view_bounds}`")
    return


@app.cell
def export(m, mo):
    # temp/ is gitignored. Every tile from z0 to one past the pyramid's top level is
    # encoded (MapLibre over-zooms the last one); a guard refuses exports estimated past
    # max_tiles. Active server-side filters apply (filtered=False snapshots every row).
    site = mo.notebook_dir().parent / "temp" / "static_embed"
    result = m.export_html("quakes", site, title="California earthquakes")
    summary = result["pmtiles"]["quakes"]
    mo.md(f"""
    Wrote **{result["index"]}** and **{summary["path"]}**: {summary["tiles"]:,} tiles,
    zooms {summary["min_zoom"]}-{summary["max_zoom"]}, {summary["bytes"] / 1e6:.1f} MB,
    in {summary["seconds"]:.1f} s.

    Open it through a server that supports Range requests (not `file://`, and not
    `python -m http.server`), e.g.:

    ```bash
    uv run python scripts/serve_site.py temp/static_embed
    ```

    and embed it in another page with
    `<iframe src="https://your.site/quakes/" style="width:100%;height:500px;border:0"></iframe>`.
    """)
    return


if __name__ == "__main__":
    app.run()
