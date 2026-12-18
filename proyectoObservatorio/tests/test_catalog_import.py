import asyncio
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook
from starlette.requests import Request

from backend import main
from scripts import update_from_excel as importer


class CatalogImportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "catalog.sqlite"
        for module, attribute, value in [
            (main, "DB_FILE", self.db), (importer, "DB_FILE", self.db),
            (importer, "DASHBOARD_JSON", self.root / "catalog.json"),
            (importer, "ML_DATASET", self.root / "ml.csv"),
        ]:
            patcher = patch.object(module, attribute, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(importer, "modelo_disponible", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def report(self, filename, headers, rows, prefix=()):
        book = Workbook()
        for row in [*prefix, headers, *rows]:
            book.active.append(row)
        path = self.root / filename
        book.save(path)
        return path

    def test_upload_route_rejects_specialized_report(self):
        report = self.report("external.xlsx", ["ID Proyecto", "Nombre Proyecto"], [[130, "Proyecto nuevo"]])

        async def request(path, body, content_type, cookie=None):
            location, _, query = path.partition("?")
            headers = [(b"content-type", content_type.encode()), (b"content-length", str(len(body)).encode())]
            if cookie:
                headers.append((b"cookie", cookie))
            scope = {
                "type": "http", "method": "POST", "scheme": "http", "http_version": "1.1",
                "path": location, "query_string": query.encode(), "headers": headers,
                "client": ("127.0.0.1", 1), "server": ("test", 80),
            }
            events = []

            async def receive():
                return {"type": "http.request", "body": body, "more_body": False}

            async def send(event):
                events.append(event)

            await main.app(scope, receive, send)
            return events[0], json.loads(b"".join(event["body"] for event in events[1:]))

        async def exercise():
            login, _ = await request(
                "/api/auth/login", b'{"username":"test","password":"test"}', "application/json"
            )
            self.assertEqual(login["status"], 200)
            cookie = dict(login["headers"])[b"set-cookie"].split(b";", 1)[0]
            contents = (
                b'--catalog\r\nContent-Disposition: form-data; name="external_files"; filename="external.xlsx"\r\n'
                b'Content-Type: application/octet-stream\r\n\r\n'
                + report.read_bytes() + b'\r\n--catalog--\r\n'
            )
            url = "/api/projects/import-excel?dry_run=true"
            denied, _ = await request(url, contents, "multipart/form-data; boundary=catalog")
            self.assertEqual(denied["status"], 401)
            response, result = await request(url, contents, "multipart/form-data; boundary=catalog", cookie)
            self.assertEqual(response["status"], 400, result)

        with patch.object(main, "ADMIN_USERNAME", "test"), patch.object(main, "ADMIN_PASSWORD", "test"), \
             patch.object(main, "UPLOAD_DIR", self.root / "uploads"):
            asyncio.run(exercise())

    def test_multi_source_preview_sync_and_manual_edits(self):
        general = self.report("gru.xlsx", [
            "CÓDIGO HERMES", "NOMBRE PROYECTO", "OBJETIVO GENERAL", "RESUMEN",
            "ESTADO ACTUAL", "FECHA PROPUESTO", "DEPARTAMENTO O INSTITUTO - DIRECTOR(A)",
            "TIPO", "DIRECTOR(A)", "NOMBRE GRUPO DE INVESTIGACIÓN", "VALOR PERSONAL UN",
        ], [
            [130.0, "Medición de energía", "Medir", "Resumen", "Activo", "2024-01-02", "Ingeniería",
             "Proyecto - Convocatoria Interna", "ANA GÓMEZ", "Grupo A ; Grupo B", 0],
            [130, "Medición de energía", "Medir", "Resumen", "Activo", "2024-01-02", "Ingeniería",
             "Proyecto - Convocatoria Interna", "Ana Gomez", "Grupo A", 0],
        ])
        products = self.report("products (73).xlsx", [
            "CÓDIGO HERMES", "NOMBRE PROYECTO", "OBJETIVO GENERAL", "RESUMEN",
            "ESTADO ACTUAL", "FECHA PROPUESTO", "DEPARTAMENTO O INSTITUTO - DIRECTOR(A)",
            "TIPO", "TIPO DE PRODUCTO PROPUESTO", "NOMBRE DE PRODUCTO LOGRADO", "CANTIDAD DE PRODUCTO"
        ], [[130, "Medición de energía", "Medir", "Resumen", "Activo", "2024-01-02", "Ingeniería",
             "Proyecto - Convocatoria Interna", "Artículo", title, 2] for title in ("A", "B", "A")])
        uploads = [("gru", general, general.name), ("productos", products, products.name)]
        batch = importer.load_source_batch(uploads)
        self.assertEqual(importer.sync_projects(batch, dry_run=True)["proyectos_nuevos"], 1)
        self.assertEqual(main.get_projects(), [])
        importer.sync_projects(batch)
        [project] = main.get_projects()
        self.assertEqual(project["institucional"]["modalidad"], "Convocatoria interna")
        self.assertEqual(set(project["grupos"]), {"Grupo A", "Grupo B"})
        self.assertEqual(project["directores"], ["Ana Gómez"])
        self.assertEqual(len(project["fuentes"]), 2)
        self.assertEqual(project["financiacion"]["Valor personal UN"], [{"importe": "0", "moneda": None}])
        self.assertEqual(set(project["productos_logrados"]), {"A","B"})
        self.assertEqual(len(batch.attrs["evidence"]["130"][1]["productos"]), 2)
        renamed = importer.load_source_batch([(role,path,"nuevo (49).xlsx") for role,path,_ in uploads])
        self.assertEqual(importer.sync_projects(renamed)["proyectos_sin_cambios"], 1)
        with self.assertRaises(ValueError):
            importer.load_source_batch([("productos", general, general.name)])

        request = Request({"type": "http", "session": {"user": {"username": "admin", "role": "admin"}}})
        first = next(m for m in main.get_categories()["macrocategorias"] if m["id"] != "M00")
        categories = [main.ProjectClassificationIn(macrocategoria_id=first["id"], subcategoria_id=c["id"])
                      for c in first["subcategorias"][:2]]
        main.edit_catalog(project["id"], main.CatalogEdit(grupos=[], categorias=categories, modalidad="Convocatoria externa", regalias="No"), request)
        importer.sync_projects(batch)
        project = next(project for project in main.get_projects() if project["codigo_hermes"] == "130")
        self.assertEqual(project["grupos"], [])
        self.assertEqual(project["institucional"]["modalidad"], "Convocatoria externa")
        self.assertEqual(project["institucional"]["regalias"], "No")
        self.assertEqual(project["institucional"]["regalias_automatica"], "No determinada")
        self.assertEqual(len(project["categorias_manuales"]), 2)
        self.assertEqual(project["clasificacion_origen"], "manual")

        main.edit_catalog(project["id"], main.CatalogEdit(grupos=["Grupo A", "Grupo B"], categorias=[]), request)
        main.rename_group(main.GroupRename(anterior="Grupo A", nombre="Grupo B"), request)
        project = next(project for project in main.get_projects() if project["codigo_hermes"] == "130")
        self.assertEqual(project["categorias_manuales"], [])
        self.assertEqual(project["grupos"], ["Grupo B"])
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM project_edit_history").fetchone()[0], 6)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM project_sources").fetchone()[0], 2)

    def make_batch(self, rows, existing_only=False):
        report = self.report("gru.xlsx", [
            "Código Hermes", "Nombre proyecto", "Objetivo general", "Resumen",
            "Estado actual", "Fecha propuesto", "Departamento o instituto - director(a)",
            "Nombre grupo de investigación", "Convocatoria",
        ], rows)
        return importer.load_source_batch([("gru", report, report.name)], existing_only=existing_only)

    def test_existing_only_enriches_without_changing_the_project_table(self):
        row = [130, "Uno", "Objetivo", "Resumen", "Activo", "2020-01-01", "D", "A", "Registro único de proyectos"]
        importer.sync_projects(self.make_batch([row]))
        with sqlite3.connect(self.db) as conn:
            before = conn.execute("SELECT * FROM projects").fetchall()
        row[-1] = "Convocatoria externa"
        batch = self.make_batch([row, [131,"Dos",*row[2:]]], existing_only=True)
        summary = importer.sync_projects(batch)
        self.assertEqual(summary["proyectos_fuera_del_catalogo"], 1)
        [project] = main.get_projects()
        self.assertEqual(project["institucional"]["modalidad"], "Convocatoria externa")
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT * FROM projects").fetchall(), before)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM project_source_history").fetchone()[0], 1)

    def test_only_hermes_identifies_a_project(self):
        def batch(rows):
            path = self.report("gru.xlsx", [
                "Código Hermes", "Nombre proyecto", "Código Quipu", "Nombre grupo de investigación",
                "Objetivo general", "Resumen", "Estado actual", "Fecha propuesto",
                "Departamento o instituto - director(a)", "Director(a)", "Convocatoria",
            ], [[*row, "Objetivo", "Resumen", "Activo", "2023-02-01", "D", "Ana Gómez",
                 "Convocatoria interna"] for row in rows])
            return importer.load_source_batch([("gru", path, path.name)])

        importer.sync_projects(batch([[130, "Igual", "400000025674", "Grupo A"]]))
        [original] = main.get_projects()
        incoming = batch([
            ["00130", "Título completamente nuevo", "400000025674", "Grupo A"],
            [130, "Otra variante", "400000025674", "Grupo B"],
            [131, "Igual", "400000025674", "Grupo A"],
            [132, "Igual", "400000025674", "Grupo A"],
            [133, "Proyecto distinto", "400000025674", "Grupo C"],
        ])
        for expected in [3, 0, 0]:
            result = importer.sync_projects(incoming)
            self.assertEqual(result["proyectos_nuevos"], expected)
            self.assertEqual(result["revisar"], [])
            projects = main.get_projects()
            self.assertEqual(len(projects), 4)
            by_code = {p["codigo_hermes"]: p for p in projects}
            self.assertEqual(set(by_code), {"130", "131", "132", "133"})
            self.assertEqual(by_code["130"]["id"], original["id"])
            self.assertEqual(by_code["130"]["nombre"], "Título completamente nuevo")
            self.assertEqual(set(by_code["130"]["grupos"]), {"Grupo A", "Grupo B"})
            self.assertEqual(by_code["131"]["grupos"], ["Grupo A"])

    def test_preserve_original_products_and_ids_across_imports(self):
        batch = self.make_batch([[130, "Título", "Objetivo", "Resumen", "Activo",
                                  "2020-01-01", "D", "A", "Registro único de proyectos"]])
        importer.sync_projects(batch)
        with sqlite3.connect(self.db) as conn:
            conn.executemany("INSERT INTO project_products (project_id,tipo,producto) VALUES (1,'logrado',?)",
                             [("Memorias",), ("memorias",)])
            old = conn.execute("SELECT id, producto FROM project_products ORDER BY id").fetchall()
        batch.attrs["evidence"]["130"][0]["productos_logrados"] = ["MEMORIAS", "Artículo", "articulo"]
        for _ in range(2):
            importer.sync_projects(batch)
            with sqlite3.connect(self.db) as conn:
                rows = conn.execute("SELECT id, producto FROM project_products ORDER BY id").fetchall()
                self.assertEqual(rows[:2], old)
                self.assertEqual([text for _, text in rows[2:]], ["Artículo"])

    def test_finance_roundtrip_and_override(self):
        from scripts.limpieza import export_master
        from openpyxl import load_workbook
        def batch(value):
            path = self.report("GRU (15).xlsx", [
                "Código Hermes", "Nombre proyecto", "Objetivo general", "Resumen",
                "Estado actual", "Fecha propuesto", "Departamento o instituto - director(a)",
                "Nombre grupo de investigación", "TOTAL RECURSOS INTERNOS", "VALOR EJECUTADO"
            ], [[31,"Proyecto","Obj","Resumen","Activo","2019-01-01","Ing","A",value,"30.000,00"]])
            return importer.load_source_batch([("gru",path,path.name)])
        first = batch("10.000,50")
        export_master(first,self.root / "master.xlsx")
        sheet = load_workbook(self.root / "master.xlsx").active
        headers, record = list(sheet.values)
        importer.sync_projects(first)
        project = main.get_projects()[0]
        self.assertEqual(project["finanzas"]["total"],record[headers.index("presupuesto_registrado")])
        self.assertEqual(project["finanzas"]["total"],"10000.50")
        preview=importer.sync_projects(batch("12.000"),dry_run=True)
        self.assertEqual(preview["cambios_financiacion"],1)
        self.assertEqual(main.get_projects()[0]["finanzas"]["total"],"10000.50")
        importer.sync_projects(batch(None))
        self.assertEqual(main.get_projects()[0]["finanzas"]["total"],"10000.50")
        request = Request({"type":"http","session":{"user":{"role":"admin","username":"prueba"}}})
        def correct(value):
            return main.edit_catalog(project["id"],main.CatalogEdit(importes={"Recursos internos":value}),request)
        correct("27.000")
        importer.sync_projects(batch("15.000"))
        self.assertEqual(main.get_projects()[0]["finanzas"]["total"],"27000")
        self.assertEqual(len(main.finance_evidence(project["id"])["historial"]),1)
        self.assertEqual(correct(None)["finanzas"]["total"],"15000")

    def test_execution_review_reimport(self):
        def batch(state, funding, executed=None):
            path = self.report("GRU (10).xlsx", [
                "Código Hermes", "Nombre proyecto", "Objetivo general", "Resumen",
                "Estado actual", "Fecha propuesto", "Departamento o instituto - director(a)",
                "Nombre grupo de investigación", "TOTAL RECURSOS FINANCIADORES EXTERNOS", "VALOR EJECUTADO"
            ], [[31,"Proyecto","Obj","Resumen",state,"2019-01-01","Ing","A",funding,executed]]*2)
            return importer.load_source_batch([("gru",path,path.name)])
        request = Request({"type":"http","session":{"user":{"role":"admin","username":"prueba"}}})
        importer.sync_projects(batch("Propuesto", 100))
        self.assertIsNone(main.get_projects()[0]["finanzas"]["total"])
        importer.sync_projects(batch("Por finalizar entidad externa", 100))
        self.assertEqual(main.get_projects()[0]["finanzas"]["total"], "100")
        self.assertEqual(main.execution_reviews(),[])
        pending=batch("Finalizado",100)
        self.assertEqual(importer.sync_projects(pending)["nuevas_revisiones"],1)
        [review]=main.execution_reviews()
        self.assertTrue(review["financiado"])
        main.edit_catalog(review["id"],main.CatalogEdit(sin_ejecucion_disponible=True),request)
        importer.sync_projects(pending)
        self.assertEqual(main.execution_reviews()[0]["estado"],"revisado")
        change=batch("Finalizado",200)
        self.assertEqual(importer.sync_projects(change,dry_run=True)["nuevas_revisiones"],1)
        self.assertEqual(main.execution_reviews()[0]["estado"],"revisado")
        importer.sync_projects(change)
        self.assertEqual(main.execution_reviews()[0]["estado"],"pendiente")
        main.edit_catalog(review["id"],main.CatalogEdit(importes={"Valor ejecutado":"0"}),request)
        self.assertEqual(importer.sync_projects(batch("Finalizado",200,80))["conflictos_manuales"],1)
        self.assertEqual(main.execution_reviews()[0]["importe"],"0")
        main.edit_catalog(review["id"],main.CatalogEdit(importes={"Valor ejecutado":None}),request)
        self.assertEqual(main.execution_reviews(),[])
        self.assertEqual(main.get_projects()[0]["finanzas"]["ejecutado"],"80")

    def test_cleaning_matches_sync(self):
        from scripts.limpieza import export_master
        from openpyxl import load_workbook
        batch = self.make_batch([[code, str(code), obj, "Texto", "Activo", date, "D", "G", "Sin origen"]
                                 for code,obj,date in [(1,"Obj","2016-01-01"), (2,"Obj",None),
                                     (3,"Obj","2015-12-31"), (4," ","2020-05-01")]])
        export_master(batch, self.root / "master.xlsx")
        sheet = load_workbook(self.root / "master.xlsx").active
        self.assertEqual(sheet.max_row, 2)
        result = importer.sync_projects(batch)
        self.assertEqual(result["proyectos_nuevos"], 1)
        self.assertEqual(result["modalidad"], {"No determinada":1})
        self.assertEqual(result["descartados"]["texto_incompleto"],1)


if __name__ == "__main__":
    unittest.main()
