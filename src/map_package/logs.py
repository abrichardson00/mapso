"""
Project logging. Import the shared LOGGER wherever you want to log:

    from map_package.logs import LOGGER
    LOGGER.debug("built %d zoom levels", n)

By default the library is silent (a NullHandler is attached), following the usual
practice that a library shouldn't configure handlers - the application decides where
logs go. In a notebook or app, turn logging on with:

    from map_package.logs import configure_logging
    configure_logging("DEBUG")
"""

import logging

LOGGER = logging.getLogger("map_package")
LOGGER.addHandler(logging.NullHandler())


def configure_logging(level="INFO", fmt: str = "%(asctime)s  %(levelname)-7s %(message)s"):
    """
    Attach a console handler and set the level. Opt-in convenience for notebooks/apps;
    call it once. Accepts a level name ("DEBUG") or a logging constant.
    """
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter(fmt))
    LOGGER.addHandler(handler)
    LOGGER.setLevel(level)
    LOGGER.propagate = False
    return LOGGER
