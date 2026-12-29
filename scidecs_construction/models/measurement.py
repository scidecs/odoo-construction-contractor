# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare

from .boq import QTY
from .compat import ENGINEER, MANAGER, aggregator, sql_constraints


def less(one, other):
    """Quantities are compared with the three decimals of a measurement book."""
    return float_compare(one, other, precision_digits=3) < 0


class ConstructionMeasurement(models.Model):
    _name = "construction.measurement"
    _inherit = ["construction.guard", "mail.thread", "mail.activity.mixin"]
    _description = "Measurement sheet"
    _order = "date desc, id desc"
    _steps = ("state", "name", "checked_by_id")
    _fixed = ("project_id",)

    name = fields.Char(string="Number", readonly=True, copy=False)
    project_id = fields.Many2one("construction.project", required=True, index=True, ondelete="restrict", domain="[('state', 'in', ('running', 'finished'))]")
    company_id = fields.Many2one(related="project_id.company_id", store=True, index=True)
    date = fields.Date(required=True, default=fields.Date.context_today, copy=False)
    user_id = fields.Many2one("res.users", string="Measured by", default=lambda self: self.env.user, domain=[("share", "=", False)])
    witness = fields.Char(string="For the Client", help="Who measured together with you for the client.")
    checked_by_id = fields.Many2one("res.users", string="Checked by", readonly=True, copy=False)
    note = fields.Text()
    state = fields.Selection([("draft", "Draft"), ("checked", "Checked"), ("cancelled", "Cancelled")], default="draft", required=True, readonly=True, copy=False, tracking=True, index=True)
    line_ids = fields.One2many("construction.measurement.line", "measurement_id", copy=True)

    @api.model_create_multi
    def create(self, vals_list):
        sheets = super().create(vals_list)
        for sheet in sheets:
            sheet.sudo().name = self.env["ir.sequence"].sudo().with_company(sheet.company_id).next_by_code("construction.measurement")
        return sheets

    def _check_open(self, names=None):
        for sheet in self:
            if sheet.state != "draft" and (names is None or names - {"message_follower_ids", "activity_ids"}):
                raise UserError(self.env._("%s is checked or cancelled and can't be changed.", sheet.name))
            if names and "id" in names:
                sheet.project_id.sudo()._need_state("running", "finished")

    def action_load(self):
        """A row for every item that is not finished, for entering progress in one go."""
        self.ensure_one()
        self._check_open()
        there = self.line_ids.boq_line_id
        items = self.project_id.line_ids.filtered(lambda line: line not in there and less(line.quantity_measured, line.quantity_revised))
        self.env["construction.measurement.line"].create([{"measurement_id": self.id, "boq_line_id": line.id} for line in items])
        return True

    def action_check(self):
        self._need(ENGINEER)
        for sheet in self:
            sheet._check_open()
            sheet.project_id._need_state("running", "finished")
            sheet.sudo().line_ids.filtered(lambda line: not line.quantity).unlink()
            if not sheet.line_ids:
                raise UserError(self.env._("Nothing is measured on %s.", sheet.name))
            for order in sheet.line_ids.work_line_ids.order_id:
                if order.state != "confirmed":
                    raise UserError(self.env._("Work order %s is not confirmed.", order.name))
            sheet.sudo().write({"state": "checked", "checked_by_id": self.env.uid})
            sheet._check_not_below(billed=False)
        return True

    def _check_not_below(self, billed):
        """Nothing may be measured below zero, or below what is billed when a sheet is taken away."""
        for sheet in self.sudo():
            for item in list(sheet.line_ids.boq_line_id) + list(sheet.line_ids.work_line_ids):
                if less(item.quantity_measured, item.quantity_billed if billed else 0):
                    raise UserError(self.env._("%(item)s would have %(measured)s measured and %(billed)s billed. Cancel the bill first, or enter a deduction on a new sheet.",
                                               item=item.display_name, measured="%g" % item.quantity_measured, billed="%g" % item.quantity_billed))

    def _totals(self):
        """For the printed sheet: each item with what other checked sheets up to this one have."""
        self.ensure_one()
        rows = []
        for item in self.line_ids.filtered("for_client").boq_line_id:
            mine = item.measurement_line_ids.filtered(lambda line: line.measurement_id == self and line.for_client)
            before = item.measurement_line_ids.filtered(lambda line: line.for_client and line.state == "checked" and line.measurement_id != self
                                                        and (line.date, line.measurement_id.id) < (self.date, self.id))
            rows.append({"item": item, "before": sum(before.mapped("quantity")), "quantity": sum(mine.mapped("quantity"))})
        return rows

    def action_cancel(self):
        for sheet in self:
            if sheet.state == "checked":
                self._need(MANAGER)
                sheet.sudo().state = "cancelled"
                sheet._check_not_below(billed=True)
            elif sheet.state == "draft":
                sheet.sudo().state = "cancelled"
        return True


