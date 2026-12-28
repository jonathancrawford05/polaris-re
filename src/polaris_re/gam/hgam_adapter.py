"""The published ``hgam`` package behind Polaris conventions: Polars in, Polaris exceptions out.

``hgam`` is the mgcv-parity GAM engine that was developed in this repository and then moved to
its own package. ``polaris_re.gam.gam`` and the dashboard's HGAM section fit with it through this
module, and through this module only: nothing else in ``polaris_re`` imports ``hgam``.

``hgam`` is the optional extra ``hgam`` (it is GPL-2.0-or-later, ``polaris_re`` is MIT), so
importing this module without it raises an :class:`ImportError` that says how to install it.

What the adapter does, and nothing more:

* hands ``hgam`` a Polars frame as the mapping of NumPy columns it takes (:class:`_Columns`);
* re-raises ``HgamComputationError`` as :class:`PolarisComputationError` and every other ``hgam``
  error, "not ported" refusals included, as :class:`PolarisValidationError`.

``predict_design`` / ``predict_term_design`` / ``TermSpec`` / ``parse_formula`` come from modules
``hgam`` does not list as public, which is why ``pyproject.toml`` caps its version.
"""

import dataclasses
import functools
from collections.abc import Callable, Iterator, Mapping
from typing import Literal, overload

import numpy as np
import polars as pl

from polaris_re.core.exceptions import PolarisComputationError, PolarisValidationError

try:
    import hgam
    from hgam.engine import gam_predict as _predict
    from hgam.engine.gam_term_spec import TermSpec
    from hgam.errors import HgamComputationError, HgamError
    from hgam.frontend import api as _api
    from hgam.frontend import formula as _formula
    from hgam.frontend import summary as _summary
    from hgam.frontend.formula import (
        FsCall,
        ParametricCall,
        ParsedFormula,
        SmoothCall,
        SzCall,
        TensorCall,
    )
    from hgam.frontend.summary import GamSummary, SmoothSummary
except ImportError as exc:  # pragma: no cover - exercised in a subprocess without the extra
    raise ImportError(
        "polaris_re.gam.hgam_adapter requires 'hgam' (the [hgam] optional extra). "
        "Install it with: uv sync --all-extras (or add --extra hgam to yours)"
    ) from exc

__all__ = [
    "HGAM_VERSION",
    "SATURATION_THRESHOLD",
    "FsCall",
    "GamFit",
    "GamSummary",
    "ParametricCall",
    "ParsedFormula",
    "SmoothCall",
    "SmoothSummary",
    "SzCall",
    "TensorCall",
    "TermSpec",
    "gam",
    "parse_formula",
    "predict_design",
    "predict_term_design",
]


SATURATION_THRESHOLD: float = _summary.SATURATION_THRESHOLD
"""A smooth is saturated at or above this fraction of its coefficients (ADR-265)."""

HGAM_VERSION: str = hgam.__version__
"""The installed ``hgam`` release, shown on the page beside every fit."""


