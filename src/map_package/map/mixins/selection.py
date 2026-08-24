"""SelectionMixin: selection methods for Map (see map.py). Mixed into Map; relies on the
shared instance state set up in Map.__init__."""
import polars as pl
from duckdb import DuckDBPyRelation
from map_package.map.sources import ParquetSource
from map_package.map.helpers import GLOBAL_MAP_BOUNDS_WKT
from map_package.map.config import FULL_RES_ZOOM as _FULL_RES_ZOOM


class SelectionMixin:

    def _selection_query(self, source_name: str, selection_geom_sql: str, full_resolution: bool) -> DuckDBPyRelation:
        """
        A lazy relation of a source's data intersecting `selection_geom_sql` (a SQL
        geometry expression), clipped to it, with the source's filters applied. Reads the
        full-resolution base table when full_resolution, else the current-zoom
        approximation. Geometry is returned as WKT text (this is the selection shape).
        """
        source = self.sources[source_name]
        if not isinstance(source, ParquetSource):
            raise ValueError(f"Selection not supported for source type: {type(source).__name__}")

        zoom = _FULL_RES_ZOOM if full_resolution else (self.current_zoom if self.current_zoom is not None else 0)
        table = source.table_to_fetch(zoom)

        # a selection honours EVERY active filter (client-side ones too - see
        # _build_source_filter_sql), since it's a data query, not a render
        sql_filter_string = self._build_source_filter_sql(source_name, zoom, include_client_side=True)

        # kept lazy (a DuckDBPyRelation) so callers materialize with .pl()/.df() only when
        # needed - possibly after chaining further filtering onto it.
        return self.duckdb_con.sql(f"""
            SELECT
                * EXCLUDE (geom, centroid),
                ST_AsText(ST_Intersection(geom, {selection_geom_sql})) AS geom,
                ST_AsText(ST_Centroid(ST_Intersection(geom, {selection_geom_sql}))) AS centroid
            FROM {table}
            WHERE ST_Intersects(geom, {selection_geom_sql})
            {sql_filter_string}
        """)


    def _build_polygon_selection(self, source_name: str, polygon_id: str, full_resolution: bool) -> DuckDBPyRelation:
        """Selection for one drawn polygon. Intersects the polygon only (NOT the viewport
        bounds), so the result is stable as the map is panned/zoomed."""
        poly = f"ST_GeomFromText('{self.drawn_polygons[polygon_id]}')"
        return self._selection_query(source_name, poly, full_resolution)


    def _update_selection_data(self, source_name: str = None, polygon_id: str = None):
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
        source = self.sources[source_name]
        if not isinstance(source, ParquetSource):
            raise ValueError(f"Selection not supported for source type: {type(source).__name__}")
        zoom = _FULL_RES_ZOOM if full_resolution else (self.current_zoom if self.current_zoom is not None else 0)
        table = source.table_to_fetch(zoom)
        return self.duckdb_con.sql(f"""
            SELECT
                * EXCLUDE (geom, centroid),
                ST_AsText(geom) AS geom,
                ST_AsText(ST_Centroid(geom)) AS centroid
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


    def get_data_in_polygons(self, source_name: str = None, polygon_ids: list[str] | set[str] = None,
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


    def get_data_in_selected_polygons(self, source_name: str = None, full_resolution: bool = True) -> DuckDBPyRelation | dict[str, DuckDBPyRelation]:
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


    def get_data_in_not_selected_polygons(self, source_name: str = None, full_resolution: bool = True) -> DuckDBPyRelation | dict[str, DuckDBPyRelation]:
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


    def get_data_in_bounds(self, source_name: str = None, full_resolution: bool = False) -> DuckDBPyRelation | dict[str, DuckDBPyRelation]:
        """
        Return the data visible in the map - i.e. the data whose geometries intersect the
        current map bounds - as a lazy DuckDBPyRelation (or a dict of them, keyed by
        source, if source_name is None). Only for sources created by add_data() with
        'bounds' in 'selected_by'. When nothing is in view the relation has 0 rows but the
        correct schema.

        :param source_name: Which data source (optional; all bound-selectable if omitted)
        :type source_name: str
        :param full_resolution: False (default) returns the current-zoom approximation
            already maintained for rendering (cheap - the point of bounds selection is
            "what's on screen", and at whole-world zoom the full data could be enormous);
            True re-queries the underlying full-resolution data in the current bounds.
        :type full_resolution: bool
        :rtype: DuckDBPyRelation | dict[str, DuckDBPyRelation]
        """

        if source_name is None:
            return {s: self.get_data_in_bounds(s, full_resolution=full_resolution) for s in self.bound_selectable_sources}

        if source_name not in self.bound_selectable_sources:
            raise ValueError(f'{source_name} was not set as a bound-selectable source.')

        if not full_resolution:
            return self.data_in_bounds[source_name]

        bounds_wkt = self.bounds_wkt or GLOBAL_MAP_BOUNDS_WKT
        # a full-resolution bounds selection honours every active filter (incl. client-side);
        # full-res needs no time weighting (raw ts is exact), so weight is "1.0" there
        return self.sources[source_name].get_data(
            _FULL_RES_ZOOM, bounds_wkt,
            self._build_source_filter_sql(source_name, _FULL_RES_ZOOM, include_client_side=True),
            self._build_time_weight_sql(source_name, _FULL_RES_ZOOM, include_client_side=True),
        )


    def get_data_in_bounds_polars(self, source_name: str, full_resolution: bool = False) -> pl.DataFrame:
        """
        Convenience wrapper around get_data_in_bounds that materializes to polars (0 rows
        with the correct schema when nothing is in view).

        :param source_name: Which data source
        :type source_name: str
        :param full_resolution: see get_data_in_bounds.
        :type full_resolution: bool
        :rtype: pl.DataFrame
        """
        return self.get_data_in_bounds(source_name, full_resolution=full_resolution).pl()
