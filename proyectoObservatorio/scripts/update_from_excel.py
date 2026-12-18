from __future__ import annotations

import argparse
from collections import Counter
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from build_database import (
    BASE_DIR,
    DASHBOARD_JSON,
    DB_FILE,
    ML_DATASET,
    clean_text,
    build_projects,
)
from backend.finance import financial_info, retain_previous, review_status, REVIEW
from backend.project_details import write_edit
from backend.database import (
    IS_POSTGRES,
    ensure_database_schema as ensure_base_database_schema,
    get_connection,
    table_columns,
)

from backend.project_details import (
    canonical_groups, ensure_details_schema, group_names, lock_catalog, name_key, present_details, read_details, unique_names,
)
from scripts.project_sources import hermes, read_source, read_frame

sys.path.insert(0, str(Path(__file__).resolve().parent / "ml_classifier"))
try:
    from predict import clasificar_proyecto, modelo_disponible
    _ML_IMPORT_ERROR = None
except Exception as exc:  # modelo no entrenado todavía, .pkl ausentes, dependencia faltante, etc.
    clasificar_proyecto = None
    modelo_disponible = lambda: False
    _ML_IMPORT_ERROR = str(exc)


SUMMARY_FILE = BASE_DIR / "data" / "processed" / "last_update_summary.json"
PROPOSED_PRODUCT_COLUMNS = {
    "tipo_de_producto_propuesto",
    "tipo_producto_propuesto",
    "producto_propuesto",
    "productos_propuestos",
}
ACHIEVED_PRODUCT_COLUMNS = {
    "tipo_de_producto_logrado",
    "tipo_producto_logrado",
    "nombre_de_producto_logrado",
    "nombre_producto_logrado",
}
PROTECTION_COLUMNS = {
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
}
KEYWORD_COLUMNS = {
    "palabras_clave",
    "palabra_clave",
    "keywords",
    "key_words",
    "palabras_clave_proyecto",
    "palabras_clave_del_proyecto",
}
GROUP_COLUMNS = {
    "grupo_de_investigacion",
    "nombre_grupo_de_investigacion",
    "grupo_investigacion",
    "nombre_del_grupo_de_investigacion",
}
REQUIRED_IMPORT_GROUPS = {
    "código HERMES": {"codigo_hermes"},
    "nombre del proyecto": {"nombre_proyecto"},
    "objetivo general": {"objetivo_general"},
    "resumen": {"resumen"},
    "estado actual": {"estado_actual"},
    "fecha propuesto": {"fecha_propuesto"},
    "departamento/instituto": {
        "departamento_o_instituto_investigador_principal",
        "departamento_o_instituto___investigador_principal",
        "departamento_o_instituto_director_a",
    },
}
UNASSIGNED = {
    "macrocategoria_id": "M00",
    "macrocategoria": "Sin asignar",
    "subcategoria_id": "M00-S00",
    "subcategoria": "Sin asignar",
    "clasificacion_origen": "pendiente_autoclasificacion",
    "clasificacion_confianza": 0.0,
}


ADMIN_COLUMNS = [
    "codigo_hermes",
    "nombre",
    "objetivo",
    "resumen",
    "departamento",
    "facultad",
    "grupo_de_investigacion",
    "estado",
    "ods_principal",
    "area_ocde",
    "tipo_proyecto",
    "proteccion_producto",
    "año_inicio",
    "año_fin",
    "texto_ml",
]


CLASSIFICATION_COLUMNS = [
    "macrocategoria_id",
    "macrocategoria",
    "subcategoria_id",
    "subcategoria",
    "clasificacion_origen",
    "clasificacion_confianza",
    "clasificacion_revisada",
    "clasificacion_actualizada_en",
]


def validate_report_columns(df: pd.DataFrame, *, label: str = "archivo") -> set[str]:
    source_columns = set(df.columns)
    missing_groups = [
        group_label
        for group_label, options in REQUIRED_IMPORT_GROUPS.items()
        if not source_columns & options
    ]
    if missing_groups:
        missing = ", ".join(missing_groups)
        raise ValueError(
            f"El {label} no parece ser un reporte de proyectos válido. "
            f"Faltan columnas de: {missing}. "
            "Sube el Excel oficial generado por la plataforma."
        )
    return source_columns


