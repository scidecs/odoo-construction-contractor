# -*- coding: utf-8 -*-
"""Situations that came up when somebody else read the code."""
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from ..models import compat
from ..wizard.construction_paste import parse_number
from .common import ConstructionCommon


@tagged("post_install", "-at_install")
class TestReview(ConstructionCommon):

    def reversal(self, move):
        return self.env["account.move.reversal"].with_context(active_model="account.move", active_ids=move.ids).create({"journal_id": move.journal_id.id, "date": move.date})

    def daily(self, *uses):
        return self.env["construction.daily"].create({"project_id": self.project.id, "work_done": "Walls", "use_ids": [(0, 0, use) for use in uses]})

    def on_site(self, quantity=100):
        self.env["stock.quant"]._update_available_quantity(self.cement, self.project.location_id, quantity)

    def test_no_second_invoice_for_the_same_work(self):
        self.measure((self.dig, 10))
        bill = self.bill()
        move = bill.move_ids
        with self.assertRaises(UserError):
            self.reversal(move).modify_moves()
        with self.assertRaises(UserError):
            move.copy()
        self.assertEqual(bill.move_ids, move)
        self.credit(move)
        self.assertEqual(bill.status, "credited")
        self.assertEqual(self.bill().amount_work, 333.3)
        self.reconciles(self.project)

    def test_cancelled_invoice_can_not_come_back(self):
        self.measure((self.dig, 10))
        bill = self.bill(post=False)
        bill.action_invoice()
        old = bill.move_ids
        bill.action_draft()
        self.assertEqual(old.state, "cancel")
        bill.action_confirm()
        self.post(bill)
        old.button_draft()
        with self.assertRaises(UserError):
            old.action_post()
        self.reconciles(self.project)

    def test_credit_note_stays_when_the_work_is_billed_again(self):
        self.measure((self.dig, 10))
        first = self.bill()
        note = self.credit(first.move_ids)
        again = self.bill()
        with self.assertRaises(UserError):
            note.button_draft()
        self.assertEqual((first.counts, again.counts), (False, True))

    def test_deleted_deduction_stays_away(self):
        self.project.term_deduction_ids = [(0, 0, {"name": "Water", "percent": 1})]
        self.measure((self.dig, 10))
        bill = self.bill(confirm=False)
        self.assertEqual(bill.deduction_ids.mapped("name"), ["Water"])
        bill.deduction_ids.unlink()
        bill.action_confirm()
        self.assertFalse(bill.deduction_ids)
        self.assertEqual(bill.amount_untaxed, 333.3)
        bill.action_draft()
        self.assertFalse(bill.deduction_ids)
        bill.action_refresh()
        self.assertEqual(bill.deduction_ids.mapped("name"), ["Water"])

    def test_typed_recovery_stays(self):
        self.project.recovery_percent = 25
        self.bill(kind="advance", amount_given=1000)
        self.measure((self.dig, 30))
        bill = self.bill(confirm=False)
        self.assertEqual(bill.recovery, 249.98)
        bill.with_user(self.engineer).recovery = 100
        bill.action_refresh()
        self.assertEqual(bill.recovery, 100)
        bill.action_confirm()
        self.assertEqual(bill.recovery, 100)
        self.post(bill)
        self.reconciles(self.project)
        self.measure((self.dig, 30))
        last = self.bill(confirm=False)
        last.recovery = 1000
        with self.assertRaises(UserError):
            last.action_confirm()  # only 900 is left
        last.is_final = True
        last.action_confirm()
        self.assertEqual((last.recovery, self.project.advance_open), (900, 0))

    def test_refresh_brings_new_retention(self):
        self.measure((self.dig, 10))
        bill = self.bill(confirm=False)
        self.project.retention_percent = 10
        bill.action_refresh()
        self.assertEqual(bill.retention_percent, 10)
        bill.with_user(self.engineer).retention_percent = 4
        bill.action_refresh()
        self.assertEqual(bill.retention_percent, 4)

    def test_engineer_with_another_role(self):
        """Somebody from purchasing may read vendor bills, but not everything on them."""
        self.measure((self.dig, 10))
        bill = self.bill(post=False)
        user = self.engineer
        for name in ("purchase.group_purchase_user", "sales_team.group_sale_salesman"):
            group = self.env.ref(name, raise_if_not_found=False)
            if group:
                user.write({compat.OWN_GROUPS_FIELD: [(4, group.id)]})
        self.env["ir.model.access" if compat.ODOO_MAJOR < 20 else "ir.access"].create(dict({"name": "read", "model_id": self.env.ref("account.model_account_move").id,
            "group_id": self.env.ref("scidecs_construction.group_construction_engineer").id}, **({"perm_read": True} if compat.ODOO_MAJOR < 20 else {"operation": "r"})))
        self.env.invalidate_all()
        bill.with_user(user).action_invoice()
        self.assertEqual(len(bill.move_ids), 1)

    def test_credit_of_another_kind_is_not_the_whole_bill(self):
        self.project.write({"retention_percent": 10, "tax_ids": [(5,)]})
        self.measure((self.dig, 30))
        bill = self.bill()
        self.credit(bill.move_ids, price=bill.amount_total)
        self.assertEqual(bill.net_total, 0)
        self.assertTrue(bill.counts)
        self.assertEqual(self.project.retention_held, bill.net_retention * -1)
        self.reconciles(self.project)

    def test_less_work_after_the_release(self):
        self.project.write({"retention_percent": 10, "tax_ids": [(5,)]})
        self.measure((self.dig, 30))
        self.bill()
        self.bill(kind="release", amount_given=self.project.retention_held)
        self.assertEqual(self.project.retention_held, 0)
        self.measure((self.dig, -10))
        bill = self.bill()
        self.assertEqual((bill.amount_retention, bill.amount_total), (0, -333.3))
        self.assertEqual(self.project.retention_held, 0)
        self.reconciles(self.project)

    def test_bill_without_money(self):
        self.measure((self.dig, 10))
        bill = self.bill(confirm=False)
        bill.line_ids.pay_percent = 0
        bill.action_confirm()
        self.assertEqual(bill.status, "nothing")
        self.project.action_finish()
        self.project.action_close()
        self.assertEqual(self.project.state, "closed")

    def test_paid_after_a_part_credit(self):
        self.measure((self.dig, 10))
        bill = self.bill()
        self.credit(bill.move_ids, price=33.3)
        self.assertEqual(bill.status, "part_credited")
        main = bill.move_ids.filtered(lambda move: not move.reversed_entry_id)
        receivable = lambda move: move.line_ids.filtered(lambda line: line.account_id.account_type == "asset_receivable" and not line.reconciled)
        if receivable(bill.move_ids - main):
            (receivable(main) | receivable(bill.move_ids - main)).reconcile()
        self.env["account.payment.register"].with_context(active_model="account.move", active_ids=main.ids).create({})._create_payments()
        self.assertEqual(bill.status, "paid")

    def test_close_waits_for_advance_and_material(self):
        order = self.order((self.dig, 50, 10))
        self.on_site()
        daily = self.daily({"product_id": self.cement.id, "quantity": 10, "work_order_id": order.id, "recover": True})
        daily.action_confirm()
        with self.assertRaises(UserError):
            order.action_close()
        order.with_user(self.engineer).write({"use_ids": [(1, daily.use_ids.id, {"recover": False})]})
        order.action_close()
        self.bill(kind="advance", amount_given=100)
        self.project.action_finish()
        with self.assertRaises(UserError):
            self.project.action_close()

    def test_goods_without_stock_cost_once(self):
        values = {"type": "consu", "is_storable": False} if "is_storable" in self.env["product.template"]._fields else {"detailed_type": "consu"}
        sand = self.env["product.product"].create(dict(values, name="Sand", standard_price=7))
        daily = self.daily({"product_id": sand.id, "quantity": 10})
        daily.action_confirm()
        self.assertEqual(daily.use_ids.amount, 0)

    def test_price_follows_the_material(self):
        order = self.order((self.dig, 50, 10))
        steel = self.env["product.product"].create(dict(compat.storable_values(self.env), name="Steel", standard_price=90))
        daily = self.daily({"product_id": self.cement.id, "quantity": 1, "work_order_id": order.id, "recover": True})
        self.assertEqual(daily.use_ids.recover_price, 5)
        daily.with_user(self.site).write({"use_ids": [(1, daily.use_ids.id, {"product_id": steel.id})]})
        self.assertEqual(daily.use_ids.recover_price, 90)

    def test_rest_called_off(self):
        request = self.env["construction.request"].create({"project_id": self.project.id, "line_ids": [(0, 0, {"product_id": self.cement.id, "quantity": 100})]})
        request.action_submit()
        request.action_approve()
        picking = request.line_ids.move_ids.picking_id
        picking.move_ids.quantity = 40
        picking.move_ids.picked = True
        picking.with_context(skip_backorder=False)._action_done()
        self.assertEqual(request.delivery, "part")
        request.action_cancel()
        self.assertEqual((request.delivery, request.state), ("short", "approved"))

    def test_draft_with_an_old_invoice(self):
        self.measure((self.dig, 10))
        bill = self.bill(post=False)
        bill.action_invoice()
        bill.action_draft()
        with self.assertRaises(UserError):
            bill.unlink()
        bill.action_cancel()
        self.assertEqual(bill.state, "cancelled")

    def test_copy_of_a_variation(self):
        variation = self.env["construction.variation"].create({"project_id": self.project.id, "name": "More", "line_ids": [(0, 0, {"boq_line_id": self.dig.id, "quantity": 10})]})
        copy = variation.copy()
        copy.action_submit()
        copy.action_approve()
        self.assertEqual(copy.line_ids.boq_line_id, self.dig)
        self.assertEqual((self.dig.quantity_revised, len(self.project.line_ids)), (110, 2))

    def test_conditions_are_not_for_the_site(self):
        order = self.order((self.dig, 50, 10), note="Bonus of 900")
        html = lambda user: self.env["ir.actions.report"].with_user(user)._render_qweb_html("scidecs_construction.work_order_document", order.ids)[0].decode()
        self.assertIn("Bonus of 900", html(self.engineer))
        self.assertNotIn("Bonus of 900", html(self.site))
        self.assertEqual((order.with_user(self.engineer).lines_open, order.with_user(self.boss).lines_open), (False, True))

    def test_account_of_another_company(self):
        other = self.env["res.company"].create({"name": "Other Builder"})
        account = compat.make_account(other, "Levy", "liability_current")
        with self.assertRaises(ValidationError):
            self.project.term_deduction_ids = [(0, 0, {"name": "Levy", "percent": 1, "account_id": account.id})]

    def test_early_payment_that_changes_the_tax(self):
        term = self.env["account.payment.term"].create({"name": "2% early", "early_discount": True, "discount_percentage": 2, "discount_days": 7, "early_pay_discount_computation": "mixed",
                                                        "line_ids": [(0, 0, {"value": "percent", "value_amount": 100, "nb_days": 30})]})
        self.client.property_payment_term_id = term
        self.measure((self.dig, 10))
        bill = self.bill(post=False)
        with self.assertRaisesRegex(UserError, "2% early"):
            bill.action_invoice()

    def test_paste_with_lines_in_a_cell(self):
        project = self.new_project(start=False)
        paste = lambda text: self.env["construction.paste"].create({"project_id": project.id, "text": text}).action_add()
        paste('3\t"Excavation in soil\nup to 2 m, 6"" pipe"\tm3\t120\t14.5\n4\tPipe 6" steel\tm\t1250,500\t3')
        first, second = project.line_ids[-2:]
        self.assertEqual((first.name, first.quantity, first.rate), ('Excavation in soil\nup to 2 m, 6" pipe', 120, 14.5))
        self.assertEqual((second.name, second.quantity), ('Pipe 6" steel', 1250.5))
        self.assertFalse(project.section_ids)
        with self.assertRaises(UserError):
            paste('5\t"Open\tm3\t1\t2\n6\tNext\tm3\t1\t2')
        self.assertEqual([parse_number(text) for text in ("1,250", "0,500", "12,500.25", "1250,5")], [1250, 0.5, 12500.25, 1250.5])
