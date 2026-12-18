import json
import unittest

from backend.project_details import canonical_groups, director_directory, director_names
from scripts.project_sources import add_director


class PeopleTests(unittest.TestCase):
    def test_group_labels(self):
        groups = canonical_groups(["Grupo A y Grupo B", "GRUPO Á", "Grupo C | Grupo D",
                                   "NO", "Sin selección de grupo para el aval"], {"grupo c":"Grupo B"})
        self.assertEqual(groups, ["Grupo A","Grupo B","Grupo D"])

    def test_directors(self):
        records = {}
        for i, (heading, label, ident) in enumerate((
            ("director_a", "ANA GOMEZ", "111111"),
            ("investigador_director_a", "Ana Gómez", "111111"),
            ("director_del_proyecto", "Ana Gómez", "222222"),
        )):
            source = {"fuente":"gru", "directores":[]}
            fields = {heading:label, "identificacion_director_a":ident}
            add_director(source, lambda *keys: next((fields[k] for k in keys if k in fields), ""))
            self.assertNotIn(ident,json.dumps(source))
            records[i] = {"sources":[source]}
        directory = director_directory(records)
        names = [director_names(d["sources"], directory) for d in records.values()]
        self.assertEqual(names[0],names[1])
        self.assertNotEqual(names[1],names[2])
        self.assertTrue(names[0][0].startswith("Ana Gómez"))
