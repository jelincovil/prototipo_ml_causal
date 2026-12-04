"""Prepara el dataset Twins para el contrato observed_*.csv del prototipo.

La transformación conserva el par como unidad de partición y luego genera dos
filas por par. El tratamiento operativo inicial es is_heavier, siguiendo el
benchmark de Twins/DoWhy; low_birth_weight queda disponible como alternativa.
"""
from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data_benchmark_causal" / "causal_benchmark_synthetic" / "datasets" / "synthetic" / "twins"
SEED = 20261203
RATIOS = {"train": 0.60, "validation": 0.20, "test": 0.20}


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def read_csv(name: str) -> list[dict[str, str]]:
    with (DATA / name).open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def as_float(value: str) -> float | None:
    return None if value == "" else float(value)


def mode(values: list[str]) -> float:
    numeric = [float(value) for value in values if value != ""]
    if not numeric:
        raise ValueError("No hay valores observados para imputar una covariable")
    return float(Counter(numeric).most_common(1)[0][0])


def json_write(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def row_id_hash(row_ids: list[int]) -> str:
    encoded = ("\n".join(str(value) for value in row_ids) + "\n").encode()
    return sha256_bytes(encoded)


def numeric_stats(rows: list[dict[str, float]], column: str) -> dict:
    values = np.asarray([row[column] for row in rows], dtype=float)
    counts = Counter(str(int(value)) if value in (0.0, 1.0) else str(value) for value in values)
    return {
        "n": int(len(values)),
        "mean": float(values.mean()),
        "std": float(values.std(ddof=0)),
        "min": float(values.min()),
        "max": float(values.max()),
        "value_counts": dict(counts),
    }


def main() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    x_rows = read_csv("twin_pairs_X_3years_samesex.csv")
    t_rows = read_csv("twin_pairs_T_3years_samesex.csv")
    y_rows = read_csv("twin_pairs_Y_3years_samesex.csv")

    if not (len(x_rows) == len(t_rows) == len(y_rows)):
        raise ValueError("X, T e Y no tienen el mismo número de pares")

    source_ids = [int(row[""]) for row in x_rows]
    if source_ids != list(range(len(source_ids))):
        raise ValueError("El índice común de X, T e Y no es una secuencia 0..n-1")
    if any(row[""] != t[""] or row[""] != y[""] for row, t, y in zip(x_rows, t_rows, y_rows)):
        raise ValueError("X, T e Y no están alineados por su índice común")
    if any(row[""] != row["Unnamed: 0"] for row in x_rows):
        raise ValueError("Las dos columnas de índice de X no coinciden")

    n_pairs = len(x_rows)
    rng = np.random.default_rng(SEED)
    shuffled = rng.permutation(n_pairs).tolist()
    n_train = int(n_pairs * RATIOS["train"])
    n_validation = int(n_pairs * RATIOS["validation"])
    pair_splits = {
        "train": sorted(shuffled[:n_train]),
        "validation": sorted(shuffled[n_train:n_train + n_validation]),
        "test": sorted(shuffled[n_train + n_validation:]),
    }
    if set(pair_splits["train"]) & set(pair_splits["validation"]):
        raise AssertionError("Fuga entre train y validation")
    if set(pair_splits["train"]) & set(pair_splits["test"]):
        raise AssertionError("Fuga entre train y test")
    if set(pair_splits["validation"]) & set(pair_splits["test"]):
        raise AssertionError("Fuga entre validation y test")

    index_columns = {"", "Unnamed: 0", "infant_id_0", "infant_id_1", "bord_0", "bord_1"}
    common_features = [column for column in x_rows[0] if column not in index_columns]
    covariables = common_features + ["bord"]

    # La imputación se ajusta únicamente sobre pares de train y se aplica a las
    # tres particiones. Todas las columnas de X son códigos numéricos discretos.
    train_pairs = pair_splits["train"]
    imputation = {}
    for column in common_features:
        imputation[column] = mode([x_rows[pair][column] for pair in train_pairs])
    imputation["bord_0"] = mode([x_rows[pair]["bord_0"] for pair in train_pairs])
    imputation["bord_1"] = mode([x_rows[pair]["bord_1"] for pair in train_pairs])

    fieldnames = [
        "row_id", "pair_id", "twin_side", "treatment", "outcome",
        "birth_weight", "low_birth_weight", *covariables,
    ]

    def make_row(pair: int, side: int) -> dict[str, float | int]:
        x = x_rows[pair]
        t = t_rows[pair]
        y = y_rows[pair]
        weight = float(t[f"dbirwt_{side}"])
        bord_column = f"bord_{side}"
        row: dict[str, float | int] = {
            "row_id": 2 * pair + side,
            "pair_id": pair,
            "twin_side": side,
            "treatment": side,
            "outcome": float(y[f"mort_{side}"]),
            "birth_weight": weight,
            "low_birth_weight": int(weight < 2500.0),
        }
        for column in common_features:
            value = x[column]
            row[column] = imputation[column] if value == "" else float(value)
        value = x[bord_column]
        row["bord"] = imputation[bord_column] if value == "" else float(value)
        return row

    all_rows = [make_row(pair, side) for pair in range(n_pairs) for side in (0, 1)]
    rows_by_split = {
        name: [make_row(pair, side) for pair in pairs for side in (0, 1)]
        for name, pairs in pair_splits.items()
    }

    def write_rows(name: str, rows: list[dict[str, float | int]]) -> str:
        path = DATA / name
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        return sha256_file(path)

    source_hashes = {
        name: sha256_file(DATA / name)
        for name in (
            "twin_pairs_X_3years_samesex.csv",
            "twin_pairs_T_3years_samesex.csv",
            "twin_pairs_Y_3years_samesex.csv",
        )
    }
    write_rows("observed.csv", all_rows)
    split_file_hashes = {
        name: write_rows(f"observed_{name}.csv", rows)
        for name, rows in rows_by_split.items()
    }

    split_metadata = {}
    for name, rows in rows_by_split.items():
        pair_ids = sorted({int(row["pair_id"]) for row in rows})
        row_ids = [int(row["row_id"]) for row in rows]
        split_metadata[name] = {
            "n_pairs": len(pair_ids),
            "n_rows": len(rows),
            "pair_id_min": min(pair_ids),
            "pair_id_max": max(pair_ids),
            "pair_id_sha256": row_id_hash(pair_ids),
            "row_id_min": min(row_ids),
            "row_id_max": max(row_ids),
            "row_id_sha256": row_id_hash(row_ids),
            "file": f"observed_{name}.csv",
            "file_sha256": split_file_hashes[name],
            "balance": {
                "treatment": numeric_stats(rows, "treatment"),
                "outcome": numeric_stats(rows, "outcome"),
                "low_birth_weight": numeric_stats(rows, "low_birth_weight"),
            },
        }

    metadata = {
        "schema_version": "1.0-twins-long",
        "scenario_id": "synthetic_twins",
        "name": "Twins",
        "full_name": "Twin births, 1989-1991, same-sex pairs",
        "data_origin": "OBSERVATIONAL - linked US birth and infant-death records attributed to NBER",
        "source_reference": "ReadmeTwins and Almond, Chay & Lee (2005), The Costs of Low Birth Weight",
        "n_pairs": n_pairs,
        "n_babies": len(all_rows),
        "n_covariates": len(covariables),
        "unit": "one baby nested within pair_id",
        "treatment": "treatment = is_heavier: 0 lighter twin, 1 heavier twin",
        "outcome": "outcome = mortality during the first year, copied from mort_0/mort_1",
        "alternative_exposures": {
            "birth_weight": "continuous weight in grams",
            "low_birth_weight": "1 if birth_weight < 2500 grams, otherwise 0",
        },
        "pair_structure": "Each source pair becomes two rows; pair_id is retained for grouped splitting and clustered inference, never as a predictor.",
        "excluded_identifiers": ["row_id", "infant_id_0", "infant_id_1", "Unnamed: 0", "source blank index"],
        "missing_values": {
            "source": "empty CSV fields in X",
            "strategy": "mode imputation fitted only on train pair rows and applied to validation/test",
            "imputation": imputation,
            "warning": "The imputation is a formatting choice, not a causal or clinical validation of missingness assumptions.",
        },
        "raw_source_sha256": source_hashes,
        "truth_files": "none; this observational dataset has no synthetic potential-outcome truth",
        "schema_note": "Treatment is is_heavier for compatibility with the published Twins benchmark; low_birth_weight is preserved as an explicitly named alternative and must not be silently substituted.",
    }
    json_write(DATA / "metadata.json", metadata)

    splits = {
        "schema_version": "1.0-twins-long",
        "scenario_id": "synthetic_twins",
        "source_observed_file": "observed.csv",
        "source_truth_file": None,
        "split_seed": SEED,
        "ratios_requested": RATIOS,
        "split_method": "grouped_by_pair_id_random_60_20_20",
        "row_id_definition": "zero-based positional row id in long observed.csv: 2 * pair_id + twin_side",
        "pair_id_definition": "zero-based source row index shared by X, T and Y",
        "n_total_pairs": n_pairs,
        "n_total_rows": len(all_rows),
        "splits": split_metadata,
        "validation": {
            "covers_all_pairs": sum(value["n_pairs"] for value in split_metadata.values()) == n_pairs,
            "covers_all_rows": sum(value["n_rows"] for value in split_metadata.values()) == len(all_rows),
            "no_pair_overlap": True,
            "no_row_overlap": True,
            "truth_splits": False,
        },
    }
    json_write(DATA / "splits.json", splits)

    identification = {
        "schema_version": "1.0-twins-exploratory",
        "scenario_id": "synthetic_twins",
        "identification_status": "not_evaluated",
        "treatment": "treatment / is_heavier",
        "outcome": "outcome / mortality",
        "latent_variables": [
            "zygosity_genetics",
            "fetal_health_or_congenital_anomaly",
            "placental_function_or_sharing",
            "fetal_distress",
            "selection_alive_linked",
        ],
        "valid_adjustment_sets": [],
        "assumptions": [
            "No se declara ignorabilidad por el solo hecho de haber generado el formato.",
            "El par debe respetarse en particiones, errores estándar y cualquier validación.",
            "Peso al nacer e is_heavier son exposiciones observacionales; el estimando clínico requiere aprobación separada.",
        ],
        "notes": [
            "Consultar identificabilidad_twins/dags_twins.json antes de seleccionar un DAG o conjunto de ajuste.",
            "Este archivo no contiene verdad contrafactual ni se utiliza para estimar o calibrar.",
        ],
    }
    json_write(DATA / "identification.json", identification)

    interventions = {
        "schema_version": "1.0-twins-exploratory",
        "scenario_id": "synthetic_twins",
        "source_of_truth": "none",
        "no_potential_outcome_truth": True,
        "targets": [
            {
                "type": "observational_binary_treatment_effect_candidate",
                "treatment": "treatment",
                "outcome": "outcome",
                "estimand": "ATE candidate; not validated as causal",
                "treatment_definition": "is_heavier within the same-sex twin pair",
                "potential_outcomes_available": False,
                "n_pairs": n_pairs,
                "n_rows": len(all_rows),
            }
        ],
    }
    json_write(DATA / "interventions.json", interventions)

    print(f"Twins preparado: {n_pairs} pares -> {len(all_rows)} filas individuales")
    for name, pairs in pair_splits.items():
        print(f"  {name:12s}: {len(pairs):5d} pares, {len(rows_by_split[name]):6d} filas")
    print("  tratamiento: treatment = is_heavier")
    print("  resultado:   outcome = mortality")
    print("  hashes:      splits.json generado")


if __name__ == "__main__":
    main()
