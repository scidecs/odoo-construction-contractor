# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError

from . import compat
from .bill import MONEY
from .compat import ENGINEER
from .project import KINDS

SEES = ENGINEER + ",account.group_account_invoice,account.group_account_readonly"


class AccountMove(models.Model):
    _inherit = "account.move"

    construction_bill_id = fields.Many2one("construction.bill", string="Running Bill", readonly=True, copy=False, index="btree_not_null", ondelete="restrict", groups=SEES)
    construction_project_id = fields.Many2one("construction.project", string="Construction Project", index="btree_not_null", ondelete="restrict", groups=SEES,
                                              domain="[('company_id', '=', company_id), ('state', 'in', ('running', 'finished'))]",
                                              help="The expense lines of this vendor bill count as cost of the project. Stocked products count when they are used on site.")
    construction_cost_kind = fields.Selection(KINDS, string="Cost", default="other", groups=SEES)

    @api.model_create_multi
    def create(self, vals_list):
        moves = super().create(vals_list)
        moves.filtered("reversed_entry_id")._construction_follow_original()
        return moves

    def write(self, vals):
        result = super().write(vals)
        if vals.get("reversed_entry_id"):
            self._construction_follow_original()
        return result

    def _construction_follow_original(self):
        """A credit note belongs to the bill, or to the project, of the invoice it reverses."""
        for move in self.sudo():
            original = move.reversed_entry_id
            if original.construction_bill_id and move.construction_bill_id != original.construction_bill_id:
                move.construction_bill_id = original.construction_bill_id
            if original.construction_project_id and not move.construction_project_id:
                move.write({"construction_project_id": original.construction_project_id.id, "construction_cost_kind": original.construction_cost_kind})

    def _construction_sign(self):
        """+1 when the document adds to what the client owes us, or to what we owe the subcontractor."""
        return -1 if self.move_type in ("out_refund", "in_refund") else 1

    def _construction_money(self):
        """{kind: amount without tax} of these documents. A line somebody added to a credit note by hand counts as work."""
        result = dict.fromkeys(MONEY, 0.0)
        for move in self:
            for line in move.invoice_line_ids.filtered(lambda line: line.display_type == "product"):
                result[line.construction_kind or "work"] += move._construction_sign() * line.price_subtotal
        return result

    def _construction_difference(self):
        """Why this invoice is not the same as its bill, or False."""
        self.ensure_one()
        bill = self.sudo().construction_bill_id
        if not bill or self.reversed_entry_id:
            return False
        if bill.state != "confirmed":
            return self.env._("%s is not confirmed any more. Delete this invoice.", bill.name)
        other = bill.move_ids.filtered(lambda move: move != self and move.state != "cancel" and not move.reversed_entry_id)
        if other:
            return self.env._("%(bill)s already has the invoice %(invoice)s. Delete this one.", bill=bill.name, invoice=other[0].display_name)
        sign, same = self._construction_sign(), lambda one, other: bill.currency_id.compare_amounts(one, other) == 0
        planned = dict.fromkeys(MONEY, 0.0)
        for line in bill._money_lines():
            planned[line["kind"]] += line["amount"]
        money = self._construction_money()
        if self.currency_id == bill.currency_id and self.partner_id == bill.partner_id and same(sign * self.amount_total, bill.amount_total) and all(
                same(money[kind], planned[kind]) for kind in MONEY):
            return False
        term = self.invoice_payment_term_id
        if term.early_discount and term.early_pay_discount_computation == "mixed":
            return self.env._("The payment terms %s lower the tax for early payment, so the invoice can't be the same as the bill. Choose other payment terms for this partner.", term.name)
        return self.env._("This invoice belongs to %(bill)s and must stay the same: total %(total)s, but the invoice has %(invoice)s. Take the bill back to draft to change it.",
                          bill=bill.name, total=bill.currency_id.format(bill.amount_total), invoice=self.currency_id.format(sign * self.amount_total))

    def _post(self, soft=True):
        for move in self.filtered(lambda move: move.sudo().construction_bill_id and move.is_invoice()):
            difference = move._construction_difference()
            if difference:
                raise UserError(difference)
        return super()._post(soft=soft)

    def button_draft(self):
        """The work of a bill that was credited in full may be on a later bill already."""
        for bill in self.sudo().filtered("reversed_entry_id").construction_bill_id:
            later = bill._terms().bill_ids.filtered(lambda other: other.kind == bill.kind and other.counts and other.number > bill.number)
            if bill.status == "credited" and later:
                raise UserError(self.env._("%(bill)s was credited, and its work is on %(later)s now. Take that bill back first.", bill=bill.name, later=later[-1:].name))
        return super().button_draft()

    def copy(self, default=None):
        if self.sudo().construction_bill_id and not (default or {}).get("reversed_entry_id"):
            raise UserError(self.env._("The invoice of a running bill can't be duplicated: the same work would be billed twice. Make a new running bill."))
        return super().copy(default)


