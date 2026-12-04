"""Modelo causal persistible para el prototipo.

El wrapper fija el contrato de producción alrededor de EconML:
- CausalForestDML para ATE/CATE;
- GroupKFold y ``groups`` para no separar gemelos;
- orden de features explícito;
- métodos pequeños y serializables con joblib.
"""
from __future__ import annotations

from importlib.metadata import version as package_version

import numpy as np
from econml.dml import CausalForestDML
from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
from sklearn.model_selection import GroupKFold


class CausalForestTwinModel:
    """Causal forest con cross-fitting agrupado por par."""

    model_type = "econml.dml.CausalForestDML"

    def __init__(
        self,
        feature_names: list[str],
        group_column: str = "pair_id",
        n_splits: int = 5,
        n_estimators: int = 200,
        random_state: int = 4242,
        n_jobs: int = -1,
        outcome_binary: bool = False,
    ) -> None:
        if n_estimators % 4 != 0:
            raise ValueError("n_estimators debe ser divisible por subforest_size=4")
        self.feature_names = list(feature_names)
        self.group_column = group_column
        self.n_splits = int(n_splits)
        self.n_estimators = int(n_estimators)
        self.random_state = int(random_state)
        self.n_jobs = int(n_jobs)
        self.outcome_binary = bool(outcome_binary)
        model_y = (RandomForestClassifier(
                n_estimators=80,
                min_samples_leaf=10,
                class_weight="balanced",
                random_state=self.random_state,
                n_jobs=1,
            ) if self.outcome_binary else RandomForestRegressor(
                n_estimators=80,
                min_samples_leaf=10,
                random_state=self.random_state,
                n_jobs=1,
            ))
        self.model_ = CausalForestDML(
            model_y=model_y,
            model_t=RandomForestClassifier(
                n_estimators=80,
                min_samples_leaf=10,
                class_weight="balanced",
                random_state=self.random_state + 1,
                n_jobs=1,
            ),
            discrete_outcome=self.outcome_binary,
            discrete_treatment=True,
            cv=GroupKFold(n_splits=self.n_splits),
            mc_iters=1,
            mc_agg="mean",
            n_estimators=self.n_estimators,
            min_samples_leaf=10,
            max_samples=0.45,
            honest=True,
            inference=True,
            random_state=self.random_state,
            n_jobs=self.n_jobs,
        )
        self.n_samples_ = None
        self.n_groups_ = None

    def fit(self, X, treatment, outcome, groups):
        X = np.asarray(X, dtype=float)
        treatment = np.asarray(treatment, dtype=float).reshape(-1)
        outcome = np.asarray(outcome, dtype=float).reshape(-1)
        groups = np.asarray(groups).reshape(-1)
        if X.ndim != 2 or X.shape[1] != len(self.feature_names):
            raise ValueError("X no coincide con feature_names")
        if not (len(X) == len(treatment) == len(outcome) == len(groups)):
            raise ValueError("X, treatment, outcome y groups deben tener igual longitud")
        if np.unique(groups).size < self.n_splits:
            raise ValueError("no hay suficientes pair_id para GroupKFold")
        if set(self.feature_names) & {self.group_column, "row_id", "twin_side"}:
            raise ValueError("identificadores o twin_side no pueden ser features")
        self.model_.fit(outcome, treatment, X=X, groups=groups)
        self.n_samples_ = int(len(X))
        self.n_groups_ = int(np.unique(groups).size)
        return self

    def _check_fitted(self):
        if self.n_samples_ is None:
            raise RuntimeError("el bosque causal todavía no está entrenado")

    def effect(self, X):
        self._check_fitted()
        return np.asarray(self.model_.effect(np.asarray(X, dtype=float))).reshape(-1)

    def effect_interval(self, X, alpha: float = 0.05):
        self._check_fitted()
        low, high = self.model_.effect_interval(np.asarray(X, dtype=float), alpha=alpha)
        return np.asarray(low).reshape(-1), np.asarray(high).reshape(-1)

    def ate_interval(self, X, alpha: float = 0.05):
        self._check_fitted()
        low, high = self.model_.ate_interval(np.asarray(X, dtype=float), alpha=alpha)
        return float(np.asarray(low).reshape(-1)[0]), float(np.asarray(high).reshape(-1)[0])

    def feature_importances(self):
        self._check_fitted()
        values = np.asarray(self.model_.feature_importances_, dtype=float)
        return {name: float(value) for name, value in zip(self.feature_names, values)}

    def metadata(self) -> dict:
        return {
            "tipo": self.model_type,
            "feature_order": list(self.feature_names),
            "group_column": self.group_column,
            "crossfitting": "GroupKFold",
            "n_splits": self.n_splits,
            "n_estimators": self.n_estimators,
            "random_state": self.random_state,
            "n_samples": self.n_samples_,
            "n_groups": self.n_groups_,
            "econml_version": package_version("econml"),
            "outcome_binary": self.outcome_binary,
        }
