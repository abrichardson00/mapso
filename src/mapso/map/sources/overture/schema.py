"""
Per-(theme, type) specs: how to flatten an Overture table into columns the cube can use.

Overture's GeoParquet is deeply nested - ``names`` is a STRUCT with a MAP inside it,
``categories`` a STRUCT, ``road_surface`` a LIST of STRUCTs. None of that can go through
the aggregation pipeline: a tile groups by its dimension columns, and you cannot GROUP BY
a STRUCT or COUNT(DISTINCT) a LIST. So each supported type declares a flat projection.

Declaring the column roles here has a second payoff: ``ParquetSource._classify_columns``
normally probes ``COUNT(DISTINCT col)`` per column to sort dimensions from measures, which
against a 2.5-billion-row remote table is not an option. A spec states the roles outright.

Adding a type is a dict entry - no code. ``SELECT_EXPRESSIONS`` are plain SQL evaluated
against the raw Overture parquet, so anything DuckDB can express is fair game.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ThemeSpec:
    """The flattening projection and column roles for one Overture theme/type.

    :param select: SQL expressions projecting the raw (nested) Overture columns to flat
        ones. ``geometry`` and ``bbox`` are added by the source and must NOT appear here.
    :param dimensions: GROUP BY keys of the tile cube - filtering these stays exact on
        aggregated views, so they should be the low-cardinality categoricals.
    :param measures: numeric columns aggregated as mean + sum across a tile bin.
    :param passthrough: carried through as a representative value per bin (ids, names).
    :param description: one line, used in the docstring of the generated example/docs.
    """
    select: list[str]
    dimensions: list[str] = field(default_factory=list)
    measures: list[str] = field(default_factory=list)
    passthrough: list[str] = field(default_factory=list)
    description: str = ""

    @property
    def columns(self) -> list[str]:
        return [*self.dimensions, *self.measures, *self.passthrough]


# `names."primary"` needs the quotes: `primary` is a keyword in DuckDB's parser.
_NAME = 'names."primary" AS name'

THEME_SPECS: dict[str, ThemeSpec] = {
    "buildings/building": ThemeSpec(
        select=[
            "id", _NAME, "subtype", "class",
            "height", "num_floors", "is_underground",
            "roof_shape", "roof_material", "facade_material",
        ],
        # subtype (13 values) and class (73) are the ones worth colouring and filtering
        # by. The roof/facade attributes stay passthrough on purpose: every extra
        # dimension multiplies the tile group key, and adding those three turned a London
        # extract into 5 fragmented dimensions that barely aggregated at all.
        dimensions=["subtype", "class"],
        measures=["height", "num_floors"],
        passthrough=["id", "name", "is_underground", "roof_shape", "roof_material",
                     "facade_material"],
        description="building footprints (2.5 billion worldwide) with height and class",
    ),
    "places/place": ThemeSpec(
        select=[
            "id", _NAME,
            # the TOP of Overture's category hierarchy: 13 values (food_and_drink,
            # shopping, health_care, ...) - a legend you can read and a dimension the cube
            # can actually aggregate on. taxonomy.primary has ~1,500 values, which
            # fragments every spatial bin down to single features: as a dimension it made
            # the finest tile hold every row and the extract 180MB. (Release 2026-10-21.0
            # dropped the old `categories` struct; `taxonomy` carries primary, hierarchy
            # and alternates in both the old and the new schema.)
            "taxonomy.hierarchy[1] AS category",
            'taxonomy."primary" AS subcategory',
            "confidence",
            "addresses[1].country AS country",
        ],
        dimensions=["category", "country"],
        measures=["confidence"],
        passthrough=["id", "name", "subcategory"],
        description="points of interest (88 million worldwide) with category and confidence",
    ),
    "divisions/division_area": ThemeSpec(
        select=[
            "id", _NAME, "subtype", "class", "country", "region",
            "admin_level", "is_land",
        ],
        dimensions=["subtype", "class", "country", "admin_level", "is_land"],
        measures=[],
        passthrough=["id", "name", "region"],
        description="administrative boundary polygons, country down to locality",
    ),
    "transportation/segment": ThemeSpec(
        select=["id", _NAME, "subtype", "class", "subclass"],
        dimensions=["subtype", "class"],
        measures=[],
        passthrough=["id", "name", "subclass"],
        description="road and rail segments (350 million worldwide)",
    ),
    "addresses/address": ThemeSpec(
        select=[
            "id", "street", "number", "postcode", "country",
            "address_levels[1].value AS region",
        ],
        dimensions=["country", "region"],
        measures=[],
        passthrough=["id", "street", "number", "postcode"],
        description="address points with street, number and postcode",
    ),
}

# themes whose default type is implied when only a theme is given
DEFAULT_TYPES = {
    "buildings": "building",
    "places": "place",
    "divisions": "division_area",
    "transportation": "segment",
    "addresses": "address",
}


def resolve(theme: str, type: str | None = None) -> tuple[str, str, ThemeSpec]:
    """(theme, type, spec) for a theme (+ optional type), with a helpful error if unknown."""
    if type is None:
        if theme not in DEFAULT_TYPES:
            raise ValueError(
                f"no default Overture type for theme {theme!r} - pass type= explicitly. "
                f"Known themes: {', '.join(sorted(DEFAULT_TYPES))}"
            )
        type = DEFAULT_TYPES[theme]
    key = f"{theme}/{type}"
    spec = THEME_SPECS.get(key)
    if spec is None:
        raise ValueError(
            f"no Overture spec for {key!r}. Supported: {', '.join(sorted(THEME_SPECS))}. "
            "Add one to mapso.map.sources.overture.schema.THEME_SPECS - it is a "
            "projection plus the dimension/measure/passthrough split, no code."
        )
    return theme, type, spec
