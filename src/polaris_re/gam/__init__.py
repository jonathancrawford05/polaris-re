"""``polaris_re.gam`` — GAM fits with the published ``hgam`` package, on Polars frames.

    from polaris_re.gam import gam
    fit = gam('y ~ s(x, bs="cr", k=8)', df, "gaussian")

``gam`` and the names beside it are those of :mod:`polaris_re.gam.hgam_adapter`. ``hgam`` is an
optional extra (it is GPL-2.0-or-later, ``polaris_re`` is MIT), so they are looked up on first use:
importing this package works without it, and asking for one of them then raises an
:class:`ImportError` that says how to install it. The engine that used to live here moved to
``hgam`` (ADR-268, ADR-269).

Nothing in ``polaris_re.analytics`` or ``polaris_re.core`` imports this package.
"""

import importlib
from typing import TYPE_CHECKING

from polaris_re.gam.example import GUIDE_FAMILY, GUIDE_FORMULA, load_guide_example

if TYPE_CHECKING:
    from polaris_re.gam.hgam_adapter import (
        GamFit,
        GamSummary,
        ParsedFormula,
        SmoothSummary,
        gam,
        parse_formula,
    )

__all__ = [
    "GUIDE_FAMILY",
    "GUIDE_FORMULA",
    "GamFit",
    "GamSummary",
    "ParsedFormula",
    "SmoothSummary",
    "gam",
    "load_guide_example",
    "parse_formula",
]

_FROM_ADAPTER = frozenset(__all__) - {"GUIDE_FAMILY", "GUIDE_FORMULA", "load_guide_example"}


def __getattr__(name: str) -> object:
    if name in _FROM_ADAPTER:
        return getattr(importlib.import_module("polaris_re.gam.hgam_adapter"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
