# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from . import compat
from .compat import ENGINEER, MANAGER

LOCKED_TERMS = {"retention_tax_ids", "advance_tax_ids", "partner_id"}


class ConstructionTerms(models.AbstractModel):
    """What a client contract and a subcontractor's work order have in common: terms, bills, retention and advance."""
    _name = "construction.terms"
    _inherit = "construction.guard"
    _description = "Construction: terms of payment"
    _side = None

    company_id = fields.Many2one("res.company", required=True, index=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    retention_percent = fields.Float(string="Retention %", digits=(5, 2), groups=ENGINEER, help="Held back from the work value of every running bill.")
    retention_limit = fields.Float(string="Retention Stops at %", digits=(5, 2), groups=ENGINEER, help="Percentage of the contract value. 0 means no limit.")
    recovery_percent = fields.Float(string="Advance Recovery %", digits=(5, 2), groups=ENGINEER,
                                    help="Taken from the work value of every running bill until the advance is paid back. The last bill takes the rest.")
    over_contract = fields.Selection([("block", "Stop at the contract quantity"), ("allow", "Bill everything that was measured")], string="More Than the Contract",
                                     default="block", required=True, groups=ENGINEER,
                                     help="Measurements always show what was done. This decides what goes on a bill when it is more than the contract and its approved variations.")
    product_id = fields.Many2one("product.product", string="Service for Invoices", domain="[('type', '=', 'service')]", groups=ENGINEER,
                                 help="Optional. Gives invoice lines its account and, where your country needs one, its tax code.")

    bill_count = fields.Integer(compute="_compute_money", compute_sudo=True, groups=ENGINEER)
    retention_held = fields.Monetary(compute="_compute_money", compute_sudo=True, groups=ENGINEER, help="Held back so far, less what was released and credited.")
    advance_open = fields.Monetary(string="Advance Not Recovered", compute="_compute_money", compute_sudo=True, groups=ENGINEER)
    work_billed = fields.Monetary(compute="_compute_money", compute_sudo=True, groups=ENGINEER, help="Work value of confirmed bills, without tax, before retention and advance.")
    total_billed = fields.Monetary(string="Bills with Tax", compute="_compute_money", compute_sudo=True, groups=ENGINEER,
                                   help="What the bills add up to, less credit notes. The same as the Odoo invoices once all bills are invoiced.")

    @api.depends("bill_ids.net_work", "bill_ids.net_retention", "bill_ids.net_advance", "bill_ids.net_total", "bill_ids.state")
    def _compute_money(self):
        for terms in self:
            bills = terms.bill_ids.filtered("counts")
            terms.bill_count = len(terms.bill_ids.filtered(lambda bill: bill.state != "cancelled"))
            terms.retention_held = -sum(bills.mapped("net_retention"))
            terms.advance_open = sum(bills.mapped("net_advance"))
            terms.work_billed = sum(bills.mapped("net_work"))
            terms.total_billed = sum(bills.mapped("net_total"))

    @api.constrains("retention_percent", "retention_limit", "recovery_percent")
    def _check_percent(self):
        for terms in self.sudo():
            if any(not 0 <= value <= 100 for value in (terms.retention_percent, terms.retention_limit, terms.recovery_percent)):
                raise ValidationError(self.env._("A percentage is between 0 and 100."))

    @api.constrains("tax_ids", "retention_tax_ids", "advance_tax_ids", "company_id")
    def _check_taxes(self):
        for terms in self.sudo():
            check_taxes(terms, terms.tax_ids | terms.retention_tax_ids | terms.advance_tax_ids, terms.company_id)

    @api.constrains("product_id", "company_id")
    def _check_product(self):
        for terms in self.sudo():
            check_company(terms, terms.product_id, terms.company_id)

    def write(self, vals):
        if LOCKED_TERMS & set(vals) and not self.env.su:
            for terms in self:
                if terms.sudo().bill_ids.filtered("counts"):
                    raise UserError(self.env._("The partner and the taxes on retention and advance stay as they are once a bill is confirmed."))
        return super().write(vals)

    # ------------------------------------------------------------------ bills
    def _contract_value(self):
        raise NotImplementedError

    def _bill_values(self):
        return {"side": self._side, "project_id": self.id}

    def _new_bill(self, kind):
        self.ensure_one()
        self._need(MANAGER if kind == "release" else ENGINEER)
        draft = self.env["construction.bill"].search([("id", "in", self.sudo().bill_ids.ids), ("kind", "=", kind), ("state", "=", "draft")], limit=1)
        bill = draft or self.env["construction.bill"].create(dict(self._bill_values(), kind=kind, amount_given=self.retention_held if kind == "release" else 0))
        return self._open(bill, bill.display_name)

    def action_new_bill(self):
        return self._new_bill("running")

    def action_advance(self):
        return self._new_bill("advance")

    def action_release(self):
        return self._new_bill("release")

    def action_bills(self):
        self.ensure_one()
        values = self._bill_values()
        return {"type": "ir.actions.act_window", "name": self.env._("Bills"), "res_model": "construction.bill", "view_mode": "list,form",
                "domain": [(key, "=", value) for key, value in values.items()], "context": {"default_%s" % key: value for key, value in values.items()}}


def check_taxes(record, taxes, company):
    for tax in taxes:
        if not compat.is_added_tax(tax):
            raise ValidationError(record.env._("%s is included in the price. Choose a tax that is added to the amount.", tax.name))
        if tax.company_id not in company.parent_ids:
            raise ValidationError(record.env._("%(tax)s belongs to another company than %(company)s.", tax=tax.name, company=company.name))


def check_company(record, others, company):
    """Accounts, products and the like must be shared or belong to the same company."""
    for other in others:
        companies = other.company_ids if "company_ids" in other._fields else other.company_id
        if companies and not companies & company.parent_ids:
            raise ValidationError(record.env._("%(name)s belongs to another company than %(company)s.", name=other.display_name, company=company.name))


class ConstructionTermDeduction(models.Model):
    """A deduction that comes back on every bill, such as a welfare levy or water charges."""
    _name = "construction.term.deduction"
    _inherit = "construction.guard"
    _description = "Deduction on every running bill"
    _fixed = ("project_id", "work_order_id")

    project_id = fields.Many2one("construction.project", ondelete="cascade", index=True)
    work_order_id = fields.Many2one("construction.work.order", ondelete="cascade", index=True)
    company_id = fields.Many2one("res.company", compute="_compute_company_id", store=True, index=True)
    name = fields.Char(string="Deduction", required=True)
    percent = fields.Float(string="% of the Work", digits=(6, 3), required=True)
    account_id = fields.Many2one("account.account", string="Account", help="Empty: the account of the work. For money you get back or owe to somebody else, choose an asset or liability account.")
    tax_ids = fields.Many2many("account.tax", "construction_term_deduction_tax_rel", "deduction_id", "tax_id", string="Taxes")

    @api.depends("project_id.company_id", "work_order_id.company_id")
    def _compute_company_id(self):
        for term in self:
            term.company_id = term.project_id.company_id or term.work_order_id.company_id

    @api.constrains("percent", "tax_ids", "account_id", "project_id", "work_order_id")
    def _check_term(self):
        for term in self.sudo():
            if not 0 < term.percent <= 100:
                raise ValidationError(self.env._("A percentage is between 0 and 100."))
            if bool(term.project_id) == bool(term.work_order_id):
                raise ValidationError(self.env._("A deduction belongs to a project or to a work order."))
            check_taxes(term, term.tax_ids, term.company_id)
            check_company(term, term.account_id, term.company_id)
