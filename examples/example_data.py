"""
The example notebooks' datasets: what each one is, where it comes from, and how to get it.

Every dataset is public. The small ones are committed under ``data/`` (they also back the
test suite); the large ones are built from their public source on first use into
``data/large/`` (gitignored) - a notebook calls ``dataset("roads")`` and gets a local
GeoParquet path, downloading/extracting it first if it is missing.

From the command line (prefetch before opening the notebooks)::

    uv run python examples/example_data.py              # list the datasets
    uv run python examples/example_data.py roads ais    # build these
    uv run python examples/example_data.py all          # build everything
    uv run python examples/example_data.py ports --force  # rebuild a committed file

| name        | geometry | rows   | source                                   | committed |
|-------------|----------|--------|------------------------------------------|-----------|
| ports       | point    | ~12k   | UN/LOCODE (UNECE), via datasets/un-locode | yes       |
| countries   | polygon  | 177    | Natural Earth 1:110m admin-0 countries    | yes       |
| earthquakes | point    | ~64k   | USGS ComCat, California M2.5+ since 1990  | yes       |
| roads       | line     | ~4.2M  | Overture Maps transportation, Benelux     | no        |
| land_use    | polygon  | ~1.4M  | Overture Maps land use, Benelux           | no        |
| ais         | point    | ~8.8M  | NOAA/BOEM Marine Cadastre AIS, one day    | no        |
| ais_tracks  | line     | ~344k  | the same day as hourly vessel tracks      | no        |
| population  | point    | ~13M   | Meta Data for Good / HDX, Australia       | no        |

Licences: UN/LOCODE, Natural Earth, USGS and NOAA are public domain / free to use;
Overture is ODbL (transportation, land use: derived from OpenStreetMap - "© OpenStreetMap
contributors, Overture Maps Foundation"); the HDX population grid is CC BY 4.0.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
LARGE_DIR = DATA_DIR / "large"
CACHE_DIR = LARGE_DIR / "downloads"

# The Overture extracts cover the Benelux: the Netherlands, Belgium and Luxembourg, cut to
# their borders. This is their bounding box (west, south, east, north).
BENELUX = (2.5, 49.44, 7.23, 53.56)

_USER_AGENT = {"User-Agent": "mapso-examples"}


@dataclass(frozen=True)
class Dataset:
    file: str  # relative to DATA_DIR
    description: str
    source: str
    build: Callable[[Path], None]
    committed: bool = False

    @property
    def path(self) -> Path:
        return DATA_DIR / self.file


def dataset(name: str, rebuild: bool = False) -> Path:
    """The local path of an example dataset, building it from its source if missing."""
    try:
        ds = DATASETS[name]
    except KeyError:
        raise KeyError(f"unknown dataset {name!r}; choose from {sorted(DATASETS)}") from None
    if rebuild or not ds.path.exists():
        ds.path.parent.mkdir(parents=True, exist_ok=True)
        print(f"[example_data] building {name} -> {ds.path} ({ds.source}) ...", flush=True)
        # write to a temp name first, so an interrupted build never leaves a half file
        # that the next call would take for a finished one
        tmp = ds.path.with_name(ds.path.name + ".partial")
        tmp.unlink(missing_ok=True)
        ds.build(tmp)
        tmp.replace(ds.path)
        mb = ds.path.stat().st_size / 1e6
        print(f"[example_data] {name}: {mb:,.1f} MB", flush=True)
    return ds.path


# ---- helpers -------------------------------------------------------------------------


def _connect():
    import duckdb

    con = duckdb.connect()
    con.sql("INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs;")
    return con


def _download(url: str, name: str | None = None) -> Path:
    """Download url into the cache (once), with a progress line for big files."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    dest = CACHE_DIR / (name or url.rsplit("/", 1)[-1].split("?")[0])
    if dest.exists():
        return dest
    tmp = dest.with_name(dest.name + ".partial")
    req = urllib.request.Request(url, headers=_USER_AGENT)
    with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        done, last = 0, -1
        while chunk := resp.read(1 << 20):
            out.write(chunk)
            done += len(chunk)
            pct = int(100 * done / total) if total else -1
            if total > 20e6 and pct // 10 != last:
                last = pct // 10
                print(f"  {dest.name}: {done / 1e6:,.0f} / {total / 1e6:,.0f} MB", flush=True)
    tmp.replace(dest)
    return dest


