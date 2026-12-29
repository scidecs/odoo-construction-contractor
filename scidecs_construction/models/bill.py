# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_round

from . import compat
from .boq import QTY
from .compat import ENGINEER, MANAGER, aggregator
from .measurement import less
from .terms import check_company, check_taxes

# What a line of an invoice stands for. "withheld" is a deduction that goes to an asset or liability account, so it is no cost.
MONEY = ("work", "retention", "advance", "deduction", "withheld")


class ConstructionBill(models.Model):
    """A bill to the client or from a subcontractor. Amounts that lower the bill are negative.

    What was billed before is always the sum of the bills that count: confirmed, not cancelled and not credited in full.
    """
    _name = "construction.bill"
    _inherit = ["construction.guard", "mail.thread", "mail.activity.mixin"]
    _description = "Running account bill"
    _order = "date desc, id desc"
    _steps = ("state", "number", "retained_before", "retention_open", "retention_cap", "advance_before", "recovery_typed", "retention_typed")
    _fixed = ("side", "kind", "project_id", "work_order_id")

    side = fields.Selection([("client", "To the Client"), ("subcontract", "From a Subcontractor")], required=True, default="client", index=True)
    kind = fields.Selection([("running", "Running Bill"), ("advance", "Advance"), ("release", "Retention Release")], required=True, default="running", index=True)
    is_final = fields.Boolean(string="Last Bill", help="Recovers all that is left of the advance.")
    number = fields.Integer(readonly=True, copy=False)
    name = fields.Char(string="Bill", compute="_compute_name", store=True)
    project_id = fields.Many2one("construction.project", required=True, index=True, ondelete="restrict", domain="[('state', 'in', ('running', 'finished'))]")
    work_order_id = fields.Many2one("construction.work.order", index=True, ondelete="restrict", domain="[('project_id', '=', project_id), ('state', '=', 'confirmed')]")
    partner_id = fields.Many2one("res.partner", string="Client or Subcontractor", compute="_compute_partner_id", store=True)
    company_id = fields.Many2one(related="project_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="project_id.currency_id")
    date = fields.Date(required=True, default=fields.Date.context_today, copy=False)
    vendor_ref = fields.Char(string="Subcontractor's Bill No.", copy=False)
    note = fields.Text()
    state = fields.Selection([("draft", "Draft"), ("confirmed", "Confirmed"), ("cancelled", "Cancelled")], default="draft", required=True, readonly=True, copy=False, tracking=True, index=True)

    line_ids = fields.One2many("construction.bill.line", "bill_id")
    deduction_ids = fields.One2many("construction.bill.deduction", "bill_id")
    amount_given = fields.Monetary(string="Amount", help="Of the advance, or of the retention to release.")
    retention_percent = fields.Float(string="Retention %", digits=(5, 2), compute="_compute_retention_percent", store=True, readonly=False, precompute=True)
    retained_before = fields.Monetary(string="Held Back in Total", readonly=True, help="By all bills before, also what was released since. The limit is compared with this.")
    retention_open = fields.Monetary(string="Held Back Before", readonly=True, help="Held back before this bill and not released yet.")
    retention_typed = fields.Boolean(readonly=True)
    retention_cap = fields.Monetary(string="Retention Limit", readonly=True)
    advance_before = fields.Monetary(string="Advance Open Before", readonly=True)
    recovery = fields.Monetary(string="Advance Recovery", compute="_compute_recovery", store=True, readonly=False)
    recovery_typed = fields.Boolean(readonly=True)

    amount_work = fields.Monetary(string="Work", compute="_compute_work", store=True)
    amount_retention = fields.Monetary(string="Retention", compute="_compute_totals", store=True)
    amount_advance = fields.Monetary(string="Advance", compute="_compute_totals", store=True)
    amount_deduction = fields.Monetary(string="Other Deductions", compute="_compute_totals", store=True)
    amount_untaxed = fields.Monetary(string="Before Tax", compute="_compute_totals", store=True)
    amount_tax = fields.Monetary(string="Tax", compute="_compute_totals", store=True)
    amount_total = fields.Monetary(string="Total", compute="_compute_totals", store=True)

    move_ids = fields.One2many("account.move", "construction_bill_id", groups="account.group_account_invoice,account.group_account_readonly")
    move_count = fields.Integer(compute="_compute_net", store=True)
    invoice_name = fields.Char(string="Invoice", compute="_compute_net", store=True)
    counts = fields.Boolean(compute="_compute_net", store=True, index=True, help="Confirmed, and not credited in full.")
    status = fields.Selection([
        ("draft", "Draft"), ("confirmed", "To Invoice"), ("nothing", "Nothing to Invoice"), ("invoice_draft", "Invoice in Draft"), ("posted", "Invoiced"), ("part_credited", "Credited in Part"), ("paid", "Paid"),
        ("credited", "Credited"), ("cancelled", "Cancelled")], compute="_compute_net", store=True, index=True)
    net_work = fields.Monetary(string="Work Less Credits", compute="_compute_net", store=True)
    net_retention = fields.Monetary(compute="_compute_net", store=True)
    net_advance = fields.Monetary(compute="_compute_net", store=True)
    net_deduction = fields.Monetary(compute="_compute_net", store=True)
    net_withheld = fields.Monetary(compute="_compute_net", store=True)
    net_total = fields.Monetary(string="Total Less Credits", compute="_compute_net", store=True)
    amount_credited = fields.Monetary(string="Credited", compute="_compute_net", store=True)

    # ------------------------------------------------------------------ names and links
    def _terms(self):
        """The contract behind the bill: the project for the client, the work order for a subcontractor."""
        self.ensure_one()
        return self.work_order_id if self.side == "subcontract" else self.project_id

    @api.depends("number", "kind", "project_id.code", "work_order_id.name", "state")
    def _compute_name(self):
        short = {"running": "RA", "advance": "ADV", "release": "RET"}
        labels = {"running": self.env._("running bill"), "advance": self.env._("advance"), "release": self.env._("retention release")}
        for bill in self:
            base = bill.work_order_id.name if bill.side == "subcontract" else bill.project_id.code
            bill.name = "%s/%s/%02d" % (base, short[bill.kind], bill.number) if bill.number else self.env._("%(base)s, draft %(kind)s", base=base or "", kind=labels[bill.kind])

    @api.depends("side", "project_id.partner_id", "work_order_id.partner_id")
    def _compute_partner_id(self):
        for bill in self:
            bill.partner_id = bill._terms().partner_id

    @api.depends("kind", "project_id", "work_order_id")
    def _compute_retention_percent(self):
        for bill in self:
            bill.retention_percent = bill._terms().sudo().retention_percent if bill.kind == "running" else 0.0

    # ------------------------------------------------------------------ amounts
    @api.depends("line_ids.amount")
    def _compute_work(self):
        for bill in self:
            bill.amount_work = sum(bill.line_ids.mapped("amount"))

    @api.depends("amount_work", "advance_before", "is_final", "kind")
    def _compute_recovery(self):
        for bill in self:
            bill.recovery = bill.recovery if bill.recovery_typed and not bill.is_final else bill._planned_recovery()

    def _planned_recovery(self):
        before = max(self.advance_before, 0.0)
        part = self.amount_work * self._terms().sudo().recovery_percent / 100.0
        return 0.0 if self.kind != "running" else before if self.is_final else min(max(self.currency_id.round(part), 0.0), before)

    def _retention(self):
        """Percentage of the work of this bill, not beyond the limit. When the work goes down, so does the retention, as far as it is still held."""
        held = self.currency_id.round(self.amount_work * self.retention_percent / 100.0)
        if self.retention_cap:
            held = min(held, max(self.retention_cap - self.retained_before, 0.0))
        return max(held, -max(self.retention_open, 0.0))

    @api.depends("kind", "amount_given", "retention_percent", "retained_before", "retention_open", "retention_cap", "recovery", "amount_work", "line_ids.amount", "line_ids.tax_ids",
                 "deduction_ids.signed", "deduction_ids.tax_ids", "deduction_ids.account_id", "partner_id")
    def _compute_totals(self):
        for bill in self:
            bill.amount_retention = -bill._retention() if bill.kind == "running" else bill.amount_given if bill.kind == "release" else 0.0
            bill.amount_advance = -bill.recovery if bill.kind == "running" else bill.amount_given if bill.kind == "advance" else 0.0
            bill.amount_deduction = sum(bill.deduction_ids.mapped("signed"))
            lines = bill._money_lines()
            totals = compat.tax_totals([({}, line["product"], line["taxes"], line["amount"], 1.0) for line in lines], bill.partner_id, bill.currency_id, bill.company_id) \
                if lines and bill.currency_id else (0.0, 0.0, 0.0)
            bill.amount_untaxed, bill.amount_tax, bill.amount_total = totals

    def _money_lines(self):
        """The lines of the invoice, one for each item and each deduction. The totals of the bill are worked out from the same list."""
        self.ensure_one()
        terms, none = self._terms().sudo(), self.env["account.account"]
        product = terms.product_id
        lines = [{"kind": "work", "name": line._invoice_text(), "amount": line.amount, "taxes": line.tax_ids, "account": none, "product": product} for line in self.line_ids]
        other = {"product": self.env["product.product"]}
        if self.kind == "release":
            lines.append(dict(other, kind="retention", name=self.env._("Release of retention"), amount=self.amount_retention, taxes=terms.retention_tax_ids, account=self._account("retention")))
        elif self.amount_retention:
            lines.append(dict(other, kind="retention", name=self.env._("Retention %s%%", "%g" % self.retention_percent), amount=self.amount_retention, taxes=terms.retention_tax_ids,
                              account=self._account("retention")))
        if self.amount_advance:
            lines.append(dict(other, kind="advance", name=self.env._("Advance") if self.kind == "advance" else self.env._("Recovery of advance"), amount=self.amount_advance,
                              taxes=terms.advance_tax_ids, account=self._account("advance")))
        for row in self.deduction_ids.sudo():
            withheld = (row.account_id.account_type or "").startswith(("asset", "liability"))
            lines.append(dict(other, kind="withheld" if withheld else "deduction", name=row.name, amount=row.signed, taxes=row.tax_ids, account=row.account_id,
                              product=product if not row.account_id else other["product"]))
        return [line for line in lines if not self.currency_id.is_zero(line["amount"])]

    def _account(self, what):
        return self.company_id.sudo()["construction_%s_%s_id" % (what, self.side)]

    # ------------------------------------------------------------------ the invoice is the truth once it is posted
    @api.depends("state", "amount_work", "amount_retention", "amount_advance", "amount_deduction", "amount_total", "move_ids.state", "move_ids.payment_state", "move_ids.name",
                 "move_ids.amount_total", "move_ids.reversed_entry_id", "move_ids.invoice_line_ids.price_subtotal", "move_ids.invoice_line_ids.construction_kind")
    def _compute_net(self):
        for bill in self.sudo():
            alive = bill.move_ids.filtered(lambda move: move.state != "cancel")
            posted = alive.filtered(lambda move: move.state == "posted")
            main, credits = alive.filtered(lambda move: not move.reversed_entry_id), posted.filtered("reversed_entry_id")
            planned = dict.fromkeys(MONEY, 0.0)
            lines = bill._money_lines() if bill.state == "confirmed" else []
            for line in lines:
                planned[line["kind"]] += line["amount"]
            money, total, credited = planned, bill.amount_total if bill.state == "confirmed" else 0.0, 0.0
            gone = False
            if bill.state == "confirmed" and main & posted:
                money, total = posted._construction_money(), sum(move._construction_sign() * move.amount_total for move in posted)
                credited = -sum(move._construction_sign() * move.amount_total for move in credits)
                zero = bill.currency_id.is_zero
                gone = bool(credits) and zero(total) and all(zero(value) for value in money.values())
                if gone:
                    money, total = dict.fromkeys(MONEY, 0.0), 0.0
            for kind in MONEY:
                bill["net_%s" % kind] = bill.currency_id.round(money[kind]) if bill.currency_id else money[kind]
            bill.net_total, bill.amount_credited = total, credited
            bill.counts = bill.state == "confirmed" and not gone
            bill.move_count = len(bill.move_ids)
            bill.invoice_name = ", ".join(move.name for move in (main & posted) if move.name) or False
            if bill.state != "confirmed":
                bill.status = bill.state
            elif gone:
                bill.status = "credited"
            elif not main:
                bill.status = "confirmed" if lines else "nothing"
            elif not main & posted:
                bill.status = "invoice_draft"
            elif all(move.payment_state in ("paid", "in_payment") for move in main):
                bill.status = "paid"
            else:
                bill.status = "part_credited" if credits else "posted"

    # ------------------------------------------------------------------ rules
    @api.constrains("side", "work_order_id", "project_id", "kind")
    def _check_links(self):
        for bill in self.sudo():
            if (bill.side == "subcontract") != bool(bill.work_order_id):
                raise ValidationError(self.env._("A bill from a subcontractor needs a work order, and a bill to the client has none."))
            if bill.work_order_id and bill.work_order_id.project_id != bill.project_id:
                raise ValidationError(self.env._("The work order belongs to another project."))

    @api.constrains("retention_percent", "amount_given", "recovery")
    def _check_numbers(self):
        for bill in self:
            if not 0 <= bill.retention_percent <= 100 or bill.amount_given < 0 or bill.recovery < 0:
                raise ValidationError(self.env._("Percentages are between 0 and 100, and amounts can't be negative."))

    @api.model_create_multi
    def create(self, vals_list):
        bills = super().create(vals_list)
        for bill in bills:
            terms = bill._terms()
            terms._need_state("running", "finished") if bill.side == "client" else bill._need_order()
            if self.search_count([("side", "=", bill.side), ("project_id", "=", bill.project_id.id), ("work_order_id", "=", bill.work_order_id.id), ("kind", "=", bill.kind),
                                  ("state", "=", "draft"), ("id", "!=", bill.id)]):
                raise UserError(self.env._("There is already a draft of this kind for %s. Finish or delete it first.", terms.display_name))
            bill._fill(rows=True)
        return bills

    def write(self, vals):
        result = super().write(vals)
        if not self.env.su:  # what a person typed stays, also when the bill is brought up to date
            for bill in self.sudo():
                if "recovery" in vals:
                    bill.recovery_typed = bill.currency_id.compare_amounts(bill.recovery, bill._planned_recovery()) != 0
                if "retention_percent" in vals:
                    bill.retention_typed = bill.retention_percent != bill._terms().retention_percent
        return result

    def unlink(self):
        for bill in self:
            if bill.sudo().move_ids:
                raise UserError(self.env._("%s had an invoice in Invoicing and can't be deleted. Cancel it instead.", bill.name))
        return super().unlink()

    def _need_order(self):
        if self.work_order_id.state != "confirmed":
            raise UserError(self.env._("Work order %s is not confirmed.", self.work_order_id.name))
        self.project_id._need_state("running", "finished")

    def _check_open(self, names=None):
        for bill in self:
            if bill.state != "draft" and (names is None or names - {"message_follower_ids", "activity_ids", "note"}):
                raise UserError(self.env._("%s is confirmed or cancelled and can't be changed.", bill.name))

    def copy(self, default=None):
        raise UserError(self.env._("A bill can't be copied. Make a new one: it fills itself from the measurement book."))

    # ------------------------------------------------------------------ filling a draft
    def _others(self):
        """Bills of the same contract that count."""
        return self._terms().sudo().bill_ids.filtered(lambda bill: bill.counts and bill != self)

    def _before(self):
        others = self._others()
        cap = self._terms().sudo()
        return {"retained_before": -sum(others.filtered(lambda bill: bill.kind == "running").mapped("net_retention")),
                "retention_open": -sum(others.mapped("net_retention")),
                "retention_cap": self.currency_id.round(cap._contract_value() * cap.retention_limit / 100.0),
                "advance_before": sum(others.mapped("net_advance"))}

    def _items(self):
        """The items of the contract with what may be billed of each."""
        if self.side == "client":
            return [(line, {"boq_line_id": line.id}, line.quantity_done) for line in self.project_id.sudo().line_ids]
        order = self.work_order_id.sudo()
        return [(line, {"work_line_id": line.id, "boq_line_id": line.boq_line_id.id},
                 line.quantity_measured if order.over_contract == "allow" else min(line.quantity_measured, line.quantity)) for line in order.line_ids]

    def _fill(self, rows=False):
        """Bring a draft up to date with the measurement book and with the bills before it. What the user typed for quantity and part rate stays.
        ``rows``: also the deductions of the contract and of material. Not when the bill is confirmed: a row that was deleted must stay away."""
        for bill in self._system():
            add_rows = rows or not bill.line_ids
            bill.write(bill._before())
            if bill.kind != "running":
                continue
            typed = {(line.work_line_id or line.boq_line_id): line for line in bill.line_ids}
            for item, links, billable in bill._items():
                values = bill._item_values(item, billable)
                line = typed.pop(item, None)
                if line:
                    keep = less(line.quantity_to_date, line.quantity_limit)  # typed lower: the client accepted less
                    values.pop("pay_percent")
                    if keep:
                        values["quantity_to_date"] = min(line.quantity_to_date, billable)
                    line.write(values)
                elif values["quantity_to_date"] or values["quantity_before"] or values["amount_before"]:
                    self.env["construction.bill.line"].sudo().with_context({}).create(dict(values, bill_id=bill.id, **links))
            for line in typed.values():
                line.unlink()
            if add_rows:
                bill._fill_deductions()

    def _item_values(self, item, billable):
        done = item.bill_line_ids.filtered(lambda line: line.counts and line.side == self.side and line.bill_id != self)
        last = done.sorted(lambda line: (line.bill_id.number, line.id))[-1:]
        return {"quantity_before": sum(done.mapped("quantity")), "amount_before": sum(done.mapped("amount")), "quantity_limit": billable, "quantity_to_date": billable,
                "quantity_contract": item.quantity_revised if self.side == "client" else item.quantity, "rate": item.rate, "pay_percent": last.pay_percent if last else 100.0,
                "tax_ids": [(6, 0, ((item.tax_ids if self.side == "client" else self.env["account.tax"]) or self._terms().sudo().tax_ids).ids)]}

    def _fill_deductions(self):
        rows = self.env["construction.bill.deduction"].sudo().with_context({})
        there = self.deduction_ids.term_id
        for term in self._terms().term_deduction_ids - there:
            if not self.line_ids and not self.deduction_ids:
                break
            rows.create({"bill_id": self.id, "term_id": term.id, "name": term.name, "percent": term.percent, "account_id": term.account_id.id, "tax_ids": [(6, 0, term.tax_ids.ids)]})
        if self.side == "subcontract":
            for use in self.work_order_id.use_ids.filtered(lambda use: use.recover and use.state == "confirmed" and not use._recovered_on()):
                rows.create({"bill_id": self.id, "use_id": use.id, "name": use._recover_text(), "typed_amount": use.recover_amount})

    def action_refresh(self):
        self._need(ENGINEER)
        self._check_open({"line_ids"})
        for bill in self.sudo().filtered(lambda bill: bill.kind == "running" and not bill.retention_typed):
            bill.retention_percent = bill._terms().retention_percent
        self._fill(rows=True)
        return True

    # ------------------------------------------------------------------ steps
    def action_confirm(self):
        for bill in self:
            bill._need(MANAGER if bill.kind == "release" else ENGINEER)
            terms = bill._terms()
            terms.sudo()._lock_rows()
            if bill.state != "draft":
                raise UserError(self.env._("%s is already confirmed or cancelled.", bill.name))
            bill._need_order() if bill.work_order_id else bill.project_id._need_state("running", "finished")
            bill._fill()
            bill._check_before_confirm()
            last = max(terms.sudo().bill_ids.filtered(lambda other: other.kind == bill.kind and other.state == "confirmed").mapped("number") or [0])
            bill.sudo().write({"state": "confirmed", "number": last + 1})
        return True

    def _check_before_confirm(self):
        self.ensure_one()
        compare = self.currency_id.compare_amounts
        if self.kind != "running":
            if compare(self.amount_given, 0) <= 0:
                raise UserError(self.env._("Enter an amount above zero."))
            if self.kind == "release" and compare(self.amount_given, self._terms().sudo().retention_held) > 0:
                raise UserError(self.env._("Only %s is held back.", self.currency_id.format(self._terms().sudo().retention_held)))
            return
        if not self.line_ids and not self.deduction_ids:
            raise UserError(self.env._("There is nothing to bill. Check a measurement sheet first."))
        if all(self.currency_id.is_zero(value) for value in (self.amount_work, self.amount_untaxed, self.amount_deduction)) and not any(self.line_ids.mapped("quantity")):
            raise UserError(self.env._("Nothing was measured since the last bill."))
        for line in self.line_ids:
            if less(line.quantity_limit, line.quantity_to_date):
                raise UserError(self.env._("%(item)s: %(typed)s to date is more than the %(limit)s that can be billed.", item=line.name, typed="%g" % line.quantity_to_date,
                                           limit="%g" % line.quantity_limit))
        if compare(self.recovery, max(self.advance_before, 0)) > 0:
            raise UserError(self.env._("Only %s of the advance is left to recover.", self.currency_id.format(max(self.advance_before, 0))))

    def action_draft(self):
        """Back to draft for a correction, as long as there is no invoice."""
        self._take_back("draft")
        self._fill()
        return True

    def action_cancel(self):
        self._take_back("cancelled")
        return True

    def _take_back(self, state):
        self._need(MANAGER)
        for bill in self.sudo():
            terms = bill._terms()
            terms._lock_rows()
            if bill.state != "confirmed":
                if bill.state == "draft" and state == "cancelled":
                    bill.state = state
                    continue
                raise UserError(self.env._("%s is not confirmed.", bill.name))
            if bill.move_ids.filtered(lambda move: move.state == "posted"):
                raise UserError(self.env._("The invoice of %s is posted. Credit it in Invoicing; the quantities then come back by themselves.", bill.name))
            same = terms.bill_ids.filtered(lambda other: other.kind == bill.kind and other != bill)
            if bill.kind == "running" and same.filtered(lambda other: other.counts and other.number > bill.number):
                raise UserError(self.env._("There is a later bill than %s. Take the last one back first.", bill.name))
            if state == "draft" and same.filtered(lambda other: other.state == "draft"):
                raise UserError(self.env._("There is already a draft of this kind for %s. Finish or delete it first.", terms.display_name))
            bill.move_ids.filtered(lambda move: move.state == "draft").button_cancel()
            bill.write({"state": state} if state == "cancelled" else {"state": state, "number": 0})
            if bill.currency_id.compare_amounts(terms.retention_held, 0) < 0 or bill.currency_id.compare_amounts(terms.advance_open, 0) < 0:
                raise UserError(self.env._("Retention was already released, or the advance was already recovered, against %s. Take that back first.", bill.name))

    def action_invoice(self):
        """One draft invoice or vendor bill in Odoo with the same total, to the last cent."""
        self._need(ENGINEER)
        for bill in self:
            bill._terms().sudo()._lock_rows()
            if bill.state != "confirmed":
                raise UserError(self.env._("Confirm %s first.", bill.name))
            if bill.sudo().move_ids.filtered(lambda move: move.state != "cancel" and not move.reversed_entry_id):
                raise UserError(self.env._("%s already has an invoice.", bill.name))
            bill._make_invoice()
        return self.action_view_invoice() if len(self) == 1 else True

    def _make_invoice(self):
        self.ensure_one()
        bill = self._system()
        lines = bill._money_lines()
        if not lines:
            raise UserError(self.env._("%s adds up to nothing. There is nothing to invoice.", bill.name))
        missing = [line["name"] for line in lines if line["kind"] in ("retention", "advance") and not line["account"]]
        if missing:
            raise UserError(self.env._("Choose the accounts for retention and advances first, in Construction > Settings > Accounts. Missing for: %s.", ", ".join(missing)))
        # Odoo has no invoice below zero: that is a credit note with the signs turned round
        back = bill.currency_id.compare_amounts(bill.amount_total, 0) < 0
        sign = -1 if back else 1
        client = bill.side == "client"
        terms = bill._terms()
        rows = []
        for line in lines:
            values = {"name": line["name"], "quantity": 1.0, "price_unit": sign * line["amount"], "tax_ids": [(6, 0, line["taxes"].ids)], "construction_kind": line["kind"],
                      "product_id": line["product"].id}
            account = line["account"] or (bill.company_id["construction_work_%s_id" % bill.side] if not line["product"] else line["account"])
            if account:
                values["account_id"] = account.id
            if bill.project_id.analytic_account_id and line["kind"] in ("work", "deduction"):
                values["analytic_distribution"] = {str(bill.project_id.analytic_account_id.id): 100}
            rows.append((0, 0, values))
        Move = self.env["account.move"].sudo().with_context({"lang": bill.partner_id.lang or self.env.lang}).with_company(bill.company_id)
        values = {"move_type": ("out_refund" if back else "out_invoice") if client else ("in_refund" if back else "in_invoice"), "partner_id": bill.partner_id.id,
                  "invoice_date": bill.date, "currency_id": bill.currency_id.id, "construction_bill_id": bill.id, "invoice_origin": bill.name, "invoice_user_id": self.env.uid,
                  "invoice_line_ids": rows}
        values["ref"] = (terms.contract_ref or False) if client else bill.vendor_ref or bill.name
        if "document_tax_mode" in Move._fields:
            values["document_tax_mode"] = "tax_excluded"
        move = Move.create(values)
        difference = move._construction_difference()
        if difference:
            raise UserError(difference)
        bill.message_post(body=self.env._("A draft invoice was made in Invoicing."))

    def action_view_invoice(self):
        self.ensure_one()
        if not compat.in_groups(self.env.user, self._fields["move_ids"].groups):
            return True
        moves = self.move_ids
        action = self._open(moves, self.env._("Invoices"))
        return dict(action, context={"default_move_type": "out_invoice" if self.side == "client" else "in_invoice"})


class ConstructionBillLine(models.Model):
    _name = "construction.bill.line"
    _inherit = "construction.guard"
    _description = "Item on a running bill"
    _order = "bill_id, id"
    _steps = ("bill_id", "boq_line_id", "work_line_id", "quantity_before", "amount_before", "quantity_limit", "quantity_contract", "rate", "tax_ids")

    bill_id = fields.Many2one("construction.bill", required=True, ondelete="cascade", index=True)
    counts = fields.Boolean(related="bill_id.counts", store=True)
    side = fields.Selection(related="bill_id.side", store=True)
    project_id = fields.Many2one(related="bill_id.project_id", store=True, index=True)
    company_id = fields.Many2one(related="bill_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="bill_id.currency_id")
    boq_line_id = fields.Many2one("construction.boq.line", string="Item", readonly=True, index=True, ondelete="restrict")
    work_line_id = fields.Many2one("construction.work.line", string="Work", readonly=True, index=True, ondelete="restrict")
    code = fields.Char(string="Item No.", related="boq_line_id.code")
    section_id = fields.Many2one(related="boq_line_id.section_id")
    name = fields.Text(string="Description", compute="_compute_name", store=True)
    uom_id = fields.Many2one("uom.uom", string="Unit", compute="_compute_name", store=True)
    quantity_contract = fields.Float(string="Contract", digits=QTY, readonly=True, **aggregator(None))
    quantity_limit = fields.Float(string="Can Be Billed", digits=QTY, readonly=True, help="Measured to date, as far as the contract allows it.", **aggregator(None))
    quantity_before = fields.Float(string="Previous", digits=QTY, readonly=True, **aggregator(None))
    quantity_to_date = fields.Float(string="To Date", digits=QTY, help="Type less when less was accepted. The rest comes back on the next bill.", **aggregator(None))
    quantity = fields.Float(string="This Bill", digits=QTY, compute="_compute_amount", store=True, **aggregator(None))
    rate = fields.Float(digits=(16, 4), readonly=True, **aggregator(None))
    pay_percent = fields.Float(string="Part Rate %", digits=(6, 2), default=100, help="Less than 100 for work that is done but not finished. It applies to the whole quantity to date.",
                               **aggregator(None))
    amount_before = fields.Monetary(string="Previous Amount", readonly=True)
    amount_to_date = fields.Monetary(string="Amount to Date", compute="_compute_amount", store=True)
    amount = fields.Monetary(string="Amount", compute="_compute_amount", store=True)
    tax_ids = fields.Many2many("account.tax", "construction_bill_line_tax_rel", "line_id", "tax_id", string="Taxes", readonly=True)

    @api.depends("boq_line_id", "work_line_id")
    def _compute_name(self):
        for line in self:
            item = line.work_line_id or line.boq_line_id
            line.name, line.uom_id = item.name or "", item.uom_id

    @api.depends("quantity_to_date", "quantity_before", "amount_before", "rate", "pay_percent")
    def _compute_amount(self):
        """Amount to date less the amount before: small roundings of earlier bills never add up."""
        for line in self:
            line.quantity = float_round(line.quantity_to_date - line.quantity_before, precision_digits=3)
            amount = line.quantity_to_date * line.rate * line.pay_percent / 100.0
            line.amount_to_date = line.currency_id.round(amount) if line.currency_id else amount
            line.amount = line.amount_to_date - line.amount_before

    @api.constrains("quantity_to_date", "pay_percent")
    def _check_numbers(self):
        for line in self:
            if line.quantity_to_date < 0 or not 0 <= line.pay_percent <= 100:
                raise ValidationError(self.env._("A quantity can't be negative, and the part rate is between 0 and 100."))

    def _check_open(self, names=None):
        if names is None or "id" in names:
            raise UserError(self.env._("The items come from the measurement book. Type the previous quantity in To Date to leave one out."))
        self.bill_id._check_open({"line_ids"})

    def _invoice_text(self):
        """Quantities go in the text: Odoo rounds the quantity of an invoice line to two decimals, a measurement book needs three."""
        self.ensure_one()
        first = " ".join(filter(None, (self.code, (self.name or "").strip())))
        part = self.env._(" at %s%% part rate", "%g" % self.pay_percent) if self.pay_percent != 100 else ""
        return self.env._("%(item)s\n%(quantity)s %(unit)s x %(rate)s%(part)s (to date %(total)s, previous %(before)s)", item=first, quantity=number(self.quantity),
                          unit=self.uom_id.name or "", rate=number(self.rate, 4, 2), part=part, total=number(self.quantity_to_date), before=number(self.quantity_before))


def number(value, digits=3, least=0):
    """1234.500 as 1,234.5: no needless zeros in printed quantities."""
    text = "{:,.{d}f}".format(value, d=digits)
    whole, dot, rest = text.partition(".")
    rest = rest.rstrip("0").ljust(least, "0")
    return whole + (dot + rest if rest else "")


class ConstructionBillDeduction(models.Model):
    _name = "construction.bill.deduction"
    _inherit = "construction.guard"
    _description = "Deduction on a bill"
    _order = "bill_id, id"
    _steps = ("term_id", "use_id")
    _fixed = ("bill_id",)

    bill_id = fields.Many2one("construction.bill", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="bill_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="bill_id.currency_id")
    term_id = fields.Many2one("construction.term.deduction", readonly=True, ondelete="set null")
    use_id = fields.Many2one("construction.use", string="Material", readonly=True, ondelete="restrict", index=True)
    name = fields.Char(string="Reason", required=True)
    way = fields.Selection([("deduct", "Deduct"), ("add", "Add")], default="deduct", required=True)
    percent = fields.Float(string="% of the Work", digits=(6, 3), help="Leave at 0 to type an amount.")
    typed_amount = fields.Monetary(string="Fixed Amount")
    signed = fields.Monetary(string="Amount", compute="_compute_signed", store=True)
    account_id = fields.Many2one("account.account", string="Account", help="Empty: the account of the work. An asset or liability account keeps it out of the profit of the project.")
    tax_ids = fields.Many2many("account.tax", "construction_bill_deduction_tax_rel", "deduction_id", "tax_id", string="Taxes")

    @api.depends("way", "percent", "typed_amount", "bill_id.amount_work")
    def _compute_signed(self):
        for row in self:
            amount = row.bill_id.amount_work * row.percent / 100.0 if row.percent else row.typed_amount
            amount = row.currency_id.round(amount) if row.currency_id else amount
            row.signed = amount if row.way == "add" else -amount

    @api.constrains("percent", "typed_amount", "tax_ids", "account_id")
    def _check_row(self):
        for row in self.sudo():
            if not 0 <= row.percent <= 100 or row.typed_amount < 0:
                raise ValidationError(self.env._("Type the amount without a minus, and a percentage between 0 and 100."))
            check_taxes(row, row.tax_ids, row.company_id)
            check_company(row, row.account_id, row.company_id)

    def _check_open(self, names=None):
        self.bill_id._check_open({"deduction_ids"})
        if self.use_id and names and names & {"typed_amount", "percent", "way"}:
            raise UserError(self.env._("The amount comes from the material that was handed over. Delete the row to leave it for a later bill."))
