"""Simplification policies, one module per scheme, selectable by name via `POLICIES`."""

from mapso.simplification.policies.density import DensityPolicy
from mapso.simplification.policies.legacy import LegacyPolicy
from mapso.simplification.policies.none import NoSimplification

POLICIES = {"density": DensityPolicy, "legacy": LegacyPolicy, "none": NoSimplification}
DEFAULT_POLICY = DensityPolicy

__all__ = ["DensityPolicy", "LegacyPolicy", "NoSimplification", "POLICIES", "DEFAULT_POLICY"]
