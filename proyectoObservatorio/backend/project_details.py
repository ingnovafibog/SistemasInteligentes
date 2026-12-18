"""Datos complementarios y correcciones por proyecto, compartidos por API e importador."""
import json
from backend.finance import financial_info
from backend.institutional import institutional_details
import re
import unicodedata
from datetime import datetime, timezone


def name_key(value):
    value = unicodedata.normalize("NFKD", str(value).casefold())
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in value if not unicodedata.combining(c))))


def unique_names(values):
    names = {}
    for value in values:
        value = " ".join(value.split())
        if key := name_key(value):
            names.setdefault(key, value)
    return list(names.values())


EMPTY_GROUPS = {"no", "ninguno", "sin grupo", "sin seleccion de grupo para el aval",
                "sin grupo de investigacion", "no aplica", "n a", "sin informacion"}


def group_names(value):
    parts = re.split(r"\s*[;|\r\n]\s*|\s+y\s+(?=grupo\b)", value or "", flags=re.I)
    return unique_names(v for v in parts if name_key(v) not in EMPTY_GROUPS)


def canonical_groups(values, aliases):
    return unique_names(aliases.get(name_key(g), g) for value in values for g in group_names(value))


def lock_catalog(conn, is_postgres):
    if is_postgres:
        conn.execute("LOCK TABLE projects IN SHARE ROW EXCLUSIVE MODE")
    else:
        conn.execute("BEGIN IMMEDIATE")


