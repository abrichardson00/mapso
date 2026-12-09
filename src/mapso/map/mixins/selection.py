"""SelectionMixin: selection methods for Map (see map.py). Mixed into Map; relies on the
shared instance state set up in Map.__init__."""
import math

import polars as pl
from duckdb import DuckDBPyRelation

from mapso.config import CLICK_TOLERANCE_PX
from mapso.map.config import FULL_RES_ZOOM as _FULL_RES_ZOOM
from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT, ensure_spatial, meters_per_pixel
from mapso.map.sources import ParquetSource

# metres per degree at the equator; used to convert a click pick radius (metres) into the
# planar (degree) radius that ST_DWithin on lon/lat geometries uses.
_METRES_PER_DEGREE = 111_320.0


class SelectionMixin:

    def _selection_query(self, source_name: str, selection_geom_sql: str, full_resolution: bool) -> DuckDBPyRelation:
        """
        A lazy relation of a source's data intersecting `selection_geom_sql` (a SQL
        geometry expression), clipped to it, with the source's filters applied. Reads the
        full-resolution base table when full_resolution, else the current-zoom
        approximation. Geometry is returned as WKT text (this is the selection shape).
        """
        ensure_spatial(self.duckdb_con)  # selections clip/pick with ST_* functions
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


    def _click_point_sql(self) -> str:
        lng, lat = (float(v) for v in self.new_click)
        return f"ST_GeomFromText('POINT ({lng} {lat})')"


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
        ensure_spatial(self.duckdb_con)  # selections clip/pick with ST_* functions
        source = self.sources[source_name]
        if not isinstance(source, ParquetSource):
            raise ValueError(f"Selection not supported for source type: {type(source).__name__}")

        zoom = _FULL_RES_ZOOM if full_resolution else (self.current_zoom if self.current_zoom is not None else 0)
        table = source.table_to_fetch(zoom)
        point_sql = self._click_point_sql()
        tolerance = self._click_tolerance_degrees(within_meters)
        sql_filter_string = self._build_source_filter_sql(source_name, zoom, include_client_side=True)

        # ST_DWithin/ST_Distance on lon/lat are planar (degrees - the spheroid variants
        # only accept points, not lines/polygons); the gate and the ORDER BY share that
        # metric, so the nearest feature to the cursor is first (0 for a click inside a
        # polygon, distance to the line for linestrings)
        return self.duckdb_con.sql(f"""
            SELECT
                * EXCLUDE (geom, centroid),
                ST_AsText(geom) AS geom,
                ST_AsText(ST_Centroid(geom)) AS centroid
            FROM {table}
            WHERE ST_DWithin(geom, {point_sql}, {tolerance})
            {sql_filter_string}
            ORDER BY ST_Distance(geom, {point_sql})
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
        ensure_spatial(self.duckdb_con)  # selections clip/pick with ST_* functions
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


    def get_data_in_bounds(self, source_name: str | None = None, full_resolution: bool = False) -> DuckDBPyRelation | dict[str, DuckDBPyRelation]:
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
        # a full-resolution bounds selection honours every active filter (incl. client-side)
        source = self.sources[source_name]
        filter_sql = self._build_source_filter_sql(source_name, _FULL_RES_ZOOM, include_client_side=True)
        if hasattr(source, "get_full_resolution_data"):
            # every feature in view, not a render: no feature budget stepping it coarser
            return source.get_full_resolution_data(bounds_wkt, filter_sql)
        # full-res needs no time weighting (raw ts is exact), so weight is "1.0" there
        return source.get_data(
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
