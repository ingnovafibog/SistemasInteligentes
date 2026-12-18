"""Financiación y ejecución de HERMES. Los decimales se serializan sin pérdida."""
import re
from decimal import Decimal, localcontext

CURRENCY = "COP"
COLUMNS = {
    "total_recursos_internos": "Recursos internos",
    "total_recursos_financiadoras_externas": "Recursos externos",
    "valor_personal_un": "Valor personal UN",
    "valor_contrapartida_un": "Contrapartida UN",
    "valor_ejecutado": "Valor ejecutado",
    "total_recursos_especie_financiadoras_externas": "Recursos externos en especie",
    "valor_prorrogas_personal_un": "Valor prórrogas personal UN",
    "adicion_presupuestal": "Adición presupuestal",
}
COMPONENTS = ("Recursos internos", "Recursos externos")
EXECUTED = "Valor ejecutado"
REVIEW = "revision_ejecucion"
BUDGET_STATES = frozenset({
    "aprobado", "aprobado por ocad", "en legalización", "en ejecución",
    "suspendido", "por finalizar entidad externa",
})


def finished(status):
    return str(status).strip().casefold() in {"finalizado", "finalizada"}


def money(value, currency=None):
    text = str(value).strip().upper()
    if isinstance(value, (int, float, Decimal)):
        amount = Decimal(text)
    else:
        text = re.sub(r"\s+", "", text).replace("US$", "USD").replace("€", "EUR").replace("£", "GBP")
        match = re.fullmatch(r"(COP|USD|EUR|GBP)?\$?(-?[\d.,]+)(COP|USD|EUR|GBP)?", text)
        if not match:
            return None
        prefix, text, suffix = match.groups()
        currency = prefix or suffix or currency
        if re.fullmatch(r"-?\d{1,3}(?:\.\d{3})+(?:,\d+)?", text):
            text = text.replace(".", "").replace(",", ".")
        elif re.fullmatch(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?", text):
            text = text.replace(",", "")
        elif re.fullmatch(r"-?\d+(?:[.,]\d+)?", text):
            text = text.replace(",", ".")
        else:
            return None
        amount = Decimal(text)
    if not amount.is_finite():
        return None
    return {"importe": format(amount, "f"), "moneda": currency}


def record_amounts(item, fields, line, currency):
    raw = item.setdefault("importes_originales", {})
    for column, label in COLUMNS.items():
        value = fields.get(column)
        if value is None or not str(value).strip():
            continue
        entries = raw.setdefault(label, [])
        entry = next((e for e in entries if e["original"] == str(value) and e["moneda"] == currency), None)
        if not entry:
            parsed = money(value, currency)
            entry = {"original": str(value), "moneda": currency, "filas": [], "valido": bool(parsed)}
            entries.append(entry)
            if parsed and parsed not in item["financiacion"].setdefault(label, []):
                item["financiacion"][label].append(parsed)
        entry["filas"].append(line)


def retain_previous(source, previous):
    for label, values in previous.get("financiacion", {}).items():
        if label in COLUMNS.values() and values and not source["financiacion"].get(label):
            source["financiacion"][label] = values
            source.setdefault("conservados", {})[label] = previous.get("conservados", {}).get(label, previous["archivo"])


def financial_info(sources, edits=None, status=""):
    main = [s for s in sources if s["fuente"] in ("gru", "productos")]
    fields, alerts = {}, []
    for label in COLUMNS.values():
        candidates = {}
        invalid = False
        for source in main:
            role = source["fuente"]
            invalid |= any(not r["valido"] for r in source.get("importes_originales", {}).get(label, []))
            rank = (label in source.get("conservados", {}), role != "gru")
            for v in source["financiacion"].get(label, []):
                candidates.setdefault(rank, set()).add((Decimal(v["importe"]), v["moneda"] or CURRENCY))
        if invalid:
            alerts.append(f"{label} · valor no interpretable")
        field = {"estado": "No interpretable" if invalid else "No registrado", "importe": None}
        if candidates:
            rank = min(candidates)
            best = candidates[rank]
            if len(best) != 1:
                field["estado"] = "En revisión"
                alerts.append(f"{label} · valores contradictorios en la misma fuente")
            else:
                value, currency = next(iter(best))
                origin = "Productos" if rank[1] else "GRU"
                if len(set.union(*candidates.values())) > 1:
                    alerts.append(f"{label} · importes diferentes, se usa {origin}")
                field.update(importe=format(value, "f"), moneda=currency, estado="Registrado",
                             origen=origin, conservado=rank[0])
        manual = (edits or {}).get("finanza:" + label)
        if manual is not None:
            if field["importe"] is not None and (field["moneda"] != CURRENCY or Decimal(field["importe"]) != Decimal(manual)):
                alerts.append(f"{label} · HERMES difiere de la corrección manual. Se mantiene la corrección.")
            field.update(importe=manual, moneda=CURRENCY, estado="Registrado", origen="Manual")
        fields[label] = field
    def amount(label):
        field = fields[label]
        return field["importe"] if field.get("moneda") == CURRENCY else None

    internal, external = map(amount, COMPONENTS)
    values = [Decimal(v) for v in (internal, external) if v is not None]
    closed = finished(status)
    budget = " ".join(str(status).casefold().split()) in BUDGET_STATES
    with localcontext() as ctx:
        ctx.prec = 48
        total = format(sum(values), "f") if values else None
    return dict(campos=fields, moneda=CURRENCY, alertas=alerts, finalizado=closed,
                aplica_presupuesto=budget, interna=internal, externa=external,
                total=total if budget else None,
                ejecutado=amount(EXECUTED) if closed else None)


def review_signature(info):
    # Comparar importes por valor, sin confundir cero con ausencia.
    return [str(Decimal(info[key]).normalize()) if info[key] is not None else None
            for key in ("interna", "externa", "ejecutado")]


def review_status(info, edits):
    if not info["finalizado"]:
        return None
    if info["ejecutado"] is not None:
        return "corregido" if info["campos"][EXECUTED].get("origen") == "Manual" else None
    return "revisado" if edits.get(REVIEW) == review_signature(info) else "pendiente"
