# -*- coding: utf-8 -*-
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import new_test_user

from ..models import compat
from ..models.bill import MONEY


class ConstructionCommon(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.env.user.write({"company_ids": [(4, cls.company.id)], "company_id": cls.company.id, compat.OWN_GROUPS_FIELD: [
            (4, cls.env.ref(name).id) for name in ("scidecs_construction.group_construction_manager", "stock.group_stock_manager")]})
        env = cls.env
        env["construction.settings"].create({}).action_make_accounts()
        cls.tax = cls.new_tax("T18", 18, "sale")
        cls.tax_in = cls.new_tax("P18", 18, "purchase")
        cls.m3 = env.ref("uom.product_uom_cubic_meter")
        cls.unit = env.ref("uom.product_uom_unit")
        cls.kg = env.ref("uom.product_uom_kgm")
        cls.client = env["res.partner"].create({"name": "Client One"})
        cls.sub = env["res.partner"].create({"name": "Gang One"})
        cls.store = env["stock.warehouse"].search([("company_id", "=", cls.company.id)], limit=1)
        cls.cement = env["product.product"].create(dict(compat.storable_values(env), name="Cement", standard_price=5, uom_id=cls.kg.id, **(
            {"uom_po_id": cls.kg.id} if "uom_po_id" in env["product.template"]._fields else {})))
        env["stock.quant"]._update_available_quantity(cls.cement, cls.store.lot_stock_id, 1000)
        cls.site = cls.new_user("construction_site", "site")
        cls.engineer = cls.new_user("construction_engineer", "engineer")
        cls.boss = cls.new_user("construction_boss", "manager")
        cls.project = cls.new_project()
        cls.dig, cls.concrete = cls.project.line_ids

    @classmethod
    def new_tax(cls, name, amount, use, **vals):
        return cls.env["account.tax"].create(dict({"name": name, "amount": amount, "type_tax_use": use, "company_id": cls.company.id}, **vals))

    @classmethod
    def new_user(cls, login, role):
        return new_test_user(cls.env, login=login, groups="scidecs_construction.group_construction_" + role, company_id=cls.company.id, company_ids=[(6, 0, cls.company.ids)])

    @classmethod
    def new_project(cls, start=True, **vals):
        project = cls.env["construction.project"].create(dict({
            "name": "Tower", "partner_id": cls.client.id, "tax_ids": [(6, 0, cls.tax.ids)], "member_ids": [(6, 0, cls.site.ids)], "line_ids": [
                (0, 0, {"code": "1", "name": "Excavation", "uom_id": cls.m3.id, "quantity": 100, "rate": 33.33, "sequence": 1}),
                (0, 0, {"code": "2", "name": "Concrete", "uom_id": cls.m3.id, "quantity": 50, "rate": 211.17, "sequence": 2})]}, **vals))
        if start:
            project.action_start()
        return project

    def measure(self, *rows, project=None, check=True, **vals):
        """rows: (item, quantity) or (item, quantity, work lines)"""
        lines = [(0, 0, {"boq_line_id": row[0].id, "number": abs(row[1]), "is_deduction": row[1] < 0, "work_line_ids": [(6, 0, row[2].ids if len(row) > 2 else [])]}) for row in rows]
        sheet = self.env["construction.measurement"].create(dict({"project_id": (project or self.project).id, "line_ids": lines}, **vals))
        if check:
            sheet.action_check()
        return sheet

    def order(self, *rows, project=None, confirm=True, **vals):
        """rows: (item, quantity, rate)"""
        order = self.env["construction.work.order"].create(dict({"project_id": (project or self.project).id, "partner_id": self.sub.id, "tax_ids": [(6, 0, self.tax_in.ids)], "line_ids": [
            (0, 0, {"boq_line_id": item.id, "quantity": quantity, "rate": rate}) for item, quantity, rate in rows]}, **vals))
        if confirm:
            order.action_confirm()
        return order

    def assertMoney(self, found, expected):
        """The same amount. In Odoo 17 a money field keeps 249.98 as 249.98000000000002 until it is read from the database again."""
        found, expected = (value if isinstance(value, tuple) else (value,) for value in (found, expected))
        self.assertEqual(len(found), len(expected))
        for one, other in zip(found, expected):
            self.assertAlmostEqual(one, other, 6)

    def bill(self, terms=None, kind="running", post=True, confirm=True, **vals):
        terms = terms or self.project
        bill = self.env["construction.bill"].create(dict(terms._bill_values(), kind=kind, **vals))
        if confirm:
            bill.action_confirm()
            if post:
                self.post(bill)
        return bill

    def post(self, bill):
        bill.action_invoice()
        move = bill.move_ids.filtered(lambda m: m.state == "draft")
        self.same(bill, move)
        move.action_post()
        self.same(bill, move)
        return move

    def same(self, bill, move):
        """The bill and the invoice agree on every total, to the last cent."""
        sign = move._construction_sign()
        for one, other in (("amount_total", "amount_total"), ("amount_untaxed", "amount_untaxed"), ("amount_tax", "amount_tax")):
            self.assertEqual(round(sign * move[one], 2), round(bill[other], 2), one)
        self.assertEqual(move.partner_id, bill.partner_id)

    def credit(self, move, price=None):
        """A credit note made in Invoicing, in full or for one amount of work."""
        wizard = self.env["account.move.reversal"].with_context(active_model="account.move", active_ids=move.ids).create({"journal_id": move.journal_id.id, "date": move.date})
        note = self.env["account.move"].browse(wizard.refund_moves()["res_id"])
        if price is not None:
            keep = note.invoice_line_ids.filtered(lambda line: line.construction_kind == "work")[:1]
            note.write({"invoice_line_ids": [(2, line.id) for line in note.invoice_line_ids - keep] + [(1, keep.id, {"price_unit": price})]})
        note.action_post()
        return note

    def reconciles(self, terms):
        """What the app says was billed is what the posted documents add up to."""
        self.env.invalidate_all()
        moves = self.env["account.move"].search([("construction_bill_id", "in", terms.bill_ids.ids), ("state", "=", "posted")])
        self.assertEqual(round(sum(m._construction_sign() * m.amount_total for m in moves), 2), round(terms.total_billed, 2))
        money = moves._construction_money()
        self.assertEqual({kind: round(money[kind], 2) for kind in ("work", "retention", "advance")},
                         {"work": round(terms.work_billed, 2), "retention": round(-terms.retention_held, 2) + 0.0, "advance": round(terms.advance_open, 2)})
        self.assertEqual(set(money), set(MONEY))

    def balance(self, field):
        """What the account of the company set in ``field`` holds."""
        lines = self.env["account.move.line"].search([("account_id", "=", self.company[field].id), ("parent_state", "=", "posted")])
        return round(sum(lines.mapped("balance")), 2)
