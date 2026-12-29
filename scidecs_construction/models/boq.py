# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .compat import ENGINEER, MANAGER, aggregator, sql_constraints
from .project import KINDS
from .terms import check_taxes

QTY = (16, 3)
CONTRACT = {"quantity", "rate", "uom_id"}


class ConstructionBoqLine(models.Model):
    _name = "construction.boq.line"
    _inherit = "construction.guard"
    _description = "Item of a bill of quantities"
    _order = "project_id, section_sequence, section_id, sequence, id"
    _rec_names_search = ["code", "name"]
    _steps = ("is_extra",)
    _fixed = ("project_id",)

    project_id = fields.Many2one("construction.project", required=True, ondelete="cascade", index=True)
    project_state = fields.Selection(related="project_id.state")
    company_id = fields.Many2one(related="project_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="project_id.currency_id")
    section_id = fields.Many2one("construction.section", ondelete="restrict", index=True, domain="[('project_id', '=', project_id)]")
    section_sequence = fields.Integer(string="Section Order", related="section_id.sequence", store=True)
    sequence = fields.Integer(default=10)
    code = fields.Char(string="Item No.")
    name = fields.Text(string="Description", required=True)
    uom_id = fields.Many2one("uom.uom", string="Unit", required=True)
    is_extra = fields.Boolean(string="From a Variation", readonly=True, copy=False)

    quantity = fields.Float(string="Contract Qty", digits=QTY, **aggregator(None))
    quantity_variation = fields.Float(string="Variation Qty", digits=QTY, compute="_compute_revised", store=True, **aggregator(None))
    quantity_revised = fields.Float(string="Qty with Variations", digits=QTY, compute="_compute_revised", store=True, **aggregator(None))
    quantity_measured = fields.Float(string="Measured", digits=QTY, compute="_compute_measured", store=True, **aggregator(None))
    quantity_done = fields.Float(string="Billable", digits=QTY, compute="_compute_done", store=True, help="Measured, as far as the contract allows it to be billed.", **aggregator(None))
    quantity_beyond = fields.Float(string="Beyond the Contract", digits=QTY, compute="_compute_done", store=True, **aggregator(None))
    quantity_billed = fields.Float(string="Billed to the Client", digits=QTY, compute="_compute_billed", store=True, **aggregator(None))
    quantity_sub = fields.Float(string="Billed by Subcontractors", digits=QTY, compute="_compute_ahead", store=True, **aggregator(None))
    quantity_ahead = fields.Float(string="Billed Ahead", digits=QTY, compute="_compute_ahead", store=True, **aggregator(None))
    progress = fields.Float(string="Done %", compute="_compute_done", store=True, digits=(6, 1), **aggregator(None))

    rate = fields.Float(digits=(16, 4), groups=ENGINEER, **aggregator(None))
    amount = fields.Monetary(string="Contract Amount", compute="_compute_amount", store=True, groups=ENGINEER)
    amount_revised = fields.Monetary(string="Amount with Variations", compute="_compute_amount", store=True, groups=ENGINEER)
    amount_done = fields.Monetary(string="Work Done", compute="_compute_amount", store=True, groups=ENGINEER)
    amount_beyond = fields.Monetary(string="Value Beyond the Contract", compute="_compute_amount", store=True, groups=ENGINEER)
    billed_amount = fields.Monetary(string="Billed Amount", compute="_compute_billed", store=True, groups=ENGINEER)
    amount_ahead = fields.Monetary(string="Billed Ahead Value", compute="_compute_ahead", store=True, groups=ENGINEER)
    tax_ids = fields.Many2many("account.tax", "construction_boq_line_tax_rel", "line_id", "tax_id", string="Taxes", groups=ENGINEER,
                               domain="[('type_tax_use', '=', 'sale'), ('company_id', 'parent_of', company_id)]", help="Empty: the taxes of the project.")

    # Rate analysis
    component_ids = fields.One2many("construction.component", "line_id", string="Rate Analysis", copy=True, groups=ENGINEER)
    overhead_percent = fields.Float(string="Overhead %", digits=(6, 2), groups=ENGINEER)
    profit_percent = fields.Float(string="Profit %", digits=(6, 2), groups=ENGINEER)
    cost_rate = fields.Float(string="Cost per Unit", digits=(16, 4), compute="_compute_cost_rate", store=True, readonly=False, groups=ENGINEER, **aggregator(None),
                             help="From the rate analysis. Without one, type what you expect the work to cost.")
    analysed_rate = fields.Float(string="Rate from Analysis", digits=(16, 4), compute="_compute_analysed_rate", groups=ENGINEER)
    cost_amount = fields.Monetary(string="Budget", compute="_compute_cost_amount", store=True, groups=ENGINEER)
    actual_cost = fields.Monetary(string="Actual Cost", compute="_compute_actual_cost", compute_sudo=True, groups=MANAGER)

    variation_line_ids = fields.One2many("construction.variation.line", "boq_line_id", groups=ENGINEER)
    measurement_line_ids = fields.One2many("construction.measurement.line", "boq_line_id")
    bill_line_ids = fields.One2many("construction.bill.line", "boq_line_id", groups=ENGINEER)
    work_line_ids = fields.One2many("construction.work.line", "boq_line_id")

    # ------------------------------------------------------------------ computed
    @api.depends("code", "name")
    def _compute_display_name(self):
        for line in self:
            first = (line.name or "").strip().split("\n")[0]
            line.display_name = " ".join(filter(None, (line.code, first if len(first) <= 70 else first[:67] + "...")))

    @api.depends("quantity", "variation_line_ids.quantity", "variation_line_ids.state")
    def _compute_revised(self):
        for line in self:
            line.quantity_variation = sum(line.variation_line_ids.filtered(lambda v: v.state == "approved").mapped("quantity"))
            line.quantity_revised = line.quantity + line.quantity_variation

    @api.depends("measurement_line_ids.quantity", "measurement_line_ids.state", "measurement_line_ids.for_client")
    def _compute_measured(self):
        for line in self:
            line.quantity_measured = sum(line.measurement_line_ids.filtered(lambda m: m.state == "checked" and m.for_client).mapped("quantity"))

    @api.depends("quantity_measured", "quantity_revised", "project_id.over_contract")
    def _compute_done(self):
        for line in self:
            done, contract = line.quantity_measured, line.quantity_revised
            line.quantity_done = done if line.project_id.over_contract == "allow" else min(done, contract)
            line.quantity_beyond = max(done - contract, 0.0)
            line.progress = 100.0 * done / contract if contract else 0.0

    @api.depends("quantity", "quantity_revised", "quantity_done", "quantity_measured", "rate")
    def _compute_amount(self):
        for line in self:
            money = line.currency_id.round if line.currency_id else lambda value: value
            line.amount = money(line.quantity * line.rate)
            line.amount_revised = money(line.quantity_revised * line.rate)
            line.amount_done = money(line.quantity_done * line.rate)
            line.amount_beyond = money(line.quantity_measured * line.rate) - line.amount_done

    @api.depends("bill_line_ids.quantity", "bill_line_ids.amount", "bill_line_ids.counts")
    def _compute_billed(self):
        for line in self:
            bills = line.bill_line_ids.filtered(lambda b: b.counts and b.side == "client")
            line.quantity_billed = sum(bills.mapped("quantity"))
            line.billed_amount = sum(bills.mapped("amount"))

    @api.depends("quantity_billed", "uom_id", "work_line_ids.quantity_billed", "work_line_ids.billed_amount", "work_line_ids.covers", "work_line_ids.uom_id")
    def _compute_ahead(self):
        """Gangs that share the whole item are added up; a gang that does one step of it is compared alone."""
        for line in self:
            work = line.work_line_ids.filtered(lambda w: w.uom_id == line.uom_id and w.quantity_billed > 0)
            whole = work.filtered(lambda w: w.covers == "whole")
            most = ahead = value = 0.0
            for group in ([whole] if whole else []) + [step for step in work - whole]:
                billed = sum(group.mapped("quantity_billed"))
                more = max(billed - line.quantity_billed, 0.0)
                most, ahead = max(most, billed), max(ahead, more)
                value += more * sum(group.mapped("billed_amount")) / billed
            line.quantity_sub, line.quantity_ahead = most, ahead
            line.amount_ahead = line.currency_id.round(value) if line.currency_id else value

    @api.depends("component_ids.amount")
    def _compute_cost_rate(self):
        for line in self:
            line.cost_rate = sum(line.component_ids.mapped("amount")) if line.component_ids else line.cost_rate

    @api.depends("cost_rate", "overhead_percent", "profit_percent")
    def _compute_analysed_rate(self):
        for line in self:
            line.analysed_rate = line.cost_rate * (1 + line.overhead_percent / 100.0) * (1 + line.profit_percent / 100.0)

    @api.depends("cost_rate", "quantity_revised")
    def _compute_cost_amount(self):
        for line in self:
            line.cost_amount = line.cost_rate * line.quantity_revised

    def _compute_actual_cost(self):
        totals = dict.fromkeys(self.ids, 0.0)
        for cost in self.env["construction.cost"].search([("boq_line_id", "in", self.ids)]):
            totals[cost.boq_line_id.id] += cost.amount
        for line in self:
            line.actual_cost = totals.get(line.id, 0.0)

    def _cost_by_kind(self):
        self.ensure_one()
        if not self.component_ids:
            return {"other": self.cost_rate}
        result = {}
        for part in self.component_ids:
            result[part.kind] = result.get(part.kind, 0.0) + part.amount
        return result

    # ------------------------------------------------------------------ rules
    @api.constrains("quantity", "rate", "cost_rate", "overhead_percent", "profit_percent")
    def _check_numbers(self):
        for line in self.sudo():
            if min(line.quantity, line.rate, line.cost_rate, line.overhead_percent, line.profit_percent) < 0:
                raise ValidationError(self.env._("Quantities, rates and percentages of an item can't be negative."))

    @api.constrains("section_id", "tax_ids")
    def _check_links(self):
        for line in self.sudo():
            if line.section_id and line.section_id.project_id != line.project_id:
                raise ValidationError(self.env._("The section belongs to another project."))
            check_taxes(line, line.tax_ids, line.company_id)

    def _check_open(self, names=None):
        """After the start, contract quantities and rates change only through a variation."""
        for line in self:
            if line.project_id.state == "estimate":
                continue
            if names is None or "id" in names:
                raise UserError(self.env._("%s has started. Use a variation to add or remove items.", line.project_id.name))
            if names & CONTRACT:
                raise UserError(self.env._("%s has started. Use a variation to change quantities, rates or units.", line.project_id.name))
            if "tax_ids" in names and line.sudo().quantity_billed:
                raise UserError(self.env._("%s is already billed. Its taxes stay as they are.", line.display_name))

    def action_use_rate(self):
        self._need(ENGINEER)
        for line in self:
            line.rate = line.analysed_rate
        return True


class ConstructionComponent(models.Model):
    _name = "construction.component"
    _inherit = "construction.guard"
    _description = "Rate analysis: part of a rate"
    _order = "line_id, sequence, id"
    _fixed = ("line_id",)

    line_id = fields.Many2one("construction.boq.line", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="line_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="line_id.currency_id")
    sequence = fields.Integer(default=10)
    kind = fields.Selection(KINDS, required=True, default="material")
    product_id = fields.Many2one("product.product", string="Material", domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]")
    name = fields.Char(string="Description", compute="_compute_name", store=True, readonly=False, required=True, precompute=True)
    quantity = fields.Float(string="Qty per Unit", digits=(16, 4), default=1)
    uom_name = fields.Char(string="Unit", compute="_compute_uom_name", store=True, readonly=False, precompute=True)
    price = fields.Float(digits=(16, 4), compute="_compute_price", store=True, readonly=False, precompute=True)
    amount = fields.Float(string="Cost per Unit", digits=(16, 4), compute="_compute_amount", store=True)

    sql_constraints(locals(), ("positive", "CHECK(quantity >= 0 AND price >= 0)", "Quantity and price of a rate analysis can't be negative."))

    @api.depends("product_id")
    def _compute_name(self):
        for part in self:
            part.name = part.product_id.display_name if part.product_id else part.name or ""

    @api.depends("product_id")
    def _compute_uom_name(self):
        for part in self:
            part.uom_name = part.product_id.uom_id.name if part.product_id else part.uom_name

    @api.depends("product_id")
    def _compute_price(self):
        for part in self:
            part.price = part.product_id.with_company(part.line_id.company_id or self.env.company).standard_price if part.product_id else part.price

    @api.depends("quantity", "price")
    def _compute_amount(self):
        for part in self:
            part.amount = part.quantity * part.price
