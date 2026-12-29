# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from .common import ConstructionCommon


@tagged("post_install", "-at_install")
class TestAccess(ConstructionCommon):

    MODELS = ("project", "section", "boq.line", "component", "measurement", "measurement.line", "work.order", "work.line", "variation", "variation.line", "bill", "bill.line", "bill.deduction",
              "daily", "labour", "machine.log", "photo", "use", "request", "request.line", "trade", "machine", "cost", "term.deduction")

    def test_people_outside_see_nothing(self):
        user = new_test_user(self.env, login="construction_nobody", groups="base.group_user", company_id=self.company.id, company_ids=[(6, 0, self.company.ids)])
        for name in self.MODELS:
            with self.subTest(model=name), self.assertRaises(AccessError):
                self.env["construction." + name].with_user(user).search([])

    def test_invoices_still_work_for_everybody_else(self):
        """An accountant without a role in this app opens and posts invoices as before."""
        user = new_test_user(self.env, login="construction_accountant", groups="account.group_account_invoice", company_id=self.company.id, company_ids=[(6, 0, self.company.ids)])
        self.measure((self.dig, 10))
        bill = self.bill(post=False)
        bill.action_invoice()
        move = bill.move_ids.with_user(user)
        move.read()
        move.action_post()
        self.assertEqual(bill.status, "posted")
        note = self.credit(move)
        self.assertEqual((note.sudo().construction_bill_id, bill.status), (bill, "credited"))

    def test_site_sees_own_projects_without_money(self):
        other = self.new_project(member_ids=[])
        Project = self.env["construction.project"].with_user(self.site)
        self.assertEqual(Project.search([]), self.project)
        with self.assertRaises(AccessError):
            other.with_user(self.site).read(["name"])
        with self.assertRaises(AccessError):
            self.project.with_user(self.site).read(["amount_revised"])
        with self.assertRaises(AccessError):
            self.dig.with_user(self.site).read(["rate"])
        with self.assertRaises(AccessError):
            self.env["construction.bill"].with_user(self.site).search([])
        with self.assertRaises(AccessError):
            Project.search([("amount_revised", ">", 1)])
        for name in ("measurement", "daily", "request"):
            with self.assertRaises(UserError):
                self.env["construction." + name].with_user(self.site).create({"project_id": other.id})

    def test_engineer_has_no_profit(self):
        with self.assertRaises(AccessError):
            self.project.with_user(self.engineer).read(["profit_done"])
        with self.assertRaises(AccessError):
            self.env["construction.cost"].with_user(self.engineer).search([])
        self.project.with_user(self.engineer).read(["amount_revised", "retention_held"])

    def test_steps_can_not_be_written(self):
        self.measure((self.dig, 10))
        bill = self.bill(confirm=False)
        order = self.order((self.concrete, 5, 5), confirm=False)
        sheet = self.measure((self.dig, 1), check=False)
        for record, vals in ((bill, {"state": "confirmed"}), (bill, {"amount_total": 1}), (bill, {"net_work": 1}), (bill, {"advance_before": 9}), (bill.line_ids, {"quantity_before": 5}),
                             (bill.line_ids, {"quantity_limit": 500}), (bill.line_ids, {"rate": 900}), (order, {"state": "confirmed"}), (sheet, {"state": "checked"}), (self.project, {"state": "closed"}),
                             (self.dig, {"quantity_measured": 90}), (sheet.line_ids, {"quantity": 90})):
            for user in (self.engineer, self.boss):
                with self.subTest(record=record, vals=vals, user=user.login), self.assertRaises(UserError):
                    record.with_user(user).write(vals)

    def test_hidden_default_values(self):
        """default_ keys in a call are values too."""
        Sheet = self.env["construction.measurement"].with_user(self.site)
        sheet = Sheet.with_context(default_state="checked", default_name="X").create({"project_id": self.project.id})
        self.assertEqual(sheet.state, "draft")
        order = self.order((self.concrete, 5, 5))
        use = self.env["construction.daily"].with_user(self.site).with_context(default_recover=True, default_recover_price=500, default_unit_cost=7).create({
            "project_id": self.project.id, "use_ids": [(0, 0, {"product_id": self.cement.id, "quantity": 1, "work_order_id": order.id})]}).sudo().use_ids
        self.assertEqual((use.recover, use.recover_price, use.unit_cost), (False, 0, 0))
        self.measure((self.dig, 10))
        bill = self.env["construction.bill"].with_user(self.engineer).with_context(default_state="confirmed", default_net_work=5, default_number=9).create(self.project._bill_values())
        self.assertEqual((bill.state, bill.number), ("draft", 0))

    def test_only_managers(self):
        self.project.retention_percent = 10
        self.measure((self.dig, 10))
        bill = self.bill(post=False)
        with self.assertRaises(UserError):
            bill.with_user(self.engineer).action_cancel()
        with self.assertRaises(UserError):
            self.project.with_user(self.engineer).action_release()
        with self.assertRaises(UserError):
            self.env["construction.settings"].with_user(self.engineer).create({}).action_save()
        with self.assertRaises(UserError):
            self.project.with_user(self.engineer).action_cancel()

    def test_whole_job_with_the_real_roles(self):
        """No step needs a right that the role does not have."""
        self.project.write({"retention_percent": 10, "recovery_percent": 20})
        site, engineer, boss = (self.env(user=user) for user in (self.site, self.engineer, self.boss))
        order = engineer["construction.work.order"].create({"project_id": self.project.id, "partner_id": self.sub.id, "line_ids": [(0, 0, {"boq_line_id": self.concrete.id, "quantity": 50, "rate": 70})]})
        order.action_confirm()
        sheet = site["construction.measurement"].create({"project_id": self.project.id, "line_ids": [
            (0, 0, {"boq_line_id": self.concrete.id, "number": 5, "work_line_ids": [(6, 0, order.line_ids.ids)]})]})
        engineer["construction.measurement"].browse(sheet.id).action_check()
        project = engineer["construction.project"].browse(self.project.id)
        for terms in (project, order):
            bill = engineer["construction.bill"].browse(terms.action_new_bill()["res_id"])
            self.assertEqual(bill.line_ids.quantity, 5)
            bill.action_confirm()
            bill.action_invoice()
            self.same(bill, bill.sudo().move_ids)
            bill.sudo().move_ids.action_post()
        release = boss["construction.bill"].browse(boss["construction.project"].browse(self.project.id).action_release()["res_id"])
        release.action_confirm()
        release.action_invoice()
        self.assertEqual(release.status, "invoice_draft")
        boss["construction.project"].browse(self.project.id).read()
        project.read()
        site["construction.project"].browse(self.project.id).read()
