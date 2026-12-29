# -*- coding: utf-8 -*-
import base64
import io

from dateutil.relativedelta import relativedelta
from PIL import Image

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import ConstructionCommon


@tagged("post_install", "-at_install")
class TestSite(ConstructionCommon):

    def on_site(self, product=None):
        self.env.invalidate_all()
        return self.env["stock.quant"]._get_available_quantity(product or self.cement, self.project.location_id)

    def deliver(self, quantity=200, done=None):
        request = self.env["construction.request"].with_user(self.site).create({"project_id": self.project.id, "line_ids": [(0, 0, {"product_id": self.cement.id, "quantity": quantity})]})
        request.action_submit()
        request.with_user(self.engineer).action_approve()
        move = request.sudo().line_ids.move_ids
        move.quantity = done or quantity
        move.picked = True
        move.picking_id._action_done()
        self.env.invalidate_all()
        return request

    def daily(self, user=None, **vals):
        return self.env["construction.daily"].with_user(user or self.site).create(dict({"project_id": self.project.id, "work_done": "Work"}, **vals))

    def test_request_to_site(self):
        request = self.deliver()
        self.assertEqual((request.delivery, request.state, self.on_site()), ("full", "approved", 200))
        kind = request.sudo().line_ids.move_ids.picking_id.picking_type_id
        self.assertTrue(kind.construction_supply)
        again = self.deliver(10)
        self.assertEqual(again.sudo().line_ids.move_ids.picking_id.picking_type_id, kind, "One kind of transfer for each store")
        with self.assertRaises(UserError):
            request.with_user(self.engineer).action_cancel()

    def test_part_delivery_and_backorder(self):
        request = self.deliver(200, done=150)
        self.assertEqual((request.delivery, request.line_ids.delivered, self.on_site()), ("part", 150, 150))
        rest = request.sudo().line_ids.move_ids.filtered(lambda move: move.state not in ("done", "cancel"))
        self.assertEqual(rest.product_uom_qty, 50, "The rest still belongs to the request")
        request.with_user(self.engineer).action_cancel()
        self.assertEqual((rest.state, request.state), ("cancel", "approved"))

    def test_site_can_not_approve(self):
        request = self.env["construction.request"].with_user(self.site).create({"project_id": self.project.id, "line_ids": [(0, 0, {"product_id": self.cement.id, "quantity": 1})]})
        request.action_submit()
        with self.assertRaises(UserError):
            request.action_approve()
        with self.assertRaises(UserError):
            request.line_ids.quantity = 5000
        request.action_draft()
        request.line_ids.quantity = 5
        for quantity in (0, -2):
            with self.assertRaises(ValidationError):
                request.line_ids.quantity = quantity

    def test_use_on_site(self):
        self.deliver()
        daily = self.daily(use_ids=[(0, 0, {"product_id": self.cement.id, "quantity": 30, "boq_line_id": self.concrete.id})])
        daily.action_confirm()
        self.assertEqual((self.on_site(), daily.sudo().use_ids.amount), (170, 150))
        with self.assertRaises(UserError):
            daily.use_ids.quantity = 1
        with self.assertRaises(UserError):
            daily.action_open_again()
        daily.with_user(self.engineer).action_open_again()
        self.assertEqual(self.on_site(), 200)
        daily.use_ids.quantity = 50
        daily.action_confirm()
        self.assertEqual(self.on_site(), 150)

    def test_more_than_there_is(self):
        self.deliver(20)
        daily = self.daily(use_ids=[(0, 0, {"product_id": self.cement.id, "quantity": 21})])
        with self.assertRaisesRegex(UserError, "Only 20"):
            daily.action_confirm()
        self.assertEqual((daily.state, self.on_site()), ("draft", 20))

    def test_material_deducted_from_the_gang(self):
        self.deliver()
        order = self.order((self.concrete, 50, 90))
        daily = self.daily(use_ids=[(0, 0, {"product_id": self.cement.id, "quantity": 30, "work_order_id": order.id})])
        daily.action_confirm()
        daily.with_user(self.engineer).use_ids.write({"recover": True, "recover_price": 6})
        self.measure((self.concrete, 5, order.line_ids))
        bill = self.bill(order)
        self.assertEqual((bill.amount_work, bill.amount_deduction), (450, -180))
        with self.assertRaises(UserError):
            daily.with_user(self.engineer).action_open_again()
        self.measure((self.concrete, 5, order.line_ids))
        self.assertEqual(self.bill(order).amount_deduction, 0, "Deducted once")
        self.credit(bill.move_ids)
        self.env.invalidate_all()
        self.assertEqual(daily.sudo().use_ids._recovered_on().id, False)

    def test_people_and_machines(self):
        mason = self.env["construction.trade"].create({"name": "Mason T", "day_hours": 10, "day_rate": 100, "overtime_rate": 15, "company_id": self.company.id})
        digger = self.env["construction.machine"].create({"name": "Digger", "hour_rate": 60, "idle_rate": 20, "company_id": self.company.id})
        order = self.order((self.concrete, 50, 90))
        yesterday = fields.Date.context_today(self.project) - relativedelta(days=1)
        daily = self.daily(date=yesterday, labour_ids=[(0, 0, {"trade_id": mason.id, "people": 3, "overtime": 2}), (0, 0, {"trade_id": mason.id, "people": 9, "work_order_id": order.id})],
                           machine_ids=[(0, 0, {"machine_id": digger.id, "hours": 5, "idle_hours": 2})])
        seen = daily.sudo()
        self.assertEqual((daily.people, seen.labour_ids.mapped("amount"), seen.machine_ids.amount, seen.cost), (12, [390, 0], 340, 730))
        daily.action_confirm()
        today = self.daily()
        today.action_copy_yesterday()
        self.assertEqual((today.people, len(today.machine_ids), today.sudo().machine_ids.idle_hours), (12, 1, 0))
        with self.assertRaises(ValidationError):
            today.labour_ids[0].hours = 25
        with self.assertRaises(ValidationError):
            today.labour_ids[0].people = 0

    def test_report_rules(self):
        self.daily()
        with mute_logger("odoo.sql_db"), self.assertRaises(Exception), self.cr.savepoint():
            self.daily()
        night = self.daily(shift="night", work_done=False)
        with self.assertRaises(UserError):
            night.action_confirm()
        tomorrow = self.daily(date=fields.Date.context_today(self.project) + relativedelta(days=1))
        with self.assertRaises(UserError):
            tomorrow.action_confirm()

    def test_photos(self):
        stream = io.BytesIO()
        Image.new("RGB", (800, 600), "#8a7a5c").save(stream, "JPEG")
        picture = base64.b64encode(stream.getvalue()).decode()
        daily = self.daily(photo_ids=[(0, 0, {"image": picture, "name": "Footing"})])
        daily.action_confirm()
        self.assertTrue(daily.photo_ids.image_256)
        html = self.env["ir.actions.report"]._render_qweb_html("scidecs_construction.report_daily", daily.ids)[0].decode()
        self.assertIn("data:image/jpg;base64,/9j/", html)
        self.env["construction.photo"].with_user(self.site).create({"daily_id": daily.id, "image": picture, "name": "Added later"})
        with self.assertRaises(UserError):
            daily.photo_ids[0].unlink()
        with self.assertRaises(UserError):
            daily.photo_ids[0].name = "Something else"

    def test_other_project_is_refused(self):
        other = self.new_project()
        with self.assertRaises(ValidationError):
            self.daily(use_ids=[(0, 0, {"product_id": self.cement.id, "quantity": 1, "boq_line_id": other.line_ids[0].id})])
