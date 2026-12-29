# -*- coding: utf-8 -*-
from odoo.tests import tagged

from .common import ConstructionCommon


@tagged("post_install", "-at_install")
class TestDemo(ConstructionCommon):

    def test_example_data(self):
        self.env["construction.trade"]._make_first_trades()
        self.env["construction.project"]._load_demo()
        villa = self.env["construction.project"].search([("name", "=", "Lake View Villa")])
        self.assertEqual((villa.state, villa.variation_count, villa.work_order_count), ("running", 2, 3))
        self.assertGreater(villa.amount_ahead, 0)
        self.assertGreater(villa.profit_done, 0)
        self.assertEqual(villa.advance_open >= 0, True)
        self.reconciles(villa)
