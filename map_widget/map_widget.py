import marimo as mo
import polars as pl
from maplibre import Layer, LayerType, MapOptions
from maplibre.basemaps import Carto
from maplibre.controls import Marker, MarkerOptions
from maplibre.controls import FullscreenControl
from maplibre.ipywidget import MapWidget as MaplibreMap
from maplibre.sources import GeoJSONSource, VectorTileSource
import numpy as np
from time import sleep

from duckdb_tile_server.duckdb_tile_server import DuckDBTileServer
from map_widget.layer import make_layer_config, detect_layer_type, possible_layer_types
from map_widget.filter import make_filter_config
from map_widget.update_handlers import handle_click_update, handle_bounds_update
from map_widget.helpers import render_cmap_png, maplibre_bounds_to_wkt, remove_multi_from_geom_type
from config import COLORMAPS, LAYER_TYPES_DICT, LAYER_TYPES, DUCKDB_NUMERIC_TYPES, DUCKDB_TIMESTAMP_TYPES
from map_widget.components.layer_options import color_dropdown, color_by_dropdown, layer_options
from map_widget.components.filter_options import filter_options


# def unwrap_polygon(polygon):
#     """ChatGPT's finest"""
#     coords = list(polygon.exterior.coords)
#     unwrapped = []
#     prev_lon = None
#     offset = 0
#     for lon, lat in coords:
#         if prev_lon is not None:
#             delta = lon + offset - prev_lon
#             if delta > 180:
#                 offset -= 360
#             elif delta < -180:
#                 offset += 360
#         prev_lon = lon + offset
#         unwrapped.append((lon + offset, lat))
#     return type(polygon)(unwrapped)


