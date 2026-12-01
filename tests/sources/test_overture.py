"""
Overture source: catalogue pruning, the flattening projection, the streaming guard and
pyramid caching.

Most of this is offline by design - the parts worth testing are decisions made from
catalogue METADATA (which files does this viewport need? is it affordable to stream?), and
those are pure functions over a bbox list. A fake catalogue exercises them with no
network. The tests that genuinely need Overture are marked `network` and skipped unless
MAPSO_TEST_NETWORK=1, so the default suite stays hermetic and fast.
"""
import json
import os
from pathlib import Path

import pytest

from mapso.map import Map
from mapso.map.sources.overture import OvertureStorage, resolve
from mapso.map.sources.overture.catalog import PartFile, part_bboxes
from mapso.map.sources.overture.schema import THEME_SPECS
from mapso.map.sources.overture.source import OVERTURE_REMOTE, OvertureSource
from mapso.map.sources.parquet.storage import WKB
from mapso.map.sources.parquet_source import Bbox

network = pytest.mark.skipif(
    os.environ.get("MAPSO_TEST_NETWORK") != "1",
    reason="hits Overture's S3/STAC; set MAPSO_TEST_NETWORK=1 to run",
)

LONDON = (-0.25, 51.44, 0.0, 51.56)


# ---- bbox arithmetic ------------------------------------------------------------

def _part(index, west, south, east, north, rows=1000):
    return PartFile(index=index, url=f"https://example.invalid/part-{index:05d}.parquet",
                    west=west, south=south, east=east, north=north, num_rows=rows)


def test_partfile_intersects_is_inclusive_at_the_edge():
    part = _part(0, 0.0, 0.0, 10.0, 10.0)
    assert part.intersects(5, 5, 6, 6)          # inside
    assert part.intersects(-5, -5, 0.0, 0.0)    # touching the corner
    assert part.intersects(-5, -5, 50, 50)      # enclosing
    assert not part.intersects(10.1, 0, 20, 10)  # just east
    assert not part.intersects(0, 10.1, 10, 20)  # just north


def test_bbox_carries_its_numbers_and_is_still_sql():
    bbox = Bbox("xmax >= 1", 1, 2, 3, 4)
    # it must stay usable everywhere a plain predicate string is
    assert isinstance(bbox, str)
    assert bbox == "xmax >= 1"
    assert f"WHERE {bbox}" == "WHERE xmax >= 1"
    assert bbox.numbers == (1, 2, 3, 4)


def test_bbox_sql_from_numbers_round_trips_through_the_predicate():
    bbox = OvertureSource.bbox_sql_from_numbers(-1.0, 50.0, 2.0, 52.0)
    assert bbox.numbers == (-1.0, 50.0, 2.0, 52.0)
    assert "xmin <= 2.0" in bbox and "ymax >= 50.0" in bbox


# ---- theme specs ----------------------------------------------------------------

def test_every_spec_declares_a_role_for_every_projected_column():
    """A column that is selected but given no role is silently dropped from the cube."""
    for key, spec in THEME_SPECS.items():
        projected = {expr.split(" AS ")[-1].strip().strip('"') if " AS " in expr
                     else expr.strip()
                     for expr in spec.select}
        assert projected == set(spec.columns), f"{key}: {projected ^ set(spec.columns)}"


def test_spec_dimensions_stay_low_cardinality_by_construction():
    """Guards the mistake that made a London places extract 180MB: a high-cardinality
    column as a dimension fragments every spatial bin down to single features."""
    assert "subcategory" not in THEME_SPECS["places/place"].dimensions
    assert "subcategory" in THEME_SPECS["places/place"].passthrough
    assert THEME_SPECS["buildings/building"].dimensions == ["subtype", "class"]


def test_resolve_defaults_the_type_and_explains_unknown_themes():
    assert resolve("buildings")[:2] == ("buildings", "building")
    assert resolve("places", "place")[:2] == ("places", "place")
    with pytest.raises(ValueError, match="no default Overture type"):
        resolve("not_a_theme")
    with pytest.raises(ValueError, match="no Overture spec"):
        resolve("buildings", "not_a_type")


# ---- the STAC collection's bbox list -----------------------------------------------

def _items(n):
    return [{"rel": "item", "href": f"https://stac.overturemaps.org/r/t/x/{i:05d}/{i:05d}.json"}
            for i in range(n)]


