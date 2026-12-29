# -*- coding: utf-8 -*-
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import ConstructionCommon


@tagged("post_install", "-at_install")
class TestBill(ConstructionCommon):

    def test_first_and_second_bill(self):
        self.measure((self.dig, 33.333))
        one = self.bill()
        self.assertEqual((one.name[-5:], one.amount_work, one.status), ("RA/01", round(33.333 * 33.33, 2), "posted"))
        self.measure((self.dig, 33.333), (self.concrete, 7.777))
        two = self.bill()
        line = two.line_ids[0]
        self.assertEqual((line.quantity_before, line.quantity_to_date, line.quantity), (33.333, 66.666, 33.333))
        self.assertAlmostEqual(line.amount, round(66.666 * 33.33, 2) - one.amount_work, 2)
        self.assertAlmostEqual(self.project.work_billed, self.project.amount_done, 2)
        self.assertEqual(self.project.amount_to_bill, 0)
        self.reconciles(self.project)

    def test_many_small_bills_add_up(self):
        """Rounding never piles up: after any number of bills the total is quantity x rate."""
        self.project.write({"retention_percent": 7.5, "recovery_percent": 13})
        self.bill(kind="advance", amount_given=300)
        for _turn in range(9):
            self.measure((self.dig, 1.111), (self.concrete, 0.333))
            self.bill()
        self.assertAlmostEqual(self.project.work_billed, round(9.999 * 33.33, 2) + round(2.997 * 211.17, 2), 2)
        self.reconciles(self.project)

    def test_retention_advance_and_deductions(self):
        self.project.write({"retention_percent": 10, "recovery_percent": 25, "term_deduction_ids": [(0, 0, {"name": "Welfare levy", "percent": 1})]})
        advance = self.bill(kind="advance", amount_given=500)
        self.assertEqual(advance.amount_total, 500)
        self.assertEqual((self.project.advance_open, self.balance("construction_advance_client_id")), (500, -500))
        self.measure((self.dig, 40))
        bill = self.bill(confirm=False)
        bill.write({"deduction_ids": [(0, 0, {"name": "Water", "typed_amount": 12.34}), (0, 0, {"name": "Bonus", "way": "add", "typed_amount": 50})]})
        bill.action_confirm()
        self.post(bill)
        work = round(40 * 33.33, 2)
        self.assertEqual((bill.amount_work, bill.amount_retention, bill.amount_advance), (work, -133.32, -333.3))
        self.assertAlmostEqual(bill.amount_deduction, -13.33 - 12.34 + 50, 2)
        self.assertAlmostEqual(bill.amount_tax, round(work * 0.18, 2), 2)
        self.assertAlmostEqual(bill.amount_total, work * 1.18 - 133.32 - 333.3 + 24.33, 1)
        self.assertEqual((self.project.retention_held, self.project.advance_open), (133.32, 166.7))
        self.assertEqual((self.balance("construction_retention_client_id"), self.balance("construction_advance_client_id")), (133.32, -166.7))
        self.measure((self.dig, 40))
        self.bill()
        self.assertEqual(self.project.advance_open, 0, "Never more than what is left")
        self.reconciles(self.project)

    def test_release(self):
        self.project.retention_percent = 10
        self.measure((self.dig, 40))
        self.bill()
        with self.assertRaises(UserError):
            self.bill(kind="release", amount_given=200)
        self.env["construction.bill"].search([("state", "=", "draft")]).unlink()
        self.bill(kind="release", amount_given=33.32)
        self.assertEqual(self.project.retention_held, 100)
        action = self.project.action_release()
        last = self.env["construction.bill"].browse(action["res_id"])
        self.assertEqual(last.amount_given, 100)
        last.action_confirm()
        self.post(last)
        self.assertEqual((self.project.retention_held, self.balance("construction_retention_client_id")), (0, 0))
        self.reconciles(self.project)

    def test_retention_limit(self):
        self.project.write({"retention_percent": 10, "retention_limit": 2})
        cap = round(self.project.amount_revised * 0.02, 2)
        self.measure((self.dig, 60))
        self.bill()
        self.measure((self.dig, 40))
        self.bill()
        self.measure((self.concrete, 10))
        bill = self.bill()
        self.assertEqual(self.project.retention_held, cap)
        self.assertEqual(bill.amount_retention, 0)

    def test_tax_only_on_what_is_paid(self):
        """Tax on the retention when it is released, and on the advance when it is received."""
        self.project.write({"retention_percent": 10, "recovery_percent": 100, "retention_tax_ids": [(6, 0, self.tax.ids)], "advance_tax_ids": [(6, 0, self.tax.ids)]})
        advance = self.bill(kind="advance", amount_given=100)
        self.assertEqual(advance.amount_total, 118)
        self.measure((self.dig, 10))
        bill = self.bill()
        self.assertAlmostEqual(bill.amount_tax, (333.3 - 33.33 - 100) * 0.18, 2)
        release = self.bill(kind="release", amount_given=33.33)
        self.assertAlmostEqual(release.amount_tax, 6, 2)
        self.assertAlmostEqual(self.project.total_billed, 333.3 * 1.18, 1)
        self.reconciles(self.project)

    def test_several_taxes(self):
        five, levy = self.new_tax("T5", 5, "sale"), self.new_tax("L0.75", 0.75, "sale")
        self.project.action_back_to_estimate()
        self.concrete.tax_ids = five | levy
        self.project.action_start()
        for _turn in range(3):
            self.measure((self.dig, 3.337), (self.concrete, 1.113))
            self.bill()
        self.reconciles(self.project)

    def test_included_tax_is_refused(self):
        name = "price_include_override" if "price_include_override" in self.env["account.tax"]._fields else "price_include"
        tax = self.new_tax("Inside", 10, "sale", **{name: "tax_included" if name.endswith("override") else True})
        with self.assertRaises(ValidationError):
            self.project.tax_ids = tax

    def test_part_rate(self):
        self.measure((self.concrete, 10))
        bill = self.bill(confirm=False)
        bill.line_ids.pay_percent = 80
        bill.action_confirm()
        self.assertEqual(bill.amount_work, round(2111.7 * 0.8, 2))
        self.post(bill)
        self.measure((self.concrete, 5))
        two = self.bill(confirm=False)
        self.assertEqual(two.line_ids.pay_percent, 80, "The part rate stays until it is lifted")
        two.line_ids.pay_percent = 100
        two.action_confirm()
        self.assertAlmostEqual(two.amount_work, round(15 * 211.17, 2) - bill.amount_work, 2)

    def test_client_accepts_less(self):
        self.measure((self.dig, 50))
        bill = self.bill(confirm=False)
        bill.line_ids.quantity_to_date = 44.5
        bill.action_refresh()
        self.assertEqual(bill.line_ids.quantity_to_date, 44.5)
        bill.line_ids.quantity_to_date = 51
        bill.action_confirm()
        self.assertEqual(bill.line_ids.quantity, 50, "Never more than what was measured")

    def test_less_measured_makes_a_credit_note(self):
        self.project.retention_percent = 10
        self.measure((self.dig, 50))
        self.bill()
        self.measure((self.dig, -20))
        self.assertEqual(self.dig.quantity_measured, 30)
        bill = self.bill()
        self.assertEqual(bill.move_ids.move_type, "out_refund")
        self.assertAlmostEqual(bill.amount_work, -666.6, 2)
        self.assertAlmostEqual(self.project.retention_held, 99.99, 2)
        self.reconciles(self.project)

    def test_credit_in_full(self):
        """The bill no longer counts: its quantities, retention and advance come back on the next one."""
        self.project.write({"retention_percent": 10, "recovery_percent": 50})
        self.bill(kind="advance", amount_given=1000)
        self.measure((self.dig, 40))
        bill = self.bill()
        before = bill.amount_total
        self.credit(bill.move_ids)
        self.env.invalidate_all()
        self.assertEqual((bill.status, bill.counts, bill.amount_credited), ("credited", False, before))
        self.assertEqual((self.dig.quantity_billed, self.project.retention_held, self.project.advance_open), (0, 0, 1000))
        again = self.bill()
        self.assertEqual((again.line_ids.quantity, again.amount_total), (40, before))
        self.reconciles(self.project)

    def test_credit_in_part(self):
        self.project.retention_percent = 10
        self.measure((self.dig, 40))
        bill = self.bill()
        self.credit(bill.move_ids, price=100.01)
        self.env.invalidate_all()
        self.assertEqual(bill.status, "part_credited")
        self.assertAlmostEqual(bill.net_work, 1333.2 - 100.01, 2)
        self.assertAlmostEqual(bill.net_total, bill.amount_total - round(100.01 * 1.18, 2), 2)
        self.assertEqual(self.dig.quantity_billed, 40)
        self.reconciles(self.project)

    def test_two_part_credits_in_full(self):
        self.measure((self.dig, 40))
        bill = self.bill()
        move = bill.move_ids
        self.credit(move, price=1000)
        self.credit(move, price=333.2)
        self.env.invalidate_all()
        self.assertEqual((round(bill.net_total, 2), bill.status), (0, "credited"))
        self.assertEqual(self.dig.quantity_billed, 0)
        self.reconciles(self.project)

    def test_invoice_back_to_draft_and_changed(self):
        self.measure((self.dig, 40))
        bill = self.bill()
        move = bill.move_ids
        move.button_draft()
        self.assertEqual(bill.status, "invoice_draft")
        move.write({"invoice_line_ids": [(1, move.invoice_line_ids[0].id, {"price_unit": 1})]})
        with self.assertRaises(UserError):
            move.action_post()

    def test_take_back(self):
        self.measure((self.dig, 40))
        one = self.bill(post=False)
        one.action_invoice()
        one.with_user(self.boss).action_draft()
        self.assertEqual((one.state, one.number, one.move_ids.state), ("draft", 0, "cancel"))
        one.action_confirm()
        self.post(one)
        with self.assertRaises(UserError):
            one.action_draft()
        self.measure((self.dig, 10))
        two = self.bill(post=False)
        three_sheet = self.measure((self.dig, 10))
        three = self.bill(post=False)
        with self.assertRaises(UserError):
            two.action_cancel()
        three.action_cancel()
        two.action_cancel()
        three_sheet.action_cancel()
        self.assertEqual(self.dig.quantity_billed, 40)
        self.reconciles(self.project)

    def test_release_blocks_taking_back(self):
        self.project.retention_percent = 10
        self.measure((self.dig, 40))
        bill = self.bill(post=False)
        self.bill(kind="release", amount_given=50, post=False)
        with self.assertRaises(UserError):
            bill.action_cancel()

    def test_cancelled_invoice_can_be_made_again(self):
        self.measure((self.dig, 40))
        bill = self.bill(post=False)
        bill.action_invoice()
        with self.assertRaises(UserError):
            bill.action_invoice()
        bill.move_ids.button_cancel()
        self.assertEqual(bill.status, "confirmed")
        self.post(bill)
        self.assertEqual(bill.status, "posted")

    def test_no_double_or_empty_bill(self):
        with self.assertRaises(UserError):
            self.bill()
        self.env["construction.bill"].search([]).unlink()
        self.measure((self.dig, 40))
        self.bill(confirm=False)
        with self.assertRaises(UserError):
            self.bill(confirm=False)
        self.assertEqual(self.project.action_new_bill()["res_id"], self.project.bill_ids.id)
        self.project.bill_ids.action_confirm()
        with self.assertRaises(UserError):
            self.project.bill_ids.action_confirm()
        with self.assertRaises(UserError):
            self.bill()

    def test_missing_accounts_are_named(self):
        self.company.construction_retention_client_id = False
        self.project.retention_percent = 10
        self.measure((self.dig, 40))
        bill = self.bill(post=False)
        with self.assertRaisesRegex(UserError, "Retention"):
            bill.action_invoice()

    def test_withheld_tax_is_no_cost(self):
        asset = self.company.construction_retention_client_id
        self.project.term_deduction_ids = [(0, 0, {"name": "Tax withheld", "percent": 2, "account_id": asset.id})]
        self.measure((self.dig, 100))
        bill = self.bill()
        self.assertEqual((bill.net_withheld, bill.net_deduction), (-66.66, 0))
        self.assertEqual(self.project.client_deductions, 0)
        self.assertEqual(bill.status, "posted")

    def test_paid(self):
        self.measure((self.dig, 10))
        bill = self.bill()
        self.env["account.payment.register"].with_context(active_model="account.move", active_ids=bill.move_ids.ids).create({})._create_payments()
        self.assertEqual(bill.status, "paid")

    def test_analytic_and_service(self):
        plan = self.env["account.analytic.plan"].create({"name": "Projects"})
        account = self.env["account.analytic.account"].create({"name": "Tower", "plan_id": plan.id, "company_id": self.company.id})
        service = self.env["product.product"].create({"name": "Building Work", "type": "service", "taxes_id": False})
        self.project.write({"analytic_account_id": account.id, "product_id": service.id})
        self.measure((self.dig, 10))
        move = self.bill().move_ids
        self.assertEqual((move.invoice_line_ids.product_id, move.invoice_line_ids.analytic_distribution), (service, {str(account.id): 100}))
        self.assertIn("10 m", move.invoice_line_ids.name)

    def test_last_bill_takes_the_advance(self):
        self.project.recovery_percent = 10
        self.bill(kind="advance", amount_given=500)
        self.measure((self.dig, 100))
        bill = self.bill(is_final=True)
        self.assertEqual((bill.amount_advance, self.project.advance_open), (-500, 0))
