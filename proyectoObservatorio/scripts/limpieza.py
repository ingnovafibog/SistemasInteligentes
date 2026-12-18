"""Exportación inicial de los proyectos admitidos por el importador común."""
from pathlib import Path
import argparse
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.build_database import BASE_DIR, MASTER_FILE
from scripts.update_from_excel import load_source_batch
from backend.finance import financial_info, COLUMNS
from backend.institutional import institutional_details


def initial_batch():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gru", type=Path, default=BASE_DIR / "data/raw/main.xlsx")
    parser.add_argument("--productos", type=Path, default=BASE_DIR / "data/raw/productos.xlsx")
    args = parser.parse_args()
    return load_source_batch([(role, path, path.name) for role, path in vars(args).items()])


def export_master(batch, path=MASTER_FILE):
    records = []
    for row in batch.to_dict("records"):
        sources = batch.attrs["evidence"][row["codigo_hermes"]]
        info = institutional_details(sources, row["tipo_proyecto"], {})
        for key in ("productos_propuestos", "productos_logrados"):
            row[key] = " ; ".join(value for source in sources for value in source[key])
        finance = financial_info(sources, status=row["estado"])
        for column, label in COLUMNS.items():
            field = finance["campos"][label]
            row[column] = field["importe"] if field["importe"] is not None else field["estado"]
        row["presupuesto_registrado"] = finance["total"]
        records.append({**row, **{k: info[k] for k in ("modalidad", "regalias", "motivo_modalidad", "motivo_regalias")}})
    path.parent.mkdir(parents=True, exist_ok=True)
    import pandas as pd
    pd.DataFrame(records).to_excel(path, index=False)


if __name__ == "__main__":
    export_master(initial_batch())
