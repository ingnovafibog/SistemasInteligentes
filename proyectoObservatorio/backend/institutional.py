"""Reglas institucionales sin dependencias del clasificador temático."""
import re
import unicodedata

FIELDS = ("tipo", "tipo_proyecto", "tipo_de_convocatoria", "convocatoria", "modalidad")
UNKNOWN = "No determinada"
INTERNAL, EXTERNAL, JOINT = ("Convocatoria " + x for x in ("interna", "externa", "conjunta"))
TEACHING = "Jornada docente"
REGISTER = "Registro único de proyectos"
MODES = (INTERNAL, EXTERNAL, JOINT, TEACHING, REGISTER, UNKNOWN)
ROYALTIES = ("Sí", "No", UNKNOWN)


def normalize(value):
    text = unicodedata.normalize("NFKD", str(value or "").casefold())
    text = " ".join(re.findall(r"[^\W_]+", "".join(c for c in text if not unicodedata.combining(c))))
    return re.sub(r"\b(?:u n a l|universidad nacional(?: de colombia)?)\b", "unal", text)


def origin(fields):
    calls = [fields[k] for k in ("convocatoria", "modalidad")]
    headings = [fields[k] for k in ("tipo_de_convocatoria", "tipo", "tipo_proyecto")]
    specific = set()
    for text in calls:
        if re.search(r"\bjornadas? docentes?\b", text):
            specific.add(TEACHING)
        if re.search(r"\bconvocatorias? externas?\b", text):
            specific.add(EXTERNAL)
        if re.search(r"\bconvocatorias? internas?\b", text):
            specific.add(INTERNAL)
    if len(specific) > 1:
        return UNKNOWN, "Se contradicen las modalidades explícitas."
    if specific == {TEACHING}:
        return TEACHING, "Jornada docente explícita en convocatoria o modalidad."
    own = outside = joint = ambiguous = False
    for text in calls:
        # Descartar participantes sin función organizadora.
        text = re.split(
            r"\b(?:financiad[ao] por|cofinanciad[ao] por|patrocinad[ao] por|"
            r"con (?:el |la )?(?:apoyo|financiamiento|patrocinio|financiacion|colaboracion) de|"
            r"en beneficio de|dirigid[ao] a|para beneficiar a|para estudiantes de)\b", text
        )[0]
        university = bool(re.search(r"\bunal\b", text))
        partner = re.search(
            r"\b(?:universidad (?!nacional)|instituto |fundacion |agrosavia|min ?ciencias|"
            r"col ?ciencias|ministerio |gobernacion |alcaldia )", text)
        joint |= bool(university and partner and re.search(
            r"\b(?:conjunt\w*|coorganiz\w*|alianza|organizada por .+ y)\b", text))
        own |= bool(university or re.search(
            r"\b(?:facultad de \w+|sede (?:bogota|medellin|manizales|palmira|tumaco|"
            r"orinoquia|amazonia|caribe|la paz))\b", text) and not partner)
        agency = r"(?:col ?ciencias|min ?ciencias)"
        ambiguous |= bool(re.search(r"\b" + agency + r"\b", text))
        outside |= bool(re.search(
            r"(?:^convocatorias? (?:n?\d+ )?(?:de |del )?|"
            r"\b(?:organizad[ao]s? por|convocada por|convoca) (?:el |la )?)" + agency + r"\b", text)
            or re.search(r"^" + agency + r" (?:convoca|organiza|abre convocatoria)\b", text)
            or re.search(r"\b(?:organizada|convocada) por (?:la |el )?"
                         r"(?:universidad |ministerio |gobernacion |alcaldia |instituto |fundacion )", text))
    if specific:
        mode = specific.pop()
        if joint or (mode == INTERNAL and outside):
            return UNKNOWN, "La etiqueta de convocatoria contradice al organizador."
        return mode, "Etiqueta explícita en convocatoria o modalidad."
    if joint:
        return JOINT, "Coorganización o alianza explícita de la UNAL con otra institución."
    if own and outside:
        return UNKNOWN, "Organizadores incompatibles sin evidencia de coorganización."
    if outside:
        return EXTERNAL, "Entidad externa identificada en la convocatoria como convocante."
    if any(re.search(r"\bcontrapartidas?\b", t) for t in calls):
        return UNKNOWN, "Contrapartidas no identifica por sí sola el origen."
    if own:
        return INTERNAL, "Convocatoria vinculada explícitamente a la UNAL, su facultad o sede."
    if any(re.search(r"\bregistro unico (?:de )?proyectos?\b", t) for t in calls):
        return REGISTER, "Registro único explícito sin otro origen específico."
    if ambiguous:
        return UNKNOWN, "Se menciona una entidad externa sin precisar si organiza."
    flags = {label for label in (INTERNAL, EXTERNAL) if any(normalize(label) in t for t in headings)}
    if len(flags) == 1:
        return flags.pop(), "Indicación institucional explícita en el tipo."
    return UNKNOWN, "Tipos contradictorios." if flags else "Sin organizador ni modalidad inequívocos."


def classify(records):
    modes, reasons, funding = set(), set(), set()
    for raw in records:
        fields = {k: normalize(raw.get(k)) for k in FIELDS}
        mode, reason = origin(fields)
        modes.add(mode)
        reasons.add(reason)
        for key in ("tipo", "tipo_proyecto"):
            text = fields[key]
            negative = r"\b(?:sin |no (?:financiad[oa] (?:por|con) )?)(?:recursos de |financiacion (?:por|con) )?regalias?\b"
            if re.search(negative, text):
                funding.add("No")
            if re.search(r"\bregalias?\b", re.sub(negative, "", text)):
                funding.add("Sí")
    mode = next(iter(modes)) if len(modes) == 1 else UNKNOWN
    reason = " ".join(sorted(reasons)) if len(modes) == 1 else (
        "Filas con distinta modalidad." if modes else "Sin campos institucionales.")
    return dict(modalidad=mode, motivo_modalidad=reason,
                regalias=next(iter(funding)) if len(funding) == 1 else UNKNOWN,
                motivo_regalias=("Mención explícita en TIPO o TIPO PROYECTO." if len(funding) == 1
                                 else "Evidencia contradictoria." if funding else "Sin evidencia explícita de regalías."))


def institutional_details(sources, project_type, edits):
    principal = [s for s in sources if s["fuente"] in ("gru", "productos")]
    originals = []
    for source in principal:
        for record in source.get("originales", []):
            if record not in originals:
                originals.append(record)
    if not originals:
        # Antes de la migración solo se guardaban el tipo y la convocatoria.
        for source in principal:
            for call in source["complementos"].get("Convocatoria", []) or [""]:
                for kind in source.get("tipos_originales") or [""]:
                    originals.append(dict(tipo=kind, tipo_proyecto=project_type, convocatoria=call))
    if not originals and project_type:
        originals.append({"tipo_proyecto": project_type})
    # Completar únicamente campos vacíos con un único valor informado.
    # Cuando ambas fuentes dan valores distintos se evalúan las dos versiones.
    available = {k: {r[k] for r in originals if r.get(k)} for k in FIELDS}
    defaults = {k: next(iter(v)) for k, v in available.items() if len(v) == 1}
    effective = [{k: row.get(k) or defaults.get(k, "") for k in FIELDS} for row in originals]
    result = classify(effective)
    result["originales"] = originals
    for field in ("modalidad", "regalias"):
        result[field + "_automatica"] = result[field]
        result[field + "_manual"] = edits.get(field)
        if edits.get(field):
            result[field] = edits[field]
    return result
