from __future__ import annotations

import json
import os
import secrets
import sqlite3
import tempfile
from pathlib import Path
from typing import Any
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from backend.finance import (COLUMNS, CURRENCY, COMPONENTS, EXECUTED, REVIEW, money,
                             financial_info, review_signature, review_status)
from backend.project_details import (
    ensure_details_schema, lock_catalog, name_key, present_details, read_details,
    rename_research_group, unique_names, write_edit, canonical_groups, director_display_name, group_names,
)

from backend.database import (
    IS_POSTGRES,
    ensure_database_schema,
    get_connection,
    is_integrity_error,
    table_columns,
)


BASE_DIR = Path(__file__).resolve().parents[1]
DB_FILE = BASE_DIR / "data" / "processed" / "proyectos.db"
CATEGORIES_FILE = BASE_DIR / "data" / "dashboard" / "categorias.json"
UPLOAD_DIR = BASE_DIR / "data" / "processed" / "uploads"

app = FastAPI(title="Observatorio UNAL API")

# Las credenciales se configuran por variables de entorno al desplegar. Los
# valores por defecto solo facilitan la ejecución local y deben reemplazarse.
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"] if IS_POSTGRES else os.getenv("ADMIN_PASSWORD", "admin123")
SESSION_SECRET = os.getenv("SESSION_SECRET") or secrets.token_urlsafe(48)

app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET,
    same_site="lax",
    https_only=os.getenv("COOKIE_SECURE", "false").lower() == "true",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def initialize_database() -> None:
    # PostgreSQL solo se alimenta por la importación explícita de HERMES.
    if not IS_POSTGRES:
        DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    with get_conn():
        pass


class ProjectIn(BaseModel):
    codigo_hermes: str | None = None
    nombre: str = Field(min_length=1)
    objetivo: str = Field(min_length=1)
    departamento: str = Field(min_length=1)
    facultad: str | None = None
    grupo_de_investigacion: str | None = None
    año_inicio: int
    año_fin: int | None = None
    estado: str = Field(min_length=1)
    ods_principal: str | None = None
    proteccion_producto: str | None = None
    macrocategoria_id: str = Field(min_length=1)
    macrocategoria: str = Field(min_length=1)
    subcategoria_id: str = Field(min_length=1)
    subcategoria: str = Field(min_length=1)
    palabras_clave: list[str] = Field(default_factory=list)
    productos_propuestos: list[str] = Field(default_factory=list)
    productos_logrados: list[str] = Field(default_factory=list)
    productos_esperados: list[str] = Field(default_factory=list)


class ProjectClassificationIn(BaseModel):
    macrocategoria_id: str = Field(min_length=1)
    subcategoria_id: str = Field(min_length=1)


class LoginIn(BaseModel):
    username: str = Field(min_length=1)
    password: str = Field(min_length=1)


def current_user(request: Request) -> dict[str, str] | None:
    user = request.session.get("user")
    if not isinstance(user, dict) or user.get("role") != "admin":
        return None
    return {"username": str(user.get("username", "")), "role": user["role"]}


def require_admin(request: Request) -> None:
    if not current_user(request):
        raise HTTPException(status_code=401, detail="Inicia sesión como administrador para realizar esta acción.")


def get_conn():
    conn = get_connection(DB_FILE)
    ensure_classification_columns(conn)
    return conn


def ensure_classification_columns(conn) -> None:
    ensure_database_schema(conn)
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