def test_collection_bboxes_pair_with_items_with_or_without_an_overall_extent():
    parts = [[-180, -85, -75, 28], [-75, -85, 0, 50], [0, 20, 180, 84]]
    # releases up to 2026-08-19.0: exactly one bbox per item
    assert part_bboxes(parts, _items(3)) == parts
    # from 2026-10-21.0: STAC's overall extent first, then one per item
    overall = [-180, -85, 180, 84]
    assert part_bboxes([overall, *parts], _items(3)) == parts
    # a leading box that does NOT contain the rest is not an overall extent
    with pytest.raises(RuntimeError, match="4 bboxes but 3 items"):
        part_bboxes([[0, 0, 1, 1], *parts], _items(3))
    with pytest.raises(RuntimeError, match="5 bboxes but 3 items"):
        part_bboxes([overall, overall, *parts], _items(3))
    # item links out of part order would silently mis-pair files and boxes
    with pytest.raises(RuntimeError, match="no longer in part order"):
        part_bboxes(parts, list(reversed(_items(3))))


# ---- the streaming guard (offline, via a fake catalogue) -------------------------

class _FakeCatalog:
    """Enough OvertureCatalog surface for the guard: bbox -> (files, rows)."""
    release = "test-release"

    def __init__(self, files):
        self.files = files
        self.row_count = sum(f.num_rows for f in files)
        self.columns = []

    def files_for(self, w, s, e, n):
        return [f for f in self.files if f.intersects(w, s, e, n)]

    def estimate(self, w, s, e, n):
        hits = self.files_for(w, s, e, n)
        return len(hits), sum(f.num_rows for f in hits)

    def urls_for(self, w, s, e, n):
        return [f.url for f in self.files_for(w, s, e, n)]


def _guard_source(storage=None, files=None, bbox=LONDON):
    """An OvertureSource with the constructor bypassed - only the guard's inputs set."""
    from mapso.simplification import DEFAULT_POLICY

    src = OvertureSource.__new__(OvertureSource)
    src.name = "t"
    src.bbox = bbox
    src.storage = storage or OvertureStorage()
    src._persist_full_res = src.storage.full_res == "local"
    src.streaming_blocked = False
    src.release, src.theme, src.type = "test-release", "places", "place"
    src._policy = DEFAULT_POLICY()
    src._encoding = WKB  # as __init__ sets it; _build_signature records it
    src._spec = THEME_SPECS["places/place"]
    src._dimensions_override, src._dimension_max_cardinality = None, 0
    src._parse_dates, src._partition_columns = {}, []
    src._catalog = _FakeCatalog(files if files is not None else
                                [_part(i, -180 + i * 10, -85, -170 + i * 10, 85)
                                 for i in range(36)])
    return src


def test_guard_allows_a_city_viewport():
    src = _guard_source()
    assert src._can_read_raw(OvertureSource.bbox_sql_from_numbers(*LONDON))
    assert src.streaming_blocked is False


def test_guard_blocks_a_whole_world_viewport():
    src = _guard_source()
    assert not src._can_read_raw(OvertureSource.bbox_sql_from_numbers(-180, -85, 180, 85))
    assert src.streaming_blocked is True


def test_guard_blocks_on_area_even_when_few_files_are_touched():
    """Area is the point: one enormous part file is still an unaffordable viewport."""
    src = _guard_source(files=[_part(0, -180, -85, 180, 85, rows=10)])
    assert src._can_read_raw(OvertureSource.bbox_sql_from_numbers(*LONDON))
    assert not src._can_read_raw(OvertureSource.bbox_sql_from_numbers(-60, -30, 60, 30))


def test_guard_blocks_on_file_count_even_for_a_modest_area():
    narrow = [_part(i, -1 + i * 0.01, 50, -0.99 + i * 0.01, 51) for i in range(40)]
    src = _guard_source(files=narrow, storage=OvertureStorage(max_stream_files=4))
    assert not src._can_read_raw(OvertureSource.bbox_sql_from_numbers(-1, 50, -0.5, 51))


def test_guard_is_bypassed_when_full_resolution_is_local():
    """With full resolution spilled to disk there is no remote scan to protect against."""
    src = _guard_source(storage=OvertureStorage(full_res="local"))
    assert src._can_read_raw(OvertureSource.bbox_sql_from_numbers(-180, -85, 180, 85))


def test_guard_falls_back_to_the_configured_bbox_when_given_none():
    """The selection path has no viewport; the source's own extent is the sane default."""
    src = _guard_source()
    assert src._can_read_raw(None)
    src_nobox = _guard_source(bbox=None)
    assert not src_nobox._can_read_raw(None)


# ---- the remote read fragment ----------------------------------------------------

