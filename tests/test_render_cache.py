"""
Tests for the view-update render cache:

- WORLD regime (render reads the coarsest, most aggregated tile): the layer holds the
  whole-world dataset, set once; returning to whole-world view re-pushes the cached
  GeoJSON without a query, and rebuilds it only when the filters changed.
- DYNAMIC regime (any finer zoom): the layer holds a BUFFERED superset of the viewport;
  a refetch happens only when the viewport escapes that superset or the zoom moves more
  than the hysteresis band. Small pans/zooms cost nothing.
- The bounds selection (data_in_bounds) always tracks the exact current viewport, even
  when the render push is skipped.
"""
import pytest

from mapso import synthetic
from mapso.config import ZOOM_SIMPLIFICATION_STEP
from mapso.map import Map
from mapso.map.config import MIN_ZOOM_SIMPLIFIED
from mapso.simplification import NoSimplification
from testutil import FixedPlanPolicy


@pytest.fixture
def agg_map():
    # fixed pyramid (policy min 0 -> clamped to the MIN_ZOOM_SIMPLIFIED floor 4, max 8)
    df = synthetic.clustered_points(n=2000, clusters=6)
    m = Map(render="geojson", render_buffer_fraction=0.2, zoom_hysteresis=1.0)
    m.add_data("pts", df, storage="geoparquet", selected_by=["bounds"],
               simplification=FixedPlanPolicy())
    m.add_layer("pts", "circle")
    m.show()
    return m


class Counters:
    """Count source.plan_render (fetch planning: count scans) and widget set_data pushes."""

    def __init__(self, m, src):
        self.plan = 0
        self.pushed = []
        orig_plan = src.plan_render
        orig_set_data = m.m.set_data

        def counting_plan(*args, **kwargs):
            self.plan += 1
            return orig_plan(*args, **kwargs)

        def counting_set_data(layer_name, data, *args, **kwargs):
            self.pushed.append(data)
            return orig_set_data(layer_name, data, *args, **kwargs)

        src.plan_render = counting_plan
        m.m.set_data = counting_set_data


def view(m, zoom, west, south, east, north):
    m._handle_update({
        "type": "change",
        "name": "view_state",
        "new": {"zoom": zoom, "bounds": {
            "_sw": {"lng": west, "lat": south}, "_ne": {"lng": east, "lat": north}}},
    })


def dynamic_zoom(src):
    """A zoom in the dynamic (per-viewport) regime, or skip the test if there is none."""
    zoom = src.max_zoom_simplified
    if zoom <= 0 or src.renders_coarsest_tile(zoom):
        pytest.skip("no dynamic-regime zoom for this dataset")
    return zoom


def test_world_view_sets_layer_once(agg_map):
    m, src = agg_map, agg_map.sources["pts"]
    c = Counters(m, src)

    assert src.renders_coarsest_tile(0.5)
    view(m, 0.5, -180, -85, 180, 85)
    # initial layer data is already the whole-world dataset: no query, no push
    assert c.plan == 0 and c.pushed == []

    # panning while whole-world: still nothing
    view(m, 0.5, -170, -80, 170, 80)
    assert c.plan == 0 and c.pushed == []


def test_small_pan_within_buffer_skips_refetch(agg_map):
    m, src = agg_map, agg_map.sources["pts"]
    c = Counters(m, src)
    zoom = dynamic_zoom(src)

    view(m, zoom, -30, 30, 40, 70)
    assert c.plan == 1
    assert len(c.pushed) == 1  # one layer

    # small pan, still inside the buffered bounds (20% margin: -44/22/54/78)
    view(m, zoom, -25, 35, 45, 75)
    assert c.plan == 1 and len(c.pushed) == 1

    # pan past the buffered east edge (54) -> refetch
    view(m, zoom, 30, 30, 100, 70)
    assert c.plan == 2 and len(c.pushed) == 2


def test_zoom_hysteresis(agg_map):
    m, src = agg_map, agg_map.sources["pts"]
    c = Counters(m, src)
    zoom = dynamic_zoom(src)

    view(m, zoom, -30, 30, 40, 70)
    assert c.plan == 1

    # half a level deeper (bounds shrink toward the centre): inside the hysteresis
    # band AND inside the buffered bounds -> no refetch
    view(m, zoom + 0.5, -17.5, 40, 22.5, 60)
    assert c.plan == 1

    # 1.5 levels past the last fetch -> refetch, even though still inside the buffer
    view(m, zoom + 1.5, -8.75, 45, 11.25, 55)
    assert c.plan == 2


