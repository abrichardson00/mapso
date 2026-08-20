import polars as pl
import duckdb
import httpx
import json 
import os
from pathlib import Path
from fastapi import HTTPException
from vt2geojson.tools import vt_bytes_to_geojson


def preprocess_df(df: pl.DataFrame):
    """
    TODO: make this more complete
    """

    c = df.columns
    c = [col.lower() for col in c]
    if "geom" in c:
        return df

    lat_col = None
    lon_col = None
    if "latitude" in c and "longitude" in c:
        lat_col = "latitude"
        lon_col = "longitude"
    elif "lat" in c and "lon" in c:
        lat_col = "lat"
        lon_col = "lon"
    elif "lat" in c and "lng" in c:
        lat_col = "lat"
        lon_col = "lng"

    if lat_col is not None and lon_col is not None:
        with duckdb.connect() as con:
            con.execute("INSTALL spatial; LOAD spatial; SET arrow_large_buffer_size=true;")
            return con.sql(f"""SELECT *, ST_AsText(ST_Point({lon_col}, {lat_col})) AS geom FROM df""").pl()

    raise ValueError("No valid geometry detected")


def fetch_mvt_as_geojson(mvt_source, z, x, y, query_params: str = None) -> tuple[dict, bytes]:
        
    url = f'{mvt_source}/{z}/{x}/{y}.mvt'

    if query_params is not None: 
        url += f"?{query_params.removeprefix('?')}"

    # Construct actual source URL
    # url = source_url.format(z=z, x=x, y=y)

    print(url)

    try:
        with httpx.Client() as client:
            r = client.get(url, timeout=10.0)
            r.raise_for_status()
            raw_tile = r.content
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Error fetching tile: {str(e)}")

    return vt_bytes_to_geojson(raw_tile, x, y, z), raw_tile


def temp_dump_geojson(geojson_dict: dict, name: str, z: int, x: int, y: int):

    output_dir = Path(f"tmp/{name}")
    output_dir.mkdir(exist_ok=True)
    
    json_path = output_dir / f"{z}_{x}_{y}.geojson"
    
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(geojson_dict, f, indent=2)


def delete_temp_geojson(name: str, z: int, x: int, y: int): 
    os.remove(f"tmp/{name}/{z}_{x}_{y}.geojson")
