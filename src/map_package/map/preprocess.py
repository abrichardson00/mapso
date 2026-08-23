"""
Normalise assorted user inputs into a polars DataFrame with a WKT-text ``geom`` column
that downstream ``ST_GeomFromText`` can parse.
"""

import polars as pl

# common names for an existing geometry column, and lat/lon pairs, checked case-insensitively
_GEOM_COL_ALIASES = ("geom", "geometry", "wkt", "the_geom", "geom_wkt", "shape")
_LATLON_ALIASES = (
    ("latitude", "longitude"),
    ("lat", "lon"),
    ("lat", "lng"),
    ("lat", "long"),
)


def looks_point_like(df) -> bool:
    """
    Cheap, pre-build guess at whether the data is points (vs lines/polygons), by column
    names + a small WKT sample - used to pick a default storage (points aggregate well as a
    cube; lines/polygons must keep their geometry, so a single-aggregate backend). Not
    authoritative (the source computes is_point_like exactly); just a good default.
    """
    cols = {c.lower(): c for c in df.columns}
    if any(a in cols and b in cols for a, b in _LATLON_ALIASES):
        return True
    for alias in _GEOM_COL_ALIASES:
        if alias in cols:
            sample = [str(v).strip().upper() for v in list(df[cols[alias]].head(50)) if v is not None]
            if not sample:
                return True
            return sum(s.startswith(("POINT", "MULTIPOINT")) for s in sample) > len(sample) / 2
    return True  # no geometry column found - assume points


def preprocess_df(df) -> pl.DataFrame:
    """
    Return a polars DataFrame with a WKT-text ``geom`` column. Accepts:

    - a geopandas GeoDataFrame (its geometry is converted to WKT),
    - a frame with an existing geometry column under a common name (WKT text kept as-is;
      shapely geometry objects converted to WKT),
    - a frame with latitude/longitude columns (turned into POINT WKT).

    Pure polars/shapely - no DuckDB spin-up - so it's cheap and doesn't allocate an
    uncapped in-memory database per call.
    """
    # geopandas GeoDataFrame (subclass of pandas) -> WKT, handled before the pandas path
    try:
        import geopandas as gpd
        if isinstance(df, gpd.GeoDataFrame):
            geom_name = df.geometry.name
            plain = df.drop(columns=[geom_name])
            out = pl.from_pandas(plain)
            return out.with_columns(pl.Series("geom", df.geometry.to_wkt()))
    except ImportError:
        pass

    if isinstance(df, pl.DataFrame):
        pdf = df
    else:
        import pandas as pd
        pdf = pl.from_pandas(df) if isinstance(df, pd.DataFrame) else pl.DataFrame(df)

    lower_to_actual = {c.lower(): c for c in pdf.columns}

    for alias in _GEOM_COL_ALIASES:
        if alias in lower_to_actual:
            actual = lower_to_actual[alias]
            # shapely geometry objects -> WKT text
            if pdf[actual].dtype == pl.Object:
                pdf = pdf.with_columns(
                    pl.col(actual).map_elements(
                        lambda g: g.wkt if g is not None else None, return_dtype=pl.Utf8
                    )
                )
            return pdf.rename({actual: "geom"}) if actual != "geom" else pdf

    for lat_alias, lon_alias in _LATLON_ALIASES:
        if lat_alias in lower_to_actual and lon_alias in lower_to_actual:
            lat = lower_to_actual[lat_alias]
            lon = lower_to_actual[lon_alias]
            return pdf.with_columns(
                pl.format("POINT ({} {})", pl.col(lon), pl.col(lat)).alias("geom")
            )

    raise ValueError(
        "Could not detect geometry. Provide a geopandas GeoDataFrame, a geometry column "
        f"named one of {_GEOM_COL_ALIASES}, or latitude/longitude columns. "
        f"Got columns: {list(pdf.columns)}"
    )