def test_budget_downgraded_plan_refetches_on_zoom_in(agg_map):
    # Past the pyramid top every zoom maps to the same "full-res" level, so the level test
    # alone never refetches there. But the feature budget can downgrade a full-res render
    # to a tile (a dense, wide viewport); zooming in shrinks the viewport, so the raw read
    # may now fit - the cache must notice the stored plan is not what the zoom implies.
    # (Overture buildings over London stayed on the z12 tile all the way to z19.)
    m, src = agg_map, agg_map.sources["pts"]
    c = Counters(m, src)
    zoom = src.max_zoom_simplified + 1.5  # full-res zoom
    assert src.path_for_zoom(zoom)[1] is True

    budget = src.RENDER_FEATURE_BUDGET
    src.RENDER_FEATURE_BUDGET = -1  # no count fits (even 0 rows) -> coarsest tile
    view(m, zoom, -30, 30, 40, 70)
    src.RENDER_FEATURE_BUDGET = budget
    assert c.plan == 1
    assert m.render_state["pts"]["plan"][1] is False  # downgraded, not raw

    # inside the hysteresis band: still no refetch, downgraded or not
    view(m, zoom + 0.5, -17.5, 40, 22.5, 60)
    assert c.plan == 1

    # past the band, same matched level, viewport inside the buffer: the stale plan refetches
    view(m, zoom + 1.5, -8.75, 45, 11.25, 55)
    assert c.plan == 2
    assert "over budget" in m.last_source_update["pts"]["reason"]
    assert m.render_state["pts"]["plan"][1] is True  # now raw

    # once the plan matches the zoom, further zooming is free again
    view(m, zoom + 3.0, -2, 48, 4, 52)
    assert c.plan == 2
    assert "render plan is unchanged" in m.last_source_update["pts"]["reason"]


def test_min_zoom_floor_clamps_pyramid_and_extends_world_regime(agg_map):
    m, src = agg_map, agg_map.sources["pts"]
    # the fixture's fixed policy asks for min_zoom=0; the config floor must raise it
    assert src.min_zoom_simplified == MIN_ZOOM_SIMPLIFIED
    # the world (coarsest-tile) regime therefore covers everything below the floor and the
    # one tile step above it (the step is a tuning knob, so it is read, not pinned)
    top_of_world = MIN_ZOOM_SIMPLIFIED + ZOOM_SIMPLIFICATION_STEP
    assert src.renders_coarsest_tile(MIN_ZOOM_SIMPLIFIED - 0.1)
    assert src.renders_coarsest_tile(top_of_world - 0.1)
    assert not src.renders_coarsest_tile(top_of_world)

    c = Counters(m, src)
    # below that boundary: the static whole-world layer, no query
    view(m, top_of_world - 0.1, -180, -85, 180, 85)
    assert c.plan == 0 and c.pushed == []


def test_pyramid_floor_not_applied_when_pyramid_does_not_reach_it():
    # sparse data + a shallow fixed pyramid (max 2 < floor 4): the floor would leave an
    # empty pyramid, so it stays off and the pyramid keeps its own start
    df = synthetic.uniform_points(n=40, bbox=(-10, 35, 30, 65))
    m = Map(render="geojson")
    m.add_data("d", df, storage="geoparquet", simplification=FixedPlanPolicy(min_zoom=0, max_zoom=2))
    src = m.sources["d"]
    assert src.min_zoom_simplified == 0
    assert src.max_zoom_simplified == 2
    assert src.renders_coarsest_tile(0.5)
    assert not src.renders_coarsest_tile(2.5)