def test_read_sql_narrows_to_the_intersecting_files():
    src = _guard_source()
    src._spec = THEME_SPECS["buildings/building"]
    sql = src._read_sql(OVERTURE_REMOTE, OvertureSource.bbox_sql_from_numbers(*LONDON))
    assert sql.startswith("(SELECT") and "read_parquet([" in sql
    # London straddles the meridian, so it lands in 2 of the 36 fake strips - the point
    # is that the read is pruned to them and not to the whole catalogue
    n_files = sql.count("https://example.invalid")
    assert 0 < n_files <= 2 < len(src._catalog.files)
    # and the nested Overture columns are flattened on the way through
    assert "bbox.xmin AS xmin" in sql
    assert "geometry AS geom" in sql
    assert 'names."primary" AS name' in sql


def test_read_sql_caps_the_file_list_at_the_stream_budget():
    files = [_part(i, -1, 50, 1, 52) for i in range(20)]  # all overlap
    src = _guard_source(files=files, storage=OvertureStorage(max_stream_files=3))
    src._spec = THEME_SPECS["buildings/building"]
    sql = src._read_sql(OVERTURE_REMOTE, OvertureSource.bbox_sql_from_numbers(-0.5, 50.5, 0.5, 51.5))
    assert sql.count("https://example.invalid") == 3


def test_read_sql_never_emits_an_empty_file_list():
    """read_parquet([]) is a parse error; a viewport off the data must still build SQL."""
    src = _guard_source(files=[_part(0, -1, 50, 1, 52)])  # data only near London
    src._spec = THEME_SPECS["buildings/building"]
    sql = src._read_sql(OVERTURE_REMOTE, OvertureSource.bbox_sql_from_numbers(120, -80, 121, -79))
    assert sql.count("https://example.invalid") == 1


def test_read_sql_delegates_local_tile_paths_to_the_parent():
    src = _guard_source()
    src._partition_columns = []
    assert src._read_sql("/tmp/z6.parquet") == "read_parquet('/tmp/z6.parquet')"


# ---- storage configuration -------------------------------------------------------

def test_tiles_local_requires_a_bbox():
    m = Map()
    with pytest.raises(ValueError, match="needs a bbox"):
        m.add_overture("x", theme="buildings")


def test_full_res_remote_is_the_default_and_skips_the_local_spill():
    assert OvertureStorage().full_res == "remote"
    assert OvertureSource._persist_full_res is False


def _signature_source(storage=None, policy=None):
    src = _guard_source(storage=storage)
    if policy is not None:
        src._policy = policy
    return src


def test_build_signature_tracks_settings_that_change_the_tiles():
    """A pyramid cached under a different cutoff/policy is stale even though its files are
    all present and its bbox covers the request - the bug that made z14 keep rendering an
    aggregated tile after the cutoff default changed."""
    base = _signature_source()._build_signature()
    assert _signature_source()._build_signature() == base

    other_cutoff = _signature_source(OvertureStorage(stream_cutoff_zoom=None))
    assert other_cutoff._build_signature() != base

    other_full_res = _signature_source(OvertureStorage(full_res="local"))
    assert other_full_res._build_signature() != base


def test_build_signature_ignores_render_time_guard_settings():
    """Guard thresholds gate reads, not builds - tuning them must not discard a pyramid."""
    base = _signature_source()._build_signature()
    tweaked = _signature_source(OvertureStorage(max_stream_files=2, max_stream_area=1.0))
    assert tweaked._build_signature() == base


def test_build_signature_captures_policy_calibration():
    """DensityPolicy bakes the mapso.config constants into instance attributes, so tuning
    TARGET_BIN_PX_NONPOINT / MAX_FEATURES_PER_BIN invalidates the cache too."""
    from mapso.simplification.policies import DensityPolicy

    base = _signature_source(policy=DensityPolicy())._build_signature()
    assert _signature_source(policy=DensityPolicy(target_per_bin=16.0))._build_signature() != base
    assert _signature_source(policy=DensityPolicy(max_features_per_bin=99))._build_signature() != base
    assert _signature_source(policy=DensityPolicy(target_bin_px_nonpoint=9))._build_signature() != base


def test_pyramid_stops_at_zoom_12_by_default():
    """Deeper levels approach full resolution, which streaming already covers, so they
    mostly cost disk - a London places extract went 115MB -> 38MB at this cutoff."""
    assert OvertureStorage().stream_cutoff_zoom == 12


# ---- freshness -------------------------------------------------------------------

def test_pinned_release_never_touches_the_network():
    from mapso.map.sources.overture import catalog as cat

    def explode(*a, **k):
        raise AssertionError("resolve_release must not fetch for a pinned release")

    original, cat._fetch = cat._fetch, explode
    try:
        assert cat.resolve_release("2026-08-19.0") == "2026-08-19.0"
    finally:
        cat._fetch = original


