/**
 * Host the notebook's map cell. mapso's widget creates its MapLibre map once its
 * container has a real size and follows it with a ResizeObserver, so nothing else is
 * needed here. Studio resolves <marimo-cell> names statically: the name is spelled out.
 */
export const VesselsMap = () => <marimo-cell name="map_view" className="map-host" />;
