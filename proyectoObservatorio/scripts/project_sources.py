"""Normaliza reportes institucionales y conserva evidencia por código HERMES."""
import re
from hashlib import sha256
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pandas as pd

from backend.institutional import FIELDS

from backend.project_details import group_names, name_key, unique_names

from backend.finance import money, record_amounts


def header(value):
    key = name_key(value).replace(" ", "_")
    if key == "total_recursos_financiadores_externos":
        return "total_recursos_financiadoras_externas"
    return key


def clean(value):
    return "" if pd.isna(value) else str(value).strip()


def hermes(value):
    value = clean(value)
    return str(int(value.split(".")[0])) if re.fullmatch(r"[0-9]+(?:\.0+)?", value) else ""


def read_frame(path, filename):
    filename = Path(filename).name
    raw = pd.read_excel(path, header=None, dtype=object, keep_default_na=False)
    header_index = next((i for i, row in enumerate(raw.values[:15])
                         if {"codigo_hermes", "id_proyecto"} & {header(v) for v in row if not pd.isna(v)}), None)
    if header_index is None:
        raise ValueError(f"{filename}: se requiere una columna Código HERMES o ID Proyecto.")
    cols = [header(v) if not pd.isna(v) else "" for v in raw.values[header_index]]
    if not {"nombre_proyecto", "titulo_proyecto", "nombre_del_proyecto", "titulo"} & set(cols):
        raise ValueError(f"{filename}: se requiere un título de proyecto.")
    frame = raw.iloc[header_index + 1:].copy()
    frame.columns = cols
    return frame.fillna("")


PRODUCT_FIELDS = (
    "tipo_de_producto_propuesto", "cantidad_de_producto", "cumplio_con_la_entrega_del_producto",
    "tipo_de_producto_logrado", "nombre_de_producto_logrado", "subtipo_de_producto",
    "enlace_o_link_del_producto", "fecha_de_entrega_del_producto_o_publicacion",
    "es_suceptible_de_proteccion_producto", "lugar_de_deposito_del_producto",
    "objetivo_de_desarrollo_sostenible_producto", "area_ocde_productos",
)


DIRECTOR_FIELDS = (
    "director_a", "investigador_director_a", "investigador_director", "investigadora_directora",
    "nombre_del_director_del_proyecto", "nombre_del_director", "nombre_director_a",
    "director_del_proyecto", "director_a_del_proyecto", "director", "directora",
    "investigador_principal", "docente_investigador_principal",
)


def add_director(item, pick):
    name = pick(*DIRECTOR_FIELDS)
    if not name or not any(c.isalpha() for c in name) or "@" in name or re.search(r"\d{5,}", name):
        return
    identifier = pick("identificacion_director_a", "identificacion_investigador_director_a",
                      "identificacion_director", "identificacion_del_director",
                      "identificacion_investigador_principal")
    identifier = re.sub(r"\.0$", "", identifier)
    fingerprint = sha256(identifier.encode()).hexdigest() if identifier.isdigit() and int(identifier) else ""
    entry = {"name": name, "key": fingerprint}
    if entry not in item.setdefault("director_entries", []):
        item["director_entries"].append(entry)
        item["directores"].append(name)


def read_source(frame, source, filename, primary):
    filename = Path(filename).name
    cols = frame.columns
    projects = {}
    warnings = defaultdict(int)
    for index, row in zip(frame.index, frame.values):
        line = int(index) + 1
        fields = dict(zip(cols, row))
        def pick(*keys):
            return next((clean(fields[k]) for k in keys if k in fields and clean(fields[k])), "")
        code = hermes(pick("codigo_hermes", "id_proyecto"))
        title = pick("nombre_proyecto", "titulo_proyecto", "nombre_del_proyecto", "titulo")
        if not code:
            warnings["filas_sin_codigo"] += bool(title)
            continue
        item = projects.setdefault(code, {
            "archivo": filename, "fuente": source, "filas": [], "titulos": [], "tipos": [],
            "modalidades": [], "directores": [], "grupos": [], "financiacion": {},
            "productos_propuestos": [], "productos_logrados": [],
            "identificadores": {}, "complementos": {}, "tipos_originales": [],

        })
        item["filas"].append(line)
        original = {key: pick(key) for key in FIELDS}
        if original not in item.setdefault("originales", []):
            item["originales"].append(original)
        if source == "productos":
            product = {key: pick(key) for key in PRODUCT_FIELDS}
            if any(product.values()) and product not in item.setdefault("productos", []):
                item["productos"].append(product)
            item["productos_propuestos"].append(pick("tipo_de_producto_propuesto", "tipo_producto_propuesto", "producto_propuesto", "productos_propuestos"))
            item["productos_logrados"].append(pick("nombre_de_producto_logrado", "nombre_producto_logrado", "tipo_de_producto_logrado", "tipo_producto_logrado"))
            protection = pick("es_suceptible_de_proteccion_producto", "es_susceptible_de_proteccion_producto")
            if protection:
                values = item["complementos"].setdefault("Protección de productos", [])
                if protection not in values:
                    values.append(protection)
        if title and title not in item["titulos"]:
            item["titulos"].append(title)
        currency = pick("moneda", "codigo_moneda").upper() or None
        currency = {"PESOS COLOMBIANOS": "COP", "DÓLARES ESTADOUNIDENSES": "USD",
                    "EUROS": "EUR"}.get(currency, currency)
        record_amounts(item, fields, line, currency)
        end = fields.get("fecha_de_cambio_de_estado_a_finalizado")
        if end and not item.get("fecha_finalizacion"):
            date = pd.to_datetime(end, errors="coerce", dayfirst=True) if isinstance(end, str) else pd.to_datetime(end, errors="coerce")
            if pd.notna(date):
                item["fecha_finalizacion"] = date.date().isoformat()
        general = primary.get(code) if source == "productos" else None
        if general and len(item["filas"]) > 1:
            continue
        raw_type = pick("tipo", "tipo_proyecto")
        if raw_type and not general:
            item["tipos_originales"].append(raw_type)
        if not general or not general["directores"]:
            add_director(item, pick)
        item["grupos"].extend(group_names(pick("nombre_grupo_de_investigacion", "grupo_de_investigacion",
                                               "grupo_investigacion", "nombre_del_grupo_de_investigacion")))
        for label, keys in {
            "QUIPU": ("codigo_quipu",), "BPIN": ("codigo_bpin",), "SIGP": ("codigo_sigp_actei",),
        }.items():
            if identifier := pick(*keys):
                values = item["identificadores"].setdefault(label, [])
                if identifier not in values:
                    values.append(identifier)
        for label, column in {
            "Entidad ejecutora": "entidad_ejecutora", "Entidad financiadora": "entidad_financiadora",
            "Entidad participante": "entidad_participante", "OCAD": "ocad_que_aprueba",
            "Acuerdo OCAD": "numero_de_acuerdo_ocad", "Convocatoria": "convocatoria",
            "Protección de productos": "es_suceptible_de_proteccion_producto",
        }.items():
            if value := pick(column):
                values = item["complementos"].setdefault(label, [])
                if value not in values:
                    values.append(value)
    for item in projects.values():
        for field in ("grupos", "directores", "productos_propuestos", "productos_logrados"):
            item[field] = unique_names(item[field])
        for field in ("tipos", "tipos_originales", "modalidades"):
            item[field] = sorted(set(item[field]))
    return projects, dict(warnings)