def ensure_details_schema(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS project_source_history (
            project_id INTEGER NOT NULL REFERENCES projects(id),
            source_key TEXT NOT NULL, digest TEXT NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY (project_id, source_key, digest)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS project_sources (
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            source_key TEXT NOT NULL,
            payload TEXT NOT NULL,
            PRIMARY KEY (project_id, source_key)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS project_edits (
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            field TEXT NOT NULL,
            payload TEXT NOT NULL,
            PRIMARY KEY (project_id, field)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS project_edit_history (
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            field TEXT NOT NULL,
            previous_payload TEXT,
            payload TEXT NOT NULL,
            changed_at TEXT NOT NULL,
            actor TEXT NOT NULL
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS research_group_aliases (
            alias_key TEXT PRIMARY KEY,
            canonical_name TEXT NOT NULL,
            changed_at TEXT NOT NULL,
            actor TEXT NOT NULL
        )
    """)


def rename_research_group(conn, old_name, new_name, actor):
    old_key = name_key(old_name)
    new_name = " ".join(new_name.split())
    now = datetime.now(timezone.utc).isoformat()
    aliases = conn.execute("SELECT alias_key, canonical_name FROM research_group_aliases").fetchall()
    affected = {old_key, name_key(new_name)}
    for row in aliases:
        if name_key(row["canonical_name"]) == old_key:
            affected.add(row["alias_key"])
    for key in affected:
        conn.execute("""
            INSERT INTO research_group_aliases (alias_key, canonical_name, changed_at, actor)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (alias_key) DO UPDATE SET canonical_name = excluded.canonical_name,
                changed_at = excluded.changed_at, actor = excluded.actor
        """, (key, new_name, now, actor))


def write_edit(conn, project_id, field, value, actor):
    payload = json.dumps(value, ensure_ascii=False)
    previous = conn.execute(
        "SELECT payload FROM project_edits WHERE project_id = ? AND field = ?", (project_id, field)
    ).fetchone()
    if previous and previous["payload"] == payload:
        return
    conn.execute("""
        INSERT INTO project_edits (project_id, field, payload) VALUES (?, ?, ?)
        ON CONFLICT (project_id, field) DO UPDATE SET payload = excluded.payload
    """, (project_id, field, payload))
    conn.execute("""
        INSERT INTO project_edit_history (project_id, field, previous_payload, payload, changed_at, actor)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (project_id, field, previous["payload"] if previous else None, payload,
          datetime.now(timezone.utc).isoformat(), actor))


def director_display_name(value):
    """Format the name as written by the source, preserving its accents."""
    words = unicodedata.normalize("NFC", value).split()
    particles = {"de", "del", "la", "las", "los", "y"}
    return " ".join(
        word.lower() if index and word.casefold() in particles else word.title()
        for index, word in enumerate(words)
    )


def current_sources(sources, field):
    for role in ("gru", "productos"):
        matched = [s for s in sources if s["fuente"] == role and s.get(field)]
        if matched:
            return matched
    return sources


def director_entries(sources):
    for source in current_sources(sources, "directores"):
        entries = source.get("director_entries")
        if entries:
            yield from entries
        else:
            for name in source.get("directores", []):
                yield {"name": name, "key": ""}


def director_directory(data):
    # Sin identificador solo se normaliza la etiqueta de búsqueda.
    # No se asigna a una persona por la mera coincidencia de nombre.
    preferred, identities = {}, {}
    for details in data.values():
        for entry in director_entries(details["sources"]):
            key = entry["key"]
            if not key:
                continue
            spelling = director_display_name(entry["name"])
            current = preferred.get(key, "")
            if not current or sum(not c.isascii() for c in spelling) > sum(not c.isascii() for c in current):
                preferred[key] = spelling
    for key, name in preferred.items():
        identities.setdefault(name_key(name), []).append(key)
    for keys in identities.values():
        if len(keys) > 1:
            for number, key in enumerate(sorted(keys), 1):
                preferred[key] += f" · {number}"
    return preferred


def director_names(sources, preferred):
    return unique_names(preferred.get(entry["key"], director_display_name(entry["name"]))
                        for entry in director_entries(sources))


def read_details(conn):
    data = {}
    for row in conn.execute("SELECT * FROM project_sources ORDER BY source_key").fetchall():
        data.setdefault(row["project_id"], {}).setdefault("sources", []).append(json.loads(row["payload"]))
    preferred_directors = director_directory(data)
    for details in data.values():
        details["director_names"] = preferred_directors
    for row in conn.execute("SELECT * FROM project_edits").fetchall():
        data.setdefault(row["project_id"], {})[row["field"]] = json.loads(row["payload"])
    aliases = {row["alias_key"]: row["canonical_name"] for row in conn.execute(
        "SELECT alias_key, canonical_name FROM research_group_aliases"
    ).fetchall()}
    # Una etiqueta canónica para cada grupo en todo el catálogo.
    for row in conn.execute("SELECT id, grupo_de_investigacion FROM projects").fetchall():
        detail = data.setdefault(row["id"], {})
        detail["group_aliases"] = aliases
        values = [row["grupo_de_investigacion"], *(g for source in detail.get("sources", [])
                  for g in source["grupos"])]
        for label in canonical_groups(values, {}):
            aliases.setdefault(name_key(label), label)
    return data


def catalog_types(values):
    keys = [name_key(value) for value in values if value]
    rules = (
        ("Convocatoria Interna", lambda key: key == "interna" or "convocatoria interna" in key),
        ("Convocatoria Externa", lambda key: key == "externa" or "convocatoria externa" in key),
        ("Regalías", lambda key: any(word.startswith("regalia") for word in key.split())),
        ("Jornada Docente", lambda key: "jornada docente" in key),
    )
    return [label for label, matches in rules if any(matches(key) for key in keys)]


def present_details(row, details):
    sources = details.get("sources", [])
    groups = details.get("grupos")
    if groups is None:
        groups = [row["grupo_de_investigacion"], *(g for source in sources for g in source["grupos"])]
    groups = canonical_groups(groups, details.get("group_aliases", {}))
    directors = details.get("directores")
    if directors is None:
        directors = director_names(sources, details.get("director_names", {}))
    financing = {}
    complements = {}
    for source in sources:
        for field, values in {**source.get("identificadores", {}), **source.get("complementos", {})}.items():
            current = complements.setdefault(field, [])
            current.extend(value for value in values if value not in current)
        for field, values in source["financiacion"].items():
            current = financing.setdefault(field, [])
            current.extend(value for value in values if value not in current)
    types = {tag for source in sources for tag in source["tipos"]}
    original_types = {tag for source in sources for tag in source.get("tipos_originales", [])}
    types = types or original_types
    if not types and row["tipo_proyecto"]:
        types.add(row["tipo_proyecto"])
    modalities = {tag for source in sources for tag in source["modalidades"]}
    institution = institutional_details(sources, row["tipo_proyecto"], details)
    return {
        "institucional": institution,
        "grupos": groups,
        "grupo_de_investigacion": " ; ".join(groups),
        "directores": directors,
        "tipos_proyecto": sorted(types),
        "tipos_originales": sorted(original_types),
        "modalidades": sorted(modalities),
        "tipos_catalogo": catalog_types([*types, *original_types, *modalities, row["tipo_proyecto"]]),
        "financiacion": financing,
        "finanzas": financial_info(sources, details, row["estado"]),
        "datos_complementarios": complements,
        "fuentes": [{"archivo": s["archivo"], "tipo": s["fuente"], "filas": s["filas"]} for s in sources],
        "categorias_manuales": details.get("categorias"),
        "clasificacion_automatica": details.get("clasificacion_automatica"),
    }
