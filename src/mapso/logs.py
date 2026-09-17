"""
Project logging. Import the shared LOGGER wherever you want to log:

    from mapso.logs import LOGGER
    LOGGER.debug("built %d zoom levels", n)

By default the library is silent (a NullHandler is attached), following the usual
practice that a library shouldn't configure handlers - the application decides where
logs go. In a notebook or app, turn logging on with:

    from mapso.logs import configure_logging
    configure_logging("DEBUG")
"""

import logging

LOGGER = logging.getLogger("mapso")
LOGGER.addHandler(logging.NullHandler())

# maplibre warns at import when its optional shiny bindings are missing, and tells you to
# raise its log level to silence it. mapso only uses the anywidget bindings (see the
# maplibre[anywidget] pin in pyproject), so the warning is noise the user can't act on.
logging.getLogger("maplibre").setLevel(logging.ERROR)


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
