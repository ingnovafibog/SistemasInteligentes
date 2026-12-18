import unittest

from backend.institutional import (
    classify, UNKNOWN, EXTERNAL, INTERNAL, JOINT, REGISTER, TEACHING,
)


class InstitutionalTest(unittest.TestCase):
    def test_priority_and_new_calls(self):
        for text, expected in [
            ("CONVOCATORIA   externa", EXTERNAL),
            ("PROYECTOS – Jornada Docente", TEACHING),
            ("Registro único de proyectos", REGISTER),
            ("Contrapartidas", UNKNOWN),
            ("Convocatoria de MinCiencias", EXTERNAL),
            ("Convocatoria de la Facultad de Ingeniería 2035", INTERNAL),
            ("Convocatoria conjunta entre U.N.A.L. y Fundación Futuro", JOINT),
        ]:
            with self.subTest(text=text):
                self.assertEqual(classify([dict(tipo="Convocatoria Interna", convocatoria=text)])["modalidad"], expected)

    def test_scope_and_sponsors_are_insufficient(self):
        for text in ("NACIONAL", "SEDE", "FACULTAD"):
            for call in ("Apoyo a proyectos con financiación de Minciencias",
                         "Innovación en colaboración con Colciencias", "Minciencias como beneficiaria"):
                data = classify([dict(tipo_de_convocatoria=text, convocatoria=call)])
                self.assertEqual(data["modalidad"], UNKNOWN)
                self.assertTrue(data["motivo_modalidad"])

    def test_independent_financing(self):
        for kind, expected in [("Regalías", "Sí"), ("Sin regalías", "No"),
                               ("Investigación", UNKNOWN), ("Sin regalías y con regalías", UNKNOWN)]:
            data = classify([dict(tipo_proyecto=kind, modalidad="Registro Único de Proyectos")])
            self.assertEqual(data["regalias"], expected)
            self.assertEqual(data["modalidad"], REGISTER)
        self.assertEqual(classify([dict(convocatoria="Convocatoria externa Regalías")])["regalias"], UNKNOWN)

    def test_conflicts(self):
        result = classify([dict(convocatoria="Convocatoria interna", modalidad="Convocatoria externa")])
        self.assertEqual(result["modalidad"], UNKNOWN)
        self.assertEqual(classify([dict(tipo="Regalías"), dict(tipo="Sin regalías")])["regalias"], UNKNOWN)
