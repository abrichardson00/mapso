"""
Simplification policies: one module per scheme. A new scheme is a new module here plus a
`POLICIES` entry; the registry is how a policy can be selected by name.
"""

from mapso.simplification.policies.density import DensityPolicy
from mapso.simplification.policies.legacy import LegacyPolicy
from mapso.simplification.policies.none import NoSimplification

POLICIES = {"density": DensityPolicy, "legacy": LegacyPolicy, "none": NoSimplification}
DEFAULT_POLICY = DensityPolicy

__all__ = ["DensityPolicy", "LegacyPolicy", "NoSimplification", "POLICIES", "DEFAULT_POLICY"]
