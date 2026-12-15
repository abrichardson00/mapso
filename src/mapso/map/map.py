from collections import OrderedDict
from collections.abc import Callable
from typing import Literal

from duckdb import DuckDBPyConnection

from mapso.map.filters import Filter
from mapso.map.helpers import resolve_theme, spatial_duckdb_connect
from mapso.map.layers.layer import Layer
from mapso.map.mixins import (
    ControlsMixin,
    DataSourcesMixin,
    FilteringMixin,
    InteractionMixin,
    LayerApiMixin,
    SelectionMixin,
    TilesMixin,
    WidgetMixin,
)
from mapso.map.mixins.tiles import default_render
from mapso.map.sources import Source
from mapso.widget.widget import tooltip_css


class Map(DataSourcesMixin, LayerApiMixin, FilteringMixin, ControlsMixin, SelectionMixin, InteractionMixin,
          TilesMixin, WidgetMixin):
    """A map: data sources, layers and filters over DuckDB, drawn in a MapLibre widget.

    Renders anywhere anywidget does. The marimo, Jupyter and Shiny maps subclass it.
    """

    _OBSERVED_TRAITS = [
        "view_state",
        "clicked",
        "draw_features_created",
        "draw_features_updated",
        "draw_features_deleted",
        "draw_features_selected",
    ]

    def __init__(
        self,
        globe: bool = True,
        # maplibre's basemap enum values, spelled out to show on hover (a test keeps them in sync)
        theme: Literal[
            "dark-matter", "dark-matter-nolabels",
            "positron", "positron-nolabels",
            "voyager", "voyager-nolabels",
            "liberty", "bright",
            "auto",
        ] | tuple[str, str] = "dark-matter-nolabels",
        height: int = 500,
        render_buffer_fraction: float = 0.2,
        zoom_hysteresis: float = 1.0,
        bounds: tuple[float, float, float, float] | None = None,
        memory_limit: str | float | None = None,
        render: Literal["geojson", "mvt"] | None = None,
        map_options: dict | None = None,
        tooltip_style: dict | str | None = None,
        draw: bool = True,
    ):
        """
        :param theme: the basemap: a style name; ``"auto"`` to follow the host page's
            light/dark scheme (voyager-nolabels / dark-matter-nolabels); or a
            ``(light, dark)`` pair of style names to follow it with.
        :param bounds: the initial view as ``(min_lon, min_lat, max_lon, max_lat)``;
            None shows the whole world.
        :param render_buffer_fraction: with GeoJSON rendering, each fetch covers the
            viewport plus this fraction of its size per side, so small pans refetch nothing.
        :param zoom_hysteresis: with GeoJSON rendering, refetch only after a zoom move of
            more than this many levels.
        :param memory_limit: how much memory DuckDB may use before it spills to disk: a
            fraction of the memory available when the map is created (default 0.4) or a
            size such as "24GB". Python, input dataframes and GEOS use memory on top.
        :param render: how sources are drawn unless add_data says otherwise: 'mvt'
            (vector tiles the browser requests tile by tile) or 'geojson' (the viewport's
            features pushed as GeoJSON). Default 'mvt', or 'geojson' where DuckDB's
            spatial extension is unavailable (Pyodide).
        :param map_options: extra MapLibre map options, passed as they are (camelCase) to
            ``new maplibregl.Map(...)``, over mapso's own. E.g.
            ``{"cooperativeGestures": True}`` for a map on a scrolling page: a plain scroll
            scrolls the page, and the map zooms on Ctrl/Cmd + scroll or a pinch.
        :param tooltip_style: how the hover tooltips look. A dict of theme values
            (``background``, ``color``, ``muted`` (column names), ``accent`` (a stripe on
            top), ``border``, ``radius``, ``shadow``, ``padding``, ``font_family``,
            ``font_size``, ``max_width``), each any CSS value, so
            ``"var(--brand-bg, #fff)"`` follows the host page's theme; or a string of raw
            CSS for the ``.mapso-tooltip`` popup. A host page can also set the
            ``--mapso-tooltip-*`` variables itself.
        :param draw: show the polygon draw tool (default True). Turn it off when no
            source is selected by polygon.
        """

        self.globe = globe
        self.bounds = tuple(bounds) if bounds is not None else None
        # the basemap to open with, and the (light, dark) pair when it follows the page
        self.theme, self.theme_pair = resolve_theme(theme)
        self.height = height
        self.map_options = dict(map_options or {})
        tooltip_css(tooltip_style)  # a wrong key fails here, not when the map is shown
        self.tooltip_style = tooltip_style
        self.draw = draw

        self.render_buffer_fraction = render_buffer_fraction
        self.zoom_hysteresis = zoom_hysteresis

        # tile versions are bumped to make the browser refetch
        self.render = render if render is not None else default_render()
        self._check_render_mode(self.render)
        self._tile_versions: dict[str, int] = {}
        self._tile_cache: OrderedDict = OrderedDict()

        self.sources: dict[str, Source] = {}
        self.bound_selectable_sources = []
        self.polygon_selectable_sources = []
        self.click_selectable_sources = []
        # add_data options per source, for refresh()
        self._source_specs: dict[str, dict] = {}

        self.layers: dict[str, dict[str, Layer]] = {}
        self.filters: dict[str, Filter] = {}
        self._control_bindings = {}  # (source, filter name) -> binding, for controls()
        self._layer_control = None
        # per layer name, a layer object per type it has been, so set_layer_type restores styles
        self._layer_variants: dict[str, dict[str, Layer]] = {}
        self._filter_listeners = []
        self.crossfilter = True

        self.data_in_bounds = {}
        self.data_in_drawn_polygons = {}

        # per-source GeoJSON render state, see _handle_view_update
        self.render_state = {}
        self.world_layer_active = {}
        self.world_filter_sig = {}
        # for _debug_summary
        self.last_event = None
        self.last_source_update = {}

        self.bounds_wkt = ""
        self.old_bounds_wkt = ""
        self.current_zoom = None
        self.prev_zoom = None
        self.new_click = None
        self.old_click = None
        self.click_zoom = None  # zoom at the last click, for the pick radius
        self.drawn_polygons = {}
        self.old_drawn_polygons = {}
        # selecting gestures stamped from one counter, for get_selection(mode="latest")
        self._gesture_order = {"click": 0, "polygons": 0}
        # bumped on every filter change; part of each selection's change key
        self._filter_version = 0
        self.selected_polygon_ids = set()
        self.old_selected_polygon_ids = set()
        self.not_selected_polygon_ids = set()
        self.bound_updated_needed = False  # set when a filter change needs selections redone
        self.polygon_selection_update_needed = False

        self.duckdb_con: DuckDBPyConnection = spatial_duckdb_connect(memory_limit)
        self.widget = None

        # run after each interaction, for frontends that don't re-run reactively (Jupyter)
        self._update_callbacks: list[Callable[[Map], None]] = []
