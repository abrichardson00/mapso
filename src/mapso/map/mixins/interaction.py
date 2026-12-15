"""InteractionMixin: interaction methods for Map (see map.py). Mixed into Map; relies on the
shared instance state set up in Map.__init__."""

import os
from collections.abc import Callable
from copy import deepcopy
from typing import TYPE_CHECKING

import numpy as np

from mapso.logs import LOGGER
from mapso.map.config import FULL_RES_ZOOM as _FULL_RES_ZOOM
from mapso.map.helpers import (
    GLOBAL_MAP_BOUNDS_WKT,
    bounds_numbers_to_wkt,
    buffer_bounds_numbers,
    geojson_polygon_to_wkt,
    maplibre_bounds_to_numbers,
    maplibre_bounds_to_wkt,
    wkt_bounds_to_numbers,
)
from mapso.map.sources import ParquetSource

if TYPE_CHECKING:  # the mixin is only ever mixed into Map, which imports this module
    from mapso.map.map import Map


class InteractionMixin:

    def _handle_view_update(self, new_zoom: float, new_bounds_wkt: str, new_bounds_nums: tuple | None = None):
        """
        Update the map's data after a view change. Two regimes, per source:

        - WORLD (the render at this zoom reads the coarsest, most aggregated tile): the
          layer holds the whole-world dataset, set once - re-pushed from the world cache
          only when it is currently showing per-viewport data instead, or its filters
          changed. No per-pan fetches.
        - DYNAMIC (any finer zoom): the layer holds a BUFFERED superset of the viewport
          (Map.render_buffer_fraction, per side). A refetch happens only when the viewport
          leaves that superset or the zoom moves more than Map.zoom_hysteresis levels -
          small pans/zooms cost nothing.

        The bounds selection (data_in_bounds) is independent of both: it always tracks the
        exact current viewport, pinned to the render's file choice so it costs no count
        scans (it's lazy - materialized only when a user reads it).
        """
        self.bounds_wkt = new_bounds_wkt
        self.current_zoom = new_zoom
        if new_bounds_nums is None:
            new_bounds_nums = wkt_bounds_to_numbers(new_bounds_wkt)
        west, south, east, north = new_bounds_nums

        if self.bounds_wkt != self.old_bounds_wkt:
            for source_name, source in self.sources.items():
                if not isinstance(source, ParquetSource):
                    continue

                LOGGER.debug("zoom %s -> %s", self.prev_zoom, self.current_zoom)
                filter_sql = self._build_source_filter_sql(source_name, self.current_zoom)
                weight_sql = self._build_time_weight_sql(source_name, self.current_zoom)
                # raw (un-widened) filter for the full-resolution / selective-fallback path
                raw_filter_sql = self._build_source_filter_sql(source_name, _FULL_RES_ZOOM)

                if self._is_tiled(source_name):  # vector tiles: the browser fetches its own
                    self._tiled_view_update(source_name, filter_sql, weight_sql, raw_filter_sql,
                                            (west, south, east, north))
                    continue

                if source.renders_coarsest_tile(self.current_zoom):
                    # ---- world regime: whole-world dataset on the layer, set once ----
                    self.render_state.pop(source_name, None)
                    if not self.world_layer_active.get(source_name, True):
                        if self.world_filter_sig.get(source_name) == self._source_filter_signature(source_name):
                            self._push_world_cache(source_name)
                            action, reason = "pushed cached world GeoJSON", "filters unchanged"
                        else:  # filters changed since the cache was built: rebuild it
                            data = source.get_data(
                                0,
                                GLOBAL_MAP_BOUNDS_WKT,
                                filter_sql,
                                weight_sql,
                                raw_filter_sql,
                                labels=True,
                            )
                            self._update_layer_data(source_name, data)
                            self._refresh_world_cache(source_name)
                            action, reason = "rebuilt world GeoJSON", "filters changed since cache was built"
                        self.world_layer_active[source_name] = True
                    else:
                        action, reason = "no push", "layer already holds the whole-world dataset"
                    self.last_source_update[source_name] = {"regime": "world", "action": action, "reason": reason}
                    sel_plan = source.path_for_zoom(self.current_zoom)
                else:
                    # ---- dynamic regime: buffered fetch, refetch only on escape ----
                    state = self.render_state.get(source_name)
                    buffered = buffer_bounds_numbers(west, south, east, north, self.render_buffer_fraction)
                    if state is None:
                        refetch, reason = True, "first dynamic view"
                    elif state["buf"] is None:
                        refetch, reason = False, "last fetch was whole-world: covers any viewport"
                    elif buffered is None:
                        refetch, reason = True, "antimeridian-crossing viewport: fetched globally"
                    else:
                        dz = abs(self.current_zoom - state["zoom"])
                        level_changed = (
                            source.matched_zoom_level(state["zoom"])
                            != source.matched_zoom_level(self.current_zoom)
                        )
                        # the last fetch may have been DOWNGRADED by the feature budget
                        # (plan_render stepped to a coarser tile than the zoom implies). The
                        # viewport shrinks as the user zooms in, so the budget may now allow
                        # the finer source - that plan is stale even though the zoom-matched
                        # level did not change (past the pyramid top it never changes).
                        plan_downgraded = state["plan"] != source.path_for_zoom(self.current_zoom)
                        zoom_reason = ""
                        if dz >= self.zoom_hysteresis and (level_changed or plan_downgraded):
                            # the hysteresis band only matters when the zoom actually picks a
                            # different file; a source with no simplified tiles (or past its
                            # last level) renders the same data at every zoom
                            what = "render level changed" if level_changed else "last plan was over budget"
                            zoom_reason = f"zoom moved {dz:.2f} >= {self.zoom_hysteresis} ({what})"
                        bounds_reason = ""
                        if not (
                            state["buf"][0] <= west
                            and east <= state["buf"][2]
                            and state["buf"][1] <= south
                            and north <= state["buf"][3]
                        ):
                            bounds_reason = "viewport left the buffered bounds"
                        refetch = bool(zoom_reason or bounds_reason)
                        if zoom_reason or bounds_reason:
                            reason = " + ".join(r for r in (zoom_reason, bounds_reason) if r)
                        else:
                            reason = "inside buffered bounds and zoom hysteresis"
                            if dz >= self.zoom_hysteresis:
                                reason += f" (zoom moved {dz:.2f}, but the render plan is unchanged)"
                    if refetch:
                        if buffered is None:
                            fetch_bounds_wkt, buf = GLOBAL_MAP_BOUNDS_WKT, None
                        else:
                            fetch_bounds_wkt, buf = bounds_numbers_to_wkt(*buffered), buffered
                        bbox = source.bbox_sql(fetch_bounds_wkt)
                        plan = source.plan_render(self.current_zoom, bbox, filter_sql, raw_filter_sql)
                        data = source.build_relation(*plan, bbox, filter_sql, weight_sql, raw_filter_sql,
                                                     labels=True)
                        self._update_layer_data(source_name, data)
                        self.world_layer_active[source_name] = False
                        self.render_state[source_name] = {"zoom": self.current_zoom, "buf": buf, "plan": plan}
                        LOGGER.debug("refetched %s at zoom %s (buffered bounds)", source_name, self.current_zoom)
                        action = "refetched"
                    else:
                        LOGGER.debug("viewport inside last buffered bounds; skipping refetch for %s", source_name)
                        action = "skipped refetch"
                    self.last_source_update[source_name] = {"regime": "dynamic", "action": action, "reason": reason}
                    sel_plan = self.render_state[source_name]["plan"]

                # bounds selection: always the exact current viewport, pinned to the
                # render's file choice (no count scans; lazy until materialized)
                self.data_in_bounds[source_name] = source.build_relation(
                    *sel_plan,
                    source.bbox_sql_from_numbers(west, south, east, north),
                    filter_sql,
                    weight_sql,
                    raw_filter_sql,
                )

            # synced controls follow the viewport (crossfilter, ControlsMixin)
            self._refresh_controls()

        self.old_bounds_wkt = self.bounds_wkt
        self.prev_zoom = self.current_zoom

    def on_update(self, callback: Callable[["Map"], None]) -> "Map":
        """
        Register a function to run after each map interaction (pan, click, polygon
        draw/select). Useful in non-reactive frontends like Jupyter to refresh an
        output when the selection changes. Returns self so calls can be chained.
        """
        self._update_callbacks.append(callback)
        return self

    def _debug_summary(self) -> str:
        """
        A human-readable summary of the map's current state, for debugging what the
        view-update logic is doing: the last widget event, the current view, and per
        source the regime, what the last view update did (refetch / skipped / world
        cache push, and why), the render-cache state, and the world-cache freshness.

        In a marimo notebook, put this in a cell that references the map (e.g. just
        ``m._debug_summary()``) and it refreshes on every map interaction, since the
        map is a reactive UI element.
        """
        lines = [
            f"last event   : {self.last_event}",
            f"zoom         : {self.current_zoom}  (prev: {self.prev_zoom})",
        ]
        if self.bounds_wkt:
            west, south, east, north = wkt_bounds_to_numbers(self.bounds_wkt)
            lines.append(f"bounds       : west={west:g} south={south:g} east={east:g} north={north:g}")
        else:
            lines.append("bounds       : (no view yet)")
        lines.append(
            f"render cache : buffer fraction {self.render_buffer_fraction}, " f"zoom hysteresis {self.zoom_hysteresis}"
        )
        lines.append("sources:")
        for name, source in self.sources.items():
            if not isinstance(source, ParquetSource):
                lines.append(f"  {name}: {type(source).__name__} (dynamic source - no render cache)")
                continue
            zoom = self.current_zoom if self.current_zoom is not None else 0
            lines.append(f"  {name}: {source.describe_zoom_regime(zoom)}")
            if self._is_tiled(name):
                lines.append(f"    vector tiles: version {self._tile_versions.get(name, 0)}, "
                             f"{sum(1 for k in self._tile_cache if k[0] == name)} cached in Python")
            last = self.last_source_update.get(name)
            if last:
                lines.append(f"    last update: {last['action']} - {last['reason']}")
            state = self.render_state.get(name)
            if state is not None:
                buf = state["buf"]
                buf_s = "global" if buf is None else f"({buf[0]:g},{buf[1]:g})-({buf[2]:g},{buf[3]:g})"
                path, is_raw = state["plan"]
                lines.append(
                    f"    render st  : fetched at zoom {state['zoom']}, buffered bounds "
                    f"{buf_s}, file {os.path.basename(path)} {'(raw)' if is_raw else '(aggregated)'}"
                )
            fresh = self.world_filter_sig.get(name) == self._source_filter_signature(name)
            n_client = sum(1 for f in self.filters.get(name, {}).values() if f.client_side)
            n_server = len(self.filters.get(name, {})) - n_client
            lines.append(
                f"    world layer: {'active' if self.world_layer_active.get(name) else 'not shown'}, "
                f"cache {'fresh' if fresh else 'STALE (filters changed)'}"
            )
            lines.append(f"    filters    : {n_server} server-side, {n_client} client-side")
        return "\n".join(lines)

    def _handle_update(self, change: dict):
        """
        Apply a maplibre widget trait change to the map's state. Wired to the widget in
        show(); frontends may also call it from their own observers.
        """
        name = change.get("name")
        if change["type"] == "change" and name:
            self.last_event = name

        if change["type"] == "change" and name == "view_state":
            bounds = change["new"]["bounds"]
            bounds_wkt = maplibre_bounds_to_wkt(bounds)
            self._handle_view_update(change["new"]["zoom"], bounds_wkt, maplibre_bounds_to_numbers(bounds))

        if change["type"] == "change" and name == "clicked":
            self._stamp_gesture("click")
            self.new_click = np.array([change["new"]["lng"], change["new"]["lat"]])
            # the view doesn't change on a click, so this is exactly the click's zoom -
            # the click selection's default pick radius is a screen-pixel count at THIS zoom
            self.click_zoom = self.current_zoom
            self.old_click = np.array([181, 91])
            if "old" in change and len(change["old"]) > 0:
                self.old_click = np.array([change["old"]["lng"], change["old"]["lat"]])

        if change["type"] == "change" and name == "draw_features_created":
            for created in change["new"]:
                if created["id"] not in self.drawn_polygons:
                    self.drawn_polygons[created["id"]] = geojson_polygon_to_wkt(created["geometry"])
                    self._update_selection_data(polygon_id=created["id"])

        if change["type"] == "change" and name == "draw_features_updated":
            for updated in change["new"]:
                self.drawn_polygons[updated["id"]] = geojson_polygon_to_wkt(updated["geometry"])
                self._update_selection_data(polygon_id=updated["id"])

        if change["type"] == "change" and name == "draw_features_deleted":
            for deleted in change["new"]:
                if deleted["id"] in self.drawn_polygons:
                    self._delete_polygon_selection_data(deleted["id"])

        # a 'created' event can also change the selection without a separate
        # 'selected' event, so this branch handles 'created' too
        if change["type"] == "change" and name in ("draw_features_selected", "draw_features_created"):
            self.selected_polygon_ids = set()
            self.not_selected_polygon_ids = set()
            for selected in change["new"]:
                self.selected_polygon_ids.add(selected["id"])
                if selected["id"] not in self.drawn_polygons:
                    self.drawn_polygons[selected["id"]] = geojson_polygon_to_wkt(selected["geometry"])
                    self._update_selection_data(polygon_id=selected["id"])
            for polygon_id in self.drawn_polygons:
                if polygon_id not in self.selected_polygon_ids:
                    self.not_selected_polygon_ids.add(polygon_id)

        if change["type"] == "change" and name in ("draw_features_created", "draw_features_updated",
                                                   "draw_features_deleted"):
            self._stamp_gesture("polygons")

        # filter controls counting a polygon or click selection follow it (crossfilter)
        if change["type"] == "change" and name == "clicked":
            self._refresh_controls(scopes=("click",))
        elif change["type"] == "change" and name in ("draw_features_created", "draw_features_updated",
                                                     "draw_features_deleted"):
            self._refresh_controls(scopes=("polygons",))

        for callback in self._update_callbacks:
            callback(self)

    # -----------------------------------------------------
    # Functions for checking if bounds or drawn polygons have updated

    @property
    def view_bounds(self) -> tuple[float, float, float, float] | None:
        """The map's current view as ``(west, south, east, north)``, rounded to 4 decimals
        (~10 m), or None before a view has reported one. Pass it back as ``Map(bounds=...)``
        to open on this view; the docs gallery (docs/gallery.toml) takes it too."""
        view = getattr(getattr(self, "m", None), "view_state", None) or {}
        if "bounds" not in view:
            return None
        return tuple(round(v, 4) for v in maplibre_bounds_to_numbers(view["bounds"]))

    def _bounds_have_updated(self):
        """
        A one time check, which returns true only if the map bounds have been updated
        since this last time this function was called. If returns true, perhaps this
        could be used to trigger a set_data() call, updating a DynamicLayer?
        """
        have_updated = (self.bounds_wkt != self.old_bounds_wkt) or self.bound_updated_needed
        self.old_bounds_wkt = self.bounds_wkt
        self.bound_updated_needed = False
        return have_updated

    def _polygons_have_updated(self):
        """
        A one time check, which returns true only if the drawn polygons have been updated
        since this last time this function was called. If returns true, perhaps this
        could be used to trigger a set_data() call, updating a DynamicLayer?
        """
        have_updated = self.drawn_polygons != self.old_drawn_polygons
        have_updated = have_updated or (self.selected_polygon_ids != self.old_selected_polygon_ids)
        have_updated = have_updated or self.polygon_selection_update_needed
        self.old_drawn_polygons = deepcopy(self.drawn_polygons)
        self.old_selected_polygon_ids = deepcopy(self.selected_polygon_ids)
        self.polygon_selection_update_needed = False
        return have_updated
