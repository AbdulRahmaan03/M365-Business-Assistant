"""A mock Microsoft Graph over DemoCo, the synthetic company (02 §8.2, 03 §10).

Synthetic mode, tests and evals use it in place of real Graph. It serves every endpoint Phases 1–3 use, in Graph's
JSON shapes, and nothing else. Generate the data first with: python -m synthetic.generate
"""

from ..routes import ROUTES, Route
from .data import DEFAULT_PATH, Democo, DemocoMissingError, load_democo, weeks_until
from .graph import UNSERVED, MockGraph

__all__ = [
    "DEFAULT_PATH",
    "ROUTES",
    "UNSERVED",
    "Democo",
    "DemocoMissingError",
    "MockGraph",
    "Route",
    "load_democo",
    "weeks_until",
]
