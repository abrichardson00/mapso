"""SelectionMixin: selection methods for Map (see map.py). Mixed into Map; relies on the
shared instance state set up in Map.__init__."""
import math
import traceback
from collections.abc import Callable
from typing import Any, NamedTuple

import polars as pl
from duckdb import DuckDBPyRelation

from mapso.config import CLICK_TOLERANCE_PX
from mapso.map.config import FULL_RES_ZOOM as _FULL_RES_ZOOM
from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT, meters_per_pixel
from mapso.map.sources import DataFrameSource, ParquetSource

# metres per degree at the equator; used to convert a click pick radius (metres) into the
# planar (degree) radius that ST_DWithin on lon/lat geometries uses.
_METRES_PER_DEGREE = 111_320.0


# selection modes as a reader picks them -> the add_data(selected_by=...) mode they need
SELECTION_MODES = {"viewport": "bounds", "polygons": "polygon", "click": "click"}
SELECTION_MODE_LABELS = {
    "viewport": "Viewport",
    "polygons": "Drawn polygons",
    "click": "Clicked point",
}
# There is no "auto" mode (a polygon, else a click, else the viewport) any more: one stray
# click pinned the selection to that click until a polygon was drawn. The reader picks -
# or, with "latest", the selection follows whichever of a click or the drawn polygons the
# reader used last (see latest_selection_mode).
LATEST = "latest"
# the older names for modes, still accepted
MODE_ALIASES = {"bounds": "viewport", "polygon": "polygons"}


class Selection(NamedTuple):
    """A selection as it was when it changed (see on_selection, and MarimoMap's
    selection_state): ``mode`` is the mode it was read in ('viewport', 'polygons',
    'click', or None for a "latest" selection with nothing selected) and ``data`` the
    selected features, a lazy DuckDB relation."""
    mode: str | None
    data: DuckDBPyRelation


def mode_value(mode):
    """A mode name from a name, None, or a selection-mode control (its ``.value``)."""
    value = getattr(mode, "value", mode)
    return MODE_ALIASES.get(value, value) if isinstance(value, str) else value


