"""The build cache: reuse a previous build when both the input data's fingerprint and the
build signature (every setting that changes the build) still match."""

from __future__ import annotations

import json
import os

from mapso.logs import LOGGER
from mapso.map.sources.parquet.layout import MANIFEST_VERSION, SourceLayout

# bump when the build code changes what it writes for the same data and options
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
        """A hash of the input data; sources with no input object override this."""
        if data_input is None:
            return "no-data"
        return data_input.fingerprint(self.con)

    def _build_signature(self) -> dict:
        """Everything other than the data that changes what gets built.

        The policy contributes its resolved attributes, so tuning mapso.config's constants
        invalidates the cache.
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
        """Whether a manifest entry names a local file whose presence gates reuse (not a glob)."""
        return "*" not in path

    def _cache_is_usable(self) -> bool:
        """Whether tiles persist somewhere stable (not a throwaway temp dir or a remote URL)."""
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
        """Restore the layout from the manifest if data and settings still match.

        Returns False when the source must be built.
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
