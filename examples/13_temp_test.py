import marimo

__generated_with = "0.24.0"
app = marimo.App(width="medium", sql_output="pandas")


@app.cell
def _():
    import marimo as mo 
    import polars as pl

    return (pl,)


@app.cell
def _(pl):
    ais_sample = pl.read_csv('test_data/ais_data.csv').sample(50).select(['imo', 'event_linestring', 'posit_messages'])
    return


if __name__ == "__main__":
    app.run()
