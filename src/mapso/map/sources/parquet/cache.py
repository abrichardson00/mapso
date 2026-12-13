"""
The build cache: reuse a previous build when BOTH the input data and the pipeline settings
still match. Anything weaker silently serves tiles built from different rows.

- the DATA FINGERPRINT is a content hash of the input (see mapso.map.inputs.fingerprint
  for how each input kind computes one; a source whose input is not a dataframe overrides
  ``_data_fingerprint`` - OvertureSource returns release + part files, a true content hash
  because a release is immutable).
- the BUILD SIGNATURE is everything else that changes the build: the policy's RESOLVED
  attributes (so tuning mapso.config's calibration constants invalidates correctly), the
  dimension options, parse_dates, partitions, the geometry encoding, persist_full_res.

The cache is live only where tiles PERSIST (``persist_parquet_files`` or ``parquet_dir``);
the default throwaway mkdtemp is a new directory per run. On a hit the layout is restored
from the manifest and the cascade, the export and the in-memory tables are all skipped.
"""

from __future__ import annotations

import json
import os

from mapso.logs import LOGGER
from mapso.map.sources.parquet.layout import MANIFEST_VERSION, SourceLayout

# Bump when the BUILD CODE changes what a build writes for the same data and options (tile
# columns, their types, the cascade's SQL): the signature below otherwise sees only inputs
# and options, so an old persisted cache would keep being reused. 2: DATE time buckets keep
# their DATE type in tiles (they were TIMESTAMP), and point groups skip ST_Union_Agg.
# 3: the per-group detail budget also trims each member to its largest parts above the
# base level (coarse line/polygon tiles were carrying every part of the level below).
# 4: rows are written in Hilbert order of the bbox centre, not ORDER BY lat, lon, in
# PARQUET_ROW_GROUP_SIZE row groups (a tile file's layout, not its contents, so tuning
# that constant alone does not invalidate a cache).
BUILD_FORMAT_VERSION = 4


class BuildCacheMixin:
    """Manifest read/write and the validity checks.

    Expects on ``self``: ``name``, ``layout``, ``_src_dir``, ``_stable_dir``,
    ``_parquet_url``, ``_policy``, ``_encoding``, ``_dimensions_override``,
    ``_dimension_max_cardinality``, ``_parse_dates``, ``_partition_columns``,
    ``_persist_full_res``, ``_from_cache``.
    """

    @property
    def _manifest_path(self) -> str:
        return os.path.join(self._src_dir, "manifest.json")

    def _data_fingerprint(self, data_input=None) -> str:
        """A content hash of the INPUT DATA, so a cached build is only reused for the data
        that produced it. The input object knows how to hash itself (a frame hashes its
        rows, a file its bytes/metadata, a query its text + row count); sources with no
        input object override this."""
        if data_input is None:
            return "no-data"
        return data_input.fingerprint(self.con)

    def _build_signature(self) -> dict:
        """Everything OTHER than the data that changes what gets built.

        The policy contributes its resolved attributes rather than just its class:
        DensityPolicy bakes the global calibration constants (TARGET_BIN_PX_NONPOINT,
        MAX_FEATURES_PER_BIN, ...) into instance attributes at construction, so tuning
        those in mapso.config correctly invalidates caches instead of silently serving
        tiles built with the old values.
        """
        policy = {"class": type(self._policy).__name__}
        policy.update({
            k: v for k, v in sorted(vars(self._policy).items())
            if isinstance(v, (int, float, str, bool)) or v is None
        })
        return {
            "build_format": BUILD_FORMAT_VERSION,
            "source_class": type(self).__name__,
            "encoding": self._encoding.name,
            "policy": policy,
            "dimensions": self._dimensions_override,
            "dimension_max_cardinality": self._dimension_max_cardinality,
            "parse_dates": {k: str(v) for k, v in sorted(self._parse_dates.items())},
            "partitions": list(self._partition_columns),
            "persist_full_res": self._persist_full_res,
        }

    def _is_local_cache_file(self, path: str) -> bool:
        """Whether a manifest entry names a local file whose presence gates reuse.

        A partition glob can't be stat'd (its directories are validated by the read, which
        fails loudly rather than returning silently wrong data), and a source may point an
        entry at something that is not a file at all - OvertureSource's full-resolution
        entry is a sentinel for "stream it from Overture".
        """
        return "*" not in path

    def _cache_is_usable(self) -> bool:
        """Caching needs somewhere stable to cache TO. The default throwaway temp dir is a
        fresh mkdtemp every run, so there is nothing to find; remote-attach sources have no
        local build at all."""
        return bool(self._stable_dir and self._parquet_url is None and self._src_dir is not None)

    def _write_manifest(self, fingerprint: str):
        """Record what this build was made of, so the next run can tell if it still fits."""
        manifest = {
            "manifest_version": MANIFEST_VERSION,
            "data_fingerprint": fingerprint,
            "build": self._build_signature(),
            **self.layout.to_json(),
        }
        os.makedirs(self._src_dir, exist_ok=True)
        with open(self._manifest_path, "w") as f:
            json.dump(manifest, f, indent=2)
        LOGGER.debug("%s: wrote build manifest to %s", self.name, self._manifest_path)

    def _read_manifest(self) -> dict | None:
        try:
            with open(self._manifest_path) as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return None

    def _cached_fingerprint(self) -> str | None:
        """The data fingerprint of the build currently on disk (None when there is none)."""
        manifest = self._read_manifest()
        return manifest.get("data_fingerprint") if manifest else None

    def _load_cached_build(self, fingerprint: str) -> bool:
        """Reuse a previous build when the data AND the pipeline settings both still match.

        Returns True when the layout has been restored from the manifest (the cascade and
        the parquet export are then skipped entirely); False to build.
        """
        manifest = self._read_manifest()
        if manifest is None:
            return False
        if manifest.get("manifest_version") != MANIFEST_VERSION:
            return False
        if manifest.get("data_fingerprint") != fingerprint:
            if getattr(self, "_refresh", "auto") == "never":
                LOGGER.info("%s: input data changed since the cached build, but refresh='never' "
                            "- reusing it anyway", self.name)
            else:
                LOGGER.info("%s: input data changed since the cached build - rebuilding", self.name)
                return False
        cached_build = manifest.get("build")
        signature = self._build_signature()
        if cached_build != signature:
            changed = [k for k, v in signature.items()
                       if cached_build is None or cached_build.get(k) != v]
            LOGGER.info("%s: cached build used different %s - rebuilding",
                        self.name, ", ".join(changed) or "settings")
            return False

        try:
            layout = SourceLayout.from_json(manifest)
        except (KeyError, TypeError, ValueError):
            return False
        for path in layout.parquet_files.values():
            if self._is_local_cache_file(path) and not os.path.isfile(path):
                LOGGER.info("%s: cached build is missing %s - rebuilding", self.name, path)
                return False

        self.layout = layout
        self._from_cache = True
        LOGGER.info("%s: reusing cached build in %s (z%s-%s)", self.name, self._src_dir,
                    layout.min_zoom_simplified, layout.max_zoom_simplified)
        return True