# Los roles se identifican por estructura. Un nuevo par puede procesarse
# como un lote independiente sin interpretar los sufijos de descarga.
REPORT_MARKERS = {
    "gru": GROUP_COLUMNS,
    "productos": PROPOSED_PRODUCT_COLUMNS | ACHIEVED_PRODUCT_COLUMNS,
}


def load_source_batch(uploads, *, existing_only=False):
    frames, filenames = {}, {}
    skipped = Counter()
    for role, path, filename in uploads:
        frame = read_frame(path, filename)
        columns = validate_report_columns(frame, label=filename)
        detected = [kind for kind, markers in REPORT_MARKERS.items() if columns & markers]
        if detected != [role] or role in frames:
            raise ValueError(f"{filename}: se requiere un único reporte principal de {role} con sus columnas propias.")
        frame["codigo_hermes"] = frame["codigo_hermes"].map(hermes)
        skipped["sin_codigo"] += int(((frame.codigo_hermes == "") & frame.nombre_proyecto.map(clean_text).ne("")).sum())
        frames[role] = frame[frame.codigo_hermes != ""]
        filenames[role] = filename
    if not frames:
        raise ValueError("Se requiere GRU o Productos.")
    sources = defaultdict(list)
    primary = {}
    general = {}
    warnings = []
    for role in REPORT_MARKERS:
        if role not in frames:
            continue
        frame = frames[role]
        evidence, issues = read_source(frame, role, filenames[role], primary)
        if role == "gru":
            primary = evidence
        warnings.extend(f"{role}: {n} {k.replace('_', ' ')}." for k, n in issues.items() if n)
        for code, item in evidence.items():
            sources[code].append(item)
        # Una fila general por proyecto. Completar solo huecos con Productos.
        core = frame[[c for c in frame.columns if c in CORE_FIELDS]]
        for row in core.drop_duplicates().to_dict("records"):
            dest = general.setdefault(row["codigo_hermes"], {})
            for field, value in row.items():
                if clean_text(value):
                    dest.setdefault(field, value)
    accepted = []
    excluded = {}
    for code, row in general.items():
        date = pd.to_datetime(row.get("fecha_propuesto"), errors="coerce")
        reason = None
        if pd.isna(date):
            reason = "sin_fecha"
        elif date.year < 2016:
            reason = "anterior_2016"
        elif not row.get("resumen") or not row.get("objetivo_general"):
            reason = "texto_incompleto"
        elif not row.get("nombre_proyecto"):
            reason = "sin_titulo"
        if reason:
            skipped[reason] += 1
            excluded[code] = reason
            continue
        row["fecha_propuesto"] = date
        row["grupo_de_investigacion"] = " ; ".join(unique_names(
            group for item in sources[code] for group in item["grupos"]))
        accepted.append(row)
    master = pd.DataFrame(accepted).fillna("")
    projects = build_projects(master)
    projects.attrs.update(
        evidence=dict(sources), authoritative={row["codigo_hermes"] for row in accepted},
        source_warnings=warnings, existing_only=existing_only, excluded=excluded,
        discarded=dict(skipped), total_codes=len(general),
        products_report="productos" in frames,
        has_proposed_products=False, has_achieved_products=False, has_protection=False,
    )
    return projects


CORE_FIELDS = {"codigo_hermes", "nombre_proyecto", "estado_actual", "fecha_propuesto",
               "departamento_o_instituto_investigador_principal", "departamento_o_instituto_director_a",
               "objetivo_general", "ods_principal", "resumen", "area_ocde", "tipo_proyecto"} | KEYWORD_COLUMNS