def _copy(con, query: str, out: Path):
    # GeoParquet (GEOMETRY -> WKB with geo metadata), sorted by location so row-group
    # statistics are tight, zstd-compressed
    con.sql(f"COPY ({query}) TO '{out}' (FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE 100000)")


def _overture_urls(theme: str, type: str, bbox) -> list[str]:
    # mapso's own STAC client: just the part files whose bbox meets ours
    from mapso.map.sources.overture.catalog import OvertureCatalog

    return OvertureCatalog(theme, type).urls_for(*bbox)


def _bbox_where(bbox) -> str:
    w, s, e, n = bbox
    return f"bbox.xmin <= {e} AND bbox.xmax >= {w} AND bbox.ymin <= {n} AND bbox.ymax >= {s}"


def _benelux_sql() -> str:
    """A scalar subquery: the outline of the Benelux (Natural Earth 1:10m), so an extract
    keeps the features that touch those countries instead of a rectangle. (The box drops
    the Caribbean Netherlands.)"""
    zip_path = _download(
        "https://naciscdn.org/naturalearth/10m/cultural/ne_10m_admin_0_countries.zip"
    )
    w, s, e, n = BENELUX
    return f"""(
        SELECT ST_Intersection(ST_Union_Agg(geom), ST_MakeEnvelope({w}, {s}, {e}, {n}))
        FROM ST_Read('/vsizip/{zip_path}/ne_10m_admin_0_countries.shp')
        WHERE ADM0_A3 IN ('NLD', 'BEL', 'LUX')
    )"""


# ---- small, committed datasets -----------------------------------------------------


def _build_countries(out: Path):
    zip_path = _download(
        "https://naciscdn.org/naturalearth/110m/cultural/ne_110m_admin_0_countries.zip"
    )
    con = _connect()
    _copy(con, f"""
        SELECT
            NAME AS country,
            ISO_A2_EH AS iso_a2,
            ISO_A3_EH AS iso_a3,
            CONTINENT AS continent,
            SUBREGION AS subregion,
            CAST(POP_EST AS BIGINT) AS population,
            CAST(GDP_MD AS BIGINT) AS gdp_musd,
            ECONOMY AS economy,
            INCOME_GRP AS income_group,
            round(LABEL_X, 4) AS label_lon,
            round(LABEL_Y, 4) AS label_lat,
            geom AS geometry
        FROM ST_Read('/vsizip/{zip_path}/ne_110m_admin_0_countries.shp')
        ORDER BY country
    """, out)


# UN/LOCODE "Function" is an 8-character mask; a digit in position i means the location
# has that function: 1 port, 2 rail, 3 road, 4 airport, 5 postal, 6 multimodal,
# 7 fixed transport (pipelines, cables), B border crossing.
def _build_ports(out: Path):
    csv = _download(
        "https://raw.githubusercontent.com/datasets/un-locode/main/data/code-list.csv",
        "unlocode-code-list.csv",
    )
    countries = dataset("countries")
    con = _connect()
    _copy(con, f"""
        WITH raw AS (
            SELECT * FROM read_csv('{csv}', all_varchar = true)
            WHERE substr(Function, 1, 1) = '1'
              AND regexp_matches(Coordinates, '^\\d{{4}}[NS] \\d{{5}}[EW]$')
        ), parsed AS (
            SELECT
                Country || Location AS locode,
                Name AS name,
                Country AS country_code,
                nullif(Subdivision, '') AS subdivision,
                substr(Function, 2, 1) = '2' AS rail,
                substr(Function, 3, 1) = '3' AS road,
                substr(Function, 4, 1) = '4' AS airport,
                substr(Function, 7, 1) = '7' AS pipeline,
                substr(Function, 8, 1) = 'B' AS border_crossing,
                (CAST(substr(Coordinates, 1, 2) AS DOUBLE) + CAST(substr(Coordinates, 3, 2) AS DOUBLE) / 60)
                    * CASE substr(Coordinates, 5, 1) WHEN 'S' THEN -1 ELSE 1 END AS latitude,
                (CAST(substr(Coordinates, 7, 3) AS DOUBLE) + CAST(substr(Coordinates, 10, 2) AS DOUBLE) / 60)
                    * CASE substr(Coordinates, 12, 1) WHEN 'W' THEN -1 ELSE 1 END AS longitude,
                CASE Status
                    WHEN 'AI' THEN 'code adopted'
                    WHEN 'AA' THEN 'approved'
                    WHEN 'AC' THEN 'approved'
                    WHEN 'AF' THEN 'approved'
                    WHEN 'AS' THEN 'approved'
                    WHEN 'RL' THEN 'recognised'
                    WHEN 'RN' THEN 'recognised'
                    WHEN 'RQ' THEN 'requested'
                    WHEN 'RR' THEN 'requested'
                    ELSE 'other'
                END AS status
            FROM raw
        )
        SELECT
            p.locode, p.name, p.country_code,
            coalesce(c.country, p.country_code) AS country,
            coalesce(c.continent, 'Other') AS continent,
            p.subdivision, p.status,
            -- how the port connects inland: a readable label + a count to size circles by
            CASE
                WHEN p.rail AND p.road THEN 'rail + road'
                WHEN p.rail THEN 'rail'
                WHEN p.road THEN 'road'
                ELSE 'sea only'
            END AS connections,
            1 + p.rail::INT + p.road::INT + p.airport::INT + p.pipeline::INT AS n_modes,
            p.rail, p.road, p.airport, p.pipeline, p.border_crossing,
            round(p.latitude, 4) AS latitude,
            round(p.longitude, 4) AS longitude
        FROM parsed p
        LEFT JOIN read_parquet('{countries}') c ON c.iso_a2 = p.country_code
        WHERE p.latitude BETWEEN -90 AND 90 AND p.longitude BETWEEN -180 AND 180
        ORDER BY p.locode
    """, out)


