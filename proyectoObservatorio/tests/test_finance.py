import unittest
from backend.finance import financial_info, money, record_amounts, retain_previous


def source(role="gru", **fields):
    item = dict(fuente=role, archivo=role+".xlsx", financiacion={})
    for i in [2,3]:
        record_amounts(item, fields, i, None)
    return item


class FinanceTests(unittest.TestCase):
    def test_formats(self):
        for value in ["COP $1.234.567,89", "1,234,567.89", 1234567.89, "1234567,89"]:
            self.assertEqual(money(value)["importe"], "1234567.89")
        self.assertEqual(money("0")["importe"],"0")
        for value in (None,"","N/A","3,2,1"):
            self.assertIsNone(money(value))

    def test_coverage(self):
        data = financial_info([source(valor_ejecutado=600, valor_personal_un="desconocido")])
        self.assertIsNone(data["total"])
        self.assertEqual(data["campos"]["Valor personal UN"]["estado"],"No interpretable")
        self.assertEqual(data["campos"]["Recursos internos"]["estado"],"No registrado")
        data = financial_info([source(total_recursos_internos=0)], status="Aprobado")
        self.assertEqual(data["total"],"0")

    def test_formula_and_priority(self):
        a = source(valor_personal_un=1,total_recursos_internos=2,valor_contrapartida_un=3,
                   valor_ejecutado=70,adicion_presupuestal=80,valor_prorrogas_personal_un=90,
                   total_recursos_especie_financiadoras_externas=100)
        b = source("productos",total_recursos_internos=50,total_recursos_financiadoras_externas=4)
        result=financial_info([b,a,a], status="En ejecución")
        self.assertEqual(result["total"],"6")
        self.assertIsNone(result["ejecutado"])
        closed=financial_info([a,b],status="Finalizado")
        self.assertIsNone(closed["total"])
        self.assertEqual(closed["ejecutado"],"70")
        self.assertEqual(len(result["alertas"]),1)
        record_amounts(a,{"valor_personal_un":99},4,None)
        self.assertEqual(financial_info([a,b])["campos"]["Valor personal UN"]["estado"],"En revisión")

    def test_empty_update(self):
        new=source()
        retain_previous(new,source(total_recursos_internos="9.876,50"))
        self.assertEqual(financial_info([new],status="Suspendido")["total"],"9876.50")
        self.assertEqual(financial_info([new,source("productos",total_recursos_internos=300)],status="Suspendido")["total"],"300")

    def test_budget_status_matrix(self):
        original = source(total_recursos_internos=100, total_recursos_financiadoras_externas=25,
                          valor_ejecutado=10, valor_personal_un=75, valor_contrapartida_un=30)
        allowed = ["Aprobado", "Aprobado por OCAD", "En Legalización", "En ejecución",
                   "Suspendido", "Por finalizar entidad externa"]
        excluded = ["Ingresando Proyecto","Propuesto","No cumplió requisitos","No aprobado",
                    "Elegible","Banco Financiable","Cancelado","Sin registro"]
        for status in allowed + excluded + ["Finalizado"]:
            with self.subTest(status=status):
                data = financial_info([original], status=status)
                self.assertEqual(data["aplica_presupuesto"],status in allowed)
                self.assertEqual(data["total"], "125" if status in allowed else None)
                self.assertEqual(data["ejecutado"], "10" if status=="Finalizado" else None)
                self.assertEqual(data["campos"]["Valor personal UN"]["importe"],"75")
