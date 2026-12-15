"""
Project logging. The library is silent by default; in a notebook or app turn it on with:

    from mapso.logs import configure_logging
    configure_logging("DEBUG")
"""

import logging

LOGGER = logging.getLogger("mapso")
LOGGER.addHandler(logging.NullHandler())

# maplibre warns at import about its optional shiny bindings, which mapso doesn't use.
logging.getLogger("maplibre").setLevel(logging.ERROR)


def configure_logging(level="INFO", fmt: str = "%(asctime)s  %(levelname)-7s %(message)s"):
    """Attach a console handler and set the level ("DEBUG" or a logging constant). Call once."""
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter(fmt))
    LOGGER.addHandler(handler)
    LOGGER.setLevel(level)
    LOGGER.propagate = False
    return LOGGER
