"""Tests for the contract the experience models share (ADR-272, slice R2-a).

What the helpers compute is tested where it always was (``test_experience_gam.py``,
``test_experience_mi_surface.py``, ``test_experience_mi_custom_scale.py``), through the old import
path. Here: both paths give the same objects, the module does not depend on the older models, and
the static-base guard works without one of them.
"""

import ast
from pathlib import Path

import polars as pl
import pytest

from polaris_re import analytics
from polaris_re.analytics import experience_contract, experience_gam
from polaris_re.core.exceptions import PolarisValidationError


@pytest.mark.parametrize("name", experience_contract.__all__)
def test_the_old_module_re_exports_the_same_object(name: str) -> None:
    assert getattr(experience_gam, name) is getattr(experience_contract, name)


@pytest.mark.parametrize(
    "name", ["MIProjection", "MISurface", "aggregate_seriatim", "attach_base_rate"]
)
def test_the_package_exports_the_same_object(name: str) -> None:
    assert getattr(analytics, name) is getattr(experience_contract, name)


def test_the_contract_imports_no_model() -> None:
    tree = ast.parse(Path(experience_contract.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    models = ("polaris_re.analytics", "polaris_re.gam", "hgam", "patsy", "statsmodels")
    assert not [m for m in imported if m.startswith(models)]


def _cells(q_base: list[float]) -> pl.DataFrame:
    return pl.DataFrame(
        {"attained_age": [40, 40, 41, 41], "calendar_year": [2015, 2016] * 2, "q_base": q_base}
    )


def test_static_base_guard() -> None:
    experience_contract.assert_static_base(_cells([0.001, 0.001, 0.002, 0.002]))
    with pytest.raises(PolarisValidationError, match="looks generational"):
        experience_contract.assert_static_base(_cells([0.001, 0.0009, 0.002, 0.002]))