def _translated[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    """``fn`` with ``hgam``'s errors re-raised as Polaris's, message kept, cause chained."""

    @functools.wraps(fn)
    def inner(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return fn(*args, **kwargs)
        except HgamComputationError as exc:
            raise PolarisComputationError(str(exc)) from exc
        except HgamError as exc:
            raise PolarisValidationError(str(exc)) from exc

    return inner


parse_formula = _translated(_formula.parse_formula)
predict_design = _translated(_predict.predict_design)
predict_term_design = _translated(_predict.predict_term_design)


class _Columns(Mapping[str, object]):
    """A Polars frame as the column mapping ``hgam`` reads.

    Columns are converted on first access, so one the formula does not name is never looked at.
    Text and ``Categorical`` columns become string arrays (``hgam`` sorts their levels as R does)
    and an ``Enum`` becomes a ``Factor`` in its declared order.
    """

    def __init__(self, frame: pl.DataFrame) -> None:
        self._frame = frame
        self._cache: dict[str, object] = {}

    def __iter__(self) -> Iterator[str]:
        return iter(self._frame.columns)

    def __len__(self) -> int:
        return self._frame.width

    def __contains__(self, name: object) -> bool:
        return name in self._frame.columns

    def __getitem__(self, name: str) -> object:
        if name not in self._cache:
            if name not in self:
                raise KeyError(name)
            self._cache[name] = _to_numpy(self._frame.get_column(name))
        return self._cache[name]


def _columns(data: pl.DataFrame | Mapping[str, object]) -> Mapping[str, object]:
    return _Columns(data) if isinstance(data, pl.DataFrame) else data


def _to_numpy(col: pl.Series) -> object:
    if col.null_count():
        raise PolarisValidationError(f"gam(): column {col.name!r} contains nulls.")
    if isinstance(col.dtype, pl.Enum):
        levels = col.dtype.categories.to_list()
        return _api.Factor(col.cast(pl.String).to_list(), levels)
    if col.dtype in (pl.String, pl.Categorical):
        return np.array(col.cast(pl.String).to_list(), dtype=object)
    if col.dtype.is_numeric():
        return np.asarray(col.cast(pl.Float64).to_numpy(), dtype=np.float64)
    if col.dtype == pl.Boolean:
        return np.asarray(col.to_numpy(), dtype=np.bool_)  # hgam refuses it by dtype
    raise PolarisValidationError(
        f"gam(): column {col.name!r} has dtype {col.dtype}; the formula can use numeric, String, "
        "Categorical and Enum columns only."
    )


class GamFit(_api.GamFit):  # type: ignore[misc]
    """``hgam``'s fit, reading Polars frames and raising Polaris exceptions."""

    @overload
    def predict(
        self,
        newdata: pl.DataFrame,
        type: Literal["link", "response"] = "link",
        *,
        se_fit: Literal[False] = False,
        unconditional: bool = False,
    ) -> np.ndarray: ...

    @overload
    def predict(
        self,
        newdata: pl.DataFrame,
        type: Literal["link", "response"] = "link",
        *,
        se_fit: Literal[True],
        unconditional: bool = False,
    ) -> tuple[np.ndarray, np.ndarray]: ...

    @_translated
    def predict(
        self,
        newdata: pl.DataFrame,
        type: Literal["link", "response"] = "link",
        *,
        se_fit: bool = False,
        unconditional: bool = False,
    ) -> np.ndarray | tuple[np.ndarray, np.ndarray]:
        """``predict.gam``: the linear predictor (or response), with standard errors on request.

        For a ``bam`` fit ``hgam`` follows ``predict.bam`` and bins ``newdata`` as well, which
        only moves a covariate with more than 1,000 distinct values.
        """
        out: np.ndarray | tuple[np.ndarray, np.ndarray] = super().predict(
            _columns(newdata), type, se_fit=se_fit, unconditional=unconditional
        )
        return out

    @_translated
    def encode(self, newdata: pl.DataFrame | Mapping[str, object]) -> dict[str, np.ndarray]:
        """``newdata`` as the arrays :func:`predict_design` reads (factors as level codes).

        Also what ``hgam``'s own ``predict`` calls, with columns already converted."""
        out: dict[str, np.ndarray] = super().encode(_columns(newdata))
        return out

    @_translated
    def vcov(self, unconditional: bool = False) -> np.ndarray:
        """``Vp``, or ``Vc`` with ``unconditional=True`` (refused for some ``gam`` terms)."""
        out: np.ndarray = super().vcov(unconditional)
        return out

    @_translated
    def summary(self) -> GamSummary:
        """The fit report; ``print()`` renders it. Works for ``bam`` fits too."""
        return super().summary()


@_translated
def gam(
    formula: str,
    data: pl.DataFrame,
    family: str,
    *,
    weights: str | None = None,
    offset: str | None = None,
    select: bool = False,
    method: Literal["REML", "fREML"] = "REML",
    discrete: bool = False,
    allow_unverified_select: bool = False,
) -> GamFit:
    """Fit ``formula`` on a Polars frame with ``hgam``.

    Args:
        formula: an ``mgcv`` formula string, e.g. ``'y ~ g + s(x, bs="cr", k=8) + offset(e)'``.
        data: the frame; columns the formula does not name are ignored.
        family: e.g. ``"poisson"`` or ``'binomial(link="cloglog")'``.
        weights: name of a prior-weights column.
        offset: name of an offset column, as an alternative to ``offset(col)`` in the formula.
        select: ``mgcv``'s ``select=TRUE``.
        method, discrete: ``"REML"`` with ``False`` is ``mgcv``'s ``gam``; ``"fREML"`` with
            ``True`` is its ``bam(discrete=TRUE)``. No other pair is supported.
        allow_unverified_select: ``hgam``'s diagnostic switch. It fits ``select=True`` with a
            factor-``by`` smooth beside another smooth of the same covariate, which ``hgam``
            refuses because such a fit can miss ``mgcv``'s. For measuring that, as
            ``scripts/gam_ilec_trial.py`` does, and not for results.

    Raises:
        PolarisValidationError: ``hgam`` refused the formula, the data or an option, by name.
        PolarisComputationError: the fit failed numerically.
    """
    if not isinstance(data, pl.DataFrame):
        raise PolarisValidationError("gam(): data must be a polars DataFrame.")
    try:
        fit = _api.gam(
            formula,
            _Columns(data),
            family,
            weights=weights,
            offset=offset,
            select=select,
            method=method,
            discrete=discrete,
            allow_unverified_select=allow_unverified_select,
        )
    except HgamError:
        raise
    except (ValueError, np.linalg.LinAlgError) as exc:
        # hgam's own errors are handled by the decorator; this is NumPy or SciPy giving up inside
        # the fit, e.g. on counts in the billions with no offset.
        raise PolarisComputationError(
            f"gam(): the fit failed numerically ({exc}). A very large response with no offset is "
            "the usual cause; check the offset and the scale of the response."
        ) from exc
    return GamFit(**{f.name: getattr(fit, f.name) for f in dataclasses.fields(fit)})
