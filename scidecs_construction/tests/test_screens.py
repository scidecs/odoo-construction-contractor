# -*- coding: utf-8 -*-
from odoo.tests import Form, tagged

from .common import ConstructionCommon


@tagged("post_install", "-at_install")
class TestScreens(ConstructionCommon):

    def test_all_screens_open(self):
        """Every action in the app menu opens for the people who see it."""
        self.measure((self.dig, 10))
        self.bill()
        root = self.env.ref("scidecs_construction.menu_scidecs_construction_root")
        seen = 0
        for user in (self.site, self.engineer, self.boss):
            env = self.env(user=user)
            for menu in env["ir.ui.menu"].search([("id", "child_of", root.id), ("id", "in", list(env["ir.ui.menu"]._visible_menu_ids()))]):
                action = menu.sudo().action
                if not action or action._name != "ir.actions.act_window" or not action.res_model.startswith("construction."):
                    continue
                seen += 1
                with self.subTest(user=user.login, menu=menu.name):
                    env[action.res_model].get_views([(False, mode) for mode in action.view_mode.split(",")] + [(False, "search")])
                    if action.target != "new":
                        env[action.res_model].search([], limit=5).read()
        self.assertGreater(seen, 25)

    def test_buttons_of_the_project(self):
        self.project.member_ids = [(4, self.site.id)]
        for user, names in ((self.site, ("items", "measurements", "work_orders", "daily", "requests")), (self.boss, ("items", "variations", "bills", "costs", "ahead", "site_stock"))):
            for name in names:
                action = getattr(self.project.with_user(user), "action_" + name)()
                env = self.env(user=user)
                if action["res_model"].startswith("construction."):
                    env[action["res_model"]].get_views(action.get("views") or [(False, mode) for mode in action["view_mode"].split(",")])
                    env[action["res_model"]].search(action["domain"])

    def test_project_form(self):
        with Form(self.env(user=self.engineer)["construction.project"]) as form:
            form.name = "Typed"
            form.partner_id = self.client
            with form.line_ids.new() as line:
                line.name = "Paving"
                line.uom_id = self.m3
                line.quantity = 3
                line.rate = 10
                self.assertEqual(line.amount, 30)
        self.assertEqual(form.record.amount_contract, 30)
        with Form(form.record.line_ids) as item:
            with item.component_ids.new() as part:
                part.product_id = self.cement
                part.quantity = 2
            self.assertEqual(item.cost_rate, 10)

    def test_measurement_form(self):
        order = self.order((self.concrete, 50, 90))
        with Form(self.env(user=self.site)["construction.measurement"]) as form:
            form.project_id = self.project
            with form.line_ids.new() as line:
                line.boq_line_id = self.concrete
                line.number, line.length = 2, 1.5
                line.work_line_ids.add(order.line_ids)
                self.assertEqual((line.quantity, line.uom_id), (3, self.m3))
        self.assertEqual(form.record.line_ids.quantity, 3)

    def test_variation_order_and_request_forms(self):
        env = self.env(user=self.engineer)
        with Form(env["construction.variation"]) as form:
            form.project_id, form.name = self.project, "More"
            with form.line_ids.new() as line:
                line.boq_line_id = self.dig
                line.quantity = 2
                self.assertAlmostEqual(line.amount, 66.66, 2)
        with Form(env["construction.work.order"]) as form:
            form.project_id, form.partner_id = self.project, self.sub
            with form.line_ids.new() as line:
                line.boq_line_id = self.dig
                line.quantity, line.rate = 5, 4
                self.assertEqual((line.name, line.amount), ("Excavation", 20))
        with Form(self.env(user=self.site)["construction.request"]) as form:
            form.project_id = self.project
            with form.line_ids.new() as line:
                line.product_id = self.cement
                self.assertEqual(line.in_store, 1000)

    def test_bill_form(self):
        self.project.retention_percent = 10
        self.measure((self.dig, 10))
        with Form(self.env(user=self.engineer)["construction.bill"].with_context(default_side="client", default_project_id=self.project.id)) as form:
            pass
        bill = form.record
        self.assertEqual(bill.line_ids.quantity, 10)
        with Form(bill) as form:
            with form.line_ids.edit(0) as line:
                line.quantity_to_date = 8
            with form.deduction_ids.new() as row:
                row.name, row.typed_amount = "Water", 5
            form.retention_percent = 5
        self.assertAlmostEqual(bill.amount_work, 266.64, 2)
        self.assertEqual((bill.amount_retention, bill.amount_deduction), (-13.33, -5))

    def test_daily_form(self):
        self.env["stock.quant"]._update_available_quantity(self.cement, self.project.location_id, 9)
        trade = self.env["construction.trade"].create({"name": "Mason T", "day_rate": 100, "company_id": self.company.id})
        with Form(self.env(user=self.site)["construction.daily"]) as form:
            form.project_id = self.project
            form.work_done = "Walls"
            with form.labour_ids.new() as row:
                row.trade_id, row.people = trade, 4
            with form.use_ids.new() as row:
                row.product_id, row.quantity = self.cement, 2
                self.assertEqual(row.on_site, 9)
        self.assertEqual(form.record.people, 4)
        self.assertEqual(form.record.sudo().labour_ids.amount, 400)

    def test_reports_render(self):
        self.project.write({"retention_percent": 10, "recovery_percent": 10})
        order = self.order((self.concrete, 50, 90))
        self.bill(kind="advance", amount_given=100)
        sheet = self.measure((self.concrete, 3, order.line_ids), witness="Client Person")
        bill = self.bill()
        variation = self.env["construction.variation"].create({"project_id": self.project.id, "name": "Pool", "line_ids": [(0, 0, {"boq_line_id": self.dig.id, "quantity": 2})]})
        daily = self.env["construction.daily"].create({"project_id": self.project.id, "work_done": "Walls"})
        for name, record, text in (("bill", bill, "RA/01"), ("bill", self.project.bill_ids - bill, "ADV/01"), ("measurement", sheet, "Client Person"), ("work_order", order, "Gang One"),
                                   ("variation", variation, "Pool"), ("boq", self.project, "Excavation"), ("daily", daily, "Walls")):
            for user in (self.boss,) + ((self.site,) if name in ("measurement", "work_order", "daily") else ()):
                with self.subTest(report=name, user=user.login):
                    html = self.env["ir.actions.report"].with_user(user)._render_qweb_html("scidecs_construction.report_" + name, record.ids)[0].decode()
                    self.assertIn(text, html)
                    if user == self.site:
                        self.assertNotIn("4,500.00", html)
