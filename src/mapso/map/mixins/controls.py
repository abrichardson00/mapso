"""ControlsMixin: synced filter controls for Map (see map.py). Mixed into Map; relies on
the shared instance state set up in Map.__init__ (``_control_bindings``,
``_filter_listeners``, ``crossfilter``)."""

from collections.abc import Callable

from mapso.map.config import FULL_RES_ZOOM as _FULL_RES_ZOOM
from mapso.map.controls import FilterBinding, make_binding
from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT
from mapso.map.sources import ParquetSource
from mapso.widget.controls import SyncedControl


class ControlsMixin:

    def controls(self, source_name: str | None = None) -> dict[tuple[str, str], SyncedControl]:
        """
        One synced control widget per filter on the map (or on one source), keyed by
        ``(source_name, column)``: a brushable histogram for a range filter, a clickable
        category list for a multi-select filter. Display them anywhere anywidget renders -
        the map's filters ARE their state, so a brush in any view (a notebook, a second
        tab, a marimo-studio view) moves the brush in every view and filters the map; a
        control created or mounted later shows the filter as it is now.

        Controls are built once per filter and returned again on later calls, so a cell
        that re-runs gets the same widgets (and keeps the brush). Filters added after
        the first call get a control on the next one.

        With ``map.crossfilter`` (default True) each control also re-counts its bins for
        the current viewport and the OTHER filters on its source after every view update
        and filter change (its ``current`` trait), so the controls update FROM the map too.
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

    def control(self, source_name: str, column: str) -> SyncedControl:
        """The synced control for one filter, by its column (or its filter name)."""
        for filter_name, f in self.filters.get(source_name, {}).items():
            if column in (f.column, filter_name):
                binding = self._binding(source_name, filter_name)
                if binding is not None:
                    return binding.widget
        raise KeyError(f"no filter on {source_name!r} for {column!r}")

    def on_filter_change(self, callback: Callable[["ControlsMixin", str, str], None]) -> "ControlsMixin":
        """Run ``callback(map, source_name, filter_name)`` after any filter changes -
        from a control in any view, or from code. Returns self for chaining."""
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
        """Called by _update_filter_property once the map has re-rendered: mirror the
        filter into its own control (a no-op when the control made the change), re-count
        the other controls on the source (crossfilter), then tell the listeners."""
        for (src, name), binding in self._control_bindings.items():
            if src != source_name:
                continue
            if name == filter_name:
                binding.sync()
            elif self.crossfilter:
                binding.refresh()
        for callback in self._filter_listeners:
            callback(self, source_name, filter_name)

    def _refresh_controls(self) -> None:
        """Re-count every control's bins for the current viewport (called after a view
        update)."""
        if not self.crossfilter:
            return
        for binding in self._control_bindings.values():
            binding.refresh()

    def _crossfilter_read(self, source_name: str, filter_name: str, static: bool = False):
        """
        ``(FROM fragment, WHERE clause, weight expression, aggregated)`` to count a source's rows for a
        control: the current viewport and the source's filters EXCEPT ``filter_name`` (a
        control shows its own filter as the brush, against the distribution the other
        filters leave), through the same zoom-matched tile, bbox pruning, time-bucket
        widening and weighting the render uses. ``static`` counts the whole dataset with
        no filters. None when the source has no parquet to read (a dynamic source), or
        when neither full resolution nor any tile can be read for this viewport.
        ``aggregated`` is True when the read is a tile, where a bucketed time dimension
        holds bucket starts rather than raw timestamps.
        """
        source = self.sources.get(source_name)
        if not isinstance(source, ParquetSource):
            return None
        if static:
            zoom, bounds_wkt = _FULL_RES_ZOOM, GLOBAL_MAP_BOUNDS_WKT
        else:
            zoom = self.current_zoom if self.current_zoom is not None else 0
            bounds_wkt = self.bounds_wkt or GLOBAL_MAP_BOUNDS_WKT
        path, is_raw = source.path_for_zoom(zoom)
        bbox = source.bbox_sql(bounds_wkt)
        if is_raw and not source._can_read_raw(bbox):
            # full resolution streams from elsewhere and this viewport is too wide for it
            # (the Overture guard): count the finest local tile instead
            levels = source.layout.zoom_levels
            if not levels:
                return None
            zoom = max(levels)
            path, is_raw = source.layout.parquet_files[zoom], False
        if static:
            return source._read_sql(path, bbox), f"WHERE {bbox}", "1.0", not is_raw
        filter_zoom = _FULL_RES_ZOOM if is_raw else zoom
        flt = self._build_source_filter_sql(source_name, filter_zoom, exclude=filter_name)
        weight = "1.0" if is_raw else self._build_time_weight_sql(source_name, zoom, exclude=filter_name)
        return source._read_sql(path, bbox), f"WHERE {bbox} {flt}", weight, not is_raw
