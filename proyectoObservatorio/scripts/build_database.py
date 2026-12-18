from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

import pandas as pd


BASE_DIR = Path(__file__).resolve().parents[1]
MASTER_FILE = BASE_DIR / "data" / "processed" / "dataset_maestro_proyectos.xlsx"
DB_FILE = BASE_DIR / "data" / "processed" / "proyectos.db"
DASHBOARD_JSON = BASE_DIR / "data" / "dashboard" / "proyectos_from_db.json"
ML_DATASET = BASE_DIR / "data" / "processed" / "ml_dataset.csv"

KEYWORD_STOPWORDS = {
    "actual",
    "ademas",
    "analisis",
    "aplicacion",
    "aplicada",
    "aplicado",
    "aplicar",
    "base",
    "bogota",
    "caracterizacion",
    "colombia",
    "colombiano",
    "colombiana",
    "como",
    "con",
    "contribuir",
    "debe",
    "del",
    "desarrollo",
    "desarrollar",
    "determinar",
    "diferentes",
    "diseno",
    "disenar",
    "entre",
    "establecer",
    "esta",
    "este",
    "estas",
    "estos",
    "evaluacion",
    "evaluar",
    "forma",
    "generar",
    "ingenieria",
    "investigacion",
    "mediante",
    "modelo",
    "modelos",
    "para",
    "permitan",
    "permitir",
    "por",
    "proceso",
    "procesos",
    "producto",
    "productos",
    "proponer",
    "propuesta",
    "proyecto",
    "realizar",
    "sistema",
    "sistemas",
    "sobre",
    "traves",
    "través",
    "universidad",
    "unal",
    "una",
    "uso",
}


def clean_text(value: object) -> str:
    if pd.isna(value):
        return ""
    text = str(value).replace("\r", " ").replace("\n", " ")
    return re.sub(r"\s+", " ", text).strip()


def slugify(value: str) -> str:
    normalized = unicodedata.normalize("NFD", value.lower())
    ascii_text = "".join(c for c in normalized if unicodedata.category(c) != "Mn")
    ascii_text = re.sub(r"[^a-z0-9]+", "_", ascii_text)
    return ascii_text.strip("_")


def split_multi_value(value: str) -> list[str]:
    parts = re.split(r"\s*;\s*", clean_text(value))
    return sorted({part for part in parts if part})


def split_list_value(value: object) -> list[str]:
    parts = re.split(r"\s*(?:;|,|\|)\s*", clean_text(value))
    return sorted({part for part in parts if part})


