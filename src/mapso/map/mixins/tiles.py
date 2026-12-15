"""TilesMixin: vector-tile rendering for Map (``render="mvt"``).

The browser requests tiles over the widget comm and Python answers each with
``source.tile_mvt``. A server-side filter change bumps the source's tile version (a new URL).
"""


from mapso.logs import LOGGER
from mapso.map.config import FULL_RES_ZOOM as _FULL_RES_ZOOM
from mapso.map.config import TILE_MAX_ZOOM
from mapso.map.helpers import spatial_available
from mapso.widget import tile_url

RENDER_MODES = ("geojson", "mvt")


def default_render() -> str:
    """Vector tiles where spatial is available (ST_AsMVT), else GeoJSON (Pyodide)."""
    return "mvt" if spatial_available() else "geojson"

TILE_CACHE_SIZE = 512  # per map: other views and style reloads re-ask for the same tiles


def tile_source_id(source_name: str) -> str:
    """The widget's vector-source id for a tiled mapso source."""
    return f"{source_name}_tiles"


class TilesMixin:

    def _check_render_mode(self, render: str | None) -> str:
        render = render or self.render
        if render not in RENDER_MODES:
            raise ValueError(f"render must be one of {RENDER_MODES}, not {render!r}")
        return render

    def _is_tiled(self, source_name: str) -> bool:
        """Whether a source is drawn from vector tiles (add_data(render="mvt"))."""
        return getattr(self.sources.get(source_name), "render", "geojson") == "mvt"

    def _ensure_widget_tile_source(self, source_name: str) -> None:
        """Add a tiled source's vector source to the widget, once, before its first layer."""
        widget = getattr(self, "m", None)
        if widget is None or not self._is_tiled(source_name):
            return
        source_id = tile_source_id(source_name)
        if source_id in widget._sources:
            return
        version = self._tile_versions.setdefault(source_name, 0)
        widget.add_source(source_id, {
            "type": "vector",
            "tiles": [tile_url(source_id, version)],
            "minzoom": 0,
            "maxzoom": TILE_MAX_ZOOM,
        })

    def _serve_tile(self, source_id: str, z: int, x: int, y: int) -> bytes:
        """The widget's tile handler: MVT bytes of tile z/x/y under the current filters."""
        name = next((n for n in self.sources if tile_source_id(n) == source_id), None)
        if name is None or not self._is_tiled(name):
            raise KeyError(f"no tiled source for {source_id!r}")
        key = (name, self._tile_versions.get(name, 0), z, x, y)
        cached = self._tile_cache.get(key)
        if cached is not None:
            self._tile_cache.move_to_end(key)
            return cached
        source = self.sources[name]
        tile = source.tile_mvt(
            z, x, y,
            self._build_source_filter_sql(name, z),
            self._build_time_weight_sql(name, z),
            # un-widened filter, for the full-resolution fallback
            self._build_source_filter_sql(name, _FULL_RES_ZOOM),
        )
        self._tile_cache[key] = tile
        while len(self._tile_cache) > TILE_CACHE_SIZE:
            self._tile_cache.popitem(last=False)
        return tile

    def _invalidate_tiles(self, source_name: str) -> None:
        """The source's data changed (a filter, a rebuild): every view refetches its tiles."""
        self._tile_versions[source_name] = self._tile_versions.get(source_name, 0) + 1
        for key in [k for k in self._tile_cache if k[0] == source_name]:
            del self._tile_cache[key]
        widget = getattr(self, "m", None)
        source_id = tile_source_id(source_name)
        if widget is not None and source_id in widget._sources:
            widget.set_tiles(source_id, [tile_url(source_id, self._tile_versions[source_name])])
        LOGGER.debug("tiles %s: version %s", source_name, self._tile_versions[source_name])

    def _tiled_view_update(self, source_name: str, filter_sql: str, weight_sql: str,
                           raw_filter_sql: str, bounds_nums: tuple) -> None:
        """A view change for a tiled source: push nothing, only update the bounds selection."""
        source = self.sources[source_name]
        self.last_source_update[source_name] = {
            "regime": "tiles", "action": "no push", "reason": "the browser requests its own tiles"}
        if source_name in self.data_in_bounds:
            self.data_in_bounds[source_name] = source.build_relation(
                *source.path_for_zoom(self.current_zoom if self.current_zoom is not None else 0),
                source.bbox_sql_from_numbers(*bounds_nums),
                filter_sql, weight_sql, raw_filter_sql,
            )
