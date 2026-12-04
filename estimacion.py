"""Estimación causal con CausalForestDML y cross-fitting por grupo.

Para Twins la unidad analítica es el bebé, pero el grupo de independencia es
``pair_id``. El tratamiento operativo es ``is_heavier``: gemelo pesado frente
a ligero. El bosque estima CATE; el ATE se reporta como la media de esos CATE.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import GroupKFold

from datos import EsquemaCausal, leer
from modelo_causal import CausalForestTwinModel
from rutas import ARTEFACTOS, DATOS, ESCENARIO
from sensibilidad import (
    forest_diagnostics,
    placebo_group_permutation,
    resumen_sensibilidad,
)

SEMILLA = 4242
N_SPLITS = 5
N_ESTIMATORS = 200

CORTES = {
    "synthetic/jobs": {
        "variable": "nodegree", "umbral": 0.5,
        "etiquetas": {"1": "sin título", "0": "con título"},
        "regla": "corte declarado antes de observar resultados; no es CATE.",
    },
    "synthetic/ihdp": {
        "variable": "bw", "umbral": None,
        "etiquetas": {"1": "bw alto", "0": "bw bajo"},
        "regla": "mediana de train predeclarada; no es CATE.",
    },
    "synthetic/twins": {
        "variable": "gestat10", "umbral": None,
        "etiquetas": {"1": "edad gestacional alta", "0": "edad gestacional baja"},
        "regla": "mediana de train predeclarada para describir CATE; no es una selección por efecto.",
    },
}
UNIDAD = {
    "synthetic/jobs": "USD de 1978",
    "synthetic/ihdp": "puntos de test cognitivo",
    "synthetic/twins": "diferencia de riesgo de mortalidad",
}
ETIQUETA_UNIDAD = {
    "synthetic/jobs": "USD",
    "synthetic/ihdp": "puntos",
    "synthetic/twins": "riesgo",
}
OUTCOME_BINARY = {"synthetic/twins": True}


def _features(col: dict, esquema: EsquemaCausal) -> np.ndarray:
    return np.column_stack([col[c] for c in esquema.predictor_columns()]).astype(float)


def _groups(col: dict, esquema: EsquemaCausal) -> np.ndarray:
    groups = esquema.grupos(col)
    if ESCENARIO == "synthetic/twins":
        unique, counts = np.unique(groups, return_counts=True)
        if not np.all(counts == 2):
            raise ValueError("Twins exige exactamente dos filas por pair_id")
        d = col[esquema.tratamiento]
        for group in unique:
            values = d[groups == group]
            if np.sum(values == 1) != 1 or np.sum(values == 0) != 1:
                raise ValueError("cada pair_id debe tener un tratado y un control")
    return groups


def _folds(X, treatment, groups):
    splitter = GroupKFold(n_splits=N_SPLITS)
    folds = list(splitter.split(X, treatment, groups))
    for train_idx, test_idx in folds:
        if set(groups[train_idx]) & set(groups[test_idx]):
            raise AssertionError("fuga de pair_id entre folds")
    return folds


def _propensity_oof(X, D, groups) -> np.ndarray:
    """Propensión OOF con RF y folds agrupados; solo diagnóstico de soporte."""
    result = np.empty(len(D), dtype=float)
    for train_idx, test_idx in _folds(X, D, groups):
        model = RandomForestClassifier(
            n_estimators=100,
            min_samples_leaf=10,
            class_weight="balanced",
            random_state=SEMILLA,
            n_jobs=-1,
        )
        model.fit(X[train_idx], D[train_idx])
        result[test_idx] = model.predict_proba(X[test_idx])[:, 1]
    return result


def _cate_strata(cate: np.ndarray, col: dict, esquema: EsquemaCausal) -> dict:
    corte = CORTES[ESCENARIO]
    variable = corte["variable"]
    umbral = corte["umbral"]
    if umbral is None:
        umbral = float(np.median(col[variable]))
    hoja = {}
    grupos = (col[variable] > umbral).astype(int)
    for key in ("1", "0"):
        values = cate[grupos == int(key)]
        low, high = np.quantile(values, [0.025, 0.975]) if len(values) > 1 else (values[0], values[0])
        hoja[key] = {
            "etiqueta": corte["etiquetas"][key],
            "n": int(len(values)),
            "cate_medio": float(values.mean()),
            "cate_sd": float(values.std(ddof=1)) if len(values) > 1 else 0.0,
            "ic_descriptivo": [float(low), float(high)],
        }
    return {
        "variable": variable,
        "umbral": float(umbral),
        "regla": corte["regla"],
        "hojas": hoja,
        "nota": "Estratos descriptivos de CATE; no sustituyen un CATE individual ni prueban modificación causal.",
    }


def _evaluar_particion(model, nombre: str, esquema: EsquemaCausal) -> dict:
    col = leer(nombre)
    X = _features(col, esquema)
    groups = _groups(col, esquema)
    cate = model.effect(X)
    bootstrap = __import__("sensibilidad").cluster_bootstrap_ci(cate, groups, seed=SEMILLA, n_rep=200)
    return {
        "n": int(len(cate)),
        "n_grupos": int(np.unique(groups).size),
        "ate_cate_medio": float(cate.mean()),
        "ic_bootstrap_agrupado": bootstrap["ic95"],
        "cate_p05": float(np.quantile(cate, 0.05)),
        "cate_p50": float(np.quantile(cate, 0.50)),
        "cate_p95": float(np.quantile(cate, 0.95)),
    }


def identificacion_metadata() -> dict:
    path = DATOS / "identification.json"
    if not path.exists():
        return {"identification_status": "not_available"}
    return json.loads(path.read_text(encoding="utf-8"))


def estimar() -> dict:
    esquema = EsquemaCausal()
    col = leer("train")
    esquema.validar(list(col), col[esquema.tratamiento])
    X = _features(col, esquema)
    D = np.asarray(col[esquema.tratamiento], dtype=float)
    Y = np.asarray(col[esquema.resultado], dtype=float)
    groups = _groups(col, esquema)
    folds = _folds(X, D, groups)

    model = CausalForestTwinModel(
        feature_names=esquema.predictor_columns(),
        group_column=esquema.grupo or "row_id",
        n_splits=N_SPLITS,
        n_estimators=N_ESTIMATORS,
        random_state=SEMILLA,
        n_jobs=-1,
        outcome_binary=bool(OUTCOME_BINARY.get(ESCENARIO, False)),
    )
    model.fit(X, D, Y, groups)
    cate = model.effect(X)
    cate_low, cate_high = model.effect_interval(X)
    model_ic = model.ate_interval(X)
    propensity = _propensity_oof(X, D, groups)
    feature_importances = model.feature_importances()
    diagnostics = forest_diagnostics(
        cate, propensity, D, groups, feature_importances, cate_low, cate_high)
    bootstrap = __import__("sensibilidad").cluster_bootstrap_ci(
        cate, groups, seed=SEMILLA, n_rep=300)
    ate = float(cate.mean())
    placebo = placebo_group_permutation(Y, D, groups, ate, seed=SEMILLA, n_rep=300)
    sensitivity = resumen_sensibilidad(
        Y, D, groups, ate, cate, propensity, feature_importances)
    sensitivity["placebo_pareado"] = placebo

    model_path = ARTEFACTOS / "modelo_causal.pkl"
    ARTEFACTOS.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, model_path, compress=3)
    model_sha256 = hashlib.sha256(model_path.read_bytes()).hexdigest()

    validacion = {
        nombre: _evaluar_particion(model, nombre, esquema)
        for nombre in ("validation", "test")
    }
    metadata = model.metadata()
    metadata["modelo_sha256"] = model_sha256
    metadata["outcome_binary"] = bool(OUTCOME_BINARY.get(ESCENARIO, False))
    metadata["folds_grouped"] = True

    rangos = {
        c: [float(np.min(col[c])), float(np.max(col[c]))]
        for c in esquema.predictor_columns()
    }
    dataset_sha256 = hashlib.sha256(
        (DATOS / "observed_train.csv").read_bytes()).hexdigest()
    identificacion = identificacion_metadata()
    estimando = (
        "ATE/CATE de ser el gemelo más pesado frente al ligero sobre mortalidad infantil"
        if ESCENARIO == "synthetic/twins"
        else f"ATE/CATE de {esquema.tratamiento} sobre {esquema.resultado}"
    )

    return {
        "escenario": ESCENARIO,
        "estimando": estimando,
        "unidad": UNIDAD[ESCENARIO],
        "n": int(len(D)),
        "n_grupos": int(np.unique(groups).size),
        "tratados": int(D.sum()),
        "estimador_principal": "CausalForestDML con cross-fitting GroupKFold por pair_id",
        "ate": ate,
        "ic95": [float(x) for x in bootstrap["ic95"]],
        "ate_causal_forest": ate,
        "ic_ate_causal_forest": [float(x) for x in bootstrap["ic95"]],
        "ic_modelo_causal_forest": [float(x) for x in model_ic],
        "se_ate_agrupado": bootstrap["se"],
        "cate": {
            "media": ate,
            "sd": float(cate.std(ddof=1)),
            "p01": float(np.quantile(cate, 0.01)),
            "p05": float(np.quantile(cate, 0.05)),
            "mediana": float(np.quantile(cate, 0.50)),
            "p95": float(np.quantile(cate, 0.95)),
            "p99": float(np.quantile(cate, 0.99)),
            "min": float(cate.min()),
            "max": float(cate.max()),
            "advertencia": "CATE condicional estimado; no es el efecto contrafactual realizado de un individuo.",
        },
        "diagnosticos_bosque": diagnostics,
        "modelo_causal": metadata,
        "sensibilidad": sensitivity,
        "placebo": placebo,
        "estratos": _cate_strata(cate, col, esquema),
        "validacion_particiones": validacion,
        "identificacion": identificacion,
        "rangos_covariables": rangos,
        "features": esquema.predictor_columns(),
        "group_column": esquema.grupo,
        "dataset_sha256": dataset_sha256,
        "semilla": SEMILLA,
        "limitaciones": [
            "El bosque no resuelve confusión no medida ni convierte Twins en un experimento.",
            "La incertidumbre principal del ATE se obtiene por bootstrap agrupado sobre CATE predichos; no reentrena el bosque.",
            "Rosenbaum y Manski son sensibilidades, no pruebas de identificación.",
            "pair_id se usa para folds e inferencia, nunca como predictor.",
            "CATE no significa efecto causal individual realizado ni recomendación personal.",
        ],
    }


if __name__ == "__main__":
    result = estimar()
    ARTEFACTOS.mkdir(exist_ok=True)
    (ARTEFACTOS / "estimacion.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (ARTEFACTOS / "sensibilidad.json").write_text(
        json.dumps(result["sensibilidad"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (ARTEFACTOS / "placebo.json").write_text(
        json.dumps(result["placebo"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"CausalForestDML ATE = {result['ate']:.4f} | IC bootstrap agrupado = {result['ic95']}")
    print(f"CATE p05/p50/p95 = {result['cate']['p05']:.4f} / {result['cate']['mediana']:.4f} / {result['cate']['p95']:.4f}")
    print(f"Modelo persistido: {ARTEFACTOS / 'modelo_causal.pkl'}")