class AccountMoveReversal(models.TransientModel):
    _inherit = "account.move.reversal"

    def reverse_moves(self, is_modify=False):
        """Odoo's new invoice would not belong to the bill any more, and its work would be billed again on the next one."""
        if is_modify and self.sudo().move_ids.construction_bill_id:
            raise UserError(self.env._("This invoice belongs to a running bill. Reverse it only, and then make a new running bill: the quantities come back by themselves."))
        return super().reverse_moves(is_modify=is_modify)


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    construction_kind = fields.Selection([(kind, kind.title()) for kind in MONEY], string="Construction", readonly=True, groups=SEES)


class ResCompany(models.Model):
    _inherit = "res.company"

    construction_retention_client_id = fields.Many2one("account.account", string="Retention Held by Clients")
    construction_retention_subcontract_id = fields.Many2one("account.account", string="Retention Held from Subcontractors")
    construction_advance_client_id = fields.Many2one("account.account", string="Advances from Clients")
    construction_advance_subcontract_id = fields.Many2one("account.account", string="Advances to Subcontractors")
    construction_work_client_id = fields.Many2one("account.account", string="Income from Work")
    construction_work_subcontract_id = fields.Many2one("account.account", string="Cost of Subcontractors")


ACCOUNTS = {
    "construction_retention_client_id": "asset_current", "construction_retention_subcontract_id": "liability_current",
    "construction_advance_client_id": "liability_current", "construction_advance_subcontract_id": "asset_current"}


class ConstructionSettings(models.TransientModel):
    """Accounts of the company, for a construction manager who is not an Odoo administrator."""
    _name = "construction.settings"
    _description = "Construction: accounts"

    company_id = fields.Many2one("res.company", required=True, readonly=True, default=lambda self: self.env.company)
    construction_retention_client_id = fields.Many2one("account.account", string="Retention Held by Clients", help="Current asset: money you still get.")
    construction_retention_subcontract_id = fields.Many2one("account.account", string="Retention Held from Subcontractors", help="Current liability: money you still owe.")
    construction_advance_client_id = fields.Many2one("account.account", string="Advances from Clients", help="Current liability until the work is billed.")
    construction_advance_subcontract_id = fields.Many2one("account.account", string="Advances to Subcontractors", help="Current asset or prepayment until the work is billed.")
    construction_work_client_id = fields.Many2one("account.account", string="Income from Work", help="Empty: the account of the sales journal.")
    construction_work_subcontract_id = fields.Many2one("account.account", string="Cost of Subcontractors", help="Empty: the account of the purchase journal.")

    @api.model
    def default_get(self, names):
        values, company = super().default_get(names), self.env.company.sudo()
        values.update({name: company[name].id for name in names if name.startswith("construction_")})
        return values

    def _need_manager(self):
        if not self.env.user.has_group(compat.MANAGER):
            raise UserError(self.env._("Only a construction manager can change the accounts."))
        if self.company_id != self.env.company:
            raise UserError(self.env._("Switch to %s first.", self.company_id.name))

    def action_save(self):
        self._need_manager()
        names = [name for name in self._fields if name.startswith("construction_")]
        for name in names:
            account = self[name].sudo()
            companies = account.company_ids if "company_ids" in account._fields else account.company_id
            if account and not companies & self.company_id.sudo().parent_ids:
                raise UserError(self.env._("%s belongs to another company.", account.display_name))
            if account.account_type in ("asset_receivable", "liability_payable"):
                raise UserError(self.env._("%s is a customer or vendor account. Choose a current asset or liability account.", account.display_name))
        self.company_id.sudo().write({name: self[name].id for name in names})
        return {"type": "ir.actions.act_window_close"}

    def action_make_accounts(self):
        """Makes the missing accounts for retention and advances."""
        self._need_manager()
        company = self.company_id.sudo()
        for name, kind in ACCOUNTS.items():
            if not self[name]:
                self[name] = compat.make_account(company, self._fields[name]._description_string(self.env), kind)
        return self.action_save()