class MapWidget:
    """
    A map widget
    """

    def __init__(self):

        self.widget = None
        self.sources = {}
        self.layer_configs = {}  # DYNAMIC, changed by the UI
        self.filter_configs = {}
        self.source_configs = {}  # STATIC, generated when data uploaded
        
        self.selectable_sources = ['population']
        self.data_in_bounds = {}
        # self.get_legend, self.set_legend = mo.state({})

        # self.get_prev_drawn_items, self.set_prev_drawn_items = mo.state({})

        self.tile_server: DuckDBTileServer = DuckDBTileServer()

    def create_maplibre_map(self):

        self.m: MaplibreMap = MaplibreMap(
            MapOptions(
                style=Carto.DARK_MATTER_NOLABELS if mo.app_meta().theme == 'dark' else Carto.VOYAGER_NOLABELS
            ), 
            height=500
        )
        self.m.set_projection(type="vertical-perspective")
        self.m.add_control(FullscreenControl())
        self.m.add_mapbox_draw()

    def add_data(self, name: str, df: pl.DataFrame):

        self.tile_server.add_data(name, df)

        self.sources[f"{name}"] = VectorTileSource(
            tiles=[f"http://127.0.0.1:{self.tile_server.port}/tiles/{name}/{'{z}'}/{'{x}'}/{'{y}'}.mvt"]
        )

        self.sources[f"{name}_centroid"] = VectorTileSource(
            tiles=[f"http://127.0.0.1:{self.tile_server.port}/tiles/centroids/{name}/{'{z}'}/{'{x}'}/{'{y}'}.mvt"]
        )

        with self.tile_server.connect() as con:

            table_columns = con.sql(f"""
                SELECT column_name, data_type
                FROM information_schema.columns
                WHERE table_name = '{name}'
                ORDER BY ordinal_position;""").pl()
            
            print(table_columns)

            self.source_configs[name] = {'cols' : {}}
            for row in table_columns.iter_rows(named=True):
                col = row["column_name"]
                self.source_configs[name]['cols'][col] = {}
                if row["data_type"] == "VARCHAR":
                    self.source_configs[name]['cols'][col]["data_type"] = row["data_type"]
                    distinct_vals = con.sql(
                        f"SELECT DISTINCT {col} FROM {name} WHERE {col} IS NOT NULL ORDER BY {col}"
                    ).pl()[col]
                    if len(distinct_vals) <= 500:
                        self.source_configs[name]['cols'][col]["distinct_values"] = distinct_vals
                        self.source_configs[name]['cols'][col]["colormap"] = {
                            distinct_vals[i]: i / len(distinct_vals) for i in range(len(distinct_vals))
                        }
                        self.source_configs[name]['cols'][col]['default_filter_type'] = 'multiselect'
                    else: 
                        self.source_configs[name]['cols'][col]['default_filter_type'] = 'equals'
                
                if row['data_type'] in DUCKDB_NUMERIC_TYPES or row['data_type'] in DUCKDB_TIMESTAMP_TYPES:


                    self.source_configs[name]['cols'][col]['data_type'] = row['data_type']

                    min_value = con.sql(f"SELECT MIN({col}) AS {col} FROM {name} WHERE (NOT isnan({col})) AND ({col} IS NOT NULL)").pl()[col].item(0)
                    min_value_most_agged = con.sql(
                        f"SELECT MIN({col}) AS {col} FROM zooms.{name}_{self.tile_server.min_zoom_simplified} WHERE (NOT isnan({col})) AND ({col} IS NOT NULL)"
                    ).pl()[col].item(0)
                    min_value = min(min_value, min_value_most_agged)
                    self.source_configs[name]['cols'][col]["min"] = min_value
                    max_value = con.sql(f"SELECT MAX({col}) AS {col} FROM {name} WHERE (NOT isnan({col})) AND ({col} IS NOT NULL)").pl()[col].item(0)
                    max_value_most_agged = con.sql(
                        f"SELECT MAX({col}) AS {col} FROM zooms.{name}_{self.tile_server.min_zoom_simplified} WHERE (NOT isnan({col})) AND ({col} IS NOT NULL)"
                    ).pl()[col].item(0)
                    max_value = max(max_value, max_value_most_agged)
                    self.source_configs[name]['cols'][col]["max"] = max_value

                    if max_value is not None and min_value is not None:

                        if row['data_type'] in DUCKDB_NUMERIC_TYPES: 
                            dist = max_value - min_value
                            if dist > 0.00000001:
                                
                                bin_size = 100
                                if col == 'n_geoms_aggregated':
                                    self.source_configs[name]['cols'][col]['histogram'] = pl.from_dict({
                                        col: [i + min_value for i in range(dist)],
                                        'count': [1 for i in range(dist)]
                                    })
                                else:
                                    self.source_configs[name]['cols'][col]['histogram'] = con.sql(f"""--sql
                                        WITH with_bins AS (
                                            SELECT
                                                FLOOR({bin_size} * ({col} - {min_value}) / ({dist})) AS bin,
                                                ((FLOOR({bin_size} * ({col} - {min_value}) / ({dist})) / {bin_size}) * {dist}) + {min_value} AS {col}
                                            FROM {name}     
                                        )
                                                                                                                    
                                        SELECT FIRST({col}) AS {col}, COUNT(*) AS count FROM with_bins GROUP BY bin ORDER BY {col}
                                    """).pl()

                                self.source_configs[name]['cols'][col]["colormap"] = lambda x: (x - min_value) / (max_value - min_value)
                                self.source_configs[name]['cols'][col]['default_filter_type'] = 'range'

                        # if row['data_type'] in DUCKDB_TIMESTAMP_TYPES:
                        #     ...

            # info on geometry types
            distinct_vals_df = con.execute(f"SELECT geom_type, COUNT(*) AS cnt FROM {name} GROUP BY geom_type").pl()
            distinct_vals_df = distinct_vals_df.with_columns(pl.col('geom_type').str.strip_prefix('MULTI').alias('geom_type'))
            distinct_vals_df = distinct_vals_df.group_by('geom_type').agg(pl.col('cnt').sum())
            distinct_vals_df = distinct_vals_df.sort('cnt', descending=True)

            distinct_vals_dict = dict(zip(distinct_vals_df["geom_type"].to_list(), distinct_vals_df["cnt"].to_list()))
            
            self.source_configs[name]['geom_types'] = distinct_vals_dict
        
        self.source_configs[name]['possible_layer_types'] = possible_layer_types(self.source_configs[name])
        self.source_configs[name]['default_layer_type'] = detect_layer_type(self.source_configs[name])

        if name not in self.layer_configs:
            self.layer_configs[name] = {}

        if name not in self.filter_configs:
            self.filter_configs[name] = {}


    def add_layer(self, source, layer_type, name=None, layer_config=None):

        layer_name, created_layer_config = make_layer_config(source, layer_type, self.source_configs[source], self.layer_configs[source], name)

        self.layer_configs[source][layer_name] = created_layer_config

        # overwrite any self.layer_configs properties if they were provided
        if layer_config is not None:
            for key in self.layer_configs[source][layer_name]:
                if key in layer_config:
                    self.layer_configs[source][layer_name][key] = layer_config[key]

    def add_filter(self, source, col, name=None, filter_type=None, filter_config=None):
        
        filter_name, created_filter_config = make_filter_config(source, col, self.source_configs[source], self.filter_configs[source], name, filter_type)

        self.filter_configs[source][filter_name] = created_filter_config

        # overwrite any self.filter_configs properties if they were provided
        if filter_config is not None:
            for key in self.filter_configs[source][filter_name]:
                if key in filter_config:
                    self.filter_configs[source][filter_name][key] = filter_config[key]
        
    # def update_layer_type(self, source, layer, layer_type):
    #     prev_layer_config = self.layer_configs[source].pop(layer)
    #     print(f"{source}, {layer}, {layer_type}")
    #     self.m.add_call('removeLayer', layer)
    #     self.add_layer(source, layer_type, name=layer, layer_config=prev_layer_config)
      

    def add_all_sources(self):

        for source in self.sources:
            self.m.add_source(source, self.sources[source])

    def add_all_layers(self):
        
        for source in self.layer_configs:
            for layer in self.layer_configs[source]:
                layer_type = self.layer_configs[source][layer]['type']

                paint_properties = {
                    f"{layer_type}-color": self.layer_configs[source][layer][f"{layer_type}-color-property"],
                    f"{layer_type}-opacity": self.layer_configs[source][layer]["opacity"],
                }

                if layer_type == 'circle':
                    paint_properties['circle-radius'] = self.layer_configs[source][layer]['circle-radius-property']

                if layer_type == 'heatmap':
                    paint_properties['heatmap-radius'] = self.layer_configs[source][layer]['heatmap-radius-property']
                    paint_properties['heatmap-weight'] = self.layer_configs[source][layer]['heatmap-weight-property']

                print(f"Adding layer {self.layer_configs[source][layer]}")
                layer = Layer(
                    id=layer,
                    type=LAYER_TYPES_DICT[layer_type],
                    source=self.sources[source] if layer_type in ['fill', 'line'] else self.sources[f"{source}_centroid"],
                    source_layer=source,
                    paint=paint_properties,
                )

                self.m.add_layer(layer)

    def get_data_in_bounds(self, widget_value, source: str = None):
        if source is not None and source in self.data_in_bounds: 
            return self.data_in_bounds[source]
        else:
            return self.data_in_bounds

    def add_test_marker(self):
        lon = np.random.rand() * 50
        lat = np.random.rand() * 50
        self.m.add_marker(Marker(
            lng_lat=(lon, lat),
            options=MarkerOptions(color='red'),
        ))

    def show(self):

        # with mo.capture_stderr() as buffer:
        #   print(buffer.getvalue())
        # mo.output.clear()

        self.create_maplibre_map()
        self.add_all_sources()
        self.add_all_layers()

        self.widget = mo.ui.anywidget(self.m)
        self.widget.observe(self.handle_update, names=["view_state", "clicked"])

        # mo.output.replace(self.widget)
        return self.widget 
    
    def layer_options(self):
        return layer_options(self)
    
    def filter_options(self):
        return filter_options(self)
    

    def handle_update(self, widget_state):
        """
        Gets called automatically by the widget via self.widget.observe(self.handle_update, names=['view_state'])
        """
        if widget_state["type"] == "change" and widget_state["name"] == "view_state":
            new_bounds_wkt = maplibre_bounds_to_wkt(widget_state["new"]["bounds"])

            old_bounds_wkt = ""
            if "old" in widget_state:
                if len(widget_state["old"]) > 0:
                    old_bounds_wkt = maplibre_bounds_to_wkt(widget_state["old"]["bounds"])

            if new_bounds_wkt != old_bounds_wkt:
                handle_bounds_update(self, new_bounds_wkt, widget_state['new']['zoom'])

        if widget_state["type"] == "change" and widget_state["name"] == "clicked":
            new_click = np.array([widget_state["new"]["lng"], widget_state["new"]["lat"]])

            old_click = np.array([181, 91])
            if "old" in widget_state:
                if len(widget_state["old"]) > 0:
                    old_click = np.array([widget_state["old"]["lng"], widget_state["old"]["lat"]])

            # if not np.isclose(new_click, old_click, atol=0.000000001).all():
            #     handle_click_update(self, new_click[0], new_click[1])

    def check_for_update(self, drawn_items):
        # drawn_items = self.widget.get_state()["draw_feature_collection_all"]
        prev_drawn_items = self.get_prev_drawn_items()
        if str(drawn_items) != str(prev_drawn_items):
            self.set_prev_drawn_items(drawn_items)
            # the drawn content on the map was updated. This means different selectables might have
            # been selected, so we should update the filterables based on the new selections.
            return True
        return False

    def update_selections(self, marimo_widget) -> tuple[dict, dict]:
        drawn_items = marimo_widget.get_state()["draw_feature_collection_all"]
        needs_update = self.check_for_update(drawn_items)
        # print(drawn_items)
        if needs_update:
            print("drawn items updated")

        return self.current_selections, self.current_filtered_data
