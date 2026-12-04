"""Núcleo del servicio para ATE y CATE del bosque causal.

El servicio no lee CSV. Carga únicamente el champion, verifica hashes del
manifest y deserializa el CausalForestDML validado. Fuera de soporte o con una
puerta inválida responde abstención sin número.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import joblib

from registro import champion, sha256_archivo, verificar_alias
from rutas import ARTEFACTOS, REGISTRO

_cache: dict = {}
TITULOS = {
    "poblacional": "ATE POBLACIONAL",
    "cate": "CATE ESTIMADO",
    "heterogeneidad_estimada": "CATE ESTIMADO",
    "estrato": "CATE ESTIMADO",
}


def _num(x: float, decimals: int = 4) -> str:
    text = f"{float(x):,.{decimals}f}"
    return text.replace(",", "\u00a0").replace(".", ",").replace("\u00a0", ".")


def _hash_ok(path: Path, expected: str) -> bool:
    return path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == expected


def _cargar() -> dict:
    if "bundle" in _cache:
        return _cache["bundle"]
    version = "desconocida"
    try:
        version = champion()
        folder = REGISTRO / version
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        estimacion = json.loads((folder / "estimacion.json").read_text(encoding="utf-8"))
        tarjeta = json.loads((folder / "tarjeta.json").read_text(encoding="utf-8"))
        if not all(isinstance(doc, dict) for doc in (manifest, estimacion, tarjeta)):
            raise ValueError("el bundle debe contener objetos JSON")
        if not verificar_alias():
            raise ValueError("alias o hashes JSON no verifican")
        model = None
        model_file = manifest.get("archivos", {}).get("modelo_causal.pkl")
        if model_file:
            model_path = folder / "modelo_causal.pkl"
            if not _hash_ok(model_path, model_file):
                raise ValueError("hash del modelo causal no verifica")
            model = joblib.load(model_path)
            if not hasattr(model, "effect") or not hasattr(model, "effect_interval"):
                raise ValueError("el pickle no expone la interfaz causal esperada")
        for key in ("estimando", "poblacion"):
            tarjeta[key]
        for key in ("ate", "ic95", "unidad", "estimador_principal", "rangos_covariables", "features"):
            estimacion[key]
        monitor = None
        monitor_path = ARTEFACTOS / "monitor_estado.json"
        if monitor_path.exists():
            monitor = json.loads(monitor_path.read_text(encoding="utf-8"))
            if not isinstance(monitor, dict) or monitor.get("version") != version:
                monitor = None
    except Exception as exc:
        return {
            "version": version,
            "estimacion": {},
            "tarjeta": {},
            "manifest": {},
            "modelo": None,
            "monitor": None,
            "integridad_valida": False,
            "motivo_carga": f"no se pudo cargar o validar el bundle champion: {exc}",
        }
    bundle = {
        "version": version,
        "estimacion": estimacion,
        "tarjeta": tarjeta,
        "manifest": manifest,
        "modelo": model,
        "monitor": monitor,
        "integridad_valida": True,
    }
    _cache["bundle"] = bundle
    return bundle


def _estado_puerta(bundle: dict) -> str:
    if not bundle.get("integridad_valida"):
        return "falla"
    monitor = bundle.get("monitor") or {}
    return str(monitor.get("estado_puerta") or bundle["manifest"].get("puerta", "desconocido"))


def _abstencion_por_puerta(bundle: dict, tipo: str) -> dict | None:
    if not bundle.get("integridad_valida"):
        return {
            "estado": "abstencion", "tipo": tipo,
            "motivo": bundle.get("motivo_carga", "bundle inválido"),
            "estado_puerta": "falla", "integridad_valida": False,
            "version": bundle.get("version", "desconocida"),
        }
    state = _estado_puerta(bundle)
    if state == "falla":
        return {
            "estado": "abstencion", "tipo": tipo,
            "motivo": "la puerta del champion está en falla",
            "estado_puerta": state, "version": bundle["version"],
        }
    return None


def _perfil_X(bundle: dict, perfil: dict):
    features = list(bundle["estimacion"]["features"])
    missing = [feature for feature in features if feature not in perfil]
    if missing:
        return None, f"faltan covariables del perfil: {missing}"
    values = []
    for feature in features:
        try:
            value = float(perfil[feature])
        except (TypeError, ValueError):
            return None, f"{feature} no es numérica"
        if not math.isfinite(value):
            return None, f"{feature} no es finita"
        values.append(value)
    return [values], None


def _motivos_soporte(bundle: dict, perfil: dict) -> list[str]:
    motives = []
    for feature, limits in bundle["estimacion"].get("rangos_covariables", {}).items():
        if feature not in perfil:
            continue
        value = float(perfil[feature])
        if value < limits[0] or value > limits[1]:
            motives.append(f"{feature}={value:g} fuera de [{limits[0]:g}, {limits[1]:g}]")
    return motives


def _identificacion_resumen(value: dict) -> dict:
    status = value.get("identification_status", value.get("identificacion_pasa"))
    return {
        "status": status,
        "evaluada": status not in (None, "not_evaluated"),
        "nota": "El bosque no resuelve confusión no medida ni valida el DAG.",
    }


def _sensibilidad_resumen(value: dict) -> dict:
    return {
        "manski": value.get("manski", {}).get("ate"),
        "manski_incluye_cero": value.get("manski", {}).get("incluye_cero"),
        "rosenbaum_gamma_tipping": value.get("rosenbaum", {}).get("gamma_tipping_point_05"),
        "cate_psi": value.get("diagnosticos_bosque", {}).get("cate", {}).get("psi"),
        "e_value": value.get("e_value"),
    }


def salud() -> dict:
    bundle = _cargar()
    if not bundle.get("integridad_valida"):
        return {
            "estado": "abstencion", "version": bundle["version"],
            "estado_puerta": "falla", "integridad_valida": False,
            "modelo": {"disponible": False},
            "motivo": bundle.get("motivo_carga"),
        }
    estimation = bundle["estimacion"]
    model_meta = estimation.get("modelo_causal", {})
    return {
        "estado": "ok",
        "version": bundle["version"],
        "estimando": bundle["tarjeta"]["estimando"],
        "estado_puerta": _estado_puerta(bundle),
        "integridad_valida": True,
        "modelo": {
            "tipo": model_meta.get("tipo"),
            "disponible": bundle.get("modelo") is not None,
            "hash_verificado": bundle.get("modelo") is not None,
            "cate_disponible": bundle.get("modelo") is not None,
            "group_column": estimation.get("group_column"),
            "feature_count": len(estimation.get("features", [])),
        },
        "diagnosticos_bosque": estimation.get("diagnosticos_bosque", {}),
        "identificacion": _identificacion_resumen(estimation.get("identificacion", {})),
        "sensibilidad": _sensibilidad_resumen(estimation.get("sensibilidad", {})),
        "monitor": bundle.get("monitor"),
    }


def efecto() -> dict:
    bundle = _cargar()
    abstention = _abstencion_por_puerta(bundle, "poblacional")
    if abstention:
        return abstention
    estimation = bundle["estimacion"]
    effect = float(estimation["ate"])
    interval = [float(x) for x in estimation["ic95"]]
    return {
        "estado": "respuesta", "tipo": "poblacional",
        "estimando": bundle["tarjeta"]["estimando"],
        "efecto": effect, "ate": effect, "unidad": estimation["unidad"],
        "efecto_texto": f"{_num(effect)} {estimation['unidad']} (IC 95 %: {_num(interval[0])} a {_num(interval[1])})",
        "ic95": interval,
        "interpretacion": "ATE estimado como media de CATE del CausalForestDML.",
        "que_cubre_el_ic": "bootstrap agrupado por pair_id sobre CATE predichos; no cubre identificación causal no observada",
        "estimador": estimation["estimador_principal"],
        "modelo_causal": estimation.get("modelo_causal", {}),
        "estado_puerta": _estado_puerta(bundle),
        "integridad_valida": True,
        "diagnosticos_bosque": estimation.get("diagnosticos_bosque", {}),
        "sensibilidad": estimation.get("sensibilidad", {}),
        "placebo": estimation.get("placebo", {}),
        "identificacion": estimation.get("identificacion", {}),
        "limitaciones": bundle["tarjeta"].get("limitaciones", []),
        "version": bundle["version"],
    }


def cate(perfil: dict) -> dict:
    bundle = _cargar()
    abstention = _abstencion_por_puerta(bundle, "cate")
    if abstention:
        return abstention
    model = bundle.get("modelo")
    if model is None:
        return {"estado": "abstencion", "tipo": "cate",
                "motivo": "el champion no contiene un modelo causal .pkl",
                "estado_puerta": _estado_puerta(bundle), "version": bundle["version"]}
    X, error = _perfil_X(bundle, perfil)
    if error:
        return {"estado": "abstencion", "tipo": "cate", "motivo": error,
                "estado_puerta": _estado_puerta(bundle), "version": bundle["version"]}
    motives = _motivos_soporte(bundle, perfil)
    if motives:
        return {"estado": "abstencion", "tipo": "cate", "motivo": "; ".join(motives),
                "estado_puerta": _estado_puerta(bundle), "version": bundle["version"]}
    try:
        value = float(model.effect(X)[0])
        low, high = model.effect_interval(X)
        interval = [float(low[0]), float(high[0])]
    except Exception as exc:
        return {"estado": "abstencion", "tipo": "cate",
                "motivo": f"no se pudo calcular CATE: {exc}",
                "estado_puerta": _estado_puerta(bundle), "version": bundle["version"]}
    return {
        "estado": "respuesta", "tipo": "cate",
        "estimando": "CATE E[Y(1)-Y(0)|X=x] estimado por CausalForestDML",
        "cate": value, "efecto": value, "unidad": bundle["estimacion"]["unidad"],
        "ic95": interval, "cate_intervalo": interval,
        "efecto_texto": f"{_num(value)} {bundle['estimacion']['unidad']} (IC 95 %: {_num(interval[0])} a {_num(interval[1])})",
        "interpretacion": "Heterogeneidad condicional estimada; no es el efecto contrafactual realizado de este individuo.",
        "que_cubre_el_ic": "incertidumbre del CATE del bosque bajo sus supuestos y entrenamiento",
        "no_es": ["efecto individual realizado", "recomendación personal", "prueba de identificación causal"],
        "modelo_causal": bundle["estimacion"].get("modelo_causal", {}),
        "estado_puerta": _estado_puerta(bundle),
        "identificacion": bundle["estimacion"].get("identificacion", {}),
        "limitaciones": bundle["tarjeta"].get("limitaciones", []),
        "version": bundle["version"],
    }


def consulta(perfil: dict) -> dict:
    return cate(perfil)


def heterogeneidad(perfil: dict) -> dict:
    payload = cate(perfil)
    payload["tipo"] = "heterogeneidad_estimada" if payload.get("estado") == "respuesta" else "heterogeneidad_estimada"
    payload["advertencias"] = [
        "La salida es un CATE estimado por bosque, no un efecto individual realizado.",
        "El intervalo es condicional al modelo y no demuestra identificación causal.",
    ]
    return payload


def efecto_individual(perfil: dict) -> dict:
    payload = cate(perfil)
    payload["deprecacion"] = "alias deprecado; usa /cate o /heterogeneidad"
    return payload


def campos_formulario() -> dict:
    bundle = _cargar()
    if not bundle.get("integridad_valida") or bundle.get("modelo") is None:
        return {}
    ranges = bundle["estimacion"].get("rangos_covariables", {})
    return {
        feature: {"min": float(low), "max": float(high), "valor": round((low + high) / 2, 4)}
        for feature, (low, high) in ranges.items()
    }


def formatear(payload: dict) -> str:
    title = TITULOS.get(payload.get("tipo", ""), "RESPUESTA")
    header = f"{title} — versión {payload.get('version', '')}"
    if payload.get("estado") != "respuesta":
        warnings = "\n".join(f"Advertencia: {x}" for x in payload.get("advertencias", []))
        return f"{header}\n{'-' * len(header)}\n\nABSTENCIÓN: {payload.get('motivo')}\n{warnings}\n"
    rows = [
        ("Estimando", payload.get("estimando", "")),
        ("Efecto/CATE", f"{_num(payload.get('efecto', payload.get('cate', 0)))} {payload.get('unidad', '')}"),
        ("IC 95 %", " a ".join(_num(x) for x in payload.get("ic95", []))),
        ("Puerta", payload.get("estado_puerta", "")),
        ("Lectura", payload.get("interpretacion", "")),
        ("Alcance", payload.get("que_cubre_el_ic", "")),
    ]
    if payload.get("deprecacion"):
        rows.append(("Deprecación", payload["deprecacion"]))
    return header + "\n" + "-" * len(header) + "\n\n" + "\n".join(
        f"{label}: {value}" for label, value in rows)


def efecto_lista_de_prueba() -> list[str]:
    return ["/salud", "/efecto", "/consulta", "/cate", "/heterogeneidad", "/efecto_individual"]
