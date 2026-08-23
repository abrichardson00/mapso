import marimo

__generated_with = "0.24.0"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo
    from map_package.ui.marimo import MarimoMap
    from map_package.map.simplification import NoSimplification
    from map_package import synthetic

    return MarimoMap, mo, synthetic


@app.cell
def _(mo):
    mo.md("""
    # Dataset variations

    Each synthetic dataset type rendered in its own map, in full (no aggregation).
    Pan/zoom, or use the draw control (top-right) to draw a polygon. Points, polygons
    and lines each pick a sensible default layer.
    """)
    return


@app.cell
def _(MarimoMap, synthetic):
    def make_map(df, layer_type):
        m = MarimoMap()
        m.add_data("d", df, selected_by=["polygon", "bounds"]) # , simplification=NoSimplification())
        m.add_layer("d", layer_type)
        return m.show()

    maps = {
        "Uniform points (Europe)": make_map(synthetic.uniform_points(n=40000, bbox=(-10, 35, 30, 65)), "circle"),
        "Clustered points": make_map(synthetic.clustered_points(n=40000, clusters=8), "circle"),
        "Grid polygons": make_map(synthetic.grid_polygons(nx=18, ny=12), "fill"),
        "Lines": make_map(synthetic.lines(n=40000), "line"),
    }
    return (maps,)


@app.cell
def _(maps, mo):
    mo.vstack([mo.vstack([mo.md(f"### {name}"), widget]) for name, widget in maps.items()])
    return


if __name__ == "__main__":
    app.run()
