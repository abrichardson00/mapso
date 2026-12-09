import marimo

__generated_with = "0.24.0"
app = marimo.App(width="medium")


@app.cell
def _():
    import time
    import marimo as mo
    import polars as pl
    from mapso.map import Map
    from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT as GLOBAL
    from mapso import synthetic

    return GLOBAL, Map, mo, pl, synthetic, time


@app.cell
def _(mo):
    mo.md("""
    # Benchmark: performance vs. row count

    Pick a dataset size, storage backend, and temporal type, then run. Measures the
    one-time **build** (ingest + simplify) and the per-view **render** at a few zooms.
    Large sizes (500k+) take a while to build - that's what we're measuring.
    """)
    return


@app.cell
def _(mo):
    n_rows = mo.ui.dropdown(
        {"10k": 10_000, "50k": 50_000, "100k": 100_000, "500k": 500_000, "1M": 1_000_000},
        value="100k", label="rows",
    )
    # how geometry is stored in the parquet tiles: WKB (GeoParquet) or GeoJSON text
    storage = mo.ui.dropdown(["geoparquet", "parquet"], value="geoparquet", label="storage")
    dataset = mo.ui.dropdown(["timestamps", "dates"], value="timestamps", label="dataset")
    run = mo.ui.run_button(label="Run benchmark")
    mo.hstack([n_rows, storage, dataset, run], justify="start", gap=1)
    return dataset, n_rows, run, storage


@app.cell
def _(GLOBAL, Map, dataset, mo, n_rows, pl, run, storage, synthetic, time):
    mo.stop(not run.value, mo.md("*Configure options above and click **Run benchmark**.*"))

    n = n_rows.value
    df = (synthetic.timestamped_points(n=n) if dataset.value == "timestamps"
          else synthetic.dated_points(n=n))

    t0 = time.perf_counter()
    m = Map()
    m.add_data("d", df, storage=storage.value)
    build_s = time.perf_counter() - t0

    src = m.sources["d"]
    rows = []
    for z in (1, 6, 14):
        t = time.perf_counter()
        feats = len(src.get_data(z, GLOBAL).pl())
        rows.append({"zoom": z, "features": feats, "render_ms": round(1000 * (time.perf_counter() - t), 1)})

    mo.vstack([
        mo.md(f"**{n:,} rows** · storage `{storage.value}` · {dataset.value} · build **{build_s:.2f}s**"),
        pl.DataFrame(rows),
    ])
    return


if __name__ == "__main__":
    app.run()
