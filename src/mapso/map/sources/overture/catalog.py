"""
Overture STAC catalogue client: which part files does a viewport need?

A collection.json gives one bbox per part file, and the S3 bucket listing maps each part
index to its object key, so two cached requests answer every viewport offline.
Responses are cached in ``$MAPSO_CACHE_DIR`` or ``~/.cache/mapso/overture``.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from mapso.logs import LOGGER

STAC_ROOT = "https://stac.overturemaps.org"
S3_BUCKET_URL = "https://overturemaps-us-west-2.s3.us-west-2.amazonaws.com/"
S3_NS = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}

# the part index embedded in an Overture object key: part-00124-{uuid}-c000.zstd.parquet
_PART_RE = re.compile(r"part-(\d{5})-")

# releases are immutable, so this is housekeeping; the root catalogue is never cached
_CACHE_TTL_SECONDS = 24 * 60 * 60


def cache_dir() -> Path:
    root = os.environ.get("MAPSO_CACHE_DIR")
    if root:
        return Path(root)
    return Path.home() / ".cache" / "mapso" / "overture"


def _fetch(url: str, cache_key: str | None = None, ttl: int = _CACHE_TTL_SECONDS) -> bytes:
    """GET `url`, memoised on disk under `cache_key` (no caching when it is None).

    A failed fetch falls back to a stale cached copy when there is one.
    """
    path = (cache_dir() / cache_key) if cache_key else None
    if path is not None and path.is_file():
        age = time.time() - path.stat().st_mtime
        if age < ttl:
            return path.read_bytes()
    t = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            body = response.read()
    except Exception as e:
        if path is not None and path.is_file():
            LOGGER.warning("overture: could not reach %s (%s) - using the cached copy "
                           "from %s", url, e,
                           time.strftime("%Y-%m-%d %H:%M", time.localtime(path.stat().st_mtime)))
            return path.read_bytes()
        raise
    LOGGER.debug("overture: fetched %s (%.1f KB) in %.3fs", url, len(body) / 1e3,
                 time.perf_counter() - t)
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    return body


def resolve_release(release: str = "latest") -> str:
    """Turn 'latest' into a concrete release id (e.g. '2026-08-19.0')."""
    if release and release != "latest":
        return release
    # ttl=0: a cached root would hide a new release
    root = json.loads(_fetch(f"{STAC_ROOT}/catalog.json", "root-catalog.json", ttl=0))
    resolved = root.get("latest")
    if not resolved:
        raise RuntimeError(
            f"the Overture STAC root at {STAC_ROOT}/catalog.json did not report a "
            "'latest' release; pass an explicit release= instead"
        )
    LOGGER.info("overture: latest release is %s", resolved)
    return resolved


# the part index in an item link: https://stac.../{release}/{theme}/{type}/00012/00012.json
_ITEM_RE = re.compile(r"/(\d{5})/\1\.json$")


def part_bboxes(bboxes: list, items: list, what: str = "") -> list:
    """The per-part-file bboxes of a collection, in item order.

    Drops a leading overall extent (STAC lists it first) and checks there is one box per
    item, with the item links in part order.
    """
    if len(bboxes) == len(items) + 1 and len(items) > 0:
        rest = bboxes[1:]
        west, south = min(b[0] for b in rest), min(b[1] for b in rest)
        east, north = max(b[2] for b in rest), max(b[3] for b in rest)
        overall = bboxes[0]
        if overall[0] <= west and overall[1] <= south and overall[2] >= east and overall[3] >= north:
            bboxes = rest
    if len(bboxes) != len(items):
        raise RuntimeError(
            f"Overture STAC collection for {what} lists {len(bboxes)} bboxes but "
            f"{len(items)} items - the by-index pairing this client relies on no longer holds"
        )
    for position, item in enumerate(items):
        match = _ITEM_RE.search(str(item.get("href", "")))
        if match and int(match.group(1)) != position:
            raise RuntimeError(
                f"Overture STAC collection for {what}: item link {position} points at part "
                f"{match.group(1)} - the item links are no longer in part order"
            )
    return bboxes


@dataclass(frozen=True)
class PartFile:
    """One Overture GeoParquet part file, with the bbox and row count STAC reports for it."""
    index: int
    url: str
    west: float
    south: float
    east: float
    north: float
    num_rows: int

    def intersects(self, west: float, south: float, east: float, north: float) -> bool:
        return (self.west <= east and self.east >= west
                and self.south <= north and self.north >= south)


class OvertureCatalog:
    """The part files of one Overture theme/type, queryable by bbox without touching data.

    :param theme: Overture theme, e.g. 'buildings', 'places', 'divisions'.
    :param type: the type within the theme, e.g. 'building', 'place', 'division_area'.
    :param release: a release id, or 'latest' to resolve the current one from STAC.
    """

    def __init__(self, theme: str, type: str, release: str = "latest"):
        self.theme = theme
        self.type = type
        self.release = resolve_release(release)
        self._load()

    # ---- catalogue load ----------------------------------------------------------

    def _load(self):
        prefix = f"{self.release}/{self.theme}/{self.type}"
        collection = json.loads(_fetch(
            f"{STAC_ROOT}/{prefix}/collection.json",
            f"{prefix}/collection.json",
        ))
        items = [link for link in collection.get("links", []) if link.get("rel") == "item"]
        bboxes = part_bboxes(collection["extent"]["spatial"]["bbox"], items,
                             f"{self.theme}/{self.type}")

        self.row_count: int = collection.get("table:row_count") or 0
        self.columns: list[str] = [c["name"] for c in collection.get("table:columns", [])]

        # per-item row counts; an even split when absent (they only feed an estimate)
        summaries = collection.get("summaries", {})
        num_rows = summaries.get("num_rows") or []
        if len(num_rows) != len(items):
            num_rows = [self.row_count // max(len(items), 1)] * len(items)

        keys = self._list_objects()
        self.files: list[PartFile] = []
        for i, bbox in enumerate(bboxes):
            key = keys.get(i)
            if key is None:
                # skipping it would silently drop data
                raise RuntimeError(
                    f"Overture part {i:05d} of {self.theme}/{self.type} is in the STAC "
                    f"catalogue but not in the S3 listing for release {self.release}"
                )
            self.files.append(PartFile(
                index=i, url=S3_BUCKET_URL + urllib.parse.quote(key),
                west=bbox[0], south=bbox[1], east=bbox[2], north=bbox[3],
                num_rows=int(num_rows[i]),
            ))
        LOGGER.info("overture: %s/%s release %s - %d part files, %s rows",
                    self.theme, self.type, self.release, len(self.files), f"{self.row_count:,}")

    def _list_objects(self) -> dict[int, str]:
        """part index -> S3 object key, from the bucket listing (1 request per 1000 files)."""
        prefix = f"release/{self.release}/theme={self.theme}/type={self.type}/"
        keys: dict[int, str] = {}
        token = None
        page = 0
        while True:
            url = (f"{S3_BUCKET_URL}?list-type=2"
                   f"&prefix={urllib.parse.quote(prefix)}&max-keys=1000")
            if token:
                url += "&continuation-token=" + urllib.parse.quote(token)
            body = _fetch(url, f"{self.release}/{self.theme}/{self.type}/listing-{page}.xml")
            tree = ET.fromstring(body)
            for contents in tree.findall("s:Contents", S3_NS):
                key = contents.find("s:Key", S3_NS).text
                match = _PART_RE.search(key)
                if match:
                    keys[int(match.group(1))] = key
            nxt = tree.find("s:NextContinuationToken", S3_NS)
            if nxt is None:
                break
            token, page = nxt.text, page + 1
        if not keys:
            raise RuntimeError(
                f"no Overture parquet files found for {self.theme}/{self.type} at release "
                f"{self.release} - the release may have been pruned from S3 (only the most "
                "recent couple are kept); try release='latest'"
            )
        return keys

    # ---- bbox queries (offline) ---------------------------------------------------

    def files_for(self, west: float, south: float, east: float, north: float) -> list[PartFile]:
        """The part files whose bbox intersects the given viewport."""
        return [f for f in self.files if f.intersects(west, south, east, north)]

    def estimate(self, west: float, south: float, east: float, north: float) -> tuple[int, int]:
        """(file count, upper-bound row count) for a viewport, from metadata only."""
        hits = self.files_for(west, south, east, north)
        return len(hits), sum(f.num_rows for f in hits)

    def urls_for(self, west: float, south: float, east: float, north: float) -> list[str]:
        return [f.url for f in self.files_for(west, south, east, north)]

    @property
    def all_urls(self) -> list[str]:
        return [f.url for f in self.files]
