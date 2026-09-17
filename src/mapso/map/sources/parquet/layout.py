"""
SourceLayout: what a built parquet source IS, separated from how it was built.

Everything the read path needs to serve renders, selections and filters from a set of
parquet tiles lives here - and it is exactly what the build cache's ``manifest.json``
serialises. That identity is the point: a cache hit restores a layout, a fresh build
produces one, a remote attach constructs one without any build at all, and the Overture
source assembles one from its own pipeline. None of them poke at a dozen private
attributes on the source; they hand over a layout.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

# Bumped when the tile layout or manifest shape changes, so a pyramid cached by an older
# mapso is rebuilt rather than read with the wrong schema.
MANIFEST_VERSION = 1


@dataclass
class SourceLayout:
    """The read-side description of a built source.

    :param parquet_files: ``{'full': path, zoom: path, ...}`` - a single file per entry,
        a hive partition glob, or a source-specific sentinel (OvertureSource's remote
        marker). Keys are ``'full'`` or an int zoom level.
    :param zoom_levels: the tile zoom levels present, ascending.
    :param min_zoom_simplified: the pyramid's coarsest zoom.
    :param max_zoom_simplified: the pyramid's finest zoom (0 = no pyramid).
    :param is_point_like: whether the dataset is mostly points (from the stats scan).
    :param dimensions: the cube's GROUP BY keys (exact filtering on aggregated views).
    :param measures: numeric columns aggregated as mean + sum.
    :param passthrough: columns carried as a representative value per bin.
    :param time_bucket: timestamp dimension -> truncation granularity.
    :param partition_types: hive partition column -> DuckDB type (pins the read schema).
    """
    parquet_files: dict = field(default_factory=dict)
    zoom_levels: list[int] = field(default_factory=list)
    min_zoom_simplified: int = 0
    max_zoom_simplified: int = 0
    is_point_like: bool = False
    dimensions: list[str] = field(default_factory=list)
    measures: list[str] = field(default_factory=list)
    passthrough: list[str] = field(default_factory=list)
    time_bucket: dict[str, str] = field(default_factory=dict)
    partition_types: dict[str, str] = field(default_factory=dict)

    # ---- (de)serialisation: the manifest body ------------------------------------

    def to_json(self) -> dict:
        d = asdict(self)
        # JSON keys are strings; the zoom keys come back as ints in from_json
        d["parquet_files"] = {str(k): v for k, v in self.parquet_files.items()}
        return d

    @classmethod
    def from_json(cls, d: dict) -> SourceLayout:
        files = {(int(k) if k.isdigit() else k): v for k, v in d.get("parquet_files", {}).items()}
        return cls(
            parquet_files=files,
            zoom_levels=list(d["zoom_levels"]),
            min_zoom_simplified=d["min_zoom_simplified"],
            max_zoom_simplified=d["max_zoom_simplified"],
            is_point_like=d["is_point_like"],
            dimensions=list(d["dimensions"]),
            measures=list(d["measures"]),
            passthrough=list(d["passthrough"]),
            time_bucket=dict(d["time_bucket"]),
            partition_types=dict(d["partition_types"]),
        )
