# -*- coding: utf-8 -*-
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from ..wizard.construction_paste import parse_number
from .common import ConstructionCommon


@tagged("post_install", "-at_install")
class TestContract(ConstructionCommon):

    def test_values_and_rate_analysis(self):
        project = self.new_project(start=False)
        self.assertEqual(project.amount_contract, 100 * 33.33 + 50 * 211.17)
        line = project.line_ids[0]
        line.write({"overhead_percent": 10, "profit_percent": 20, "component_ids": [
            (0, 0, {"kind": "material", "product_id": self.cement.id, "quantity": 2}), (0, 0, {"kind": "labour", "name": "Helper", "quantity": 0.5, "price": 30})]})
        self.assertEqual((line.component_ids[0].price, line.component_ids[0].name), (5, "Cement"))
        self.assertAlmostEqual(line.cost_rate, 25)
        self.assertAlmostEqual(line.analysed_rate, 33)
        line.action_use_rate()
        self.assertAlmostEqual(line.rate, 33)
        self.assertEqual(line.cost_amount, 2500)

    def test_start_needs_client_and_items(self):
        with self.assertRaises(UserError):
            self.new_project(partner_id=False)
        with self.assertRaises(UserError):
            self.new_project(line_ids=[])

    def test_contract_is_fixed_after_the_start(self):
        for vals in ({"quantity": 5}, {"rate": 1}, {"uom_id": self.kg.id}):
            with self.assertRaises(UserError):
                self.dig.with_user(self.boss).write(vals)
        with self.assertRaises(UserError):
            self.env["construction.boq.line"].with_user(self.boss).create({"project_id": self.project.id, "name": "X", "uom_id": self.kg.id, "quantity": 1})
        with self.assertRaises(UserError):
            self.dig.with_user(self.boss).unlink()
        self.dig.with_user(self.engineer).name = "Excavation in rock"

    def test_back_to_estimate(self):
        self.project.action_back_to_estimate()
        self.dig.quantity = 120
        self.project.action_start()
        self.measure((self.dig, 5))
        with self.assertRaises(UserError):
            self.project.action_back_to_estimate()

    def test_variation(self):
        variation = self.env["construction.variation"].with_user(self.engineer).create({"project_id": self.project.id, "name": "Pool", "extra_days": 10, "line_ids": [
            (0, 0, {"boq_line_id": self.dig.id, "quantity": 20}), (0, 0, {"boq_line_id": self.concrete.id, "quantity": -5}),
            (0, 0, {"code": "V1", "name": "Tiles", "uom_id": self.unit.id, "quantity": 7, "rate": 12.5})]})
        amount = round(20 * 33.33, 2) - round(5 * 211.17, 2) + 87.5
        self.assertAlmostEqual(variation.amount, amount, 2)
        variation.action_submit()
        with self.assertRaises(UserError):
            variation.action_approve()
        self.assertEqual(self.project.amount_variation, 0)
        variation.with_user(self.boss).action_approve()
        self.assertEqual((self.dig.quantity, self.dig.quantity_revised, self.concrete.quantity_revised), (100, 120, 45))
        new = self.project.line_ids.filtered("is_extra")
        self.assertEqual((new.name, new.quantity, new.quantity_revised, new.rate), ("Tiles", 0, 7, 12.5))
        self.assertAlmostEqual(self.project.amount_variation, amount, 2)
        self.assertEqual(self.project.extension_days, 10)
        variation.with_user(self.boss).action_cancel()
        self.assertEqual(self.dig.quantity_revised, 100)
        self.assertFalse(self.project.line_ids.filtered("is_extra"))
        self.assertEqual(self.project.amount_variation, 0)

    def test_variation_rules(self):
        Variation = self.env["construction.variation"]
        for row in ({"boq_line_id": self.dig.id, "quantity": 5, "rate": 1}, {"boq_line_id": self.dig.id, "quantity": 0},
                    {"name": "New", "uom_id": self.unit.id, "quantity": -1, "rate": 2}):
            with self.assertRaises(ValidationError):
                Variation.create({"project_id": self.project.id, "name": "Bad", "line_ids": [(0, 0, row)]})
        self.measure((self.dig, 60))
        self.bill()
        less = Variation.create({"project_id": self.project.id, "name": "Less", "line_ids": [(0, 0, {"boq_line_id": self.dig.id, "quantity": -50})]})
        less.action_submit()
        with self.assertRaises(UserError):
            less.action_approve()

    def test_variation_with_measured_work_stays(self):
        variation = self.env["construction.variation"].create({"project_id": self.project.id, "name": "More", "line_ids": [(0, 0, {"boq_line_id": self.dig.id, "quantity": 30})]})
        variation.action_submit()
        variation.action_approve()
        self.measure((self.dig, 125))
        self.bill()
        with self.assertRaises(UserError):
            variation.action_cancel()

    def test_measurement_sheet(self):
        sheet = self.env["construction.measurement"].with_user(self.site).create({"project_id": self.project.id, "line_ids": [
            (0, 0, {"boq_line_id": self.concrete.id, "number": 4, "length": 2.5, "width": 0.3, "depth": 0.45}),
            (0, 0, {"boq_line_id": self.concrete.id, "number": 1, "length": 0.5, "width": 0.3, "is_deduction": True}),
            (0, 0, {"boq_line_id": self.dig.id})]})
        self.assertEqual(sheet.line_ids.mapped("quantity"), [1.35, -0.15, 0])
        with self.assertRaises(UserError):
            sheet.action_check()
        self.assertEqual(self.concrete.quantity_measured, 0)
        sheet.with_user(self.engineer).action_check()
        self.assertEqual(len(sheet.line_ids), 2, "Empty rows go")
        self.assertAlmostEqual(self.concrete.quantity_measured, 1.2, 3)
        for vals in ({"date": "2025-01-01"}, {"line_ids": [(0, 0, {"boq_line_id": self.dig.id, "number": 1})]}):
            with self.assertRaises(UserError):
                sheet.with_user(self.boss).write(vals)
        sheet.with_user(self.boss).action_cancel()
        self.assertEqual(self.concrete.quantity_measured, 0)

    def test_measurement_rules(self):
        other = self.new_project()
        with self.assertRaises(ValidationError):
            self.measure((other.line_ids[0], 1))
        with self.assertRaises(ValidationError):
            self.env["construction.measurement"].create({"project_id": self.project.id, "line_ids": [(0, 0, {"boq_line_id": self.dig.id, "number": -3})]})
        with self.assertRaises(UserError):
            self.measure((self.dig, -3))
        with self.assertRaises(UserError):
            self.measure()
        sheet = self.measure((self.dig, 30))
        self.bill()
        with self.assertRaises(UserError):
            sheet.action_cancel()

    def test_load_open_items(self):
        self.measure((self.dig, 100))
        sheet = self.env["construction.measurement"].with_user(self.site).create({"project_id": self.project.id})
        sheet.action_load()
        self.assertEqual(sheet.line_ids.boq_line_id, self.concrete)

    def test_beyond_the_contract(self):
        self.measure((self.dig, 130))
        self.assertEqual((self.dig.quantity_done, self.dig.quantity_beyond), (100, 30))
        self.assertAlmostEqual(self.project.amount_beyond, 30 * 33.33, 2)
        self.project.over_contract = "allow"
        self.assertEqual(self.dig.quantity_done, 130)

    def test_copy(self):
        self.measure((self.dig, 10))
        copy = self.project.copy()
        self.assertEqual((copy.state, copy.amount_contract, copy.name), ("estimate", self.project.amount_contract, "Tower (copy)"))
        self.assertEqual(copy.line_ids.mapped("quantity_measured"), [0, 0])

    def test_life_of_a_project(self):
        self.project.write({"retention_percent": 10, "defects_months": 6})
        self.measure((self.dig, 100))
        bill = self.bill(post=False)
        self.project.action_finish()
        self.assertTrue(self.project.retention_due_on)
        with self.assertRaises(UserError):
            self.project.action_close()
        self.post(bill)
        with self.assertRaises(UserError):
            self.project.action_close()
        self.bill(kind="release", amount_given=self.project.retention_held)
        self.project.action_close()
        with self.assertRaises(UserError):
            self.project.name = "Other"
        with self.assertRaises(UserError):
            self.measure((self.dig, 1))
        self.project.action_resume()
        self.assertEqual(self.project.state, "finished")

    def test_paste(self):
        project = self.new_project(start=False, line_ids=[])
        text = "No\tDescription\tUnit\tQty\tRate\n1\tEarthwork\n1.1\tDigging\tcum\t1,250.50\t14.25\n1.2\tFilling\tm3\t30\t\n2\tFinishes\t\t\t\n2.1\tCornice\tmystery unit\t7\t3\n"
        self.env["construction.paste"].with_user(self.engineer).create({"project_id": project.id, "text": text}).action_add()
        self.assertEqual(project.section_ids.mapped("name"), ["1 Earthwork", "2 Finishes"])
        self.assertEqual([(line.code, line.quantity, line.rate, line.section_id.name) for line in project.line_ids],
                         [("1.1", 1250.5, 14.25, "1 Earthwork"), ("1.2", 30, 0, "1 Earthwork"), ("2.1", 7, 3, "2 Finishes")])
        self.assertEqual(project.line_ids[0].uom_id, self.m3)
        self.assertEqual(project.line_ids[2].uom_id.name, "mystery unit")
        for bad in ("", "1\tDigging\tcum\tmany\t2\n2\tx\tcum\tone\t1", "1\t\tm3\t3\t4"):
            with self.assertRaises(UserError):
                self.env["construction.paste"].create({"project_id": project.id, "text": bad}).action_add()
        self.assertEqual(len(project.line_ids), 3)
        with self.assertRaises(UserError):
            self.env["construction.paste"].create({"project_id": self.project.id, "text": text}).action_add()

    def test_numbers(self):
        for text, value in (("1,250.50", 1250.5), ("1.250,50", 1250.5), ("1 250", 1250), ("12,5", 12.5), ("12.5", 12.5), ("1,250", 1250), ("1.250.000", 1250000), ("-3", None), ("x", None), ("", None)):
            self.assertEqual(parse_number(text), value, text)
