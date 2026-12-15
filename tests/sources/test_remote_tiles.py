"""
Remote tile reads (add_data(parquet_url=...)): the source's parquet tiles are read over
http(s) (DuckDB's httpfs extension) at render time instead of from local disk.

The tiles are built locally (persisted), served by a plain local http.server, and a
second Map attaches to them via parquet_url - the remote source must render exactly what
the local one does (same tiles, same plan). az:// / abfss:// take the same code path
(served by the azure extension) but can't be integration-tested here without an Azure
account; their scheme routing is covered by the unit tests at the bottom.
"""
import http.server
import math
import socketserver
import threading
from pathlib import Path

import polars as pl
import pytest

from mapso.map import Map
from mapso.map.remote import is_remote, join_url, remote_extension, url_scheme
from testutil import AGG_POLICY, DATASETS, render

REPO_ROOT = Path(__file__).resolve().parents[2]
ZOOMS = [1, 6, 14]  # aggregated ... full resolution (AGG_POLICY caps tiles at z8)


@pytest.fixture()
def http_tile_server():
    """A local HTTP server over the repo's temp/ dir (where persist_parquet_files writes)."""
    root = REPO_ROOT / "temp"
    root.mkdir(exist_ok=True)

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(root), **kwargs)

        def log_message(self, *args):
            pass

    server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{port}"
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def _rows(frame: pl.DataFrame):
    """A frame's rows as a sorted list of tuples (order-independent comparison). NaNs
    (e.g. in `area` of some unions) are normalised to a sentinel: nan != nan would
    otherwise make otherwise-identical rows unequal."""
    def clean(v):
        if isinstance(v, float) and math.isnan(v):
            return "__nan__"
        return v

    return sorted(tuple(clean(v) for v in row) for row in frame.iter_rows())


def _build_local_and_remote(name: str, df, storage: str, http_tile_server, **kwargs):
    """Build the same source twice: locally (tiles persisted to temp/{name}) and by
    attaching to those tiles over http. Returns (local_map, remote_map)."""
    m_local = Map()
    m_local.add_data(name, df, storage=storage, persist_parquet_files=True,
                     simplification=AGG_POLICY, **kwargs)
    m_remote = Map()
    m_remote.add_data(name, df, storage=storage,
                      parquet_url=f"{http_tile_server}/{name}",
                      simplification=AGG_POLICY, **kwargs)
    return m_local, m_remote


# ---- parity: the remote source renders exactly what the local one does -------------

@pytest.mark.parametrize("storage", ["geoparquet", "parquet"])
@pytest.mark.parametrize("dataset", ["grid_points", "clustered_points", "grid_polygons", "lines"])
def test_remote_attach_renders_like_local(dataset, storage, http_tile_server):
    df = DATASETS[dataset]
    m_local, m_remote = _build_local_and_remote("remote_pts", df, storage, http_tile_server)
    local, remote = m_local.sources["remote_pts"], m_remote.sources["remote_pts"]
    assert local._parquet_files["full"].endswith("full.parquet")  # sanity: local file
    assert remote._parquet_files["full"].startswith("http://")    # and the remote URL
    for z in ZOOMS:
        a = render(local, z)
        b = render(remote, z)
        assert len(a) == len(b) > 0
        assert int(a["n_geoms_aggregated"].sum()) == int(b["n_geoms_aggregated"].sum())
        assert _rows(a) == _rows(b)