def _build_earthquakes(out: Path):
    # USGS ComCat answers at most 20,000 events per query, so ask one year at a time
    import datetime as dt

    con = _connect()
    files = []
    for year in range(1990, dt.date.today().year + 1):
        url = (
            "https://earthquake.usgs.gov/fdsnws/event/1/query?format=csv&orderby=time-asc"
            f"&starttime={year}-01-01&endtime={year + 1}-01-01"
            "&minlatitude=32&maxlatitude=42.1&minlongitude=-125&maxlongitude=-114&minmagnitude=2.5"
        )
        files.append(str(_download(url, f"usgs-california-{year}.csv")))
    # column names follow the NCEDC catalogue the earlier version of these notebooks used
    _copy(con, f"""
        SELECT
            CAST(time AS TIMESTAMP) AS DateTime,
            round(latitude, 5) AS Latitude,
            round(longitude, 5) AS Longitude,
            round(depth, 2) AS Depth,
            round(mag, 2) AS Magnitude,
            magType AS MagType,
            nst AS NbStations,
            gap AS Gap,
            round(dmin, 4) AS Distance,
            round(rms, 3) AS RMS,
            upper(net) AS Source,
            type AS EventType,
            place AS Place,
            id AS EventID
        FROM read_csv({files}, union_by_name = true,
                      types = {{'nst': 'INTEGER', 'gap': 'DOUBLE', 'dmin': 'DOUBLE'}})
        ORDER BY DateTime
    """, out)
    # the current year is still growing: don't keep it cached
    (CACHE_DIR / f"usgs-california-{dt.date.today().year}.csv").unlink(missing_ok=True)


# ---- large, fetched datasets -----------------------------------------------------------


def _build_roads(out: Path):
    # every road, path and railway segment in the Benelux: ~4.2M lines
    urls = _overture_urls("transportation", "segment", BENELUX)
    con = _connect()
    con.sql(f"CREATE TABLE benelux AS SELECT {_benelux_sql()} AS geom")
    _copy(con, f"""
        SELECT
            id,
            names."primary" AS name,
            subtype,
            coalesce(class, 'unknown') AS class,
            -- a coarser grouping of class, for colouring a whole country
            CASE
                WHEN subtype = 'rail' THEN 'railway'
                WHEN subtype = 'water' THEN 'waterway'
                WHEN class IN ('motorway', 'trunk') THEN 'motorway'
                WHEN class IN ('primary', 'secondary', 'tertiary') THEN 'main road'
                WHEN class IN ('residential', 'living_street', 'unclassified', 'service') THEN 'local road'
                WHEN class IN ('footway', 'path', 'steps', 'pedestrian', 'cycleway', 'bridleway', 'track')
                    THEN 'path or track'
                ELSE 'other'
            END AS road_type,
            round(ST_Length_Spheroid(ST_FlipCoordinates(geometry)), 1) AS length_m,
            geometry
        FROM read_parquet({urls}), benelux
        WHERE {_bbox_where(BENELUX)} AND ST_Intersects(geometry::GEOMETRY, benelux.geom::GEOMETRY)
        ORDER BY ST_Hilbert(geometry, ST_Extent(ST_MakeEnvelope({", ".join(map(str, BENELUX))})))
    """, out)


