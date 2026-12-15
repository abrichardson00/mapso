"""SelectionMixin: Map's selection methods (viewport, drawn polygons, clicks)."""
import math
import traceback
from collections.abc import Callable
from typing import Any, NamedTuple

from duckdb import DuckDBPyRelation

from mapso.config import CLICK_TOLERANCE_PX
from mapso.map.config import FULL_RES_ZOOM as _FULL_RES_ZOOM
from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT, meters_per_pixel
from mapso.map.sources import DataFrameSource, ParquetSource

_METRES_PER_DEGREE = 111_320.0  # at the equator


# selection mode -> the add_data(selected_by=...) mode it needs
SELECTION_MODES = {"viewport": "bounds", "polygons": "polygon", "click": "click"}
SELECTION_MODE_LABELS = {
    "viewport": "Viewport",
    "polygons": "Drawn polygons",
    "click": "Clicked point",
}
LATEST = "latest"
MODE_ALIASES = {"bounds": "viewport", "polygon": "polygons"}


class Selection(NamedTuple):
    """A selection as it was when it changed.

    ``mode`` is the mode it was read in ('viewport', 'polygons', 'click', or None for a
    "latest" selection with nothing selected) and ``data`` the selected features, a lazy
    DuckDB relation.
    """
    mode: str | None
    data: DuckDBPyRelation


def mode_value(mode):
    """A mode name from a name, None, or a selection-mode control (its ``.value``)."""
    value = getattr(mode, "value", mode)
    return MODE_ALIASES.get(value, value) if isinstance(value, str) else value


