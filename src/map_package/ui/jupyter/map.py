from map_package.map import Map


class JupyterMap(Map):
    """
    Map for Jupyter / IPython. The base map already renders and reacts in Jupyter
    (it's an anywidget), so this only adds the piece marimo gives you for free: an
    output that refreshes when the selection changes.

    Usage:
        m = JupyterMap()
        m.add_data("ports", df, selected_by="polygon")
        m.add_layer("ports", "circle")
        display(m.show())
        display(m.selection_output("ports"))   # updates as you draw/select polygons
    """

    def selection_output(self, source_name: str, kind: str = "polygons"):
        """
        Return an ipywidgets.Output showing a source's current selection, refreshed on
        every map interaction. `kind` is 'polygons' (selected polygons) or 'bounds'
        (the visible area).
        """
        from ipywidgets import Output
        from IPython.display import display, clear_output

        out = Output()

        def refresh(m: Map):
            with out:
                clear_output(wait=True)
                if kind == "bounds":
                    display(m.get_data_in_bounds_polars(source_name))
                else:
                    display(m.get_data_in_selected_polygons(source_name))

        self.on_update(refresh)
        return out
