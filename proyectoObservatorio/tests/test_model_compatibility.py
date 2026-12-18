import unittest

from scripts import update_from_excel as importer


class ModelCompatibilityTest(unittest.TestCase):
    def test_serialized_models_predict_on_a_new_project(self):
        result = importer.classify_project({
            "nombre": "Optimización de redes eléctricas",
            "objetivo": "Analizar el consumo de energía en redes de distribución.",
            "resumen": "Predicción de demanda eléctrica con series temporales.",
        })
        self.assertEqual(result["clasificacion_origen"], "modelo_ml")
        self.assertNotEqual(result["macrocategoria_id"], "M00")
        self.assertTrue(result["subcategoria_id"].startswith(result["macrocategoria_id"] + "-"))