def _build_land_use(out: Path):
    # land use across the Benelux, minus the ~half of Overture's polygons that are
    # 'managed grass' verges and lawns (mostly a few metres across): ~1.4M polygons
    urls = _overture_urls("base", "land_use", BENELUX)
    con = _connect()
    con.sql(f"CREATE TABLE benelux AS SELECT {_benelux_sql()} AS geom")
    _copy(con, f"""
        SELECT
            id,
            names."primary" AS name,
            subtype,
            class,
            round(ST_Area_Spheroid(ST_FlipCoordinates(geometry)) / 1e4, 4) AS area_ha,
            geometry
        FROM read_parquet({urls}), benelux
        WHERE {_bbox_where(BENELUX)} AND ST_Intersects(geometry::GEOMETRY, benelux.geom::GEOMETRY)
          AND NOT (subtype = 'managed' AND class = 'grass')
          AND ST_GeometryType(geometry) IN ('POLYGON', 'MULTIPOLYGON')
        ORDER BY ST_Hilbert(geometry, ST_Extent(ST_MakeEnvelope({", ".join(map(str, BENELUX))})))
    """, out)


AIS_DAY = "2023-06-01"


def _ais_csv(day: str = AIS_DAY) -> Path:
    """The day's CSV (~940 MB), extracted from its zip (~340 MB) into the cache once."""
    y, m, d = day.split("-")
    zip_path = _download(f"https://coast.noaa.gov/htdata/CMSP/AISDataHandler/{y}/AIS_{y}_{m}_{d}.zip")
    csv = CACHE_DIR / f"AIS_{y}_{m}_{d}.csv"
    if not csv.exists():
        with zipfile.ZipFile(zip_path) as zf:
            member = next(n for n in zf.namelist() if n.endswith(".csv"))
            with zf.open(member) as src, open(csv.with_suffix(".partial"), "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
        csv.with_suffix(".partial").replace(csv)
    return csv


# AIS ship-type codes (ITU-R M.1371) plus the US-only 1001-1025 range NOAA's data carries,
# reduced to a handful of groups a legend can hold
_VESSEL_GROUP_SQL = """
    CASE
        WHEN VesselType IS NULL OR VesselType = 0 THEN 'unknown'
        WHEN VesselType = 30 OR VesselType IN (1001, 1002) THEN 'fishing'
        WHEN VesselType IN (31, 32, 52, 1020, 1021, 1023, 1025) THEN 'tug / tow'
        WHEN VesselType IN (36, 37, 1019, 1022) THEN 'pleasure / sailing'
        WHEN VesselType BETWEEN 40 AND 49 THEN 'high-speed craft'
        WHEN VesselType BETWEEN 60 AND 69 OR VesselType IN (1012, 1013, 1014, 1015) THEN 'passenger'
        WHEN VesselType BETWEEN 70 AND 79 OR VesselType IN (1003, 1004, 1016) THEN 'cargo'
        WHEN VesselType BETWEEN 80 AND 89 OR VesselType IN (1017, 1024) THEN 'tanker'
        WHEN VesselType IN (33, 34, 35, 50, 51, 53, 54, 55, 58, 1005, 1006, 1007, 1008,
                            1009, 1010, 1011, 1018) THEN 'service / government'
        ELSE 'other'
    END
"""

_NAV_STATUS_SQL = """
    CASE
        WHEN Status IS NULL OR Status = 15 THEN 'not reported'
        WHEN Status = 0 THEN 'under way (engine)'
        WHEN Status = 1 THEN 'at anchor'
        WHEN Status = 2 THEN 'not under command'
        WHEN Status = 3 THEN 'restricted manoeuvrability'
        WHEN Status = 5 THEN 'moored'
        WHEN Status = 7 THEN 'fishing'
        WHEN Status = 8 THEN 'under way (sail)'
        ELSE 'other'
    END
"""


def _ais_positions_sql(day: str = AIS_DAY) -> str:
    return f"""
        SELECT
            MMSI AS mmsi,
            CAST(BaseDateTime AS TIMESTAMP) AS time,
            LAT AS latitude,
            LON AS longitude,
            CASE WHEN SOG < 102.3 THEN SOG END AS speed_knots,
            CASE WHEN COG < 360 THEN COG END AS course,
            nullif(VesselName, '') AS vessel_name,
            IMO AS imo,
            {_VESSEL_GROUP_SQL} AS vessel_group,
            {_NAV_STATUS_SQL} AS nav_status,
            CASE WHEN Length > 0 THEN Length END AS length_m,
            CASE WHEN Draft > 0 THEN Draft END AS draft_m
        FROM read_csv('{_ais_csv(day)}', types = {{'MMSI': 'BIGINT', 'VesselType': 'INTEGER',
                                               'Status': 'INTEGER', 'IMO': 'VARCHAR'}})
        WHERE LAT BETWEEN -90 AND 90 AND LON BETWEEN -180 AND 180
    """


def _build_ais(out: Path):
    # one day of AIS broadcasts from every vessel in US waters: ~8.8M positions
    con = _connect()
    _copy(con, f"{_ais_positions_sql()} ORDER BY round(longitude, 1), round(latitude, 1), time", out)


def ais_positions(days: list[str]) -> list[Path]:
    """Every AIS position of each of `days` (ISO dates), one GeoParquet per day in
    data/large/ais/ (built once). Each day's CSV is deleted once converted - they are
    ~940 MB each - except AIS_DAY's, which the `ais` dataset keeps using; the zips stay."""
    out_dir = LARGE_DIR / "ais"
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for day in days:
        out = out_dir / f"positions_{day}.parquet"
        if not out.exists():
            print(f"building AIS positions for {day} ...", flush=True)
            con = _connect()
            _copy(con, f"{_ais_positions_sql(day)} ORDER BY mmsi, time", out.with_suffix(".partial"))
            out.with_suffix(".partial").replace(out)
            if day != AIS_DAY:
                _ais_csv(day).unlink()
        paths.append(out)
    return paths


def _build_ais_tracks(out: Path):
    # the same day as vessel TRACKS: a vessel's positions in time order, split into voyage
    # legs wherever it went silent for over an hour, or jumped further than ~60 knots could
    # take it (a bad GPS fix) - either would otherwise be drawn as a straight line across
    # land - and each leg cut into HOURLY pieces, so a time filter can show where vessels
    # were in a window rather than whole-day voyages. A piece starts at the previous
    # piece's last position, so the pieces of a leg still join up on the map. `time` is the
    # piece's hour. Pieces with no movement (a moored vessel repeating one position)
    # are dropped: a line needs two distinct points.
    con = _connect()
    _copy(con, ais_tracks_sql(f"read_parquet('{dataset('ais')}')"), out)


def ais_tracks_sql(positions: str, piece: str = "1 hour") -> str:
    """The tracks query (see _build_ais_tracks) over `positions`, a FROM fragment of AIS
    positions - one day, or several (a vessel's legs then run across midnight). `piece`
    is the length a leg is cut into (a DuckDB interval: "1 hour", "5 minutes"); `time` is
    each piece's start."""
    return f"""
        WITH steps AS (
            SELECT *,
                epoch(time - lag(time) OVER w) / 3600 AS dt_hours,
                greatest(abs(latitude - lag(latitude) OVER w),
                         abs(longitude - lag(longitude) OVER w) * cos(radians(latitude))) AS jump_deg
            FROM {positions}
            WINDOW w AS (PARTITION BY mmsi ORDER BY time)
        ), ordered AS (
            SELECT *,
                CASE WHEN dt_hours > 1 OR jump_deg > 0.02 + dt_hours THEN 1 ELSE 0 END AS new_leg
            FROM steps
        ), legs AS (
            SELECT *, sum(new_leg) OVER (PARTITION BY mmsi ORDER BY time) AS leg
            FROM ordered
        ), linked AS (
            -- the position before each one IN THE SAME LEG: a piece's first point
            SELECT *,
                time_bucket(INTERVAL '{piece}', time) AS hour,  -- the piece's start
                lag(time) OVER l AS prev_time,
                lag(longitude) OVER l AS prev_lon,
                lag(latitude) OVER l AS prev_lat
            FROM legs
            WINDOW l AS (PARTITION BY mmsi, leg ORDER BY time)
        ), pieces AS (
            SELECT
                mmsi,
                leg,
                hour,
                any_value(vessel_name) AS vessel_name,
                any_value(vessel_group) AS vessel_group,
                max(length_m) AS length_m,
                coalesce(arg_min(prev_time, time), min(time)) AS start_time,
                max(time) AS end_time,
                count(*) AS n_positions,
                round(avg(speed_knots), 2) AS mean_speed_knots,
                round(max(speed_knots), 2) AS max_speed_knots,
                arg_min(prev_lon, time) AS first_lon,
                arg_min(prev_lat, time) AS first_lat,
                list(ST_Point(longitude, latitude) ORDER BY time) AS points
            FROM linked
            GROUP BY mmsi, leg, hour
        ), joined AS (
            SELECT * EXCLUDE (first_lon, first_lat, points),
                CASE WHEN first_lon IS NULL THEN points
                     ELSE list_prepend(ST_Point(first_lon, first_lat), points) END AS points
            FROM pieces
        ), tracks AS (
            -- (built after the filter: ST_MakeLine rejects a one-point list)
            SELECT * EXCLUDE (points), ST_MakeLine(points) AS geometry
            FROM joined
            WHERE len(list_distinct(list_transform(points, p -> ST_AsText(p)))) >= 2
        )
        SELECT
            mmsi, leg, vessel_name, vessel_group, length_m,
            hour AS time,
            * EXCLUDE (mmsi, leg, hour, vessel_name, vessel_group, length_m, geometry),
            round(ST_Length_Spheroid(ST_FlipCoordinates(geometry)) / 1000, 3) AS distance_km,
            geometry
        FROM tracks
        ORDER BY mmsi, start_time
    """


def _build_population(out: Path):
    # Meta's high-resolution population density for Australia (30m grid cells with
    # people in them): ~13M points
    zip_path = _download(
        "https://data.humdata.org/dataset/5ac850be-31be-4b6d-848c-c477b89b1c85/resource/"
        "b36cce9b-d707-4328-96a8-240b1b26781f/download/population_aus_2018-10-01.csv.zip",
        "population_aus_2018-10-01.csv.zip",
    )
    with tempfile.TemporaryDirectory(dir=CACHE_DIR) as tmp:
        with zipfile.ZipFile(zip_path) as zf:
            member = next(n for n in zf.namelist() if n.endswith(".csv"))
            csv = Path(zf.extract(member, tmp))
        con = _connect()
        _copy(con, f"""
            SELECT latitude, longitude,
                   round(population_2015, 3) AS population_2015,
                   round(population_2020, 3) AS population_2020
            FROM read_csv('{csv}')
            ORDER BY round(longitude, 1), round(latitude, 1)
        """, out)


DATASETS: dict[str, Dataset] = {
    "countries": Dataset(
        "countries.parquet", "177 country polygons with continent, population, GDP",
        "Natural Earth 1:110m", _build_countries, committed=True,
    ),
    "ports": Dataset(
        "ports.parquet", "every UN/LOCODE location with a port function, worldwide",
        "UNECE UN/LOCODE", _build_ports, committed=True,
    ),
    "earthquakes": Dataset(
        "california_earthquakes.parquet", "California earthquakes, magnitude 2.5+, 1990-",
        "USGS ComCat", _build_earthquakes, committed=True,
    ),
    "roads": Dataset(
        "large/roads_benelux.parquet", "every road, path and railway in the Benelux",
        "Overture Maps (transportation/segment)", _build_roads,
    ),
    "land_use": Dataset(
        "large/land_use_benelux.parquet", "land use polygons across the Benelux",
        "Overture Maps (base/land_use)", _build_land_use,
    ),
    "ais": Dataset(
        "large/ais_positions.parquet", f"every AIS position in US waters on {AIS_DAY}",
        "NOAA / BOEM Marine Cadastre", _build_ais,
    ),
    "ais_tracks": Dataset(
        "large/ais_tracks.parquet", f"hourly vessel tracks in US waters on {AIS_DAY}",
        "NOAA / BOEM Marine Cadastre", _build_ais_tracks,
    ),
    "population": Dataset(
        "large/population_australia.parquet", "Australia's population on a 30m grid",
        "Meta Data for Good (HDX)", _build_population,
    ),
}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("names", nargs="*", help="datasets to build, or 'all'")
    parser.add_argument("--force", action="store_true", help="rebuild even if present")
    args = parser.parse_args(argv)
    if not args.names:
        for name, ds in DATASETS.items():
            state = "present" if ds.path.exists() else "missing"
            kind = "committed" if ds.committed else "fetched"
            print(f"{name:12} {state:8} {kind:9} {ds.file:40} {ds.description} ({ds.source})")
        return
    names = list(DATASETS) if args.names == ["all"] else args.names
    for name in names:
        dataset(name, rebuild=args.force)


if __name__ == "__main__":
    sys.exit(main())