def clean_optional(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value if value and value != "—" else None


def project_text(project: ProjectIn) -> str:
    parts = [
        project.nombre,
        project.objetivo,
        project.ods_principal or "",
        project.proteccion_producto or "",
        " ".join(project.palabras_clave),
    ]
    return " ".join(part.strip() for part in parts if part and part.strip())


def get_category_labels(macro_id: str, sub_id: str) -> tuple[str, str]:
    categories = json.loads(CATEGORIES_FILE.read_text(encoding="utf-8"))
    macro = next(
        (item for item in categories.get("macrocategorias", []) if item.get("id") == macro_id),
        None,
    )
    if not macro:
        raise HTTPException(status_code=400, detail="Macrocategoría no válida.")

    sub = next(
        (item for item in macro.get("subcategorias", []) if item.get("id") == sub_id),
        None,
    )
    if not sub:
        raise HTTPException(status_code=400, detail="Subcategoría no válida.")

    return macro["nombre"], sub["nombre"]


def row_to_project(
    row: sqlite3.Row,
    products: dict[str, list[str]] | None = None,
    keywords: list[str] | None = None,
    details: dict | None = None,
) -> dict[str, Any]:
    products = products or {}
    proposed = products.get("propuesto", [])
    achieved = products.get("logrado", [])
    legacy = products.get("esperado", [])
    combined = sorted(set(proposed + achieved + legacy))
    return {
        "id": row["id"],
        "codigo_hermes": row["codigo_hermes"] or "",
        "nombre": row["nombre"],
        "objetivo": row["objetivo"] or "",
        "departamento": row["departamento"] or "",
        "facultad": row["facultad"] or "",
        "año_inicio": row["año_inicio"],
        "año_fin": row["año_fin"],
        "estado": row["estado"] or "",
        "ods_principal": row["ods_principal"] or "",
        "proteccion_producto": row["proteccion_producto"] or "",
        "grupo_de_investigacion": row["grupo_de_investigacion"] or "",
        "macrocategoria_id": row["macrocategoria_id"] or "M00",
        "macrocategoria": row["macrocategoria"] or "Sin asignar",
        "subcategoria_id": row["subcategoria_id"] or "M00-S00",
        "subcategoria": row["subcategoria"] or "Sin asignar",
        "clasificacion_origen": row["clasificacion_origen"] or "sin_asignar",
        "clasificacion_confianza": row["clasificacion_confianza"],
        "clasificacion_revisada": bool(row["clasificacion_revisada"]),
        "clasificacion_actualizada_en": row["clasificacion_actualizada_en"],
        "palabras_clave": keywords or [],
        "productos_propuestos": proposed,
        "productos_logrados": achieved,
        "productos_esperados": combined,
        **present_details(row, details or {}),
    }


def fetch_products(conn: sqlite3.Connection) -> dict[int, dict[str, list[str]]]:
    products: dict[int, dict[str, list[str]]] = {}
    rows = conn.execute(
        "SELECT project_id, tipo, producto FROM project_products ORDER BY producto"
    ).fetchall()
    for row in rows:
        project_products = products.setdefault(row["project_id"], {})
        product_type = row["tipo"] or "esperado"
        project_products.setdefault(product_type, []).append(row["producto"])
    return products


def fetch_keywords(conn: sqlite3.Connection) -> dict[int, list[str]]:
    keywords: dict[int, list[str]] = {}
    rows = conn.execute(
        "SELECT project_id, palabra FROM project_keywords ORDER BY palabra"
    ).fetchall()
    for row in rows:
        keywords.setdefault(row["project_id"], []).append(row["palabra"])
    return keywords


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/auth/me")
def get_current_user(request: Request) -> dict[str, Any]:
    return {"user": current_user(request)}


@app.post("/api/auth/login")
def login(credentials: LoginIn, request: Request) -> dict[str, dict[str, str]]:
    username = credentials.username.strip()
    role: str | None = None
    if secrets.compare_digest(username, ADMIN_USERNAME) and secrets.compare_digest(credentials.password, ADMIN_PASSWORD):
        role = "admin"
    if not role:
        raise HTTPException(status_code=401, detail="Credenciales de administrador incorrectas.")

    user = {"username": username, "role": role}
    request.session["user"] = user
    return {"user": user}


@app.post("/api/auth/logout")
def logout(request: Request) -> Response:
    request.session.clear()
    return Response(status_code=204)


@app.get("/api/categories")
def get_categories() -> Any:
    return json.loads(CATEGORIES_FILE.read_text(encoding="utf-8"))


@app.get("/api/projects")
def get_projects() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM projects ORDER BY id").fetchall()
        products = fetch_products(conn)
        keywords = fetch_keywords(conn)
        details = read_details(conn)
    return [
        row_to_project(row, products.get(row["id"], {}), keywords.get(row["id"], []), details.get(row["id"]))
        for row in rows
    ]


@app.post("/api/projects", status_code=201, dependencies=[Depends(require_admin)])
def create_project(project: ProjectIn) -> dict[str, Any]:
    from scripts.project_sources import hermes

    codigo = hermes(project.codigo_hermes) or clean_optional(project.codigo_hermes)

    with get_conn() as conn:
        lock_catalog(conn, IS_POSTGRES)
        next_id = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM projects").fetchone()[0]
        try:
            conn.execute(
                """
                INSERT INTO projects (
                  id, codigo_hermes, nombre, objetivo, resumen, departamento,
                  facultad, grupo_de_investigacion, estado, ods_principal, area_ocde, tipo_proyecto,
                  proteccion_producto, año_inicio, año_fin, macrocategoria_id, macrocategoria,
                  subcategoria_id, subcategoria, clasificacion_origen,
                  clasificacion_confianza, clasificacion_revisada,
                  clasificacion_actualizada_en, texto_ml
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    next_id,
                    codigo,
                    project.nombre.strip(),
                    project.objetivo.strip(),
                    "",
                    project.departamento.strip(),
                    clean_optional(project.facultad) or "Ingeniería",
                    clean_optional(project.grupo_de_investigacion) or "",
                    project.estado.strip(),
                    clean_optional(project.ods_principal) or "",
                    "",
                    "Registro manual",
                    clean_optional(project.proteccion_producto) or "",
                    project.año_inicio,
                    project.año_fin,
                    project.macrocategoria_id.strip(),
                    project.macrocategoria.strip(),
                    project.subcategoria_id.strip(),
                    project.subcategoria.strip(),
                    "manual",
                    1.0,
                    1,
                    datetime.now(timezone.utc).isoformat(),
                    project_text(project),
                ),
            )
        except Exception as exc:
            if is_integrity_error(exc):
                conn.rollback()
                raise HTTPException(
                    status_code=409,
                    detail="Ya existe un proyecto con ese código HERMES.",
                ) from exc
            raise

        proposed_products = project.productos_propuestos or project.productos_esperados
        for product in proposed_products:
            product = product.strip()
            if product:
                conn.execute(
                    "INSERT INTO project_products (project_id, tipo, producto) VALUES (?, ?, ?)",
                    (next_id, "propuesto", product),
                )
        for product in project.productos_logrados:
            product = product.strip()
            if product:
                conn.execute(
                    "INSERT INTO project_products (project_id, tipo, producto) VALUES (?, ?, ?)",
                    (next_id, "logrado", product),
                )
        for keyword in project.palabras_clave:
            keyword = keyword.strip()
            if keyword:
                conn.execute(
                    "INSERT INTO project_keywords (project_id, palabra) VALUES (?, ?)",
                    (next_id, keyword),
                )

        conn.commit()
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (next_id,)).fetchone()
        products = fetch_products(conn).get(next_id, {})
        keywords = [
            row["palabra"]
            for row in conn.execute(
                "SELECT palabra FROM project_keywords WHERE project_id = ? ORDER BY palabra",
                (next_id,),
            )
        ]

    return row_to_project(row, products, keywords)


class CatalogEdit(BaseModel):
    sin_ejecucion_disponible: bool = False
    importes: dict[str, str | None] | None = None
    modalidad: str | None = None
    regalias: str | None = None
    grupos: list[str] | None = None
    directores: list[str] | None = None
    categorias: list[ProjectClassificationIn] | None = None


class GroupRename(BaseModel):
    anterior: str
    nombre: str


@app.get("/api/execution-reviews", dependencies=[Depends(require_admin)])
def execution_reviews():
    with get_conn() as conn:
        details = read_details(conn)
        reviews = {}
        for row in conn.execute("SELECT id, codigo_hermes, estado FROM projects").fetchall():
            data = details.get(row["id"], {})
            sources = data.get("sources", [])
            info = financial_info(sources, data, row["estado"])
            status = review_status(info, data)
            if not status:
                continue
            end = next((s["fecha_finalizacion"] for role in ("gru", "productos")
                        for s in sources if s["fuente"] == role and s.get("fecha_finalizacion")), None)
            funded = info["interna"] is not None or info["externa"] is not None
            code = row["codigo_hermes"]
            reviews[code or f"id-{row['id']}"] = dict(id=row["id"], estado=status,
                fecha=end, financiado=funded, importe=info["ejecutado"])
    return sorted(reviews.values(), key=lambda r: (not r["financiado"], r["fecha"] or "9999", r["id"]))


@app.get("/api/projects/{project_id}/finance", dependencies=[Depends(require_admin)])
def finance_evidence(project_id: int):
    with get_conn() as conn:
        evidence = []
        for row in conn.execute("SELECT payload FROM project_sources WHERE project_id = ?", (project_id,)):
            source = json.loads(row["payload"])
            if source["fuente"] in ("gru", "productos"):
                evidence.append({"archivo": source["archivo"], "valores": source.get("importes_originales", {}),
                                 "conservados": source.get("conservados", {})})
        history = [dict(row) for row in conn.execute(
            "SELECT field, payload, changed_at, actor FROM project_edit_history "
            "WHERE project_id = ? AND (field LIKE 'finanza:%' OR field = ?) ORDER BY changed_at DESC", (project_id, REVIEW))]
    return {"formula": COMPONENTS, "fuentes": evidence, "historial": history}


@app.patch("/api/projects/{project_id}/catalog", dependencies=[Depends(require_admin)])
def edit_catalog(project_id: int, edit: CatalogEdit, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        lock_catalog(conn, IS_POSTGRES)
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Proyecto no encontrado.")
        actor = current_user(request)["username"]
        from backend.institutional import MODES, ROYALTIES
        for field, options in (("modalidad", MODES), ("regalias", ROYALTIES)):
            value = getattr(edit, field)
            if value is not None:
                if value and value not in options:
                    raise HTTPException(status_code=422, detail=f"Valor inválido para {field}.")
                write_edit(conn, project_id, field, value or None, actor)
        for label, raw in (edit.importes or {}).items():
            if label not in COLUMNS.values():
                raise HTTPException(status_code=422, detail="Rubro financiero desconocido.")
            amount = money(raw, CURRENCY) if raw is not None else None
            if raw is not None and (not amount or amount["moneda"] != CURRENCY or len(amount["importe"]) > 32):
                raise HTTPException(status_code=422, detail=f"Revisa el importe de {label} en {CURRENCY}.")
            write_edit(conn, project_id, "finanza:" + label, amount["importe"] if amount else None, actor)
        if edit.sin_ejecucion_disponible or edit.importes:
            data = read_details(conn).get(project_id, {})
            info = financial_info(data.get("sources", []), data, row["estado"])
            if edit.sin_ejecucion_disponible:
                if review_status(info, data) not in ("pendiente", "revisado"):
                    raise HTTPException(status_code=409, detail="El proyecto ya no está pendiente de ejecución.")
                write_edit(conn, project_id, REVIEW, review_signature(info), actor)
            elif data.get(REVIEW) and review_status(info, data) != "revisado":
                write_edit(conn, project_id, REVIEW, None, actor)
        if edit.grupos is not None:
            write_edit(conn, project_id, "grupos", canonical_groups(edit.grupos, {}), actor)
        if edit.directores is not None:
            if any("@" in v or any(c.isdigit() for c in v.split(" · ")[0]) for v in edit.directores):
                raise HTTPException(status_code=422, detail="Utiliza solo nombres, sin correos ni documentos.")
            names = unique_names(director_display_name(v) for v in edit.directores)
            write_edit(conn, project_id, "directores", names, actor)
        if edit.categorias is not None:
            categories = []
            seen = set()
            for item in edit.categorias:
                macro_id, sub_id = item.macrocategoria_id.strip(), item.subcategoria_id.strip()
                macro, sub = get_category_labels(macro_id, sub_id)
                if (macro_id, sub_id) in seen:
                    continue
                seen.add((macro_id, sub_id))
                categories.append(dict(macrocategoria_id=macro_id, macrocategoria=macro,
                                       subcategoria_id=sub_id, subcategoria=sub))
            if row["clasificacion_origen"] == "modelo_ml":
                write_edit(conn, project_id, "clasificacion_automatica", {
                    key: row[key] for key in ("macrocategoria_id", "macrocategoria", "subcategoria_id",
                                              "subcategoria", "clasificacion_confianza")
                }, actor)
            write_edit(conn, project_id, "categorias", categories, actor)
            primary = categories[0] if categories else dict(
                macrocategoria_id="M00", macrocategoria="Sin asignar",
                subcategoria_id="M00-S00", subcategoria="Sin asignar"
            )
            conn.execute("""
                UPDATE projects SET macrocategoria_id = ?, macrocategoria = ?,
                  subcategoria_id = ?, subcategoria = ?, clasificacion_origen = 'manual',
                  clasificacion_confianza = 1.0, clasificacion_revisada = 1,
                  clasificacion_actualizada_en = ? WHERE id = ?
            """, (*primary.values(), datetime.now(timezone.utc).isoformat(), project_id))
        conn.commit()
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        return row_to_project(row, fetch_products(conn).get(project_id), fetch_keywords(conn).get(project_id),
                              read_details(conn).get(project_id))


@app.patch("/api/projects/{project_id}/classification", dependencies=[Depends(require_admin)])
def update_project_classification(project_id: int, classification: ProjectClassificationIn, request: Request):
    return edit_catalog(project_id, CatalogEdit(categorias=[classification]), request)


@app.patch("/api/research-groups", dependencies=[Depends(require_admin)])
def rename_group(edit: GroupRename, request: Request):
    if len(group_names(edit.anterior)) != 1 or len(group_names(edit.nombre)) != 1:
        raise HTTPException(status_code=400, detail="Indica el grupo y el nombre de destino.")
    updated = 0
    with get_conn() as conn:
        lock_catalog(conn, IS_POSTGRES)
        details = read_details(conn)
        for row in conn.execute("SELECT * FROM projects").fetchall():
            groups = present_details(row, details.get(row["id"], {}))["grupos"]
            if any(name_key(group) == name_key(edit.anterior) for group in groups):
                updated += 1
        if not updated:
            raise HTTPException(status_code=404, detail="Grupo no encontrado.")
        rename_research_group(conn, edit.anterior, edit.nombre, current_user(request)["username"])
        conn.commit()
    return {"proyectos_actualizados": updated}


@app.post("/api/projects/import-excel", dependencies=[Depends(require_admin)])
async def import_projects_excel(
    dry_run: bool = Query(default=True),
    gru_file: UploadFile | None = File(None),
    products_file: UploadFile | None = File(None),
) -> dict[str, Any]:
    uploads = [(role, upload) for role, upload in
               (("gru", gru_file), ("productos", products_file)) if upload is not None]
    if not uploads:
        raise HTTPException(status_code=400, detail="Selecciona al menos un reporte.")
    if len({(role, upload.filename) for role, upload in uploads}) != len(uploads):
        raise HTTPException(status_code=400, detail="Hay archivos con el mismo nombre en una fuente.")
    for label, upload in uploads:
        filename = upload.filename or ""
        if not filename.lower().endswith((".xlsx", ".xls")):
            raise HTTPException(
                status_code=400,
                detail=f"Debes subir un archivo Excel válido para {label}.",
            )

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    temp_paths: list[Path] = []
    reports = []

    try:
        for label, upload in uploads:
            contents = await upload.read()
            if not contents:
                raise HTTPException(status_code=400, detail=f"El archivo {label} está vacío.")

            suffix = Path(upload.filename or "").suffix or ".xlsx"
            with tempfile.NamedTemporaryFile(
                suffix=suffix,
                dir=UPLOAD_DIR,
                delete=False,
            ) as temp_file:
                temp_file.write(contents)
                temp_paths.append(Path(temp_file.name))
                reports.append((label, temp_paths[-1], upload.filename))

        from scripts.update_from_excel import load_source_batch, sync_projects

        projects = await run_in_threadpool(load_source_batch, reports)
        summary = await run_in_threadpool(sync_projects, projects, dry_run=dry_run)
        summary["archivo_gru"] = gru_file.filename if gru_file else None
        summary["archivo_productos"] = products_file.filename if products_file else None
        summary["archivos"] = [filename for _, _, filename in reports]
        if not dry_run:
            summary["projects"] = await run_in_threadpool(get_projects)

        return summary
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"No se pudo procesar el Excel: {exc}",
        ) from exc
    finally:
        for temp_path in temp_paths:
            if temp_path.exists():
                temp_path.unlink()


@app.get("/")
def index() -> FileResponse:
    return FileResponse(BASE_DIR / "index.html")


app.mount("/css", StaticFiles(directory=BASE_DIR / "css"), name="css")
app.mount("/js", StaticFiles(directory=BASE_DIR / "js"), name="js")
