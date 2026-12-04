"""Verificación de identificabilidad de los DAGs de Twins con DoWhy.

Se reportan dos escenarios:
1. ``todos_los_nodos_observados``: identificabilidad gráfica del DAG declarado.
2. ``solo_datos_twins``: los nodos marcados como no observados en el catálogo
   se mantienen en el grafo, pero DoWhy los trata como latentes.

La segunda capa es la relevante para no confundir identificabilidad teórica con
identificabilidad disponible en los archivos actuales.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
from dowhy import CausalModel

HERE = Path(__file__).resolve().parent
INPUT = HERE / "dags_twins.json"
OUTPUT = HERE / "verificacion_identificabilidad_dowhy.json"
SELECTED_DOT = HERE / "dag_seleccionado_twins.dot"
SELECTED_SVG = HERE / "dag_seleccionado_twins.svg"
SELECTED_PNG = HERE / "dag_seleccionado_twins.png"


def dot_graph(dag: dict, catalog: dict, mark_latent: bool = True) -> str:
    lines = [
        "digraph {",
        "  graph [rankdir=LR, bgcolor=\"white\", pad=0.2, nodesep=0.35, ranksep=0.65];",
        "  node [shape=box, style=filled, fontname=\"DejaVu Sans\", fontsize=10];",
        "  edge [fontname=\"DejaVu Sans\", fontsize=8, color=\"#374151\"];",
    ]
    for node in dag["nodos"]:
        label = catalog[node]["etiqueta"].replace('"', '\\"')
        if mark_latent and not catalog[node].get("observado_en_dataset", False):
            lines.append(
                f'  {node} [label="{label}\\n(latente/no medido)", '
                'fillcolor="#FDE68A", color="#B45309", shape=ellipse];'
            )
        else:
            lines.append(
                f'  {node} [label="{label}", fillcolor="#DBEAFE", color="#2563EB"];'
            )
    for source, target in dag["aristas"]:
        lines.append(f"  {source} -> {target};")
    lines.append("}")
    return "\n".join(lines) + "\n"


def verification_data(nodes: list[str]) -> pd.DataFrame:
    # Los valores son solo un contenedor para que CausalModel pueda construir
    # el grafo; la identificabilidad se decide por la estructura, no por estos
    # datos ficticios.
    return pd.DataFrame({node: np.arange(8, dtype=float) for node in nodes})


def run_dowhy(dag: dict, catalog: dict, hide_latent: bool) -> dict:
    nodes = list(dict.fromkeys(dag["nodos"]))
    data = verification_data(nodes)
    graph = dot_graph(dag, catalog, mark_latent=hide_latent)
    try:
        model = CausalModel(
            data=data,
            treatment=dag["tratamiento"],
            outcome=dag["resultado"],
            graph=graph,
            proceed_when_unidentifiable=True,
        )
        if hide_latent:
            # CausalModel marca como observadas las columnas entregadas. Se
            # corrige el atributo gráfico para representar el contrato del
            # catálogo y se vuelve a ejecutar el identificador de DoWhy.
            for node in nodes:
                if not catalog[node].get("observado_en_dataset", False):
                    model._graph._graph.nodes[node]["observed"] = "no"
        identified = model.identify_effect(proceed_when_unidentifiable=True)
        backdoor = getattr(identified, "backdoor_variables", {}) or {}
        general = getattr(identified, "general_adjustment_variables", {}) or {}
        frontdoor = getattr(identified, "frontdoor_variables", []) or []
        iv = getattr(identified, "instrumental_variables", []) or []
        backdoor_default = backdoor.get("backdoor")
        general_default = general.get("general_adjustment")
        is_identifiable = bool(
            backdoor_default is not None
            or general_default is not None
            or frontdoor
            or iv
        )
        return {
            "ok": True,
            "identifiable": is_identifiable,
            "backdoor_variables": backdoor,
            "general_adjustment_variables": general,
            "frontdoor_variables": frontdoor,
            "instrumental_variables": iv,
            "default_backdoor": backdoor_default,
            "default_adjustment": general_default,
            "estimands": {
                key: (None if value is None else str(value.get("estimand")))
                for key, value in (getattr(identified, "estimands", {}) or {}).items()
            },
            "summary": str(identified),
        }
    except Exception as exc:  # Un DAG mal formado no debe detener los demás.
        return {
            "ok": False,
            "identifiable": False,
            "error": f"{type(exc).__name__}: {exc}",
        }


def has_latent_common_ancestor(dag: dict, catalog: dict) -> list[str]:
    treatment = dag["tratamiento"]
    outcome = dag["resultado"]
    parents = {node: [] for node in dag["nodos"]}
    for source, target in dag["aristas"]:
        parents.setdefault(target, []).append(source)

    def ancestors(node: str) -> set[str]:
        found: set[str] = set()
        pending = list(parents.get(node, []))
        while pending:
            current = pending.pop()
            if current in found:
                continue
            found.add(current)
            pending.extend(parents.get(current, []))
        return found

    common = ancestors(treatment) & ancestors(outcome)
    return sorted(
        node for node in common
        if not catalog[node].get("observado_en_dataset", False)
    )


def fit_score(dag: dict, verification: dict) -> tuple[int, list[str]]:
    score = 0
    reasons = []
    refs = set(dag.get("base_literatura", []))
    if dag["resultado"] == "mortality":
        score += 2
        reasons.append("mortalidad infantil como resultado")
    if dag["tratamiento"] == "birth_weight":
        score += 5
        reasons.append("peso al nacer como exposición central de Almond-Chay-Lee")
    elif dag["tratamiento"] == "is_heavier":
        score += 4
        reasons.append("comparación intra-par del gemelo pesado frente al ligero")
    if "pair_id" in dag["nodos"]:
        score += 3
        reasons.append("estructura explícita por par")
    if "gestational_age" in dag["nodos"]:
        score += 1
        reasons.append("edad gestacional")
    if "birth_weight" in dag["nodos"]:
        score += 1
        reasons.append("peso en gramos disponible")
    if "almond_chay_lee_2005" in refs:
        score += 4
        reasons.append("referencia principal de Twins")
    if "dowhy_twins" in refs:
        score += 2
        reasons.append("coincide con el benchmark DoWhy")
    if verification["solo_datos_twins"]["identifiable"]:
        score += 4
        reasons.append("identificable bajo las variables actualmente medidas")
    return score, reasons


def main() -> None:
    payload = json.loads(INPUT.read_text(encoding="utf-8"))
    catalog = payload["catalogo_nodos"]
    results = []
    for dag in payload["dags"]:
        all_observed = run_dowhy(dag, catalog, hide_latent=False)
        observed_data = run_dowhy(dag, catalog, hide_latent=True)
        verification = {
            "todos_los_nodos_observados": all_observed,
            "solo_datos_twins": observed_data,
        }
        latent_common = has_latent_common_ancestor(dag, catalog)
        score, reasons = fit_score(dag, verification)
        results.append({
            "id": dag["id"],
            "titulo": dag["titulo"],
            "tratamiento": dag["tratamiento"],
            "resultado": dag["resultado"],
            "nodos_no_observados_en_dataset": [
                node for node in dag["nodos"]
                if not catalog[node].get("observado_en_dataset", False)
            ],
            "ancestros_latentes_comunes": latent_common,
            "verificacion_dowhy": verification,
            "fit_score": score,
            "fit_reasons": reasons,
        })

    # La selección solicitada es bibliográfica: primero se exige que DoWhy
    # identifique el DAG declarado y luego se prioriza el ajuste a Twins. La
    # segunda capa se conserva aparte para no confundir identificación teórica
    # con identificación disponible en los archivos.
    eligible_graph = [
        result for result in results
        if result["verificacion_dowhy"]["todos_los_nodos_observados"]["identifiable"]
    ]
    eligible_data = [
        result for result in results
        if result["verificacion_dowhy"]["solo_datos_twins"]["identifiable"]
    ]
    if not eligible_graph:
        selected = None
        selection_note = (
            "Ningún DAG es identificable ni siquiera bajo el grafo declarado."
        )
    else:
        selected = max(eligible_graph, key=lambda result: (result["fit_score"], result["id"]))
        if selected in eligible_data:
            selection_note = (
                "Seleccionado entre los DAGs identificables gráfica y empíricamente "
                "con las variables actualmente medidas, priorizando ajuste a Twins."
            )
        else:
            selection_note = (
                "Seleccionado entre los DAGs identificables bajo el grafo declarado "
                "por su mejor ajuste a la literatura de Twins. No es identificable con "
                "las variables actualmente medidas porque contiene causas latentes; "
                "no debe usarse todavía para una estimación causal observacional."
            )
    current_data_selection = max(eligible_data, key=lambda result: (result["fit_score"], result["id"])) if eligible_data else None

    selected_dag = next(
        (dag for dag in payload["dags"] if selected and dag["id"] == selected["id"]),
        None,
    )
    if selected_dag:
        SELECTED_DOT.write_text(dot_graph(selected_dag, catalog), encoding="utf-8")
        dot_executable = shutil.which("dot") or "/home/enrique/miniconda3/bin/dot"
        subprocess.run([dot_executable, "-Tsvg", str(SELECTED_DOT), "-o", str(SELECTED_SVG)], check=True)
        subprocess.run([dot_executable, "-Tpng", "-Gdpi=180", str(SELECTED_DOT), "-o", str(SELECTED_PNG)], check=True)

    report = {
        "schema_version": "1.0-dowhy-verification",
        "tool": "DoWhy 0.14",
        "input": INPUT.name,
        "n_dags": len(results),
        "method": {
            "graphical": "CausalModel.identify_effect(proceed_when_unidentifiable=True)",
            "todos_los_nodos_observados": "prueba de identificabilidad del DAG declarado",
            "solo_datos_twins": "nodos con observado_en_dataset=false se marcan como latentes antes de identificar",
            "warning": "La prueba gráfica no valida supuestos clínicos, medición, consistencia, SUTVA, dependencia intra-par ni calidad de los datos.",
        },
        "selected_dag": selected,
        "selected_dag_current_data": current_data_selection,
        "selection_note": selection_note,
        "counts": {
            "graph_identifiable": len(eligible_graph),
            "identifiable_with_currently_measured_nodes": len(eligible_data),
        },
        "selected_graph_files": {
            "dot": SELECTED_DOT.name if selected_dag else None,
            "svg": SELECTED_SVG.name if selected_dag else None,
            "png": SELECTED_PNG.name if selected_dag else None,
        },
        "results": results,
    }
    OUTPUT.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"DAGs verificados: {len(results)}")
    print(f"Identificables gráficamente: {len(eligible_graph)}")
    print(f"Identificables con variables medidas: {len(eligible_data)}")
    if selected:
        print(f"Seleccionado: {selected['id']} | score={selected['fit_score']}")
        print(f"SVG: {SELECTED_SVG}")
        print(f"PNG: {SELECTED_PNG}")
    else:
        print(selection_note)
    print(f"Informe: {OUTPUT}")


if __name__ == "__main__":
    main()
