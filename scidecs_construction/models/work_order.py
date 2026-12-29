# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .boq import QTY
from .compat import ENGINEER, MANAGER, aggregator
from .measurement import less
from .terms import check_taxes


class ConstructionWorkOrder(models.Model):
    _name = "construction.work.order"
    _inherit = ["construction.terms", "mail.thread", "mail.activity.mixin"]
    _description = "Work order of a subcontractor"
    _order = "id desc"
    _steps = ("state", "name")
    _fixed = ("project_id", "company_id")
    _side = "subcontract"

    name = fields.Char(string="Number", readonly=True, copy=False)
    project_id = fields.Many2one("construction.project", required=True, index=True, ondelete="restrict", domain="[('state', 'in', ('estimate', 'running'))]")
    company_id = fields.Many2one(related="project_id.company_id", store=True, index=True, required=False, default=None)
    partner_id = fields.Many2one("res.partner", string="Subcontractor", required=True, tracking=True, index=True)
    title = fields.Char(string="Work", help="For example: brickwork, labour only.")
    date = fields.Date(default=fields.Date.context_today, required=True)
    date_end = fields.Date(string="To Be Finished By")
    state = fields.Selection([("draft", "Draft"), ("confirmed", "Confirmed"), ("closed", "Closed"), ("cancelled", "Cancelled")], default="draft", required=True, readonly=True,
                             copy=False, tracking=True, index=True)
    note = fields.Text(string="Conditions", groups=ENGINEER)
    lines_open = fields.Boolean(compute="_compute_lines_open")
    tax_ids = fields.Many2many("account.tax", "construction_work_order_tax_rel", "order_id", "tax_id", string="Taxes on Work", groups=ENGINEER,
                               domain="[('type_tax_use', '=', 'purchase'), ('company_id', 'parent_of', company_id)]")
    retention_tax_ids = fields.Many2many("account.tax", "construction_work_order_retention_tax_rel", "order_id", "tax_id", string="Taxes on Retention", groups=ENGINEER,
                                         domain="[('type_tax_use', '=', 'purchase'), ('company_id', 'parent_of', company_id)]",
                                         help="Empty: tax is on the full work value. Choose the tax when it is charged on the retention only once that is released.")
    advance_tax_ids = fields.Many2many("account.tax", "construction_work_order_advance_tax_rel", "order_id", "tax_id", string="Taxes on Advance", groups=ENGINEER,
                                       domain="[('type_tax_use', '=', 'purchase'), ('company_id', 'parent_of', company_id)]")
    term_deduction_ids = fields.One2many("construction.term.deduction", "work_order_id", string="Deductions on Every Bill", copy=True, groups=ENGINEER)
    line_ids = fields.One2many("construction.work.line", "order_id", copy=True)
    bill_ids = fields.One2many("construction.bill", "work_order_id", groups=ENGINEER)
    use_ids = fields.One2many("construction.use", "work_order_id", string="Material Handed Over", groups=ENGINEER)
    amount_total = fields.Monetary(string="Order Value", compute="_compute_amount_total", store=True, groups=ENGINEER)

    @api.depends("name", "partner_id", "title")
    def _compute_display_name(self):
        for order in self:
            order.display_name = " ".join(filter(None, (order.name, order.sudo().partner_id.name, order.title and "(%s)" % order.title)))

    _rec_names_search = ["name", "partner_id.name", "title"]

    @api.depends("state")
    @api.depends_context("uid")
    def _compute_lines_open(self):
        manager = self.env.user.has_group(MANAGER)
        for order in self:
            order.lines_open = order.state == "draft" or order.state == "confirmed" and manager

    @api.depends("line_ids.amount")
    def _compute_amount_total(self):
        for order in self:
            order.amount_total = sum(order.line_ids.mapped("amount"))

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        for order in orders:
            order.sudo().name = self.env["ir.sequence"].sudo().with_company(order.company_id).next_by_code("construction.work.order")
        return orders

    def _contract_value(self):
        return self.sudo().amount_total

    def _bill_values(self):
        return {"side": self._side, "project_id": self.project_id.id, "work_order_id": self.id}

    def _check_open(self, names=None):
        for order in self:
            if names is None and order.state != "draft":
                raise UserError(self.env._("%s is confirmed and can't be deleted. Cancel it instead.", order.name))
            if names and order.state in ("closed", "cancelled") and names - {"message_follower_ids", "activity_ids"}:
                raise UserError(self.env._("%s is closed.", order.name))

    def action_confirm(self):
        self._need(ENGINEER)
        for order in self:
            if order.state != "draft":
                raise UserError(self.env._("%s is already confirmed.", order.name))
            order.project_id._need_state("running")
            if not order.line_ids:
                raise UserError(self.env._("Add the work of %s first.", order.name))
            order.sudo().state = "confirmed"
        return True

    def action_close(self):
        self._need(MANAGER)
        for order in self.sudo():
            if order.state != "confirmed":
                raise UserError(self.env._("%s is not confirmed.", order.name))
            if not order.currency_id.is_zero(order.retention_held) or not order.currency_id.is_zero(order.advance_open):
                raise UserError(self.env._("%s still has retention to release or an advance to recover.", order.name))
            if order.bill_ids.filtered(lambda bill: bill.state == "draft"):
                raise UserError(self.env._("%s still has a draft bill.", order.name))
            order._check_recovered()
            order.state = "closed"
        return True

    def _check_recovered(self):
        for order in self:
            left = order.use_ids.filtered(lambda use: use.recover and use.state == "confirmed" and not use._recovered_on())
            if left:
                raise UserError(self.env._("%(order)s: %(material)s is not deducted yet. Make a running bill, or take the tick away under Material Handed Over.",
                                           order=order.name, material=", ".join(left.product_id.mapped("display_name"))))

    def action_reopen(self):
        self._need(MANAGER)
        self.sudo().filtered(lambda order: order.state in ("closed", "cancelled")).state = "confirmed"
        return True

    def action_cancel(self):
        self._need(MANAGER)
        for order in self.sudo():
            if order.bill_ids.filtered("counts") or order.line_ids.measurement_line_ids.filtered(lambda line: line.state == "checked"):
                raise UserError(self.env._("%s has checked measurements or confirmed bills. Close it instead.", order.name))
            order.state = "cancelled"
        return True


