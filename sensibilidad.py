"""Sensibilidad y diagnósticos para el bosque causal de Twins.

Las métricas se centran en lo que necesita un CausalForestDML: solapamiento,
estabilidad del CATE, incertidumbre agrupada por par y sensibilidad a confusión
no medida. Manski y Rosenbaum son cotas/sensibilidades, no pruebas de causalidad.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy.stats import binom


def cotas_manski(y: np.ndarray, d: np.ndarray,
                 soporte: tuple[float, float] | None = None) -> dict:
    """Cotas de Manski para ATE binario sin ignorabilidad condicional."""
    y = np.asarray(y, dtype=float).reshape(-1)
    d = np.asarray(d, dtype=float).reshape(-1)
    if y.size == 0 or y.size != d.size:
        raise ValueError("y y d deben tener el mismo tamaño, mayor que cero")
    if not np.all(np.isfinite(y)) or not np.all(np.isfinite(d)):
        raise ValueError("y y d deben ser finitos")
    if not np.all(np.isin(d, [0.0, 1.0])):
        raise ValueError("d debe ser binario")
    if d.sum() == 0 or d.sum() == len(d):
        raise ValueError("se necesitan tratados y controles")
    if soporte is None:
        lower, upper = float(y.min()), float(y.max())
        source = "rango observado; ilustrativo, no soporte poblacional"
        observed = True
    else:
        lower, upper = map(float, soporte)
        source = "soporte poblacional declarado"
        observed = False
    if lower > upper or y.min() < lower or y.max() > upper:
        raise ValueError("soporte inválido para el resultado")
    p = float(d.mean())
    y1 = float(y[d == 1].mean())
    y0 = float(y[d == 0].mean())
    ey1 = [p * y1 + (1 - p) * lower, p * y1 + (1 - p) * upper]
    ey0 = [(1 - p) * y0 + p * lower, (1 - p) * y0 + p * upper]
    ate = [float(ey1[0] - ey0[1]), float(ey1[1] - ey0[0])]
    return {
        "metodo": "Manski sin ignorabilidad condicional",
        "aplicable": True,
        "n": int(len(y)),
        "p_tratados": p,
        "media_y_d1": y1,
        "media_y_d0": y0,
        "soporte_y": [lower, upper],
        "fuente_soporte": source,
        "soporte_observado": observed,
        "ate": ate,
        "ancho": float(ate[1] - ate[0]),
        "incluye_cero": bool(ate[0] <= 0 <= ate[1]),
        "identificacion_puntual": False,
        "limites": "No demuestra identificación ni sustituye un DAG o un diseño válido.",
    }


def rosenbaum_sensibilidad_pareada(
    y: np.ndarray,
    d: np.ndarray,
    groups: np.ndarray,
    gamma_grid: tuple[float, ...] = (1.0, 1.25, 1.5, 2.0, 3.0, 4.0, 5.0),
) -> dict:
    """Sensibilidad tipo Rosenbaum para diferencias dentro de pares.

    Usa el signo de la diferencia de resultado entre el tratado y el control.
    La probabilidad extrema de un signo positivo es Gamma/(1+Gamma). Es una
    prueba de sensibilidad para una asignación pareada hipotéticamente oculta,
    no una prueba de que ``is_heavier`` sea aleatoria.
    """
    y = np.asarray(y, dtype=float).reshape(-1)
    d = np.asarray(d, dtype=float).reshape(-1)
    groups = np.asarray(groups).reshape(-1)
    if not (len(y) == len(d) == len(groups)):
        raise ValueError("y, d y groups deben tener igual longitud")
    diffs = []
    incomplete = []
    for group in np.unique(groups):
        idx = groups == group
        treated = y[idx & (d == 1)]
        control = y[idx & (d == 0)]
        if len(treated) != 1 or len(control) != 1:
            incomplete.append(group)
            continue
        diffs.append(float(treated[0] - control[0]))
    if incomplete or not diffs:
        return {
            "metodo": "Rosenbaum pareado",
            "aplicable": False,
            "motivo": "cada grupo debe tener exactamente un tratado y un control",
            "n_grupos_incompletos": len(incomplete),
        }
    diffs = np.asarray(diffs)
    nonzero = diffs != 0
    signs = diffs[nonzero] > 0
    n = int(signs.size)
    positive = int(signs.sum())
    rows = []
    for gamma in gamma_grid:
        p_low = 1.0 / (1.0 + gamma)
        p_high = gamma / (1.0 + gamma)
        # Two-sided conservative bounds for the observed sign statistic.
        p_upper = min(1.0, 2.0 * binom.sf(positive - 1, n, p_high))
        p_lower = min(1.0, 2.0 * binom.cdf(positive, n, p_low))
        rows.append({
            "gamma": float(gamma),
            "p_value_lower_bias": float(p_lower),
            "p_value_upper_bias": float(p_upper),
            "oculta_significancia_05": bool(p_upper > 0.05),
        })
    tipping = next((row["gamma"] for row in rows if row["oculta_significancia_05"]), None)
    return {
        "metodo": "Rosenbaum pareado para sesgo oculto en la asignación",
        "aplicable": True,
        "gamma_grid": [float(x) for x in gamma_grid],
        "n_grupos": int(len(diffs)),
        "n_diferencias_no_nulas": n,
        "positivas": positive,
        "proporcion_positiva": float(positive / n),
        "resultados": rows,
        "gamma_tipping_point_05": tipping,
        "advertencia": (
            "is_heavier se define por peso observado y no es un tratamiento aleatorio; "
            "Rosenbaum aquí es una sensibilidad pareada, no una validación del diseño."
        ),
    }


def cluster_bootstrap_ci(
    effects: np.ndarray,
    groups: np.ndarray,
    seed: int = 4242,
    n_rep: int = 300,
) -> dict:
    """IC bootstrap agrupado por pair_id sobre efectos ya predichos."""
    effects = np.asarray(effects, dtype=float).reshape(-1)
    groups = np.asarray(groups).reshape(-1)
    unique = np.unique(groups)
    if len(effects) != len(groups) or len(unique) < 2:
        raise ValueError("effects y groups inválidos para bootstrap agrupado")
    means = {group: float(effects[groups == group].mean()) for group in unique}
    values = np.asarray(list(means.values()), dtype=float)
    rng = np.random.default_rng(seed)
    sampled = rng.integers(0, len(values), size=(n_rep, len(values)))
    boot = values[sampled].mean(axis=1)
    return {
        "metodo": "bootstrap no paramétrico agrupado por pair_id",
        "n_rep": int(n_rep),
        "n_grupos": int(len(unique)),
        "ate": float(values.mean()),
        "se": float(values.std(ddof=1) / math.sqrt(len(values))),
        "ic95": [float(np.quantile(boot, 0.025)), float(np.quantile(boot, 0.975))],
        "advertencia": "Este bootstrap remuestrea grupos sobre CATE ya predichos; no reentrena el bosque.",
    }


def forest_diagnostics(
    cate: np.ndarray,
    propensity: np.ndarray,
    treatment: np.ndarray,
    groups: np.ndarray,
    feature_importances: dict[str, float],
    effect_low: np.ndarray | None = None,
    effect_high: np.ndarray | None = None,
) -> dict:
    """Diagnósticos de soporte, tratamiento y distribución CATE."""
    cate = np.asarray(cate, dtype=float).reshape(-1)
    e = np.asarray(propensity, dtype=float).reshape(-1)
    d = np.asarray(treatment, dtype=float).reshape(-1)
    groups = np.asarray(groups).reshape(-1)
    if not (len(cate) == len(e) == len(d) == len(groups)):
        raise ValueError("diagnósticos con longitudes incompatibles")
    e_clip = np.clip(e, 1e-6, 1 - 1e-6)
    quantiles = np.quantile(cate, [0.01, 0.05, 0.25, 0.50, 0.75, 0.95, 0.99])
    prop_quantiles = np.quantile(e_clip, [0.01, 0.05, 0.50, 0.95, 0.99])
    overlap = (e_clip >= 0.05) & (e_clip <= 0.95)
    top_features = sorted(feature_importances.items(), key=lambda item: -item[1])[:10]
    result = {
        "n": int(len(cate)),
        "n_grupos": int(np.unique(groups).size),
        "tratamiento_rate": float(d.mean()),
        "propension": {
            "min": float(e_clip.min()),
            "max": float(e_clip.max()),
            "quantiles": [float(x) for x in prop_quantiles],
            "fraccion_solapamiento_005_095": float(overlap.mean()),
            "advertencia": "Los rangos marginales no prueban soporte multivariable.",
        },
        "cate": {
            "media": float(cate.mean()),
            "sd": float(cate.std(ddof=1)),
            "quantiles": [float(x) for x in quantiles],
            "min": float(cate.min()),
            "max": float(cate.max()),
        },
        "feature_importance_top10": {key: float(value) for key, value in top_features},
    }
    if effect_low is not None and effect_high is not None:
        low = np.asarray(effect_low, dtype=float)
        high = np.asarray(effect_high, dtype=float)
        result["cate"]["ic95"] = {
            "media_low": float(low.mean()),
            "media_high": float(high.mean()),
            "fraccion_ic_contiene_cero": float(np.mean((low <= 0) & (high >= 0))),
        }
    return result


def placebo_group_permutation(
    y: np.ndarray,
    treatment: np.ndarray,
    groups: np.ndarray,
    observed_ate: float,
    seed: int = 4242,
    n_rep: int = 300,
) -> dict:
    """Placebo de asignación que intercambia el tratamiento dentro de cada par."""
    y = np.asarray(y, dtype=float)
    treatment = np.asarray(treatment, dtype=float)
    groups = np.asarray(groups)
    rng = np.random.default_rng(seed)
    group_values = []
    for group in np.unique(groups):
        idx = groups == group
        if int(treatment[idx].sum()) != 1 or int(idx.sum()) != 2:
            return {"aplicable": False, "motivo": "se requieren pares completos 1:1"}
        group_values.append((y[idx], idx))
    placebos = np.empty(n_rep)
    for rep in range(n_rep):
        diffs = []
        for values, _ in group_values:
            sign = 1 if rng.random() < 0.5 else -1
            diffs.append(sign * float(values[1] - values[0]))
        placebos[rep] = float(np.mean(diffs))
    p = float((1 + np.sum(np.abs(placebos) >= abs(observed_ate))) / (n_rep + 1))
    return {
        "metodo": "placebo por intercambio dentro de pair_id",
        "aplicable": True,
        "n_rep": int(n_rep),
        "ate_observado": float(observed_ate),
        "placebo_media": float(placebos.mean()),
        "placebo_ic95": [float(np.quantile(placebos, 0.025)), float(np.quantile(placebos, 0.975))],
        "p_valor_aprox": p,
        "placebo_ok": bool(p <= 0.05),
        "advertencia": "Evalúa calibración bajo intercambio pareado; no prueba ignorabilidad.",
    }


def resumen_sensibilidad(y, d, groups, ate, cate, propensity, feature_importances):
    manski = cotas_manski(y, d, soporte=(0.0, 1.0))
    rosenbaum = rosenbaum_sensibilidad_pareada(y, d, groups)
    bootstrap = cluster_bootstrap_ci(cate, groups)
    diagnostics = forest_diagnostics(cate, propensity, d, groups, feature_importances)
    return {

        "manski": manski,
        "rosenbaum": rosenbaum,
        "bootstrap_agrupado": bootstrap,
        "diagnosticos_bosque": diagnostics,
        "e_value": {
            "aplicable": False,
            "motivo": "El resultado de Twins es binario; no se usa el E-value continuo del prototipo anterior.",
        },
        "valor_robustez_ols": {
            "aplicable": False,
            "motivo": "El estimador principal ya no es OLS.",
        },
        "ate": float(ate),
        "advertencia": "Ninguna sensibilidad convierte observaciones Twins en un efecto causal identificado.",
    }
