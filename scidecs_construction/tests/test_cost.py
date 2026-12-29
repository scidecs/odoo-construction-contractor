# -*- coding: utf-8 -*-
from odoo.tests import tagged

from .common import ConstructionCommon


@tagged("post_install", "-at_install")
class TestCost(ConstructionCommon):

    def vendor_bill(self, price, kind="other", product=None, **vals):
        move = self.env["account.move"].create(dict({"move_type": "in_invoice", "partner_id": self.sub.id, "invoice_date": "2026-01-10", "construction_project_id": self.project.id,
                                                      "construction_cost_kind": kind, "invoice_line_ids": [(0, 0, {"name": "Crane", "quantity": 1, "price_unit": price, "tax_ids": False,
                                                                                                                  "product_id": product and product.id})]}, **vals))
        move.action_post()
        return move

    def test_every_source_once(self):
        project = self.project
        project.action_back_to_estimate()
        self.concrete.component_ids = [(0, 0, {"kind": "material", "name": "Cement", "quantity": 10, "price": 5}), (0, 0, {"kind": "subcontract", "name": "Gang", "quantity": 1, "price": 90})]
        self.dig.cost_rate = 20
        project.action_start()
        self.assertEqual((project.budget_material, project.budget_subcontract, project.budget_other, project.budget_total), (2500, 4500, 2000, 9000))
        self.env["stock.quant"]._update_available_quantity(self.cement, project.location_id, 100)
        trade = self.env["construction.trade"].create({"name": "Mason T", "day_rate": 100, "company_id": self.company.id})
        machine = self.env["construction.machine"].create({"name": "Digger", "hour_rate": 60, "company_id": self.company.id})
        order = self.order((self.concrete, 50, 90), retention_percent=10)
        self.env["construction.daily"].create({
            "project_id": project.id, "use_ids": [(0, 0, {"product_id": self.cement.id, "quantity": 40, "boq_line_id": self.concrete.id})], "labour_ids": [(0, 0, {"trade_id": trade.id, "people": 2})],
            "machine_ids": [(0, 0, {"machine_id": machine.id, "hours": 3})]}).action_confirm()
        self.measure((self.concrete, 4, order.line_ids))
        self.bill(order)
        self.vendor_bill(77)
        self.vendor_bill(500, product=self.cement)  # stock: counts when it is used
        self.env.invalidate_all()
        self.assertEqual((project.actual_material, project.actual_labour, project.actual_machine, project.actual_subcontract, project.actual_other), (200, 200, 180, 360, 77))
        self.assertEqual(project.cost_total, 1017)
        self.assertEqual((project.earned_material, project.earned_subcontract), (200, 360))
        self.assertAlmostEqual(project.profit_done, 4 * 211.17 - 1017, 2)
        self.assertEqual(self.concrete.actual_cost, 560)
        rows = self.env["construction.cost"].search([("project_id", "=", project.id)])
        self.assertEqual(sum(rows.mapped("amount")), 1017)
        self.assertEqual(len(rows), len(set(rows.ids)))

    def test_credits_lower_the_cost(self):
        order = self.order((self.concrete, 50, 90))
        self.measure((self.concrete, 4, order.line_ids))
        bill = self.bill(order)
        self.credit(bill.move_ids, price=60)
        vendor = self.vendor_bill(100, "machine")
        self.env["account.move.reversal"].with_context(active_model="account.move", active_ids=vendor.ids).create({"journal_id": vendor.journal_id.id}).refund_moves()
        note = vendor.reversal_move_ids if "reversal_move_ids" in vendor._fields else vendor.reversal_move_id
        self.assertEqual(note.construction_project_id, self.project)
        note.action_post()
        self.env.invalidate_all()
        self.assertEqual((self.project.actual_subcontract, self.project.actual_machine), (300, 0))
        self.credit(bill.move_ids.filtered(lambda move: not move.reversed_entry_id), price=300)
        self.env.invalidate_all()
        self.assertEqual(self.project.actual_subcontract, 0)

    def test_draft_and_cancelled_do_not_count(self):
        order = self.order((self.concrete, 50, 90))
        self.measure((self.concrete, 4, order.line_ids))
        bill = self.bill(order, confirm=False)
        self.assertEqual(self.project.cost_total, 0)
        bill.action_confirm()
        self.env.invalidate_all()
        self.assertEqual(self.project.cost_total, 360)
        bill.action_cancel()
        self.env.invalidate_all()
        self.assertEqual(self.project.cost_total, 0)