class ConstructionWorkLine(models.Model):
    _name = "construction.work.line"
    _inherit = "construction.guard"
    _description = "Work given to a subcontractor"
    _order = "order_id, sequence, id"
    _rec_names_search = ["name", "order_id.name", "order_id.partner_id.name"]
    _fixed = ("order_id",)

    order_id = fields.Many2one("construction.work.order", required=True, ondelete="cascade", index=True)
    order_state = fields.Selection(related="order_id.state")
    project_id = fields.Many2one(related="order_id.project_id", store=True, index=True)
    company_id = fields.Many2one(related="order_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="order_id.currency_id")
    sequence = fields.Integer(default=10)
    boq_line_id = fields.Many2one("construction.boq.line", string="Item", index=True, ondelete="restrict", domain="[('project_id', '=', project_id)]",
                                  help="Empty for work that the client doesn't pay for as an item, such as scaffolding.")
    name = fields.Text(string="Description", compute="_compute_name", store=True, readonly=False, required=True, precompute=True)
    uom_id = fields.Many2one("uom.uom", string="Unit", compute="_compute_uom_id", store=True, readonly=False, required=True, precompute=True)
    covers = fields.Selection([("whole", "The whole item"), ("step", "One step of it")], default="whole", required=True,
                              help="Gangs that do the whole item are added up when the app compares with what the client was billed. One step, such as only the shuttering, is compared alone.")
    quantity = fields.Float(digits=QTY, required=True, default=1, **aggregator(None))
    rate = fields.Float(digits=(16, 4), groups=ENGINEER, **aggregator(None))
    amount = fields.Monetary(compute="_compute_amount", store=True, groups=ENGINEER)
    quantity_measured = fields.Float(string="Measured", digits=QTY, compute="_compute_measured", store=True, **aggregator(None))
    quantity_billed = fields.Float(string="Billed", digits=QTY, compute="_compute_billed", store=True, **aggregator(None))
    billed_amount = fields.Monetary(compute="_compute_billed", store=True, groups=ENGINEER)
    measurement_line_ids = fields.Many2many("construction.measurement.line", "construction_measurement_work_rel", "work_line_id", "measurement_line_id")
    bill_line_ids = fields.One2many("construction.bill.line", "work_line_id", groups=ENGINEER)

    @api.depends("order_id.name", "order_id.partner_id", "name")
    def _compute_display_name(self):
        for line in self:
            first = (line.name or "").strip().split("\n")[0]
            line.display_name = "%s: %s" % (line.order_id.sudo().partner_id.name or line.order_id.name or "", first if len(first) <= 50 else first[:47] + "...")

    @api.depends("boq_line_id")
    def _compute_name(self):
        for line in self:
            line.name = line.boq_line_id.name if line.boq_line_id else line.name or ""

    @api.depends("boq_line_id")
    def _compute_uom_id(self):
        for line in self:
            line.uom_id = line.boq_line_id.uom_id or line.uom_id

    @api.depends("quantity", "rate")
    def _compute_amount(self):
        for line in self:
            line.amount = line.quantity * line.rate

    @api.depends("measurement_line_ids.quantity", "measurement_line_ids.state")
    def _compute_measured(self):
        for line in self:
            line.quantity_measured = sum(line.measurement_line_ids.filtered(lambda m: m.state == "checked").mapped("quantity"))

    @api.depends("bill_line_ids.quantity", "bill_line_ids.amount", "bill_line_ids.counts")
    def _compute_billed(self):
        for line in self:
            bills = line.bill_line_ids.filtered("counts")
            line.quantity_billed = sum(bills.mapped("quantity"))
            line.billed_amount = sum(bills.mapped("amount"))

    @api.constrains("quantity", "rate", "boq_line_id", "project_id")
    def _check_line(self):
        for line in self.sudo():
            if line.quantity <= 0 or line.rate < 0:
                raise ValidationError(self.env._("A work order needs a quantity above zero, and no negative rate."))
            if line.boq_line_id and line.boq_line_id.project_id != line.project_id:
                raise ValidationError(self.env._("The item belongs to another project."))

    def _check_open(self, names=None):
        for line in self:
            state = line.order_id.state
            if state in ("closed", "cancelled"):
                raise UserError(self.env._("%s is closed.", line.order_id.name))
            used = line.sudo().bill_line_ids or line.sudo().measurement_line_ids
            if state == "confirmed":
                self._need(MANAGER)
                if used and (names is None or names & {"boq_line_id", "uom_id", "rate"}):
                    raise UserError(self.env._("%s is measured or billed. Its item, unit and rate stay as they are. Add a new line for a new rate.", line.display_name))

    def write(self, vals):
        before = {line.id: line.quantity for line in self} if "quantity" in vals else {}
        result = super().write(vals)
        for line in self:
            if line.id in before and line.order_id.state == "confirmed":
                if less(line.quantity, line.quantity_billed):
                    raise UserError(self.env._("%s is already billed beyond that quantity.", line.display_name))
                line.order_id.message_post(body=self.env._("%(line)s: quantity %(old)s changed to %(new)s.", line=line.display_name, old="%g" % before[line.id], new="%g" % line.quantity))
        return result
