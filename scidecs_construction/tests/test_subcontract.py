# -*- coding: utf-8 -*-
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import ConstructionCommon


@tagged("post_install", "-at_install")
class TestSubcontract(ConstructionCommon):

    def test_measured_once_billed_twice(self):
        order = self.order((self.concrete, 50, 90), retention_percent=5)
        self.measure((self.concrete, 12.5, order.line_ids))
        client, gang = self.bill(), self.bill(order)
        self.assertEqual((client.line_ids.quantity, gang.line_ids.quantity), (12.5, 12.5))
        self.assertEqual((gang.move_ids.move_type, gang.amount_work, gang.amount_retention), ("in_invoice", 1125, -56.25))
        self.assertEqual((order.retention_held, self.balance("construction_retention_subcontract_id")), (56.25, -56.25))
        self.assertEqual(self.concrete.quantity_ahead, 0)
        self.reconciles(order)
        self.reconciles(self.project)

    def test_paid_ahead(self):
        order = self.order((self.concrete, 50, 90))
        self.measure((self.concrete, 20, order.line_ids))
        self.bill(order)
        self.assertEqual((self.concrete.quantity_ahead, self.concrete.amount_ahead, self.project.amount_ahead), (20, 1800, 1800))
        action = self.project.action_ahead()
        self.assertEqual(self.env["construction.boq.line"].search(action["domain"]), self.concrete)
        self.bill()
        self.assertEqual((self.concrete.quantity_ahead, self.project.amount_ahead), (0, 0))

    def test_two_gangs_and_steps(self):
        """Gangs that share an item are added up; a gang that does one step of it is compared alone."""
        one, two = self.order((self.concrete, 25, 90)), self.order((self.concrete, 25, 100))
        step = self.order((self.concrete, 50, 20))
        step.line_ids.covers = "step"
        self.measure((self.concrete, 10, one.line_ids | step.line_ids), (self.concrete, 5, two.line_ids | step.line_ids))
        self.assertEqual((one.line_ids.quantity_measured, two.line_ids.quantity_measured, step.line_ids.quantity_measured), (10, 5, 15))
        self.bill()
        for order in (one, two, step):
            self.bill(order)
        self.assertEqual((self.concrete.quantity_sub, self.concrete.quantity_ahead), (15, 0))
        sheet = self.measure((self.concrete, 4, one.line_ids))
        self.bill(one)
        self.assertEqual(self.concrete.quantity_ahead, 4)
        with self.assertRaises(UserError):
            sheet.action_cancel()

    def test_over_the_order(self):
        order = self.order((self.concrete, 10, 90))
        self.measure((self.concrete, 12, order.line_ids))
        self.assertEqual(self.bill(order).line_ids.quantity, 10)
        order.over_contract = "allow"
        self.assertEqual(self.bill(order).line_ids.quantity, 2)

    def test_work_without_an_item(self):
        order = self.order(line_ids=[(0, 0, {"name": "Scaffolding", "uom_id": self.unit.id, "quantity": 30, "rate": 11})])
        self.env["construction.measurement"].create({"project_id": self.project.id, "line_ids": [
            (0, 0, {"for_client": False, "work_line_ids": [(6, 0, order.line_ids.ids)], "number": 30})]}).action_check()
        self.assertEqual(self.bill(order).amount_work, 330)

    def test_units_must_agree(self):
        order = self.order(line_ids=[(0, 0, {"name": "Shuttering", "boq_line_id": self.concrete.id, "uom_id": self.unit.id, "quantity": 30, "rate": 11, "covers": "step"})])
        with self.assertRaises(ValidationError):
            self.measure((self.concrete, 3, order.line_ids))
        self.env["construction.measurement"].create({"project_id": self.project.id, "line_ids": [
            (0, 0, {"boq_line_id": self.concrete.id, "for_client": False, "work_line_ids": [(6, 0, order.line_ids.ids)], "number": 30})]}).action_check()
        self.assertEqual((order.line_ids.quantity_measured, self.concrete.quantity_measured), (30, 0))

    def test_changes_after_confirming(self):
        order = self.order((self.concrete, 50, 90))
        with self.assertRaises(UserError):
            order.line_ids.with_user(self.engineer).quantity = 60
        order.line_ids.with_user(self.boss).write({"quantity": 60, "rate": 95})
        self.measure((self.concrete, 20, order.line_ids))
        self.bill(order)
        with self.assertRaises(UserError):
            order.line_ids.with_user(self.boss).rate = 80
        with self.assertRaises(UserError):
            order.line_ids.with_user(self.boss).quantity = 10
        with self.assertRaises(UserError):
            order.action_cancel()

    def test_vendor_credit_and_advance(self):
        order = self.order((self.concrete, 50, 90), recovery_percent=50)
        self.bill(order, kind="advance", amount_given=400)
        self.assertEqual(self.balance("construction_advance_subcontract_id"), 400)
        self.measure((self.concrete, 5, order.line_ids))
        bill = self.bill(order)
        self.assertEqual((bill.amount_advance, order.advance_open), (-225, 175))
        self.credit(bill.move_ids)
        self.env.invalidate_all()
        self.assertEqual((order.advance_open, order.line_ids.quantity_billed), (400, 0))
        self.reconciles(order)

    def test_close(self):
        order = self.order((self.concrete, 50, 90), retention_percent=5)
        self.measure((self.concrete, 5, order.line_ids))
        self.bill(order)
        with self.assertRaises(UserError):
            order.action_close()
        self.bill(order, kind="release", amount_given=order.retention_held)
        order.action_close()
        with self.assertRaises(UserError):
            self.bill(order)
