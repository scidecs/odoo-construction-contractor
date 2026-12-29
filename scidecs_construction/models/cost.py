# -*- coding: utf-8 -*-
from odoo import fields, models, tools

from . import compat
from .project import KINDS

STOCKED = "pt.type = 'product'" if compat.ODOO_MAJOR < 18 else "pt.is_storable"


class ConstructionCost(models.Model):
    """Everything a project has cost, one row for each source. Nothing is stored twice: this is a query."""
    _name = "construction.cost"
    _description = "Cost of a project"
    _auto = False
    _order = "date desc, id desc"
    _depends = {
        "construction.use": ["project_id", "company_id", "date", "boq_line_id", "work_order_id", "product_id", "amount", "state"],
        "construction.labour": ["project_id", "company_id", "date", "boq_line_id", "trade_id", "amount", "state"],
        "construction.machine.log": ["project_id", "company_id", "date", "boq_line_id", "machine_id", "amount", "state"],
        "construction.bill": ["project_id", "company_id", "date", "work_order_id", "partner_id", "side", "counts", "net_work", "net_deduction", "amount_work", "name"],
        "construction.bill.line": ["bill_id", "boq_line_id", "amount", "name"],
        "account.move": ["construction_project_id", "construction_cost_kind", "construction_bill_id", "state", "date", "name", "partner_id"],
        "account.move.line": ["move_id", "account_id", "balance", "display_type", "product_id", "name"],
    }

    project_id = fields.Many2one("construction.project", readonly=True)
    company_id = fields.Many2one("res.company", readonly=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    date = fields.Date(readonly=True)
    kind = fields.Selection(KINDS, string="Cost", readonly=True)
    source = fields.Selection([("use", "Material Used"), ("labour", "People"), ("machine", "Machine Hours"), ("bill", "Subcontractor's Bill"), ("vendor", "Vendor Bill")], readonly=True)
    boq_line_id = fields.Many2one("construction.boq.line", string="Item", readonly=True)
    partner_id = fields.Many2one("res.partner", string="Vendor", readonly=True)
    product_id = fields.Many2one("product.product", readonly=True)
    name = fields.Char(string="Description", readonly=True)
    amount = fields.Monetary(readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE VIEW construction_cost AS
            SELECT u.id * 10 + 1 AS id, u.project_id, u.company_id, u.date, 'material' AS kind, 'use' AS source, u.boq_line_id, w.partner_id, u.product_id, NULL::varchar AS name, u.amount
              FROM construction_use u LEFT JOIN construction_work_order w ON w.id = u.work_order_id
             WHERE u.state = 'confirmed' AND u.amount != 0
            UNION ALL
            SELECT l.id * 10 + 2, l.project_id, l.company_id, l.date, 'labour', 'labour', l.boq_line_id, NULL::integer, NULL::integer, t.name, l.amount
              FROM construction_labour l JOIN construction_trade t ON t.id = l.trade_id WHERE l.state = 'confirmed' AND l.amount != 0
            UNION ALL
            SELECT m.id * 10 + 3, m.project_id, m.company_id, m.date, 'machine', 'machine', m.boq_line_id, NULL::integer, NULL::integer, k.name, m.amount
              FROM construction_machine_log m JOIN construction_machine k ON k.id = m.machine_id WHERE m.state = 'confirmed' AND m.amount != 0
            UNION ALL
            SELECT i.id * 10 + 4, b.project_id, b.company_id, b.date, 'subcontract', 'bill', i.boq_line_id, b.partner_id, NULL::integer, b.name || ': ' || i.name, i.amount
              FROM construction_bill_line i JOIN construction_bill b ON b.id = i.bill_id WHERE b.side = 'subcontract' AND b.counts AND i.amount != 0
            UNION ALL
            SELECT b.id * 10 + 5, b.project_id, b.company_id, b.date, 'subcontract', 'bill', NULL::integer, b.partner_id, NULL::integer, b.name, b.net_work - b.amount_work + b.net_deduction
              FROM construction_bill b WHERE b.side = 'subcontract' AND b.counts AND b.net_work - b.amount_work + b.net_deduction != 0
            UNION ALL
            SELECT a.id::bigint * 10 + 6, v.construction_project_id, v.company_id, v.date, COALESCE(v.construction_cost_kind, 'other'), 'vendor', NULL::integer, v.partner_id, a.product_id,
                   v.name || ': ' || COALESCE(a.name, ''), a.balance
              FROM account_move_line a JOIN account_move v ON v.id = a.move_id JOIN account_account c ON c.id = a.account_id
              LEFT JOIN product_product p ON p.id = a.product_id LEFT JOIN product_template pt ON pt.id = p.product_tmpl_id
             WHERE v.construction_project_id IS NOT NULL AND v.construction_bill_id IS NULL AND v.state = 'posted' AND a.display_type NOT IN ('line_section', 'line_note', 'cogs')
               AND LEFT(c.account_type, 7) = 'expense' AND NOT COALESCE(""" + STOCKED + """, FALSE) AND a.balance != 0
        """)