def keyword_token(value: str) -> str:
    normalized = unicodedata.normalize("NFD", value.lower())
    ascii_text = "".join(c for c in normalized if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", "", ascii_text)


def infer_keywords(*values: object, limit: int = 8) -> list[str]:
    counts: dict[str, int] = {}
    display: dict[str, str] = {}
    text = " ".join(clean_text(value) for value in values if clean_text(value))
    for raw_word in re.findall(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9]{4,}", text):
        token = keyword_token(raw_word)
        if len(token) < 4 or token in KEYWORD_STOPWORDS:
            continue
        counts[token] = counts.get(token, 0) + 1
        display.setdefault(token, raw_word.lower())

    ordered = sorted(counts, key=lambda token: (-counts[token], display[token]))
    return [display[token] for token in ordered[:limit]]


def normalize_department(value: str) -> str:
    text = clean_text(value)
    text = re.sub(r"^\d+\s*-\s*", "", text)
    return text.title() if text.isupper() else text


def normalize_estado(value: str) -> str:
    text = clean_text(value)
    lowered = text.lower()
    from backend.finance import finished
    if finished(text):
        return "Finalizado"
    if "ejec" in lowered or "activo" in lowered:
        return "En ejecución"
    if "suspend" in lowered:
        return "Suspendido"
    return text or "Sin registro"


def first_value(row: Any, *names: str) -> object:
    for name in names:
        value = row.get(name, "")
        if clean_text(value):
            return value
    return ""


def collect_values(row: Any, *names: str) -> list[str]:
    values: list[str] = []
    for name in names:
        values.extend(split_multi_value(row.get(name, "")))
    return sorted(set(values))


def collect_list_values(row: Any, *names: str) -> list[str]:
    values: list[str] = []
    for name in names:
        values.extend(split_list_value(row.get(name, "")))
    return sorted(set(values))


def year_from_date(value: object) -> int | None:
    date = pd.to_datetime(value, errors="coerce")
    if pd.isna(date):
        return None
    return int(date.year)


def build_projects(df: pd.DataFrame) -> pd.DataFrame:
    records = []
    for idx, row in df.iterrows():
        codigo = clean_text(row.get("codigo_hermes"))
        resumen = clean_text(row.get("resumen"))
        objetivo = clean_text(row.get("objetivo_general"))
        productos_propuestos = collect_values(
            row,
            "tipo_de_producto_propuesto",
            "tipo_producto_propuesto",
            "producto_propuesto",
            "productos_propuestos",
        )
        productos_logrados = collect_values(
            row,
            "tipo_de_producto_logrado",
            "tipo_producto_logrado",
            "nombre_de_producto_logrado",
            "nombre_producto_logrado",
        )
        productos = sorted(set(productos_propuestos + productos_logrados))
        proteccion_producto = clean_text(
            first_value(
                row,
                "es_suceptible_de_proteccion_producto",
                "es_suceptible_de_proteccion___producto",
                "es_susceptible_de_proteccion_producto",
                "es_susceptible_de_proteccion___producto",
                "es_succeptible_de_proteccion_producto",
                "es_succeptible_de_proteccion___producto",
                "susceptible_de_proteccion_producto",
                "succeptible_de_proteccion_producto",
                "suceptible_de_proteccion_producto",
                "proteccion_producto",
            )
        )
        palabras_clave = collect_list_values(
            row,
            "palabras_clave",
            "palabra_clave",
            "keywords",
            "key_words",
            "palabras_clave_proyecto",
            "palabras_clave_del_proyecto",
        )
        if not palabras_clave:
            palabras_clave = infer_keywords(
                row.get("nombre_proyecto"),
                objetivo,
                resumen,
                row.get("area_ocde"),
                row.get("tipo_proyecto"),
                limit=3,
            )
        else:
            palabras_clave = palabras_clave[:3]

        records.append(
            {
                "id": idx + 1,
                "codigo_hermes": codigo,
                "nombre": clean_text(row.get("nombre_proyecto")),
                "objetivo": objetivo,
                "resumen": resumen,
                "departamento": normalize_department(
                    first_value(
                        row,
                        "departamento_o_instituto_investigador_principal",
                        "departamento_o_instituto___investigador_principal",
                        "departamento_o_instituto_director_a",
                    )
                ),
                "estado": normalize_estado(row.get("estado_actual")),
                "ods_principal": clean_text(row.get("ods_principal")),
                "area_ocde": clean_text(row.get("area_ocde")),
                "tipo_proyecto": clean_text(row.get("tipo_proyecto")),
                "grupo_de_investigacion": clean_text(
                    first_value(
                        row,
                        "grupo_de_investigacion",
                        "nombre_grupo_de_investigacion",
                        "grupo_investigacion",
                        "nombre_del_grupo_de_investigacion",
                    )
                ),
                "proteccion_producto": proteccion_producto,
                "año_inicio": year_from_date(row.get("fecha_propuesto")),
                "año_fin": None,
                "facultad": "Ingeniería",
                "macrocategoria_id": "M00",
                "macrocategoria": "Sin asignar",
                "subcategoria_id": "M00-S00",
                "subcategoria": "Sin asignar",
                "clasificacion_origen": "sin_asignar",
                "clasificacion_confianza": None,
                "clasificacion_revisada": 0,
                "clasificacion_actualizada_en": None,
                "palabras_clave": palabras_clave,
                "productos_propuestos": productos_propuestos,
                "productos_logrados": productos_logrados,
                "productos_esperados": sorted(set(productos)),
                "texto_ml": " ".join(
                    part
                    for part in [
                        clean_text(row.get("nombre_proyecto")),
                        objetivo,
                        resumen,
                        clean_text(row.get("area_ocde")),
                        clean_text(row.get("tipo_proyecto")),
                    ]
                    if part
                ),
            }
        )
    return pd.DataFrame(records)


def main() -> None:
    if __package__ in (None, ""):
        sys.path.insert(0, str(BASE_DIR))
    from scripts.update_from_excel import IS_POSTGRES, sync_projects

    if IS_POSTGRES:
        raise SystemExit("La reconstrucción del catálogo local requiere ejecutar sin DATABASE_URL.")
    from scripts.limpieza import initial_batch, export_master
    projects = initial_batch()
    export_master(projects)
    summary = sync_projects(projects)
    print(f"Database: {DB_FILE}")
    print(f"Dashboard JSON: {DASHBOARD_JSON}")
    print(f"ML dataset: {ML_DATASET}")
    print(f"Projects inserted: {summary['proyectos_nuevos']}; updated: {summary['proyectos_actualizados']}")


if __name__ == "__main__":
    main()