def test_latest_is_never_served_from_cache(tmp_path, monkeypatch):
    """Caching the root catalogue would hide a new Overture release behind an unchanged
    cache key - so a rerun must re-ask what 'latest' means, every time."""
    from mapso.map.sources.overture import catalog as cat

    monkeypatch.setenv("MAPSO_CACHE_DIR", str(tmp_path))
    calls = []

    class _Response:
        def __init__(self, body): self._body = body
        def read(self): return self._body
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_urlopen(url, timeout=None):
        calls.append(url)
        return _Response(b'{"latest": "2026-99-99.0"}')

    monkeypatch.setattr(cat.urllib.request, "urlopen", fake_urlopen)
    assert cat.resolve_release("latest") == "2026-99-99.0"
    assert cat.resolve_release("latest") == "2026-99-99.0"
    assert len(calls) == 2, "the root catalogue must be re-fetched, not cached"


def test_fetch_falls_back_to_a_stale_copy_when_offline(tmp_path, monkeypatch):
    """Re-fetching every run must not make a flaky network a hard failure."""
    from mapso.map.sources.overture import catalog as cat

    monkeypatch.setenv("MAPSO_CACHE_DIR", str(tmp_path))
    cached = tmp_path / "root-catalog.json"
    cached.write_text('{"latest": "2026-08-19.0"}')

    def offline(*a, **k):
        raise OSError("network down")

    monkeypatch.setattr(cat.urllib.request, "urlopen", offline)
    assert cat.resolve_release("latest") == "2026-08-19.0"


def test_fetch_raises_when_offline_with_nothing_cached(tmp_path, monkeypatch):
    from mapso.map.sources.overture import catalog as cat

    monkeypatch.setenv("MAPSO_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(cat.urllib.request, "urlopen",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("network down")))
    with pytest.raises(OSError, match="network down"):
        cat.resolve_release("latest")


# ---- integration (network) -------------------------------------------------------

@network
def test_catalogue_prunes_london_buildings_to_a_handful_of_files():
    from mapso.map.sources.overture.catalog import OvertureCatalog
    catalog = OvertureCatalog("buildings", "building")
    assert catalog.row_count > 1_000_000_000
    n_files, n_rows = catalog.estimate(*LONDON)
    assert 0 < n_files <= 8, f"expected a handful of files for London, got {n_files}"
    assert n_files < len(catalog.files) / 10


@network
def test_builds_renders_and_streams(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    m = Map()
    m.add_overture("poi", theme="places", bbox=LONDON)
    src = m.sources["poi"]

    assert src.geometry_types == {"POINT": pytest.approx(src.geometry_types["POINT"])}
    assert max(src._zoom_levels) == 12  # the default cutoff, not the policy's choice
    assert set(src._dimensions) == {"category", "country"}
    # tile-internal columns must not surface as filterable data
    assert not {"lon_bin", "lat_bin", "geom_family"} & set(src.columns)

    city = "POLYGON((-0.14 51.50, -0.11 51.50, -0.11 51.52, -0.14 51.52, -0.14 51.50))"
    world = "POLYGON((-180 -85, 180 -85, 180 85, -180 85, -180 -85))"

    assert len(src.get_data(6, world).pl()) > 0          # aggregated tile
    assert len(src.get_data(16, city).pl()) > 0          # streamed full resolution
    assert src.streaming_blocked is False

    # a viewport too wide to stream falls back to a tile rather than scanning the planet
    src.get_data(16, world).pl()
    assert src.streaming_blocked is True


@network
def test_pyramid_cache_is_reused_and_keyed_on_the_input(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    storage = OvertureStorage(stream_cutoff_zoom=8)

    def add(bbox):
        m = Map()
        m.add_overture("poi", theme="places", bbox=bbox, storage=storage)
        return m.sources["poi"]

    first = add(LONDON)
    assert first._from_cache is False
    manifest = Path("temp/poi/manifest.json")
    assert manifest.is_file()

    # an identical rerun reuses the build rather than re-downloading
    assert add(LONDON)._from_cache is True

    # a different bbox pulls different rows, so it is different data: rebuild
    assert add((-0.2, 51.46, -0.05, 51.54))._from_cache is False

    # the fingerprint identifies the release, so a new Overture release invalidates it
    recorded = json.loads(manifest.read_text())["data_fingerprint"]
    assert recorded.startswith(first.release)


@network
def test_data_fingerprint_tracks_the_release_and_files():
    from mapso.map.sources.overture.catalog import OvertureCatalog

    src = _guard_source()
    src._catalog = OvertureCatalog("places", "place")
    src.release = src._catalog.release
    baseline = src._data_fingerprint()
    assert src._data_fingerprint() == baseline  # stable

    src.release = "2026-07-22.0"
    assert src._data_fingerprint() != baseline