class SelectionMixin:

    def _selection_modes(self, source_name: str) -> list[str]:
        """The selection modes a source supports, from its add_data(selected_by=...)."""
        if source_name not in self.sources:
            raise KeyError(f"no source named {source_name!r}")
        enabled = {"bounds": self.bound_selectable_sources,
                   "polygon": self.polygon_selectable_sources,
                   "click": self.click_selectable_sources}
        return [mode for mode, need in SELECTION_MODES.items() if source_name in enabled[need]]

    def feature_count(self, source_name: str) -> int:
        """How many features the source holds, ignoring filters (from its stats, no query)."""
        if source_name not in self.sources:
            raise KeyError(f"no source named {source_name!r}")
        return int(sum(self.sources[source_name].geometry_types.values()))

    def _selection_scope(self, source_name: str, mode: str | None = None) -> str:
        """Validate a selection mode against the source; None means its first mode."""
        allowed = self._selection_modes(source_name)
        if not allowed:
            raise ValueError(f"{source_name!r} is not selectable: add it with "
                             "add_data(..., selected_by=['bounds', 'polygon', 'click'])")
        if mode is None:
            return allowed[0]
        if mode not in SELECTION_MODES:
            raise ValueError(f"unknown selection mode {mode!r}; expected one of "
                             f"{list(SELECTION_MODES)}")
        if mode not in allowed:
            raise ValueError(f"{source_name!r} can't be selected by {mode!r}: add "
                             f"{SELECTION_MODES[mode]!r} to its add_data(selected_by=...)")
        return mode

    def _latest_selection_mode(self, source_name: str) -> str | None:
        """'click' or 'polygons', whichever the reader used last; None if nothing is selected."""
        modes = [m for m in self._selection_modes(source_name) if m in ("click", "polygons")]
        if not modes:
            raise ValueError(f"{source_name!r} has no click or polygon selection to follow: "
                             "add it with selected_by=['click', 'polygon'] (or one of them)")
        latest = max(modes, key=lambda m: self._gesture_order[m])
        if self._gesture_order[latest] == 0:
            return None
        if latest == "polygons" and not self.drawn_polygons:
            return None
        return latest

    def _stamp_gesture(self, mode: str) -> None:
        """Record that the reader just selected by `mode` ('click' or 'polygons')."""
        self._gesture_order[mode] = max(self._gesture_order.values()) + 1

    def _resolve_selection_mode(self, source_name: str, mode: str | None = None) -> str | None:
        """``_selection_scope``, with "latest" resolved (possibly to None)."""
        mode = mode_value(mode)
        if mode == LATEST:
            return self._latest_selection_mode(source_name)
        return self._selection_scope(source_name, mode)

    def get_selection(self, source_name: str, mode: str | None = None,
                      full_resolution: bool = True) -> DuckDBPyRelation:
        """
        The selected features as a lazy DuckDBPyRelation (materialize with .pl()/.df()).

        In view, inside the drawn polygons, or at the last click, with every filter applied.
        ``mode`` is 'viewport', 'polygons' or 'click' (None: the source's first mode), e.g.
        the value of selection_mode_control(), or 'latest': whichever of the click or the
        drawn polygons the reader used last (no rows while there is neither).

        ``full_resolution`` (default True) returns the raw features; False returns the
        current-zoom aggregation (one row per drawn bin).
        """
        if mode_value(mode) == LATEST:
            scope = self._latest_selection_mode(source_name)
            if scope is None:  # nothing selected: no rows, with the selection's columns
                modes = self._selection_modes(source_name)
                if "click" in modes:
                    return self.get_clicked_data(source_name, full_resolution).limit(0)
                return self.get_data_in_polygons(source_name, polygon_ids=[],
                                                 full_resolution=full_resolution)
        else:
            scope = self._selection_scope(source_name, mode_value(mode))
        if scope == "polygons":
            return self.get_data_in_polygons(source_name, full_resolution=full_resolution)
        if scope == "click":
            return self.get_clicked_data(source_name, full_resolution=full_resolution)
        return self.get_data_in_bounds(source_name, full_resolution=full_resolution)

    def selection_mode_control(self, source_name: str, value: str | None = None,
                               label: str = "Selection"):
        """
        A synced select of the selection modes ``source_name`` supports.

        Its ``.value`` is a mode for get_selection; ``value`` sets the initial mode
        (default the first). Created once per source: later calls return the same control.
        """
        from mapso.widget.controls import SelectControl

        controls = self.__dict__.setdefault("_selection_mode_controls", {})
        control = controls.get(source_name)
        if control is None:
            modes = self._selection_modes(source_name)
            if not modes:
                self._selection_scope(source_name)  # raises the "not selectable" error
            if value not in modes:
                value = modes[0]
            control = controls[source_name] = SelectControl(
                {SELECTION_MODE_LABELS[m]: m for m in modes}, value=value, label=label)
            # the source's controls count this selection: re-count them on a mode change
            control.observe(lambda _change, src=source_name: self._refresh_source_controls(src),
                            names="value")
        return control

    def _refresh_source_controls(self, source_name: str) -> None:
        if not getattr(self, "crossfilter", False):
            return
        for (src, _), binding in getattr(self, "_control_bindings", {}).items():
            if src == source_name:
                binding.refresh()

    def on_selection(self, source_name: str, callback: Callable[[DuckDBPyRelation], None],
                     mode: Any = None, full_resolution: bool = True,
                     run_now: bool = True) -> Callable[[], None]:
        """
        Call ``callback(relation)`` whenever ``get_selection(source_name, mode,
        full_resolution)`` changes.

        It changes when the viewport moves ('viewport'), a polygon is drawn, edited or
        deleted ('polygons'), the map is clicked ('click'), either of those ('latest'), or
        a filter changes. ``mode`` is a mode name, None (the source's first mode), or a
        ``selection_mode_control()``, which the callback then follows. ``run_now`` calls it
        once straight away. An error in the callback is printed to stderr, not raised.

        Returns a function that unregisters the callback.
        """
        self._resolve_selection_mode(source_name, mode)  # a bad mode fails here
        last = [object()]

        def fire(*_):
            current = mode_value(mode)
            key = self._selection_key(source_name, current)
            if key == last[0]:
                return
            last[0] = key
            try:
                callback(self.get_selection(source_name, current, full_resolution))
            except Exception:
                traceback.print_exc()

        self._update_callbacks.append(fire)
        self._filter_listeners.append(fire)
        if hasattr(mode, "observe"):
            mode.observe(fire, names="value")
        if run_now:
            fire()
        else:  # from now on: only a change calls it
            last[0] = self._selection_key(source_name, mode_value(mode))

        def remove():
            for registry in (self._update_callbacks, self._filter_listeners):
                if fire in registry:
                    registry.remove(fire)
            if hasattr(mode, "unobserve"):
                mode.unobserve(fire, names="value")
        return remove

    def _current_selection(self, source_name: str, mode: Any = None,
                          full_resolution: bool = True) -> Selection:
        """The selection now, as a :class:`Selection` (its mode, and get_selection)."""
        mode = mode_value(mode)
        return Selection(self._resolve_selection_mode(source_name, mode),
                         self.get_selection(source_name, mode, full_resolution))

    def _selection_key(self, source_name: str, mode: str | None):
        """What a selection depends on: when this is unchanged, so is the selection."""
        mode = self._resolve_selection_mode(source_name, mode)
        if mode is None:  # "latest", with nothing selected
            state = None
        elif mode == "polygons":
            state = tuple(sorted(self.drawn_polygons.items()))
        elif mode == "click":
            click = self.new_click
            state = None if click is None else (float(click[0]), float(click[1]), self.click_zoom)
        else:
            state = (self.bounds_wkt, self.current_zoom)
        return mode, state, self._filter_version

    def _selection_query(self, source_name: str, shape_wkt: str, full_resolution: bool) -> DuckDBPyRelation:
        """A lazy relation of the source's filtered data intersecting `shape_wkt`, clipped to it."""
        source = self._selection_source(source_name)
        geo = source.selection_sql()
        geo.prepare(self.duckdb_con)
        zoom = _FULL_RES_ZOOM if full_resolution else (self.current_zoom if self.current_zoom is not None else 0)
        table = source.table_to_fetch(zoom, geo.envelope(shape_wkt))

        # a selection honours every filter, client-side ones too
        sql_filter_string = self._build_source_filter_sql(source_name, zoom, include_client_side=True)

        return self.duckdb_con.sql(f"""
            SELECT
                * EXCLUDE (geom, centroid),
                {geo.intersection_wkt("geom", shape_wkt)} AS geom,
                {geo.intersection_centroid_wkt("geom", shape_wkt)} AS centroid
            FROM {table}
            WHERE {geo.intersects("geom", shape_wkt)}
            {sql_filter_string}
        """)


    def _selection_source(self, source_name: str) -> ParquetSource:
        source = self.sources[source_name]
        if not hasattr(source, "selection_sql"):
            raise ValueError(f"Selection not supported for source type: {type(source).__name__}")
        return source


    def _build_polygon_selection(self, source_name: str, polygon_id: str, full_resolution: bool) -> DuckDBPyRelation:
        """Selection for one drawn polygon (independent of the viewport)."""
        return self._selection_query(source_name, self.drawn_polygons[polygon_id], full_resolution)


    def _click_point_wkt(self) -> str:
        lng, lat = (float(v) for v in self.new_click)
        return f"POINT ({lng} {lat})"


    def _click_tolerance_degrees(self, within_meters: float | None = None) -> float:
        """
        The click pick radius in degrees: `within_meters`, else CLICK_TOLERANCE_PX px at
        the click's zoom. Widened by 1/cos(lat), so it overshoots north-south (harmless).
        """
        lat = float(self.new_click[1])
        if within_meters is None:
            zoom = (self.click_zoom if self.click_zoom is not None
                    else (self.current_zoom if self.current_zoom is not None else 0))
            within_meters = CLICK_TOLERANCE_PX * meters_per_pixel(zoom, lat)
        cos_lat = max(math.cos(math.radians(lat)), 0.2)
        return within_meters / (_METRES_PER_DEGREE * cos_lat)


    def _build_click_selection(self, source_name: str, full_resolution: bool,
                               within_meters: float | None = None) -> DuckDBPyRelation:
        """Filtered features within the pick radius of the last click, nearest first."""
        source = self._selection_source(source_name)
        geo = source.selection_sql()
        geo.prepare(self.duckdb_con)
        zoom = _FULL_RES_ZOOM if full_resolution else (self.current_zoom if self.current_zoom is not None else 0)
        point = self._click_point_wkt()
        tolerance = self._click_tolerance_degrees(within_meters)
        table = source.table_to_fetch(zoom, geo.envelope(point, pad=tolerance))
        sql_filter_string = self._build_source_filter_sql(source_name, zoom, include_client_side=True)

        # planar distances: spatial's spheroid variants only accept points
        return self.duckdb_con.sql(f"""
            SELECT
                * EXCLUDE (geom, centroid),
                {geo.as_wkt("geom")} AS geom,
                {geo.centroid_wkt("geom")} AS centroid
            FROM {table}
            WHERE {geo.within("geom", point, tolerance)}
            {sql_filter_string}
            ORDER BY {geo.distance("geom", point)}
        """)


    def _update_selection_data(self, source_name: str | None = None, polygon_id: str | None = None):
        """Rebuild the cached full-resolution selection for a drawn or edited polygon."""
        if polygon_id is None:
            return

        sources_to_update = self.polygon_selectable_sources
        if source_name is not None:
            if source_name not in self.polygon_selectable_sources:
                return
            sources_to_update = [source_name]

        for source in sources_to_update:
            self.data_in_drawn_polygons[source][polygon_id] = self._build_polygon_selection(
                source, polygon_id, full_resolution=True
            )


    def _delete_polygon_selection_data(self, polygon_id: str):
        """Forget a drawn polygon and its cached selections."""
        self.drawn_polygons.pop(polygon_id, None)
        self.selected_polygon_ids.discard(polygon_id)
        self.not_selected_polygon_ids.discard(polygon_id)

        for s in self.polygon_selectable_sources:
            self.data_in_drawn_polygons[s].pop(polygon_id, None)

    
    def _empty_selection_relation(self, source_name: str, full_resolution: bool = True) -> DuckDBPyRelation:
        """A 0-row relation with the schema a selection at this resolution produces."""
        source = self._selection_source(source_name)
        geo = source.selection_sql()
        geo.prepare(self.duckdb_con)
        zoom = _FULL_RES_ZOOM if full_resolution else (self.current_zoom if self.current_zoom is not None else 0)
        table = source.table_to_fetch(zoom)
        return self.duckdb_con.sql(f"""
            SELECT
                * EXCLUDE (geom, centroid),
                {geo.as_wkt("geom")} AS geom,
                {geo.centroid_wkt("geom")} AS centroid
            FROM {table}
            WHERE 1=0
        """)


    def _union_polygon_selection(self, source_name: str, polygon_ids, full_resolution: bool) -> DuckDBPyRelation:
        """UNION ALL the per-polygon selection relations (empty relation if none)."""
        rel = None
        for polygon_id in polygon_ids:
            r = self._get_data_in_polygon(source_name, polygon_id, full_resolution=full_resolution)
            rel = r if rel is None else rel.union(r)
        return rel if rel is not None else self._empty_selection_relation(source_name, full_resolution)


    def _get_data_in_polygon(self, source_name: str, polygon_id: str, full_resolution: bool = True) -> DuckDBPyRelation:
        """The data intersecting one drawn polygon; the full-resolution one is cached."""
        if source_name not in self.polygon_selectable_sources:
            raise ValueError(f'{source_name} was not set as a polygon-selectable source.')
        if polygon_id not in self.drawn_polygons:
            raise ValueError(f'Missing data for the polygon id: {polygon_id}')
        if full_resolution:
            cached = self.data_in_drawn_polygons[source_name].get(polygon_id)
            if cached is not None:
                return cached
        return self._build_polygon_selection(source_name, polygon_id, full_resolution)


    def get_data_in_polygons(self, source_name: str | None = None, polygon_ids: list[str] | set[str] | None = None,
                             full_resolution: bool = True) -> DuckDBPyRelation | dict[str, DuckDBPyRelation]:
        """
        The data intersecting any drawn polygon, as a lazy DuckDBPyRelation.

        A dict of relations keyed by source when source_name is None. Only for sources
        added with 'polygon' in ``selected_by``. With nothing drawn the relation has 0 rows
        but the correct schema.

        :param source_name: Which data source (optional; all polygon-selectable if omitted)
        :type source_name: str
        :param polygon_ids: Optional subset of polygons to consider (see self.drawn_polygons).
        :type polygon_ids: list[str] | set[str]
        :param full_resolution: True (default) selects from the underlying full-resolution
            data; False from the current-zoom aggregation. Either way the selection
            ignores the viewport.
        :type full_resolution: bool
        :rtype: DuckDBPyRelation | dict[str, DuckDBPyRelation]
        """

        if len(self.polygon_selectable_sources) == 0:
            raise ValueError("To use this function, you need to create at least 1 source via self.add_data(..., selected_by='polygon')")

        if polygon_ids is None:
            polygon_ids = list(self.drawn_polygons.keys())

        if source_name is not None:
            if source_name not in self.polygon_selectable_sources:
                raise ValueError(f'{source_name} was not set as a polygon-selectable source.')
            return self._union_polygon_selection(source_name, polygon_ids, full_resolution)

        return {s: self._union_polygon_selection(s, polygon_ids, full_resolution) for s in self.polygon_selectable_sources}


    def _get_data_in_selected_polygons(self, source_name: str | None = None, full_resolution: bool = True) -> DuckDBPyRelation | dict[str, DuckDBPyRelation]:
        """get_data_in_polygons restricted to the selected drawn polygons."""
        return self.get_data_in_polygons(source_name, polygon_ids=self.selected_polygon_ids, full_resolution=full_resolution)


    def _get_data_in_not_selected_polygons(self, source_name: str | None = None, full_resolution: bool = True) -> DuckDBPyRelation | dict[str, DuckDBPyRelation]:
        """get_data_in_polygons restricted to the not-selected drawn polygons."""
        return self.get_data_in_polygons(source_name, polygon_ids=self.not_selected_polygon_ids, full_resolution=full_resolution)


    def get_clicked_data(self, source_name: str | None = None, full_resolution: bool = True,
                         within_meters: float | None = None) -> DuckDBPyRelation | dict[str, DuckDBPyRelation]:
        """
        The features within the pick radius of the last click, nearest first.

        A lazy DuckDBPyRelation (a dict keyed by source when source_name is None). Only for
        sources added with 'click' in ``selected_by``. Before the first click, or with
        nothing in range, it has 0 rows but the correct schema. The default pick radius is
        CLICK_TOLERANCE_PX screen pixels at the click's zoom.

        :param source_name: Which data source (optional; all click-selectable if omitted)
        :type source_name: str
        :param full_resolution: True (default) selects from the underlying full-resolution
            data; False from the current-zoom aggregation.
        :type full_resolution: bool
        :param within_meters: explicit pick radius in metres (default: screen-pixel based)
        :type within_meters: float
        :rtype: DuckDBPyRelation | dict[str, DuckDBPyRelation]
        """
        if source_name is not None and source_name not in self.click_selectable_sources:
            raise ValueError(f'{source_name} was not set as a click-selectable source.')
        if len(self.click_selectable_sources) == 0:
            raise ValueError("To use this function, you need to create at least 1 source via self.add_data(..., selected_by='click')")

        if self.new_click is None:
            if source_name is not None:
                return self._empty_selection_relation(source_name, full_resolution)
            return {s: self._empty_selection_relation(s, full_resolution)
                    for s in self.click_selectable_sources}

        if source_name is not None:
            return self._build_click_selection(source_name, full_resolution, within_meters)

        return {s: self._build_click_selection(s, full_resolution, within_meters)
                for s in self.click_selectable_sources}


    def get_data_in_bounds(self, source_name: str | None = None, full_resolution: bool = True) -> DuckDBPyRelation | dict[str, DuckDBPyRelation]:
        """
        The data intersecting the current map bounds, as a lazy DuckDBPyRelation.

        A dict of relations keyed by source when source_name is None. Only for sources
        added with 'bounds' in ``selected_by``.

        :param source_name: Which data source (optional; all bound-selectable if omitted)
        :type source_name: str
        :param full_resolution: True (default) streams every raw feature in view with the
            filters applied (zoomed out over a big dataset, millions of rows). False
            returns the render's aggregation: one row per screen bin with counts
            (``n_geoms_aggregated``) and each dimension collapsed to the bin's dominant
            value - cheap at any zoom, fine for totals, wrong for per-category breakdowns.
            Before the map reports a view, True covers the whole world and False is empty.
        :type full_resolution: bool
        :rtype: DuckDBPyRelation | dict[str, DuckDBPyRelation]
        """

        if source_name is None:
            return {s: self.get_data_in_bounds(s, full_resolution=full_resolution) for s in self.bound_selectable_sources}

        if source_name not in self.bound_selectable_sources:
            raise ValueError(f'{source_name} was not set as a bound-selectable source.')

        source = self.sources[source_name]
        if not full_resolution and not isinstance(source, DataFrameSource):
            return self.data_in_bounds[source_name]

        bounds_wkt = self.bounds_wkt or GLOBAL_MAP_BOUNDS_WKT
        filter_sql = self._build_source_filter_sql(source_name, _FULL_RES_ZOOM, include_client_side=True)
        if hasattr(source, "get_full_resolution_data"):
            # not a render: no feature budget stepping it coarser
            relation = source.get_full_resolution_data(bounds_wkt, filter_sql)
        else:
            relation = source.get_data(
                _FULL_RES_ZOOM, bounds_wkt, filter_sql,
                self._build_time_weight_sql(source_name, _FULL_RES_ZOOM, include_client_side=True),
            )
        return relation


    # ---- the selection geometries (WKT), not the data in them ----

    def _get_bounds_polygon(self) -> str:
        """The current viewport as a WKT POLYGON (the whole world before a view is set)."""
        return self.bounds_wkt or GLOBAL_MAP_BOUNDS_WKT


    def _drawn_polygons_wkt(self, polygon_ids) -> list[str]:
        """The WKT of the drawn polygons whose id is in `polygon_ids`, in draw order."""
        return [wkt for pid, wkt in self.drawn_polygons.items() if pid in polygon_ids]


    def _get_selected_polygon(self) -> list[str]:
        """The WKT of every selected drawn polygon."""
        return self._drawn_polygons_wkt(self.selected_polygon_ids)


    def _get_not_selected_polygons(self) -> list[str]:
        """The WKT of every drawn polygon that is not selected."""
        return self._drawn_polygons_wkt(self.not_selected_polygon_ids)


    def _get_selection_polygons(self) -> list[str]:
        """The WKT of every drawn polygon, in draw order."""
        return list(self.drawn_polygons.values())
