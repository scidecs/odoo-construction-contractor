# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .boq import QTY
from .compat import ENGINEER, MANAGER, aggregator
from .measurement import less


class ConstructionVariation(models.Model):
    _name = "construction.variation"
    _inherit = ["construction.guard", "mail.thread", "mail.activity.mixin"]
    _description = "Variation of the contract"
    _order = "id desc"
    _steps = ("state", "number", "approved_by_id", "approved_on")
    _fixed = ("project_id",)

    number = fields.Char(readonly=True, copy=False)
    name = fields.Char(string="Subject", required=True)
    project_id = fields.Many2one("construction.project", required=True, index=True, ondelete="restrict", domain="[('state', 'in', ('running', 'finished'))]")
    company_id = fields.Many2one(related="project_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="project_id.currency_id")
    date = fields.Date(default=fields.Date.context_today, required=True)
    client_ref = fields.Char(string="Client's Instruction", help="Number or date of the client's letter, email or site order.")
    reason = fields.Text()
    extra_days = fields.Integer(help="Extra time agreed with the client.")
    state = fields.Selection([("draft", "Draft"), ("submitted", "Submitted"), ("approved", "Approved"), ("rejected", "Rejected"), ("cancelled", "Cancelled")],
                             default="draft", required=True, readonly=True, copy=False, tracking=True, index=True)
    approved_by_id = fields.Many2one("res.users", string="Approved by", readonly=True, copy=False)
    approved_on = fields.Date(readonly=True, copy=False)
    line_ids = fields.One2many("construction.variation.line", "variation_id", copy=True)
    amount = fields.Monetary(compute="_compute_amount", store=True, groups=ENGINEER)

    @api.depends("number", "name")
    def _compute_display_name(self):
        for variation in self:
            variation.display_name = " ".join(filter(None, (variation.number, variation.name)))

    @api.depends("line_ids.amount")
    def _compute_amount(self):
        for variation in self:
            variation.amount = sum(variation.line_ids.mapped("amount"))

    @api.model_create_multi
    def create(self, vals_list):
        variations = super().create(vals_list)
        for variation in variations:
            variation.sudo().number = self.env["ir.sequence"].sudo().with_company(variation.company_id).next_by_code("construction.variation")
        return variations

    def _check_open(self, names=None):
        for variation in self:
            if names and "id" in names:
                variation.project_id._need_state("running", "finished")
            if variation.state != "draft" and (names is None or names - {"message_follower_ids", "activity_ids"}):
                raise UserError(self.env._("%s is no longer a draft. Set it back to draft first.", variation.display_name))

    def _move_on(self, old, new, **values):
        for variation in self:
            if variation.state not in old:
                raise UserError(self.env._("%s is not in the right state for this step.", variation.display_name))
            variation.sudo().write(dict(values, state=new))
        return True

    def action_submit(self):
        self._need(ENGINEER)
        for variation in self:
            if not variation.line_ids and not variation.extra_days:
                raise UserError(self.env._("Add items or extra days first."))
        return self._move_on(("draft",), "submitted")

    def action_approve(self):
        self._need(MANAGER)
        self._lock_rows()
        self._move_on(("submitted",), "approved", approved_by_id=self.env.uid, approved_on=fields.Date.context_today(self))
        for variation in self._system():
            variation.project_id._need_state("running", "finished")
            for line in variation.line_ids.filtered(lambda line: not line.boq_line_id):
                line.boq_line_id = self.env["construction.boq.line"].sudo().with_context({}).create({
                    "project_id": variation.project_id.id, "section_id": line.section_id.id, "code": line.code, "name": line.name, "uom_id": line.uom_id.id, "rate": line.rate,
                    "tax_ids": [(6, 0, line.tax_ids.ids)], "is_extra": True, "sequence": 1000})
            variation._check_quantities()
        return True

    def _check_quantities(self):
        for item in self.sudo().line_ids.boq_line_id:
            if less(item.quantity_revised, 0) or (item.project_id.over_contract == "block" and less(item.quantity_revised, item.quantity_billed)):
                raise UserError(self.env._("%(item)s would have a contract quantity of %(quantity)s, but %(billed)s is billed.", item=item.display_name,
                                           quantity="%g" % item.quantity_revised, billed="%g" % item.quantity_billed))

    def action_reject(self):
        self._need(MANAGER)
        return self._move_on(("submitted",), "rejected")

    def action_draft(self):
        self._need(ENGINEER)
        return self._move_on(("submitted", "rejected", "cancelled"), "draft")

    def action_cancel(self):
        """Also takes back an approved variation, as long as nothing of it is billed."""
        self._need(MANAGER)
        self._move_on(("draft", "submitted", "approved"), "cancelled", approved_by_id=False, approved_on=False)
        self._check_quantities()
        for line in self.sudo().line_ids:
            item = line.boq_line_id
            if item.is_extra and not (item.measurement_line_ids or item.bill_line_ids or item.work_line_ids or item.variation_line_ids - line):
                line.boq_line_id = False
                item.unlink()
        return True


class ConstructionVariationLine(models.Model):
    _name = "construction.variation.line"
    _inherit = "construction.guard"
    _description = "Item of a variation"
    _order = "variation_id, sequence, id"
    _fixed = ("variation_id",)

    variation_id = fields.Many2one("construction.variation", required=True, ondelete="cascade", index=True)
    project_id = fields.Many2one(related="variation_id.project_id", store=True, index=True)
    company_id = fields.Many2one(related="variation_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="variation_id.currency_id")
    state = fields.Selection(related="variation_id.state", store=True)
    sequence = fields.Integer(default=10)
    boq_line_id = fields.Many2one("construction.boq.line", string="Item", index=True, ondelete="restrict", domain="[('project_id', '=', project_id)]", help="Empty for a new item.")
    section_id = fields.Many2one("construction.section", compute="_compute_section_id", store=True, readonly=False, precompute=True, domain="[('project_id', '=', project_id)]")
    code = fields.Char(string="Item No.", compute="_compute_code", store=True, readonly=False, precompute=True)
    name = fields.Text(string="Description", compute="_compute_name", store=True, readonly=False, required=True, precompute=True)
    uom_id = fields.Many2one("uom.uom", string="Unit", compute="_compute_uom_id", store=True, readonly=False, required=True, precompute=True)
    quantity = fields.Float(string="More or Less", digits=QTY, required=True, help="Negative for work that is left out.", **aggregator(None))
    rate = fields.Float(digits=(16, 4), compute="_compute_rate", store=True, readonly=False, precompute=True, groups=ENGINEER, **aggregator(None))
    amount = fields.Monetary(compute="_compute_amount", store=True, groups=ENGINEER)
    tax_ids = fields.Many2many("account.tax", "construction_variation_line_tax_rel", "line_id", "tax_id", string="Taxes", groups=ENGINEER,
                               domain="[('type_tax_use', '=', 'sale'), ('company_id', 'parent_of', company_id)]", help="For a new item. Empty: the taxes of the project.")

    # One method for each field: a value that was given for one must not keep the others from being filled in.
    @api.depends("boq_line_id")
    def _compute_section_id(self):
        for line in self:
            line.section_id = line.boq_line_id.section_id if line.boq_line_id else line.section_id

    @api.depends("boq_line_id")
    def _compute_code(self):
        for line in self:
            line.code = line.boq_line_id.code if line.boq_line_id else line.code

    @api.depends("boq_line_id")
    def _compute_name(self):
        for line in self:
            line.name = line.boq_line_id.name if line.boq_line_id else line.name or ""

    @api.depends("boq_line_id")
    def _compute_uom_id(self):
        for line in self:
            line.uom_id = line.boq_line_id.uom_id if line.boq_line_id else line.uom_id

    @api.depends("boq_line_id")
    def _compute_rate(self):
        for line in self:
            line.rate = line.boq_line_id.rate if line.boq_line_id else line.rate

    @api.depends("quantity", "rate")
    def _compute_amount(self):
        for line in self:
            line.amount = line.quantity * line.rate

    @api.constrains("quantity", "rate", "boq_line_id", "section_id", "uom_id")
    def _check_line(self):
        for line in self.sudo():
            item = line.boq_line_id
            if not line.quantity:
                raise ValidationError(self.env._("Type how much more or less of %s.", line.name))
            if (item | self.env["construction.boq.line"]).project_id - line.project_id or line.section_id.project_id - line.project_id:
                raise ValidationError(self.env._("The item or the section belongs to another project."))
            if not item and line.quantity < 0:
                raise ValidationError(self.env._("A new item needs a quantity above zero. To leave work out, choose the item."))
            if item and (abs(line.rate - item.rate) > 0.00005 or line.uom_id != item.uom_id):
                raise ValidationError(self.env._("%s keeps its rate and unit. For another rate, add a new item.", item.display_name))
            if line.rate < 0:
                raise ValidationError(self.env._("A rate can't be negative."))

    def _check_open(self, names=None):
        self.variation_id._check_open({"line_ids"})
