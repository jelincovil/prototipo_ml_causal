"""Prueba de humo del servicio causal forest.

No levanta un puerto: usa FastAPI TestClient y comprueba ATE, CATE, abstención,
integridad del pickle y compatibilidad del alias legacy.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

import servicio_core as nucleo
from rutas import ESCENARIO
from servicio import app

client = TestClient(app)


def perfil(fuera: bool = False) -> dict:
    bundle = nucleo._cargar()
    ranges = bundle["estimacion"]["rangos_covariables"]
    values = {key: (limits[0] + limits[1]) / 2 for key, limits in ranges.items()}
    if fuera:
        first = next(iter(ranges))
        values[first] = ranges[first][1] + 1.0
    return values


def main() -> int:
    ok = True
    expected = ["/salud", "/efecto", "/consulta", "/cate", "/heterogeneidad", "/efecto_individual"]
    ok &= nucleo.efecto_lista_de_prueba() == expected

    health = client.get("/salud").json()
    ok &= health.get("estado") == "ok"
    ok &= health.get("integridad_valida") is True
    ok &= health.get("modelo", {}).get("cate_disponible") is True
    print(f"/salud: estado={health.get('estado')} modelo={health.get('modelo')}")

    ate = client.get("/efecto").json()
    ok &= ate.get("estado") == "respuesta"
    ok &= "ate" in ate and "ic95" in ate and "modelo_causal" in ate
    print(f"/efecto: ate={ate.get('ate')} ic95={ate.get('ic95')}")

    inside = perfil(False)
    outside = perfil(True)
    cate = client.post("/cate", json=inside).json()
    ok &= cate.get("estado") == "respuesta"
    ok &= "cate" in cate and "ic95" in cate
    print(f"/cate dentro: cate={cate.get('cate')} ic95={cate.get('ic95')}")

    out = client.post("/cate", json=outside).json()
    ok &= out.get("estado") == "abstencion"
    ok &= "cate" not in out and "efecto" not in out
    print(f"/cate fuera: estado={out.get('estado')} motivo={out.get('motivo')}")

    legacy = client.post("/heterogeneidad", json=inside).json()
    ok &= legacy.get("estado") == "respuesta"
    ok &= legacy.get("tipo") == "heterogeneidad_estimada"
    print(f"/heterogeneidad: tipo={legacy.get('tipo')} cate={legacy.get('cate')}")

    old_cache = dict(nucleo._cache)
    bundle = nucleo._cargar()
    original = bundle["integridad_valida"]
    bundle["integridad_valida"] = False
    try:
        failed = nucleo.cate(inside)
        ok &= failed.get("estado") == "abstencion" and "cate" not in failed
    finally:
        bundle["integridad_valida"] = original
        nucleo._cache.clear()
        nucleo._cache.update(old_cache)
    print(f"integridad inválida: {'OK' if failed.get('estado') == 'abstencion' else 'FALLÓ'}")

    print("HUMO: OK" if ok else "HUMO: FALLÓ")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