def archive_source(conn, project_id, key, payload):
    from hashlib import sha256
    conn.execute("""
        INSERT INTO project_source_history(project_id, source_key, digest, payload)
        VALUES (?, ?, ?, ?) ON CONFLICT(project_id, source_key, digest) DO NOTHING
    """, (project_id, key, sha256(payload.encode()).hexdigest(), payload))


def consolidate_evidence(conn, project_id, sources, *, evidence_only=False):
    changed = False
    for incoming in sources:
        source = {**incoming, "financiacion": dict(incoming["financiacion"])}
        key = source["fuente"]
        # Conservar instantáneas anteriores fuera de las fuentes activas.
        legacy = conn.execute(
            "SELECT source_key, payload FROM project_sources WHERE project_id = ? AND source_key LIKE ?",
            (project_id, key + ":%"),
        ).fetchall()
        for old in legacy:
            retain_previous(source, json.loads(old["payload"]))
            archive_source(conn, project_id, old["source_key"], old["payload"])
            conn.execute("DELETE FROM project_sources WHERE project_id = ? AND source_key = ?",
                         (project_id, old["source_key"]))
        existing = conn.execute(
            "SELECT payload FROM project_sources WHERE project_id = ? AND source_key = ?",
            (project_id, key),
        ).fetchone()
        if existing:
            previous = json.loads(existing["payload"])
            retain_previous(source, previous)
            previous["archivo"] = source["archivo"]
            if previous == source:
                continue
            archive_source(conn, project_id, key, existing["payload"])
        payload = json.dumps(source, ensure_ascii=False, sort_keys=True)
        conn.execute("""
            INSERT INTO project_sources (project_id, source_key, payload) VALUES (?, ?, ?)
            ON CONFLICT (project_id, source_key) DO UPDATE SET payload = excluded.payload
        """, (project_id, key, payload))
        changed = True
    if evidence_only:
        return changed
    for field, kind in (("productos_propuestos", "propuesto"), ("productos_logrados", "logrado")):
        # Conservar incluso las variantes históricas y sus IDs. Normalizar solo
        # para decidir si hace falta agregar un producto del lote actual.
        known = {name_key(value) for value in fetch_products(conn, project_id, kind)}
        incoming = unique_names(v for source in sources for v in source[field])
        for product in incoming:
            if name_key(product) not in known:
                conn.execute(
                    "INSERT INTO project_products (project_id, tipo, producto) VALUES (?, ?, ?)",
                    (project_id, kind, product),
                )
                changed = True
    reported = unique_names([
        value for source in sources for value in source["complementos"].get("Protección de productos", [])
    ])
    if len(reported) == 1:
        row = conn.execute("SELECT proteccion_producto FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not clean_text(row["proteccion_producto"]):
            conn.execute("UPDATE projects SET proteccion_producto = ? WHERE id = ?", (reported[0], project_id))
            changed = True
    return changed


def ensure_database_schema(conn: sqlite3.Connection) -> None:
    ensure_base_database_schema(conn)
    ensure_details_schema(conn)
    columns = table_columns(conn, "projects")
    migrations = {
        "clasificacion_origen": "ALTER TABLE projects ADD COLUMN clasificacion_origen TEXT DEFAULT 'sin_asignar'",
        "clasificacion_confianza": "ALTER TABLE projects ADD COLUMN clasificacion_confianza REAL",
        "clasificacion_revisada": "ALTER TABLE projects ADD COLUMN clasificacion_revisada INTEGER DEFAULT 0",
        "clasificacion_actualizada_en": "ALTER TABLE projects ADD COLUMN clasificacion_actualizada_en TEXT",
        "proteccion_producto": "ALTER TABLE projects ADD COLUMN proteccion_producto TEXT",
        "grupo_de_investigacion": "ALTER TABLE projects ADD COLUMN grupo_de_investigacion TEXT",
    }
    for column, statement in migrations.items():
        if column not in columns:
            conn.execute(statement)

    product_columns = table_columns(conn, "project_products")
    if "tipo" not in product_columns:
        conn.execute(
            "ALTER TABLE project_products ADD COLUMN tipo TEXT NOT NULL DEFAULT 'esperado'"
        )

    conn.commit()


def row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {key: row[key] for key in row.keys()}


def normalize_for_compare(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, float) and pd.isna(value):
        return ""
    return value


def is_without_category(project: dict[str, Any]) -> bool:
    macro_id = clean_text(project.get("macrocategoria_id"))
    sub_id = clean_text(project.get("subcategoria_id"))
    return macro_id in {"", "M00"} or sub_id in {"", "M00-S00"}


def should_autoclassify(project: dict[str, Any]) -> bool:
    if bool(project.get("clasificacion_revisada")):
        return False
    return is_without_category(project)


def classify_project(project: dict[str, Any]) -> dict[str, Any]:
    """
    Clasifica un proyecto usando el modelo de Machine Learning entrenado
    (scripts/ml_classifier). Si el modelo no está disponible (.pkl ausentes,
    error de carga, etc.) o la predicción falla por cualquier motivo, se
    cae de forma segura a UNASSIGNED -- nunca debe romper la importación
    masiva de proyectos por un fallo del clasificador.
    """
    if clasificar_proyecto is None or not modelo_disponible():
        return dict(UNASSIGNED)

    try:
        resultado = clasificar_proyecto(
            nombre=project.get("nombre", ""),
            objetivo=project.get("objetivo", ""),
            resumen=project.get("resumen", ""),
        )
    except Exception:
        # No interrumpe la importación si el modelo falla en un registro puntual.
        return dict(UNASSIGNED)

    confianza = resultado.get("confianza_macro")
    return {
        "macrocategoria_id": resultado["macrocategoria_id"],
        "macrocategoria": resultado["macrocategoria"],
        "subcategoria_id": resultado["subcategoria_id"],
        "subcategoria": resultado["subcategoria"],
        "clasificacion_origen": "modelo_ml",
        "clasificacion_confianza": confianza if confianza is not None else 0.0,
    }


def classification_payload(project: dict[str, Any], now: str) -> dict[str, Any]:
    classification = classify_project(project)
    return {
        **classification,
        "clasificacion_revisada": 0,
        "clasificacion_actualizada_en": now,
    }


def fetch_products(
    conn: sqlite3.Connection,
    project_id: int,
    product_type: str | None = None,
) -> list[str]:
    if product_type:
        rows = conn.execute(
            """
            SELECT producto FROM project_products
            WHERE project_id = ? AND tipo = ?
            """,
            (project_id, product_type),
        ).fetchall()
        return [row["producto"] for row in rows]

    rows = conn.execute(
        "SELECT producto FROM project_products WHERE project_id = ?",
        (project_id,),
    ).fetchall()
    return [row["producto"] for row in rows]


def fetch_keywords(conn: sqlite3.Connection, project_id: int) -> list[str]:
    rows = conn.execute(
        "SELECT palabra FROM project_keywords WHERE project_id = ?",
        (project_id,),
    ).fetchall()
    return [row["palabra"] for row in rows]


def replace_products(
    conn: sqlite3.Connection,
    project_id: int,
    products: list[str],
    product_type: str,
) -> bool:
    current = sorted({
        clean_text(product)
        for product in fetch_products(conn, project_id, product_type)
        if clean_text(product)
    })
    incoming = sorted({clean_text(product) for product in products if clean_text(product)})
    if current == incoming:
        return False

    conn.execute(
        "DELETE FROM project_products WHERE project_id = ? AND tipo = ?",
        (project_id, product_type),
    )
    for product in incoming:
        conn.execute(
            "INSERT INTO project_products (project_id, tipo, producto) VALUES (?, ?, ?)",
            (project_id, product_type, product),
        )
    return True


def replace_keywords(conn: sqlite3.Connection, project_id: int, keywords: list[str]) -> bool:
    current = sorted({
        clean_text(keyword)
        for keyword in fetch_keywords(conn, project_id)
        if clean_text(keyword)
    })
    incoming = sorted({clean_text(keyword) for keyword in keywords if clean_text(keyword)})
    if current == incoming:
        return False

    conn.execute("DELETE FROM project_keywords WHERE project_id = ?", (project_id,))
    for keyword in incoming:
        conn.execute(
            "INSERT INTO project_keywords (project_id, palabra) VALUES (?, ?)",
            (project_id, keyword),
        )
    return True


def insert_project(
    conn: sqlite3.Connection,
    project: dict[str, Any],
    next_id: int,
    now: str,
) -> dict[str, Any]:
    payload = {column: project.get(column) for column in ADMIN_COLUMNS}
    payload.update(classification_payload(project, now))
    payload["id"] = next_id

    columns = ["id", *ADMIN_COLUMNS, *CLASSIFICATION_COLUMNS]
    placeholders = ", ".join("?" for _ in columns)
    conn.execute(
        f"INSERT INTO projects ({', '.join(columns)}) VALUES ({placeholders})",
        [payload.get(column) for column in columns],
    )
    replace_products(conn, next_id, project.get("productos_propuestos") or [], "propuesto")
    replace_products(conn, next_id, project.get("productos_logrados") or [], "logrado")
    replace_keywords(conn, next_id, project.get("palabras_clave") or [])
    return payload


def update_project(
    conn: sqlite3.Connection,
    existing: dict[str, Any],
    incoming: dict[str, Any],
    now: str,
    *,
    update_proposed_products: bool,
    update_achieved_products: bool,
    update_protection: bool,
) -> tuple[bool, bool, bool, str | None]:
    updates: dict[str, Any] = {}

    for column in ADMIN_COLUMNS:
        if incoming.get(column) in (None, ""):
            continue
        if column == "codigo_hermes":
            continue
        if column == "proteccion_producto" and not update_protection:
            continue
        value = incoming[column]
        if column == "grupo_de_investigacion":
            value = " ; ".join(unique_names(group_names(existing.get(column)) + group_names(value)))
        old_value = normalize_for_compare(existing.get(column))
        if old_value != normalize_for_compare(value):
            updates[column] = value

    category_changed = False
    classification_origin = None
    reviewed = bool(existing.get("clasificacion_revisada"))
    if should_autoclassify(existing):
        classification = classification_payload(incoming, now)
        if not is_without_category(classification):
            updates.update(classification)
            category_changed = True
            classification_origin = classification.get("clasificacion_origen")

    proposed_products_changed = False
    if update_proposed_products:
        proposed_products_changed = replace_products(
            conn,
            int(existing["id"]),
            incoming.get("productos_propuestos", []),
            "propuesto",
        )
    achieved_products_changed = False
    if update_achieved_products:
        achieved_products_changed = replace_products(
            conn,
            int(existing["id"]),
            incoming.get("productos_logrados", []),
            "logrado",
        )
    keywords_changed = bool(incoming.get("palabras_clave")) and replace_keywords(
        conn,
        int(existing["id"]),
        incoming.get("palabras_clave", []),
    )

    if updates:
        assignments = ", ".join(f"{column} = ?" for column in updates)
        conn.execute(
            f"UPDATE projects SET {assignments} WHERE id = ?",
            [*updates.values(), existing["id"]],
        )

    return bool(
        updates
        or proposed_products_changed
        or achieved_products_changed
        or keywords_changed
    ), category_changed, reviewed, classification_origin


def export_dashboard_json(conn: sqlite3.Connection) -> None:
    product_rows = conn.execute(
        "SELECT project_id, tipo, producto FROM project_products ORDER BY producto"
    ).fetchall()
    keyword_rows = conn.execute(
        "SELECT project_id, palabra FROM project_keywords ORDER BY palabra"
    ).fetchall()
    proposed_products: dict[int, list[str]] = {}
    achieved_products: dict[int, list[str]] = {}
    products: dict[int, set[str]] = {}
    for row in product_rows:
        project_id = row["project_id"]
        product = row["producto"]
        products.setdefault(project_id, set()).add(product)
        if row["tipo"] == "logrado":
            achieved_products.setdefault(project_id, []).append(product)
        else:
            proposed_products.setdefault(project_id, []).append(product)
    keywords: dict[int, list[str]] = {}
    for row in keyword_rows:
        keywords.setdefault(row["project_id"], []).append(row["palabra"])

    rows = conn.execute("SELECT * FROM projects ORDER BY id").fetchall()
    records = []
    details = read_details(conn)
    for row in rows:
        project = row_to_dict(row)
        public_details = present_details(row, details.get(project["id"], {}))
        for field in ("datos_complementarios", "fuentes"):
            public_details.pop(field, None)
        records.append(
            {
                "id": project["id"],
                "codigo_hermes": project.get("codigo_hermes") or "",
                "nombre": project.get("nombre") or "",
                "objetivo": project.get("objetivo") or "",
                "departamento": project.get("departamento") or "",
                "facultad": project.get("facultad") or "",
                "año_inicio": project.get("año_inicio"),
                "año_fin": project.get("año_fin"),
                "estado": project.get("estado") or "",
                "ods_principal": project.get("ods_principal") or "",
                "proteccion_producto": project.get("proteccion_producto") or "",
                "grupo_de_investigacion": project.get("grupo_de_investigacion") or "",
                "macrocategoria_id": project.get("macrocategoria_id") or "M00",
                "macrocategoria": project.get("macrocategoria") or "Sin asignar",
                "subcategoria_id": project.get("subcategoria_id") or "M00-S00",
                "subcategoria": project.get("subcategoria") or "Sin asignar",
                "palabras_clave": keywords.get(project["id"], []),
                "productos_propuestos": proposed_products.get(project["id"], []),
                "productos_logrados": achieved_products.get(project["id"], []),
                "productos_esperados": sorted(products.get(project["id"], set())),
                **public_details,
            }
        )

    with NamedTemporaryFile("w", dir=DASHBOARD_JSON.parent, encoding="utf-8", delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(records, output, ensure_ascii=False, indent=2)
            output.close()
            temporary.replace(DASHBOARD_JSON)
        finally:
            temporary.unlink(missing_ok=True)


def export_ml_dataset(conn: sqlite3.Connection) -> None:
    rows = conn.execute(
        """
        SELECT id, codigo_hermes, nombre, objetivo, resumen, area_ocde,
               tipo_proyecto, proteccion_producto, texto_ml, macrocategoria_id, subcategoria_id
        FROM projects
        ORDER BY id
        """
    ).fetchall()
    records = [row_to_dict(row) for row in rows]
    pd.DataFrame(records).to_csv(ML_DATASET, index=False)


def sync_projects(projects: pd.DataFrame, dry_run: bool = False) -> dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat()
    update_proposed_products = bool(projects.attrs.get("has_proposed_products", True))
    update_achieved_products = bool(projects.attrs.get("has_achieved_products", True))
    update_protection = bool(projects.attrs.get("has_protection", True))
    evidence = projects.attrs.get("evidence", {})
    authoritative = projects.attrs.get("authoritative")
    existing_only = projects.attrs.get("existing_only", False)
    summary = {
        "archivo_procesado": None,
        "fecha_actualizacion": now,
        "proyectos_en_excel": projects.attrs.get("total_codes", len(projects)),
        "descartados": projects.attrs.get("discarded", {}),
        "proyectos_elegibles": len(projects),
        "revisar": [],
        "cambios_financieros": 0, "nuevos_importes": 0, "cambios_financiacion": 0, "nuevas_revisiones": 0, "conflictos_manuales": 0,
        "importes_invalidos": 0, "contradicciones_financieras": 0,
        "actualiza_productos_propuestos": update_proposed_products or projects.attrs.get("products_report", False),
        "actualiza_productos_logrados": update_achieved_products or projects.attrs.get("products_report", False),
        "actualiza_proteccion_producto": update_protection or projects.attrs.get("products_report", False),
        "proyectos_sin_codigo": projects.attrs.get("discarded", {}).get("sin_codigo", 0),
        "proyectos_nuevos": 0,
        "proyectos_actualizados": 0,
        "proyectos_sin_cambios": 0,
        "proyectos_autoclasificados": 0,
        "proyectos_pendientes_clasificacion": 0,
        "clasificaciones_revisadas_conservadas": 0,
        "errores": [],
        "advertencias": list(projects.attrs.get("source_warnings", [])),
        "dry_run": dry_run,
    }
    if not evidence and not update_proposed_products:
        summary["advertencias"].append(
            "El Excel no trae columna de producto propuesto; se conservan los valores existentes."
        )
    if not evidence and not update_achieved_products:
        summary["advertencias"].append(
            "El Excel no trae columna de producto logrado; se conservan los valores existentes."
        )
    if not evidence and not update_protection:
        summary["advertencias"].append(
            "El Excel no trae columna de susceptible de protección; se conservan los valores existentes."
        )

    if existing_only:
        summary["proyectos_fuera_del_catalogo"] = 0

    if not IS_POSTGRES:
        DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    with get_connection(DB_FILE) as conn:
        ensure_database_schema(conn)

        # Serialize catalog writes while allocating shared integer project IDs.
        lock_catalog(conn, IS_POSTGRES)
        overrides = read_details(conn)
        existing_rows = conn.execute("SELECT * FROM projects").fetchall()
        existing_by_code = {
            hermes(row["codigo_hermes"]) or clean_text(row["codigo_hermes"]): row_to_dict(row)
            for row in existing_rows
            if clean_text(row["codigo_hermes"])
        }
        next_id = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM projects").fetchone()[0]
        processed = set()
        try:
            # La evidencia en attrs puede ser grande. Evitar que pandas la copie por columna.
            for project in pd.DataFrame(projects).to_dict("records"):
                raw_code = project.get("codigo_hermes")
                code = hermes(raw_code) or clean_text(raw_code)
                if not code:
                    summary["proyectos_sin_codigo"] += 1
                    continue

                sources = evidence.get(code, [])
                existing = existing_by_code.get(code)
                if existing_only and not existing:
                    summary["proyectos_fuera_del_catalogo"] += 1
                    continue
                # load_source_batch ya consolida las filas por HERMES entre los dos reportes.
                if existing is None:
                    project["texto_ml"] = project.get("texto_ml") or " ".join(
                        str(project.get(key) or "") for key in ("nombre", "objetivo", "resumen")
                    )
                    processed.add(next_id)
                    inserted = insert_project(conn, project, next_id, now)
                    if sources:
                        consolidate_evidence(conn, next_id, sources)
                    next_id += 1
                    summary["proyectos_nuevos"] += 1
                    if inserted.get("clasificacion_origen") == "modelo_ml":
                        summary["proyectos_autoclasificados"] += 1
                    elif is_without_category(inserted):
                        summary["proyectos_pendientes_clasificacion"] += 1
                    continue

                processed.add(existing["id"])
                saved = overrides.get(existing["id"], {})
                for field in ("grupos", "directores"):
                    if field not in saved:
                        continue
                    reporting = [source for source in sources if source["fuente"] == "gru"]
                    if not reporting:
                        continue
                    incoming = [v for source in reporting for v in source[field]]
                    manual = saved[field]
                    if field == "grupos":
                        aliases = saved["group_aliases"]
                        incoming = canonical_groups(incoming, aliases)
                        manual = canonical_groups(manual, aliases)
                    if set(map(name_key, manual)) != set(map(name_key, incoming)):
                        summary["advertencias"].append(
                            f"HERMES {code}: los {field} de GRU difieren de la edición manual. Se conserva la edición.")
                changed = consolidate_evidence(
                    conn, existing["id"], sources, evidence_only=existing_only
                ) if sources else False
                if existing_only or (authoritative is not None and code not in authoritative):
                    summary["proyectos_actualizados" if changed else "proyectos_sin_cambios"] += 1
                    continue
                core_changed, category_changed, reviewed, classification_origin = update_project(
                    conn,
                    existing_by_code[code],
                    project,
                    now,
                    update_proposed_products=update_proposed_products,
                    update_achieved_products=update_achieved_products,
                    update_protection=update_protection,
                )
                if core_changed or changed:
                    summary["proyectos_actualizados"] += 1
                else:
                    summary["proyectos_sin_cambios"] += 1
                if category_changed:
                    if classification_origin == "modelo_ml":
                        summary["proyectos_autoclasificados"] += 1
                    else:
                        summary["proyectos_pendientes_clasificacion"] += 1
                if reviewed:
                    summary["clasificaciones_revisadas_conservadas"] += 1

            if evidence:
                details = read_details(conn)
                for row in conn.execute("SELECT id, codigo_hermes, estado FROM projects").fetchall():
                    pid = row["id"]
                    if pid not in processed:
                        continue
                    old = overrides.get(pid, {})
                    new = details.get(pid, {})
                    previous = existing_by_code.get(hermes(row["codigo_hermes"]), {})
                    before = financial_info(old.get("sources", []), old, previous.get("estado"))
                    after = financial_info(new.get("sources", []), new, row["estado"])
                    state = review_status(after, new)
                    if state == "pendiente" and review_status(before, old) != "pendiente":
                        summary["nuevas_revisiones"] += 1
                    if new.get(REVIEW) and state != "revisado":
                        write_edit(conn, pid, REVIEW, None, "HERMES")
                    summary["cambios_financieros"] += before["campos"] != after["campos"]
                    summary["cambios_financiacion"] += before["total"] != after["total"]
                    for label, field in after["campos"].items():
                        summary["nuevos_importes"] += (field["importe"] is not None
                            and before["campos"][label]["importe"] is None)
                    for alert in after["alertas"]:
                        key = "importes_invalidos" if "no interpretable" in alert else "contradicciones_financieras"
                        if "corrección manual" in alert:
                            key = "conflictos_manuales"
                        summary[key] += 1
                        summary["advertencias"].append(f"HERMES {row['codigo_hermes']} · {alert}")
                results = [present_details(row, details.get(row["id"], {}))["institucional"]
                           for row in conn.execute("SELECT * FROM projects").fetchall()]
                summary["ambas_no_determinadas"] = sum(
                    item["modalidad"] == item["regalias"] == "No determinada" for item in results)
                for field in ("modalidad", "regalias"):
                    summary[field] = dict(Counter(item[field] for item in results))
            if dry_run:
                conn.rollback()
            else:
                conn.commit()
                if not IS_POSTGRES:
                    try:
                        export_dashboard_json(conn)
                        if not existing_only:
                            export_ml_dataset(conn)
                    except OSError as exc:
                        summary["advertencias"].append(f"El catálogo se guardó; la exportación local falló: {exc}.")
        except Exception:
            conn.rollback()
            raise

    return summary


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Actualiza la base de proyectos desde el reporte Excel oficial."
    )
    parser.add_argument(
        "excel_file",
        nargs=None,
        type=Path,
        help="Ruta del Excel a procesar.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Calcula el resumen sin guardar cambios en la base.",
    )
    parser.add_argument("--solo-existentes", action="store_true", help="Añade evidencia al catálogo actual sin dar altas.")
    for role in ("productos",):
        parser.add_argument("--" + role.replace("_", "-"), type=Path, action="append", default=[])
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    excel_file = args.excel_file.resolve()
    if not excel_file.exists():
        raise FileNotFoundError(f"No existe el archivo: {excel_file}")

    uploads = [("gru", excel_file, excel_file.name)]
    for role in ("productos",):
        uploads.extend((role, path, path.name) for path in getattr(args, role))
    projects = load_source_batch(uploads, existing_only=args.solo_existentes)
    summary = sync_projects(projects, dry_run=args.dry_run)
    summary["archivo_procesado"] = str(excel_file)

    if not args.dry_run and not args.solo_existentes:
        SUMMARY_FILE.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
