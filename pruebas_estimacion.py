"""Pruebas del flujo CausalForestDML para Twins."""
from __future__ import annotations

import json
from pathlib import Path

import joblib
import numpy as np

from datos import EsquemaCausal, leer, verificar_splits
from estimacion import _features, _folds, _groups
from modelo_causal import CausalForestTwinModel
from rutas import ARTEFACTOS, DATOS
from sensibilidad import (
    cotas_manski,
    rosenbaum_sensibilidad_pareada,
)


def main() -> int:
    esquema = EsquemaCausal()
    train = leer("train")
    assert verificar_splits()
    esquema.validar(list(train), train[esquema.tratamiento])
    assert esquema.grupo == "pair_id"
    assert "pair_id" not in esquema.predictor_columns()
    assert "twin_side" not in esquema.predictor_columns()

    groups = _groups(train, esquema)
    D = train[esquema.tratamiento]
    Y = train[esquema.resultado]
    X = _features(train, esquema)
    assert len(np.unique(groups)) * 2 == len(groups)
    assert np.all([set(groups[a]).isdisjoint(set(groups[b]))
                   for a, b in _folds(X, D, groups)])

    # Entrenamiento pequeño para comprobar la interfaz y el cross-fitting agrupado.
    keep_groups = np.unique(groups)[:80]
    keep = np.isin(groups, keep_groups)
    small = CausalForestTwinModel(
        esquema.predictor_columns(), n_splits=4, n_estimators=40,
        random_state=4242, n_jobs=1,
    ).fit(X[keep], D[keep], Y[keep], groups[keep])
    effects = small.effect(X[keep])
    low, high = small.effect_interval(X[keep][:8])
    assert np.all(np.isfinite(effects))
    assert np.all(low <= high)
    assert not set(esquema.predictor_columns()) & {"pair_id", "row_id", "twin_side"}

    manski = cotas_manski(Y, D, soporte=(0.0, 1.0))
    rosenbaum = rosenbaum_sensibilidad_pareada(Y, D, groups)
    assert manski["ate"][0] <= manski["ate"][1]
    assert rosenbaum["aplicable"] is True

    model_path = ARTEFACTOS / "modelo_causal.pkl"
    assert model_path.exists()
    loaded = joblib.load(model_path)
    assert hasattr(loaded, "effect") and hasattr(loaded, "effect_interval")
    estimation = json.loads((ARTEFACTOS / "estimacion.json").read_text())
    assert estimation["estimador_principal"].startswith("CausalForestDML")
    assert estimation["modelo_causal"]["group_column"] == "pair_id"
    assert (DATOS / "observed_train.csv").exists()
    print("PRUEBAS: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