def test_remote_attach_aggregated_filter_exact(http_tile_server):
    from mapso.map.filters import MultiSelectFilter

    df = DATASETS["grid_points"]
    m_local, m_remote = _build_local_and_remote("remote_filt", df, "geoparquet", http_tile_server)
    local, remote = m_local.sources["remote_filt"], m_remote.sources["remote_filt"]
    for src in (local, remote):
        src.FULL_RES_FALLBACK_MAX_ROWS = 0  # force the aggregated-tile path
    flt = MultiSelectFilter(remote, "category", "f")
    flt.selected = ["alpha", "beta"]
    truth = df.filter(pl.col("category").is_in(["alpha", "beta"])).height
    got = render(remote, 1, filter_sql="AND " + flt.to_sql_condition())
    assert int(got["n_geoms_aggregated"].sum()) == truth
    # and identical to the local source under the same filter
    flt_local = MultiSelectFilter(local, "category", "f")
    flt_local.selected = ["alpha", "beta"]
    got_local = render(local, 1, filter_sql="AND " + flt_local.to_sql_condition())
    assert _rows(got) == _rows(got_local)


def test_remote_attach_bounds_selection(http_tile_server):
    df = DATASETS["clustered_points"]
    m_local, m_remote = _build_local_and_remote("remote_sel", df, "geoparquet", http_tile_server,
                                                selected_by=["bounds"])
    bounds = {"_sw": {"lng": -180, "lat": -85}, "_ne": {"lng": 180, "lat": 85}}
    update = {"type": "change", "name": "view_state", "new": {"zoom": 6.0, "bounds": bounds}}
    for m in (m_local, m_remote):
        m.add_layer("remote_sel", "circle")
        m.show()
        m._handle_update(update)
    sel_local = m_local.get_data_in_bounds("remote_sel", full_resolution=False).pl()
    sel_remote = m_remote.get_data_in_bounds("remote_sel", full_resolution=False).pl()
    assert len(sel_remote) > 0
    assert _rows(sel_local) == _rows(sel_remote)


# ---- guards: bad combinations fail fast, before any build work ----------------------

def test_parquet_url_rejects_local_path():
    with pytest.raises(ValueError, match="not a supported remote URL"):
        Map().add_data("bad", DATASETS["grid_points"], parquet_url="/tmp/tiles")


def test_parquet_url_conflicts_with_local_persist():
    with pytest.raises(ValueError, match="can't be combined"):
        Map().add_data("bad", DATASETS["grid_points"], parquet_url="http://127.0.0.1:1/x",
                       persist_parquet_files=True)


def test_partitioned_remote_tiles_rejected_over_http():
    # the check must fire before the extension is installed (no network needed here)
    with pytest.raises(ValueError, match="can't be read over http"):
        Map().add_data("bad", DATASETS["grid_points"], partitions=["category"],
                       parquet_url="http://127.0.0.1:1/x")


# ---- local builds must stay extension-free (no implicit network dependency) --------

def test_local_build_does_not_load_remote_extension():
    m = Map()
    m.add_data("local_only", DATASETS["grid_points"])
    loaded = {e for (e,) in m.duckdb_con.execute(
        "SELECT extension_name FROM duckdb_extensions() WHERE loaded").fetchall()}
    assert not loaded & {"httpfs", "azure"}


# ---- mapso.map.remote units ----------------------------------------------------------

def test_scheme_routing():
    assert url_scheme("az://acct/container/x") == "az"
    assert url_scheme("ABFSS://Acct/x") == "abfss"
    assert url_scheme("/tmp/x.parquet") == ""
    assert remote_extension("http://h/x") == "httpfs"
    assert remote_extension("https://h/x") == "httpfs"
    assert remote_extension("s3://b/x") == "httpfs"
    assert remote_extension("gs://b/x") == "httpfs"
    assert remote_extension("az://c/x") == "azure"
    assert remote_extension("azure://c/x") == "azure"
    assert remote_extension("abfss://c/x") == "azure"
    assert remote_extension("/local/x") is None
    assert is_remote("az://c/x")
    assert not is_remote("/local/x")


def test_join_url():
    assert join_url("az://acct/container", "full.parquet") == "az://acct/container/full.parquet"
    assert join_url("https://host/path/", "a", "b.parquet") == "https://host/path/a/b.parquet"
    assert join_url("http://host/p", "*", "*", "z4.parquet") == "http://host/p/*/*/z4.parquet"
