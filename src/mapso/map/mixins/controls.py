"""ControlsMixin: Map's synced filter controls and crossfilter counts."""

from collections.abc import Callable

from mapso.map import config as map_config
from mapso.map.config import FULL_RES_ZOOM as _FULL_RES_ZOOM
from mapso.map.controls import FilterBinding, make_binding
from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT, wkt_envelope
from mapso.map.sources import ParquetSource
from mapso.widget.controls import SyncedControl


class ControlsMixin:

    def controls(self, source_name: str | None = None) -> dict[tuple[str, str], SyncedControl]:
        """
        One synced control widget per filter on the map (or on one source).

        Keyed by ``(source_name, column)``: a brushable histogram for a range filter, a
        clickable category list for a multi-select filter. The map's filters are their
        state, so a brush in any view (a notebook, a second tab, a marimo-studio view)
        shows in every view and filters the map.

        Controls are built once per filter, so later calls return the same widgets.

        With ``map.crossfilter`` (default True) each control re-counts its bins for the
        current viewport and the other filters on its source. A source with a
        ``selection_mode_control`` is counted over that selection instead.
        """
        out: dict[tuple[str, str], SyncedControl] = {}
        for src, filters in self.filters.items():
            if source_name is not None and src != source_name:
                continue
            for filter_name, f in filters.items():
                binding = self._binding(src, filter_name)
                if binding is not None:
                    out[(src, f.column)] = binding.widget
        return out

    def _control(self, source_name: str, column: str) -> SyncedControl:
        """The synced control for one filter, by its column (or its filter name)."""
        for filter_name, f in self.filters.get(source_name, {}).items():
            if column in (f.column, filter_name):
                binding = self._binding(source_name, filter_name)
                if binding is not None:
                    return binding.widget
        raise KeyError(f"no filter on {source_name!r} for {column!r}")

    def on_filter_change(self, callback: Callable[["ControlsMixin", str, str], None]) -> "ControlsMixin":
        """Run ``callback(map, source_name, filter_name)`` after any filter change.

        Returns self for chaining.
        """
        self._filter_listeners.append(callback)
        return self

    # ---- internals -----------------------------------------------------------------

    def _binding(self, source_name: str, filter_name: str) -> FilterBinding | None:
        key = (source_name, filter_name)
        binding = self._control_bindings.get(key)
        if binding is None:
            binding = make_binding(self, source_name, filter_name)
            if binding is None:
                return None
            self._control_bindings[key] = binding
            if self.crossfilter:
                binding.refresh()
        return binding

    def _after_filter_change(self, source_name: str, filter_name: str) -> None:
        """Sync the filter's control, re-count the others, then tell the listeners."""
        for (src, name), binding in self._control_bindings.items():
            if src != source_name:
                continue
            if name == filter_name:
                binding.sync()
            elif self.crossfilter:
                binding.refresh()
        self._filter_version += 1
        for callback in self._filter_listeners:
            callback(self, source_name, filter_name)

    def _refresh_controls(self, scopes: tuple[str, ...] | None = None) -> None:
        """Re-count controls' bins: all of them, or those whose scope is in ``scopes``."""
        if not self.crossfilter:
            return
        for (src, _), binding in self._control_bindings.items():
            if scopes is None or self._crossfilter_scope(src) in scopes:
                binding.refresh()

    def _features_in(self, source: ParquetSource, tile_path, bbox) -> float:
        """Features a tile's rows inside ``bbox`` stand for; inf when unreadable."""
        try:
            n = self.duckdb_con.sql(
                f"SELECT SUM(n_geoms_aggregated) FROM {source._read_sql(tile_path, bbox)} WHERE {bbox}"
            ).fetchone()[0]
        except Exception:
            return float("inf")
        return float(n or 0)

    def _crossfilter_scope(self, source_name: str) -> str:
        """What a source's controls count: 'viewport', 'polygons' or 'click'."""
        control = self.__dict__.get("_selection_mode_controls", {}).get(source_name)
        if control is None:
            return "viewport"
        try:
            return self._selection_scope(source_name, control.value)
        except ValueError:
            return "viewport"

    def _crossfilter_selection(self, source_name: str, source: ParquetSource):
        """``(geometry predicate, envelope)`` for a polygon/click scope, else None.

        The envelope is None when nothing is selected yet.
        """
        scope = self._crossfilter_scope(source_name)
        if scope not in ("polygons", "click"):
            return None
        geo = source.selection_sql()
        geo.prepare(self.duckdb_con)
        if scope == "polygons":
            shapes = list(self.drawn_polygons.values())
            if not shapes:
                return (lambda g: "FALSE"), None
            boxes = [wkt_envelope(w) for w in shapes]
            env = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                   max(b[2] for b in boxes), max(b[3] for b in boxes))
            return (lambda g: "(" + " OR ".join(geo.intersects(g, w) for w in shapes) + ")"), env
        if self.new_click is None:
            return (lambda g: "FALSE"), None
        point = self._click_point_wkt()
        tol = self._click_tolerance_degrees()
        lng, lat = (float(v) for v in self.new_click)
        return (lambda g: geo.within(g, point, tol)), (lng - tol, lat - tol, lng + tol, lat + tol)

    def _crossfilter_read(self, source_name: str, filter_name: str, static: bool = False):
        """
        ``(FROM fragment, WHERE clause, weight, aggregated)`` to count rows for a control.

        Reads the viewport (or the selection scope) with every filter but ``filter_name``,
        as the render would. ``static`` counts the whole dataset unfiltered. None when
        there is nothing to read. ``aggregated`` is True for a tile read.
        """
        source = self.sources.get(source_name)
        if not isinstance(source, ParquetSource):
            return None
        selection = None if static else self._crossfilter_selection(source_name, source)
        if static:
            zoom, bounds_wkt = _FULL_RES_ZOOM, GLOBAL_MAP_BOUNDS_WKT
        elif selection is not None:
            zoom, bounds_wkt = _FULL_RES_ZOOM, GLOBAL_MAP_BOUNDS_WKT
        else:
            zoom = self.current_zoom if self.current_zoom is not None else 0
            bounds_wkt = self.bounds_wkt or GLOBAL_MAP_BOUNDS_WKT
        path, is_raw = source.path_for_zoom(zoom)
        bbox = source.bbox_sql(bounds_wkt)
        if not static and selection is None and not is_raw:
            # few enough features in view: count the raw ones, which bin exactly
            raw_path, _ = source.path_for_zoom(_FULL_RES_ZOOM)
            if source._can_read_raw(bbox) and \
                    self._features_in(source, path, bbox) <= map_config.CROSSFILTER_FULL_RES_MAX_ROWS:
                zoom, path, is_raw = _FULL_RES_ZOOM, raw_path, True
        if selection is not None:
            predicate, envelope = selection
            if envelope is None:  # nothing selected: every count is 0
                return source._read_sql(path, bbox), "WHERE FALSE", "1.0", not is_raw
            bbox = source.bbox_sql_from_numbers(*envelope)
        if is_raw and not source._can_read_raw(bbox):
            # viewport too wide to stream full resolution: count the finest local tile
            levels = source.layout.zoom_levels
            if not levels:
                return None
            zoom = max(levels)
            path, is_raw = source.layout.parquet_files[zoom], False
        if static:
            column = self.filters[source_name][filter_name].column
            levels = source.layout.zoom_levels
            if levels and column in source.layout.dimensions:
                # a dimension's per-value counts are exact in the coarsest (cheapest) tile
                coarsest = source.layout.parquet_files[min(levels)]
                return source._read_sql(coarsest), "WHERE TRUE", "1.0", True
            return source._read_sql(path, bbox), f"WHERE {bbox}", "1.0", not is_raw
        filter_zoom = _FULL_RES_ZOOM if is_raw else zoom
        flt = self._build_source_filter_sql(source_name, filter_zoom, exclude=filter_name)
        weight = "1.0" if is_raw else self._build_time_weight_sql(source_name, zoom, exclude=filter_name)
        read = source._read_sql(path, bbox)
        if selection is not None:
            read = (f"(SELECT * EXCLUDE (__mapso_geom) FROM (SELECT *, "
                    f"{source._encoding.geom_read_expr} AS __mapso_geom FROM {read} WHERE {bbox}) "
                    f"WHERE {predicate('__mapso_geom')})")
        return read, f"WHERE {bbox} {flt}", weight, not is_raw