class SelectionMixin:

    def selection_modes(self, source_name: str) -> list[str]:
        """The selection modes a source supports ('viewport', 'polygons', 'click'), from
        its add_data(selected_by=...)."""
        if source_name not in self.sources:
            raise KeyError(f"no source named {source_name!r}")
        enabled = {"bounds": self.bound_selectable_sources,
                   "polygon": self.polygon_selectable_sources,
                   "click": self.click_selectable_sources}
        return [mode for mode, need in SELECTION_MODES.items() if source_name in enabled[need]]

    def feature_count(self, source_name: str) -> int:
        """How many features the source holds (every row, no filters), from the stats
        its build or tile set already scanned: no query."""
        if source_name not in self.sources:
            raise KeyError(f"no source named {source_name!r}")
        return int(sum(self.sources[source_name].geometry_types.values()))

    def selection_scope(self, source_name: str, mode: str | None = None) -> str:
        """
        Check a selection mode - 'viewport', 'polygons' or 'click' - against the source's
        selected_by and return it. None means the source's first mode (the viewport,
        when it has one).
        """
        allowed = self.selection_modes(source_name)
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

    def latest_selection_mode(self, source_name: str) -> str | None:
        """
        'click' or 'polygons': whichever of the two the reader selected with last, among
        the modes ``source_name`` supports - the mode ``get_selection(source_name,
        "latest")`` reads. None before either, and once the last drawn polygon is deleted
        (deleting it is the latest gesture, and it leaves nothing selected).
        """
        modes = [m for m in self.selection_modes(source_name) if m in ("click", "polygons")]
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

    def resolve_selection_mode(self, source_name: str, mode: str | None = None) -> str | None:
        """``selection_scope``, with "latest" resolved to ``latest_selection_mode`` (which
        may be None: nothing selected)."""
        mode = mode_value(mode)
        if mode == LATEST:
            return self.latest_selection_mode(source_name)
        return self.selection_scope(source_name, mode)

    def get_selection(self, source_name: str, mode: str | None = None,
                      full_resolution: bool = True) -> DuckDBPyRelation:
        """
        The features the reader has selected, as a lazy DuckDBPyRelation (materialize with
        .pl()/.df()): in view, inside the drawn polygons, or at the last click, with every
        filter of the map applied. ``mode`` is 'viewport', 'polygons' or 'click' (None:
        the source's first mode, see selection_scope) - e.g. the value of
        selection_mode_control() - or 'latest': the click or the drawn polygons,
        whichever the reader used last (see latest_selection_mode; no rows while there is
        neither).

        ``full_resolution`` (default True) returns the source's raw features in every
        mode - right for any count or per-category breakdown. False returns the
        current-zoom aggregation (one row per drawn bin) instead.
        """
        if mode_value(mode) == LATEST:
            scope = self.latest_selection_mode(source_name)
            if scope is None:  # nothing selected: no rows, with the selection's columns
                modes = self.selection_modes(source_name)
                if "click" in modes:
                    return self.get_clicked_data(source_name, full_resolution).limit(0)
                return self.get_data_in_polygons(source_name, polygon_ids=[],
                                                 full_resolution=full_resolution)
        else:
            scope = self.selection_scope(source_name, mode_value(mode))
        if scope == "polygons":
            return self.get_data_in_polygons(source_name, full_resolution=full_resolution)
        if scope == "click":
            return self.get_clicked_data(source_name, full_resolution=full_resolution)
        return self.get_data_in_bounds(source_name, full_resolution=full_resolution)

    def selection_mode_control(self, source_name: str, value: str | None = None,
                               label: str = "Selection"):
        """
        A synced select of the selection modes ``source_name`` supports - its ``.value``
        is a mode for get_selection (``value`` starts it; default the first mode). Like
        the other controls its value lives in the kernel and shows the same in every
        view. Created once per source: calling it again returns the same control.
        """
        from mapso.widget.controls import SelectControl

        controls = self.__dict__.setdefault("_selection_mode_controls", {})
        control = controls.get(source_name)
        if control is None:
            modes = self.selection_modes(source_name)
            if not modes:
                self.selection_scope(source_name)  # raises the "not selectable" error
            if value not in modes:
                value = modes[0]
            control = controls[source_name] = SelectControl(
                {SELECTION_MODE_LABELS[m]: m for m in modes}, value=value, label=label)
            # the source's filter controls count this selection (ControlsMixin's
            # crossfilter): re-count them when the mode changes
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
        Call ``callback(relation)`` with ``get_selection(source_name, mode,
        full_resolution)`` - a lazy DuckDB relation; ``.pl()``/``.df()`` it - whenever
        that selection changes: the viewport moves ('viewport'), a polygon is drawn,
        edited or deleted ('polygons'), the map is clicked ('click'), either of those
        ('latest'), or a filter changes. Interactions that cannot change it (a pan, for a
        polygon selection) don't call it. (``resolve_selection_mode`` says which mode a
        'latest' selection was read in.)

        ``mode`` is a mode name, None (the source's first mode), or a
        ``selection_mode_control()``: then the callback follows the control, and also
        runs when the reader switches mode. ``run_now`` calls it once straight away.
        Returns a function that unregisters the callback.

        An error in the callback is printed (stderr, like any widget callback's: where
        it shows depends on the frontend), not raised into the map's event handling.
        """
        self.resolve_selection_mode(source_name, mode)  # a bad mode fails here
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

    def current_selection(self, source_name: str, mode: Any = None,
                          full_resolution: bool = True) -> Selection:
        """The selection now, as a :class:`Selection` (its mode, and get_selection)."""
        mode = mode_value(mode)
        return Selection(self.resolve_selection_mode(source_name, mode),
                         self.get_selection(source_name, mode, full_resolution))

    def _selection_key(self, source_name: str, mode: str | None):
        """What a selection depends on: when this is unchanged, so is the selection."""
        mode = self.resolve_selection_mode(source_name, mode)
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
        """
        A lazy relation of a source's data intersecting `shape_wkt` (a WKT geometry),
        clipped to it, with the source's filters applied. Reads the full-resolution base
        table when full_resolution, else the current-zoom approximation. Geometry is
        returned as WKT text (this is the selection shape). The geometry SQL comes from the
        source's dialect (selection_sql.py): spatial's ST_* for a built source, shapely for
        a tile set (no spatial extension, e.g. in Pyodide).
        """
        source = self._selection_source(source_name)
        geo = source.selection_sql()
        geo.prepare(self.duckdb_con)
        zoom = _FULL_RES_ZOOM if full_resolution else (self.current_zoom if self.current_zoom is not None else 0)
        table = source.table_to_fetch(zoom, geo.envelope(shape_wkt))

        # a selection honours EVERY active filter (client-side ones too - see
        # _build_source_filter_sql), since it's a data query, not a render
        sql_filter_string = self._build_source_filter_sql(source_name, zoom, include_client_side=True)

        # kept lazy (a DuckDBPyRelation) so callers materialize with .pl()/.df() only when
        # needed - possibly after chaining further filtering onto it.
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
        # a built source, a tile set, or a dynamic source (all offer selection_sql +
        # table_to_fetch)
        if not hasattr(source, "selection_sql"):
            raise ValueError(f"Selection not supported for source type: {type(source).__name__}")
        return source


    def _build_polygon_selection(self, source_name: str, polygon_id: str, full_resolution: bool) -> DuckDBPyRelation:
        """Selection for one drawn polygon. Intersects the polygon only (NOT the viewport
        bounds), so the result is stable as the map is panned/zoomed."""
        return self._selection_query(source_name, self.drawn_polygons[polygon_id], full_resolution)


    def _click_point_wkt(self) -> str:
        lng, lat = (float(v) for v in self.new_click)
        return f"POINT ({lng} {lat})"


    def _click_tolerance_degrees(self, within_meters: float | None = None) -> float:
        """
        The click selection's pick radius as a planar (degree) radius for ST_DWithin:
        `within_meters` when given, otherwise CLICK_TOLERANCE_PX screen pixels at the zoom
        the map had when the click happened. Metres are converted via metres-per-degree,
        widened by 1/cos(lat) so the radius stays ~correct in metres east-west at high
        latitudes (the degree-space circle then overshoots north-south - a harmless
        superset for a pick query, whose rows come back ordered nearest-first anyway).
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
        """
        The source's features within the pick radius of the last click point, ordered
        nearest to the click first. A click is a data query like the polygon selections, so
        it honours EVERY active filter (client-side ones too - see _build_source_filter_sql).
        """
        source = self._selection_source(source_name)
        geo = source.selection_sql()
        geo.prepare(self.duckdb_con)
        zoom = _FULL_RES_ZOOM if full_resolution else (self.current_zoom if self.current_zoom is not None else 0)
        point = self._click_point_wkt()
        tolerance = self._click_tolerance_degrees(within_meters)
        table = source.table_to_fetch(zoom, geo.envelope(point, pad=tolerance))
        sql_filter_string = self._build_source_filter_sql(source_name, zoom, include_client_side=True)

        # the distances are planar (degrees - spatial's spheroid variants only accept
        # points, not lines/polygons); the gate and the ORDER BY share that metric, so the
        # nearest feature to the cursor is first (0 for a click inside a polygon, distance
        # to the line for linestrings)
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
        """
        Refresh the cached polygon selection(s) after something that changes their contents
        (a polygon drawn/edited, or a filter changed). Stores the default full-resolution,
        viewport-independent relation; get_data_in_polygon(..., full_resolution=False)
        recomputes the current-zoom approximation on demand instead.

        Bound selections aren't cached here - they're maintained as the current-zoom
        approximation in data_in_bounds by the view-update / filter-refetch path (and
        get_data_in_bounds(..., full_resolution=True) recomputes full-res on demand).
        """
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
        """
        Delete a drawn polygon from the drawn_polygons dictionary, clear or selection data, and 
        remove from the 'selected' or 'not selected' lists
        """
        self.drawn_polygons.pop(polygon_id, None)
        self.selected_polygon_ids.discard(polygon_id)
        self.not_selected_polygon_ids.discard(polygon_id)

        for s in self.polygon_selectable_sources:
            self.data_in_drawn_polygons[s].pop(polygon_id, None)

    
    # ---------------------------------------------------------------
    # Functions for selecting data from the mapo
        
    def _empty_selection_relation(self, source_name: str, full_resolution: bool = True) -> DuckDBPyRelation:
        """
        A 0-row DuckDBPyRelation with the exact schema a polygon selection produces.
        Returned when nothing is selected so callers get an empty frame with the right
        columns/types (via .pl()/.df()) instead of None - no 0-row guards needed
        downstream. The geometry content is irrelevant (WHERE 1=0), so we skip the
        intersection clip; only the column names/types matter (they differ between the
        full-resolution base table and a zoom approximation, so match the resolution).
        """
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
            r = self.get_data_in_polygon(source_name, polygon_id, full_resolution=full_resolution)
            rel = r if rel is None else rel.union(r)
        return rel if rel is not None else self._empty_selection_relation(source_name, full_resolution)


    def get_data_in_polygon(self, source_name: str, polygon_id: str, full_resolution: bool = True) -> DuckDBPyRelation:
        """
        Return the data that intersects a specific drawn polygon on the map, as a lazy
        DuckDBPyRelation (materialize with .pl()/.df() when needed). Only for sources
        created by add_data() with 'polygon' in 'selected_by'.

        The polygon selection intersects the drawn polygon only (not the viewport), so it
        is stable as you pan/zoom.

        :param source_name: Which data source
        :type source_name: str
        :param polygon_id: The id of the drawn polygon (see self.drawn_polygons).
        :type polygon_id: str
        :param full_resolution: True (default) selects from the underlying full-resolution
            data; False selects from the current-zoom approximation (aggregated) instead.
        :type full_resolution: bool
        :rtype: DuckDBPyRelation
        """
        if source_name not in self.polygon_selectable_sources:
            raise ValueError(f'{source_name} was not set as a polygon-selectable source.')
        if polygon_id not in self.drawn_polygons:
            raise ValueError(f'Missing data for the polygon id: {polygon_id}')
        # the full-res selection is cached (and kept current by _update_selection_data on
        # draw/filter changes); the approximation is cheap to build lazily on demand
        if full_resolution:
            cached = self.data_in_drawn_polygons[source_name].get(polygon_id)
            if cached is not None:
                return cached
        return self._build_polygon_selection(source_name, polygon_id, full_resolution)


    def get_data_in_polygons(self, source_name: str | None = None, polygon_ids: list[str] | set[str] | None = None,
                             full_resolution: bool = True) -> DuckDBPyRelation | dict[str, DuckDBPyRelation]:
        """
        Return the data that intersects ANY drawn polygons on the map, as a lazy
        DuckDBPyRelation (or a dict of them, keyed by source, if source_name is None).
        Only for sources created by add_data() with 'polygon' in 'selected_by'. When
        nothing is selected the relation has 0 rows but the correct schema.

        :param source_name: Which data source (optional; all polygon-selectable if omitted)
        :type source_name: str
        :param polygon_ids: Optional subset of polygons to consider (see self.drawn_polygons).
        :type polygon_ids: list[str] | set[str]
        :param full_resolution: select from full-resolution data (default) vs the current-zoom
            approximation. See get_data_in_polygon.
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


    def get_data_in_selected_polygons(self, source_name: str | None = None, full_resolution: bool = True) -> DuckDBPyRelation | dict[str, DuckDBPyRelation]:
        """
        Like get_data_in_polygons but restricted to the SELECTED drawn polygons. Returns a
        lazy DuckDBPyRelation (or a dict of them if source_name is None).

        :param source_name: Which data source (optional)
        :type source_name: str
        :param full_resolution: select from full-resolution data (default). See get_data_in_polygon.
        :type full_resolution: bool
        :rtype: DuckDBPyRelation | dict[str, DuckDBPyRelation]
        """
        return self.get_data_in_polygons(source_name, polygon_ids=self.selected_polygon_ids, full_resolution=full_resolution)


    def get_data_in_not_selected_polygons(self, source_name: str | None = None, full_resolution: bool = True) -> DuckDBPyRelation | dict[str, DuckDBPyRelation]:
        """
        Like get_data_in_polygons but restricted to the NOT-SELECTED drawn polygons. Returns
        a lazy DuckDBPyRelation (or a dict of them if source_name is None).

        :param source_name: Which data source (optional)
        :type source_name: str
        :param full_resolution: select from full-resolution data (default). See get_data_in_polygon.
        :type full_resolution: bool
        :rtype: DuckDBPyRelation | dict[str, DuckDBPyRelation]
        """
        return self.get_data_in_polygons(source_name, polygon_ids=self.not_selected_polygon_ids, full_resolution=full_resolution)


    def get_clicked_data(self, source_name: str | None = None, full_resolution: bool = True,
                         within_meters: float | None = None) -> DuckDBPyRelation | dict[str, DuckDBPyRelation]:
        """
        Return the data of the feature(s) clicked on the map - the source's features within
        the pick radius of the LAST click point - as a lazy DuckDBPyRelation (materialize
        with .pl()/.df() when needed), ordered nearest to the click first. Only for sources
        created by add_data() with 'click' in 'selected_by'. Before the first click (or
        when nothing is in range) the relation has 0 rows but the correct schema.

        The click point itself comes from the maplibre widget (its `clicked` event); the
        feature is then identified by a spatial query on the data, which is what you want
        anyway - at aggregated zooms the rendered feature is a merged bin, and this
        resolves it to the underlying full-resolution features it was built from. The
        default pick radius is CLICK_TOLERANCE_PX screen pixels at the click's zoom and
        latitude (a few km fully zoomed out, a few metres zoomed in); pass within_meters to
        override it.

        :param source_name: Which data source (optional; all click-selectable if omitted)
        :type source_name: str
        :param full_resolution: True (default) selects from the underlying full-resolution
            data; False selects from the current-zoom approximation (aggregated) instead.
        :type full_resolution: bool
        :param within_meters: explicit pick radius in metres (default: screen-pixel based)
        :type within_meters: float
        :rtype: DuckDBPyRelation | dict[str, DuckDBPyRelation]
        """
        if source_name is not None and source_name not in self.click_selectable_sources:
            raise ValueError(f'{source_name} was not set as a click-selectable source.')
        if len(self.click_selectable_sources) == 0:
            raise ValueError("To use this function, you need to create at least 1 source via self.add_data(..., selected_by='click')")

        # no click yet -> 0 rows with the correct schema, like get_data_in_polygons before
        # anything is drawn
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
        Return the data visible in the map - i.e. the data whose geometries intersect the
        current map bounds - as a lazy DuckDBPyRelation (or a dict of them, keyed by
        source, if source_name is None). Only for sources created by add_data() with
        'bounds' in 'selected_by'. When nothing is in view the relation has 0 rows but the
        correct schema.

        :param source_name: Which data source (optional; all bound-selectable if omitted)
        :type source_name: str
        :param full_resolution: True (default) streams every raw feature in the current
            bounds, with the active filters applied (bbox-pruned, but no feature budget:
            zoomed out over a big dataset that can be millions of rows). False returns the
            current-zoom approximation already maintained for rendering: one row per screen
            bin, with counts (``n_geoms_aggregated``) and per-bin means, each dimension
            collapsed to the bin's dominant value - cheap at any zoom, fine for totals (sum
            ``n_geoms_aggregated``), wrong for a per-category breakdown. With really big
            datasets, or when a wide view would pull rows from a remote source, you may
            want False. Before the map has reported a view, True covers the whole world
            and False has no rows.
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

        # before a view has reported its bounds, full resolution covers the whole world
        bounds_wkt = self.bounds_wkt or GLOBAL_MAP_BOUNDS_WKT
        # a full-resolution bounds selection honours every active filter (incl. client-side).
        # A dynamic source has one resolution, so both kinds of bounds selection read it.
        filter_sql = self._build_source_filter_sql(source_name, _FULL_RES_ZOOM, include_client_side=True)
        if hasattr(source, "get_full_resolution_data"):
            # every feature in view, not a render: no feature budget stepping it coarser
            relation = source.get_full_resolution_data(bounds_wkt, filter_sql)
        else:
            # full-res needs no time weighting (raw ts is exact), so weight is "1.0" there
            relation = source.get_data(
                _FULL_RES_ZOOM, bounds_wkt, filter_sql,
                self._build_time_weight_sql(source_name, _FULL_RES_ZOOM, include_client_side=True),
            )
        return relation


    def get_data_in_bounds_polars(self, source_name: str, full_resolution: bool = True) -> pl.DataFrame:
        """
        Convenience wrapper around get_data_in_bounds that materializes to polars (0 rows
        with the correct schema when nothing is in view).

        :param source_name: Which data source
        :type source_name: str
        :param full_resolution: True (default) every raw feature in view; False the
            current-zoom approximation the map draws, which you may want with really big
            datasets (see get_data_in_bounds).
        :type full_resolution: bool
        :rtype: pl.DataFrame
        """
        return self.get_data_in_bounds(source_name, full_resolution=full_resolution).pl()


    # ---------------------------------------------------------------
    # The map's selection geometries themselves (as WKT), not the data in them
    # TODO: the plural, list-returning getters below (get_selected_polygon,
    # get_not_selected_polygons, get_selection_polygons) could grow an option to instead
    # return a single aggregated MULTIPOLYGON (an ST_Union of the set) when that's wanted.

    def get_bounds_polygon(self) -> str:
        """
        The current map viewport as a WKT POLYGON - the bounds of what is on screen. Useful
        for handing the viewport to another spatial query (e.g. ST_Contains on a DuckDB
        relation) or for exporting what the user is currently looking at.

        Before the view has been set (no interaction yet) this falls back to the whole-world
        bounds, the same default get_data_in_bounds uses.

        :rtype: str
        """
        return self.bounds_wkt or GLOBAL_MAP_BOUNDS_WKT


    def _drawn_polygons_wkt(self, polygon_ids) -> list[str]:
        """The WKT of the drawn polygons whose id is in `polygon_ids`, in draw order (any
        id no longer drawn is skipped)."""
        return [wkt for pid, wkt in self.drawn_polygons.items() if pid in polygon_ids]


    def get_selected_polygon(self) -> list[str]:
        """
        A WKT POLYGON for every currently-SELECTED drawn polygon (self.selected_polygon_ids)
        - the same 'selected' partition get_data_in_selected_polygons uses - as a list of
        WKT strings (an empty list when nothing is selected). The geometries are exactly as
        drawn: viewport-independent, and the same strings the polygon selections query
        against. selected + not-selected (see get_not_selected_polygons) partition all the
        drawn polygons.

        :rtype: list[str]
        """
        return self._drawn_polygons_wkt(self.selected_polygon_ids)


    def get_not_selected_polygons(self) -> list[str]:
        """
        A WKT POLYGON for every drawn polygon that is NOT currently selected
        (self.not_selected_polygon_ids) - the same 'not selected' partition
        get_data_in_not_selected_polygons uses - as a list of WKT strings (an empty list
        when every drawn polygon is selected). See get_selected_polygon.

        :rtype: list[str]
        """
        return self._drawn_polygons_wkt(self.not_selected_polygon_ids)


    def get_selection_polygons(self) -> list[str]:
        """
        Every polygon currently drawn on the map, as a list of WKT POLYGON strings (an
        empty list when nothing is drawn). This is the union of get_selected_polygon() and
        get_not_selected_polygons(). Order follows self.drawn_polygons.

        :rtype: list[str]
        """
        return list(self.drawn_polygons.values())
