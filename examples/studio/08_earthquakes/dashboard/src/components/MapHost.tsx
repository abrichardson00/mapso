/**
 * Host the notebook's map cell.
 *
 * Nothing else is needed: mapso's widget creates its MapLibre map only once its
 * container is laid out with a real size, and resizes it with its own ResizeObserver
 * (mapso/widget, js/src/index.js). An earlier workaround here nudged the host's padding
 * until the canvas matched; with mapso's widget it only ever moved the map sideways.
 */
// Studio resolves <marimo-cell> names statically, so the host spells its cell name out.
export const QuakesMap = () => <marimo-cell name="map_view" className="map-host" />;