class ConstructionMeasurementLine(models.Model):
    _name = "construction.measurement.line"
    _inherit = "construction.guard"
    _description = "Line of a measurement sheet"
    _order = "measurement_id, sequence, id"
    _fixed = ("measurement_id",)

    measurement_id = fields.Many2one("construction.measurement", required=True, ondelete="cascade", index=True)
    project_id = fields.Many2one(related="measurement_id.project_id", store=True, index=True)
    company_id = fields.Many2one(related="measurement_id.company_id", store=True, index=True)
    state = fields.Selection(related="measurement_id.state", store=True)
    date = fields.Date(related="measurement_id.date", store=True)
    sequence = fields.Integer(default=10)
    boq_line_id = fields.Many2one("construction.boq.line", string="Item", index=True, ondelete="restrict", domain="[('project_id', '=', project_id)]")
    place = fields.Char(string="Where", help="For example: Block A, first floor, grid B2.")
    number = fields.Float(string="No.", digits=(16, 3), help="How many. For progress without dimensions, type the quantity here.")
    length = fields.Float(digits=(16, 3))
    width = fields.Float(digits=(16, 3))
    depth = fields.Float(string="Height", digits=(16, 3))
    is_deduction = fields.Boolean(string="Deduct", help="For openings and corrections.")
    quantity = fields.Float(digits=QTY, compute="_compute_quantity", store=True, **aggregator(None))
    uom_id = fields.Many2one("uom.uom", string="Unit", compute="_compute_uom_id")
    work_line_ids = fields.Many2many("construction.work.line", "construction_measurement_work_rel", "measurement_line_id", "work_line_id", string="Done by",
                                     domain="[('project_id', '=', project_id), ('order_id.state', '=', 'confirmed'), '|', ('boq_line_id', '=', boq_line_id), ('boq_line_id', '=', False)]",
                                     help="Work orders of the subcontractors who did this work. The same measurement goes on their bill.")
    for_client = fields.Boolean(string="For the Client", default=True, help="Switch off when the line only pays the subcontractor, for example shuttering measured in m2 for concrete billed in m3.")

    @api.depends("number", "length", "width", "depth", "is_deduction")
    def _compute_quantity(self):
        for line in self:
            values = [value for value in (line.number, line.length, line.width, line.depth) if value]
            quantity = 1.0 if values else 0.0
            for value in values:
                quantity *= value
            line.quantity = round(quantity + 1e-9, 3) * (-1 if line.is_deduction else 1)

    @api.depends("boq_line_id", "work_line_ids", "for_client")
    def _compute_uom_id(self):
        for line in self:
            line.uom_id = line.boq_line_id.uom_id if line.for_client and line.boq_line_id else line.work_line_ids[:1].uom_id

    @api.constrains("number", "length", "width", "depth")
    def _check_numbers(self):
        for line in self:
            if min(line.number, line.length, line.width, line.depth) < 0:
                raise ValidationError(self.env._("Type the sizes without a minus and tick Deduct."))

    @api.constrains("boq_line_id", "work_line_ids", "for_client")
    def _check_links(self):
        for line in self.sudo():
            work = line.work_line_ids
            if line.for_client and not line.boq_line_id:
                raise ValidationError(self.env._("Choose the item, or switch off For the Client."))
            if not line.for_client and not work:
                raise ValidationError(self.env._("Choose the work order that this line pays."))
            if (line.boq_line_id.project_id | work.project_id) - line.project_id:
                raise ValidationError(self.env._("The item or the work order belongs to another project."))
            for item in work:
                if line.boq_line_id and item.boq_line_id and item.boq_line_id != line.boq_line_id:
                    raise ValidationError(self.env._("%(work)s is not about %(item)s.", work=item.display_name, item=line.boq_line_id.display_name))
            if len(work.uom_id | (line.boq_line_id.uom_id if line.for_client else work.uom_id[:1])) > 1:
                raise ValidationError(self.env._("The units differ. Enter a line for each unit, and switch off For the Client on the one that only pays the subcontractor."))

    def _check_open(self, names=None):
        self.measurement_id._check_open()
