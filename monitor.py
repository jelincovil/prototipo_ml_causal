"""Monitorización del bosque causal y de su soporte de producción.

Las ventanas de Twins se construyen por ``pair_id``: nunca se conserva un solo
bebé de un par. Las señales principales son solapamiento, deriva de covariables,
deriva de CATE y estabilidad del ATE predicho.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

import joblib
import numpy as np

from datos import EsquemaCausal, leer
from estimacion import _features, _groups, _propensity_oof
from rutas import ARTEFACTOS, ESCENARIO, REGISTRO

SEMILLA_VENTANA = 4242
FACTORES_UMBRALES = (0.8, 1.0, 1.2)
ESTADO = {"continuar": "pasa", "alertar": "alerta",
          "revisar_identificacion": "alerta", "reentrenar": "alerta", "abstenerse": "falla"}
PUERTA = {"continuar": "pasa", "alertar": "alerta",
          "revisar_identificacion": "revisar_identificacion", "reentrenar": "reentrenar", "abstenerse": "falla"}
ORDEN = {"continuar": 0, "alertar": 1, "revisar_identificacion": 2, "reentrenar": 3, "abstenerse": 4}
CONFIG = {
    "synthetic/jobs": {"sana_n": 700, "deriva": ("age", 10.0), "positividad": "re74"},
    "synthetic/ihdp": {"sana_n": 300, "deriva": ("bw", 1.0), "positividad": "bw"},
    "synthetic/twins": {"sana_n": 10000, "deriva": ("gestat10", 1.0), "positividad": "gestat10"},
}


def _pair_indices(col: dict, esquema: EsquemaCausal, n_pairs: int | None = None) -> np.ndarray:
    groups = _groups(col, esquema)
    unique = np.unique(groups)
    if n_pairs is not None:
        rng = np.random.default_rng(SEMILLA_VENTANA)
        unique = rng.choice(unique, min(n_pairs, len(unique)), replace=False)
    return np.flatnonzero(np.isin(groups, unique))


def _copy_select(col: dict, indices: np.ndarray) -> dict:
    return {key: values[indices] for key, values in col.items()}


def ventana_sana(train: dict, esquema: EsquemaCausal) -> dict:
    return _copy_select(train, _pair_indices(train, esquema, CONFIG[ESCENARIO]["sana_n"]))


def ventana_deriva(train: dict, esquema: EsquemaCausal) -> dict:
    variable, shift = CONFIG[ESCENARIO]["deriva"]
    ventana = {key: values.copy() for key, values in train.items()}
    ventana[variable] = ventana[variable] + shift
    return ventana


def ventana_positividad(train: dict, esquema: EsquemaCausal) -> dict:
    eje = train[CONFIG[ESCENARIO]["positividad"]]
    groups = _groups(train, esquema)
    unique = np.unique(groups)
    group_values = {group: float(np.mean(eje[groups == group])) for group in unique}
    p25, p75 = np.quantile(list(group_values.values()), [0.25, 0.75])
    D = train[esquema.tratamiento]
    keep = [group for group in unique
            if ((D[groups == group] == 1).any() and group_values[group] > p75)
            or ((D[groups == group] == 0).any() and group_values[group] < p25)]
    return _copy_select(train, np.flatnonzero(np.isin(groups, keep)))


def ventana_balance(train: dict, esquema: EsquemaCausal) -> dict:
    variable = CONFIG[ESCENARIO]["positividad"]
    ventana = {key: values.copy() for key, values in train.items()}
    desv = float(train[variable].std())
    ventana[variable] = np.where(
        train[esquema.tratamiento] == 1,
        train[variable] + 0.3 * desv,
        train[variable] - 0.3 * desv,
    )
    return ventana


def ventana_confusor_oculto(train: dict, esquema: EsquemaCausal) -> dict:
    rng = np.random.default_rng(SEMILLA_VENTANA + 1)
    groups = _groups(train, esquema)
    U_group = {group: rng.normal() for group in np.unique(groups)}
    U = np.asarray([U_group[group] for group in groups])
    ventana = {key: values.copy() for key, values in train.items()}
    if ESCENARIO != "synthetic/twins":
        ventana[esquema.resultado] = train[esquema.resultado] + 0.8 * U
    return ventana


VENTANAS = {
    "sana": ventana_sana,
    "deriva": ventana_deriva,
    "positividad": ventana_positividad,
    "balance": ventana_balance,
    "confusor_oculto": ventana_confusor_oculto,
}


def psi(ref: np.ndarray, new: np.ndarray, bins: int = 10, eps: float = 1e-4) -> float:
    cuts = np.unique(np.quantile(ref, np.linspace(0, 1, bins + 1)))
    if len(cuts) < 2:
        return 0.0
    a = np.histogram(ref, bins=cuts)[0] / len(ref)
    b = np.histogram(new, bins=cuts)[0] / len(new)
    a, b = np.clip(a, eps, None), np.clip(b, eps, None)
    return float(np.sum((a - b) * np.log(a / b)))


def _cargar_modelo(version: str):
    return joblib.load(REGISTRO / version / "modelo_causal.pkl")


def medir_ventana(train: dict, ventana: dict, esquema: EsquemaCausal, *,
                   modelo, cate_champion: np.ndarray | None = None,
                   ate_champion: float | None = None) -> dict:
    Dw = np.asarray(ventana[esquema.tratamiento], dtype=float)
    groups = _groups(ventana, esquema)
    if np.unique(Dw).size < 2 or len(np.unique(groups)) < 2:
        return {"n": len(Dw), "n_grupos": len(np.unique(groups)), "tratamiento_varia": False}
    X = _features(ventana, esquema)
    cate = modelo.effect(X)
    propensity = _propensity_oof(X, Dw, groups)
    overlap = (propensity >= 0.05) & (propensity <= 0.95)
    covariates = esquema.predictor_columns()
    psis = {c: psi(train[c], ventana[c]) for c in covariates}
    cate_psi = psi(cate_champion, cate) if cate_champion is not None else 0.0
    ate = float(cate.mean())
    return {
        "n": int(len(Dw)),
        "n_grupos": int(len(np.unique(groups))),
        "tratamiento_varia": True,
        "pair_completo": bool(ESCENARIO != "synthetic/twins" or np.all(np.bincount(
            np.searchsorted(np.unique(groups), groups)) == 2)),
        "solapamiento": float(overlap.mean()),
        "propension_min": float(propensity.min()),
        "propension_max": float(propensity.max()),
        "psis": psis,
        "psi_max": max(psis.values(), default=0.0),
        "cate_psi": float(cate_psi),
        "cate_media": ate,
        "cate_p05": float(np.quantile(cate, 0.05)),
        "cate_p95": float(np.quantile(cate, 0.95)),
        "ate_ventana": ate,
        "estabilidad_diff": None if ate_champion is None else abs(ate - ate_champion),
    }


def clasificar_ventana(medidas: dict, umbrales: dict, *,
                       ate_champion: float | None = None,
                       placebo_ok: bool = True) -> dict:
    if not medidas.get("tratamiento_varia", False):
        return {"estado": "falla", "accion": "abstenerse", "estado_puerta": "falla",
                "n": medidas.get("n"), "motivo": ["el tratamiento no varía"],
                "solapamiento": None}
    motivos = []
    accion = "continuar"
    if not medidas.get("pair_completo", True):
        accion = "abstenerse"
        motivos.append("la ventana contiene pares incompletos")
    elif medidas["solapamiento"] < umbrales["solape_min"]:
        accion = "abstenerse"
        motivos.append("solapamiento insuficiente para el bosque")
    elif not placebo_ok:
        accion = "revisar_identificacion"
        motivos.append("placebo pareado no pasa")
    elif medidas["psi_max"] > umbrales["psi_alerta"]:
        accion = "reentrenar"
        motivos.append(f"deriva de covariables: PSI máximo {medidas['psi_max']:.3f}")
    elif medidas["cate_psi"] > umbrales.get("cate_psi_alerta", 0.25):
        accion = "alertar"
        motivos.append(f"deriva de CATE: PSI {medidas['cate_psi']:.3f}")
    elif (medidas.get("estabilidad_diff") is not None and ate_champion is not None
          and medidas["estabilidad_diff"] > umbrales["efecto_estabilidad"] * max(abs(ate_champion), 0.01)):
        accion = "alertar"
        motivos.append("ATE de ventana fuera del umbral de estabilidad")
    else:
        motivos.append("todo dentro de umbral")
    return {
        "estado": ESTADO[accion],
        "accion": accion,
        "estado_puerta": PUERTA[accion],
        "n": medidas["n"],
        "n_grupos": medidas["n_grupos"],
        "motivo": motivos,
        "solapamiento": round(medidas["solapamiento"], 3),
        "psi_max": round(medidas["psi_max"], 3),
        "cate_psi": round(medidas["cate_psi"], 3),
        "ate_ventana": round(medidas["ate_ventana"], 4),
        "ate_champion": ate_champion,
        "estabilidad_diff": medidas.get("estabilidad_diff"),
    }


def umbrales_escalados(umbrales: dict, factor: float) -> dict:
    scaled = dict(umbrales)
    for key in ("psi_alerta", "cate_psi_alerta", "efecto_estabilidad"):
        scaled[key] = float(umbrales[key]) * factor
    scaled["solape_min"] = min(1.0, max(0.0, umbrales["solape_min"] * factor))
    return scaled


def sensibilidad_umbrales(medidas, umbrales, *, ate_champion, placebo_ok, resultados_base):
    results = {}
    changes = 0
    for name, values in medidas.items():
        variants = {}
        for factor in FACTORES_UMBRALES:
            classification = clasificar_ventana(
                values, umbrales_escalados(umbrales, factor),
                ate_champion=ate_champion, placebo_ok=placebo_ok)
            changed = classification["accion"] != resultados_base[name]["accion"]
            changes += int(changed and factor != 1.0)
            variants[str(factor)] = {
                "accion": classification["accion"],
                "estado_puerta": classification["estado_puerta"],
                "cambia_respecto_base": changed,
                "motivo": classification["motivo"],
            }
        results[name] = variants
    return {
        "factores": list(FACTORES_UMBRALES),
        "resultados": results,
        "n_cambios": changes,
        "interpretacion": "Sensibilidad local a convenciones del monitor; no es calibración universal.",
    }


if __name__ == "__main__":
    esquema = EsquemaCausal()
    train = leer("train")
    version = champion = (REGISTRO / "champion").read_text().strip()
    tarjeta = json.loads((REGISTRO / version / "tarjeta.json").read_text())
    estimacion = json.loads((REGISTRO / version / "estimacion.json").read_text())
    modelo = _cargar_modelo(version)
    train_cate = modelo.effect(_features(train, esquema))
    ate = float(estimacion["ate"])
    placebo_ok = bool(estimacion.get("placebo", {}).get("placebo_ok", True))
    umbrales = tarjeta["umbrales"]
    medidas = {}
    resultados = {}
    for name, builder in VENTANAS.items():
        measured = medir_ventana(
            train, builder(train, esquema), esquema, modelo=modelo,
            cate_champion=train_cate, ate_champion=ate)
        medidas[name] = measured
        resultados[name] = clasificar_ventana(
            measured, umbrales, ate_champion=ate, placebo_ok=placebo_ok)
        print(f"[{name:15s}] {resultados[name]['accion']} | {resultados[name]['motivo']}")
    sensibilidad = sensibilidad_umbrales(
        medidas, umbrales, ate_champion=ate, placebo_ok=placebo_ok,
        resultados_base=resultados)
    produccion = os.environ.get("SIC_VENTANA", "sana")
    if produccion not in resultados:
        produccion = "sana"
    prod = resultados[produccion]
    peor = max(resultados.values(), key=lambda value: ORDEN[value["accion"]])
    estado = {
        "version": version,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "ventana_produccion": produccion,
        "estado": prod["estado"],
        "accion": prod["accion"],
        "estado_puerta": prod["estado_puerta"],
        "peor_accion": peor["accion"],
        "peor_estado_puerta": peor["estado_puerta"],
        "modelo_sha256": estimacion.get("modelo_causal", {}).get("modelo_sha256"),
        "ventanas": resultados,
        "sensibilidad_umbrales": sensibilidad,
    }
    ARTEFACTOS.mkdir(exist_ok=True)
    (ARTEFACTOS / "monitor_estado.json").write_text(
        json.dumps(estado, indent=2, ensure_ascii=False) + "\n")
    print(f"sensibilidad ±20 %: {sensibilidad['n_cambios']} cambios")
    print(f"puerta de producción: {prod['estado_puerta']} ({prod['accion']})")