def test_zoom_change_without_plan_change_does_not_refetch():
    # a no-simplification source renders the same full-res data at every zoom, so a zoom
    # move beyond the hysteresis band must NOT refetch identical data. (Sparse data so the
    # clustering deepener adds no tile: then the source truly has no coarsest tile.)
    df = synthetic.uniform_points(n=40, bbox=(-10, 35, 30, 65))
    m = Map(render="geojson", render_buffer_fraction=0.2, zoom_hysteresis=1.0)
    m.add_data("d", df, storage="geoparquet", simplification=NoSimplification())
    m.add_layer("d", "circle")
    m.show()
    src = m.sources["d"]
    c = Counters(m, src)

    view(m, 0.5, -30, 30, 40, 70)
    assert c.plan == 1  # first dynamic view (this source has no coarsest tile)

    # a real zoom event also changes the bounds; these stay inside the buffered superset
    view(m, 3.5, -25, 35, 45, 75)
    assert c.plan == 1  # zoom moved 3.0 >= 1.0, but the render plan is unchanged
    assert "skipped refetch" in m.last_source_update["d"]["action"]
    assert "render plan is unchanged" in m.last_source_update["d"]["reason"]

    view(m, 3.5, 30, 30, 100, 70)
    assert c.plan == 2  # the viewport left the buffered bounds


def test_world_reentry_pushes_cached_geojson(agg_map):
    m, src = agg_map, agg_map.sources["pts"]
    c = Counters(m, src)
    zoom = dynamic_zoom(src)

    view(m, zoom, -30, 30, 40, 70)
    assert c.plan == 1

    # zoom out to the world regime: the layer is re-set from the cached world GeoJSON -
    # no query, no plan, and the cached object is pushed verbatim (the circle layer
    # renders from the centroid source)
    assert src.renders_coarsest_tile(1.0)
    view(m, 1.0, -180, -85, 180, 85)
    assert c.plan == 1
    assert any(p is src.world_centroid_geojson for p in c.pushed)

    # and further whole-world panning stays cheap
    view(m, 1.0, -170, -80, 170, 80)
    assert c.plan == 1


def test_world_cache_rebuilt_when_filters_change(agg_map):
    m, src = agg_map, agg_map.sources["pts"]
    c = Counters(m, src)
    zoom = dynamic_zoom(src)

    m.add_filter("pts", "category")
    view(m, zoom, -30, 30, 40, 70)
    assert c.plan == 1

    # narrow the filter while zoomed in: the dynamic view re-fetches, but the cached
    # world GeoJSON (built before the filter existed) is now stale
    flt = next(iter(m.filters["pts"].values()))
    m._update_filter_property("pts", flt.name, {"selected": ["alpha"]})
    assert c.plan == 2  # _rerender_source re-fetched the dynamic view

    # returning to the world view must rebuild (not re-push) the world dataset
    view(m, 1.0, -180, -85, 180, 85)
    assert c.plan == 3
    assert any(p is src.world_centroid_geojson for p in c.pushed)
    # and the rebuilt world dataset honours the filter
    cats = {f["properties"]["category"] for f in src.world_geojson["features"]}
    assert cats == {"alpha"}


def test_debug_summary_reports_state(agg_map):
    m, src = agg_map, agg_map.sources["pts"]
    Counters(m, src)  # patches plan_render; this test asserts on the summary, not the counts
    zoom = dynamic_zoom(src)

    view(m, zoom, -30, 30, 40, 70)
    s = m._debug_summary()
    assert "last event   : view_state" in s
    assert "refetched" in s and "first dynamic view" in s
    assert "fetched at zoom" in s and "buffered bounds" in s

    # small pan inside the buffer -> skip, and the summary says so
    view(m, zoom, -25, 35, 45, 75)
    s = m._debug_summary()
    assert "skipped refetch" in s and "inside buffered bounds" in s

    # world reentry -> cached push
    view(m, 1.0, -180, -85, 180, 85)
    s = m._debug_summary()
    assert "pushed cached world GeoJSON" in s
    assert "coarsest tile" in s and "cache fresh" in s


def test_bounds_selection_tracks_actual_viewport_when_render_skipped(agg_map):
    m, src = agg_map, agg_map.sources["pts"]
    c = Counters(m, src)
    zoom = dynamic_zoom(src)

    # whole-world viewport at a dynamic zoom; the buffer is the whole world, so any
    # subsequent viewport is "inside" it and the render push is skipped
    view(m, zoom, -180, -85, 180, 85)
    n_first = int(m.get_data_in_bounds("pts", full_resolution=False).pl()["n_geoms_aggregated"].sum())
    assert n_first == 2000  # aggregation conserves the feature count

    # pan to the western half: no refetch, but the bounds selection tracks the new
    # (smaller) viewport exactly
    view(m, zoom, -180, -85, 0, 85)
    assert c.plan == 1
    n_second = int(m.get_data_in_bounds("pts", full_resolution=False).pl()["n_geoms_aggregated"].sum())
    assert 0 < n_second < n_first
