# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import ConstructionCommon


@tagged("post_install", "-at_install")
class TestCompanies(ConstructionCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        data = cls.setup_other_company() if hasattr(cls, "setup_other_company") else cls.company_data_2
        cls.second = data["company"]
        cls.env.user.company_ids = [(4, cls.second.id)]

    def test_other_company_is_hidden(self):
        other = self.env["construction.project"].with_company(self.second).create({"name": "Elsewhere", "company_id": self.second.id})
        for user in (self.engineer, self.boss):
            self.assertNotIn(other, self.env["construction.project"].with_user(user).search([]))
            with self.assertRaises(AccessError):
                other.with_user(user).read(["name"])

    def test_nothing_is_mixed(self):
        tax = self.env["account.tax"].with_company(self.second).create({"name": "Other", "amount": 5, "type_tax_use": "sale", "company_id": self.second.id})
        with self.assertRaises(ValidationError):
            self.project.tax_ids = tax
        store = self.env["stock.warehouse"].search([("company_id", "=", self.second.id)], limit=1)
        self.assertTrue(store)
        with self.assertRaises(ValidationError):
            self.project.warehouse_id = store
        with self.assertRaises(UserError):
            self.project.with_user(self.boss).company_id = self.second

    def test_second_company_works_alone(self):
        env = self.env(context=dict(self.env.context, allowed_company_ids=[self.second.id]))
        env["construction.settings"].create({}).action_make_accounts()
        self.assertTrue(self.second.construction_retention_client_id)
        self.assertNotEqual(self.second.construction_retention_client_id, self.company.construction_retention_client_id)
        project = env["construction.project"].create({"name": "Second", "partner_id": self.client.id, "retention_percent": 5, "line_ids": [
            (0, 0, {"name": "Work", "uom_id": self.unit.id, "quantity": 10, "rate": 9.99})]})
        self.assertEqual((project.company_id, project.warehouse_id.company_id), (self.second, self.second))
        project.action_start()
        self.measure((project.line_ids, 5), project=project)
        # the first company is the one switched on, the bill still belongs to the second
        bill = self.bill(project)
        self.assertEqual(bill.move_ids.company_id, self.second)
        self.assertEqual(project.retention_held, 2.5)
        self.reconciles(project)
