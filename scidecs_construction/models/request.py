# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from . import compat
from .compat import ENGINEER, QTY_DIGITS
from .measurement import less


class ConstructionRequest(models.Model):
    _name = "construction.request"
    _inherit = ["construction.guard", "mail.thread", "mail.activity.mixin"]
    _description = "Material request of a site"
    _order = "id desc"
    _steps = ("state", "name", "approved_by_id", "called_off")
    _fixed = ("project_id",)

    name = fields.Char(string="Number", readonly=True, copy=False)
    project_id = fields.Many2one("construction.project", required=True, index=True, ondelete="restrict", domain="[('state', 'in', ('running', 'finished'))]",
                                 default=lambda self: self.env["construction.daily"]._default_project())
    company_id = fields.Many2one(related="project_id.company_id", store=True, index=True)
    date_needed = fields.Date(string="Needed On", default=fields.Date.context_today, required=True)
    user_id = fields.Many2one("res.users", string="Requested by", default=lambda self: self.env.user, domain=[("share", "=", False)])
    approved_by_id = fields.Many2one("res.users", string="Approved by", readonly=True, copy=False)
    note = fields.Text()
    state = fields.Selection([("draft", "Draft"), ("submitted", "Waiting for Approval"), ("approved", "Approved"), ("rejected", "Rejected"), ("cancelled", "Cancelled")],
                             default="draft", required=True, readonly=True, copy=False, tracking=True, index=True)
    line_ids = fields.One2many("construction.request.line", "request_id", copy=True)
    delivery = fields.Selection([("none", "Nothing Yet"), ("part", "In Part"), ("short", "Rest Called Off"), ("full", "Delivered")], compute="_compute_delivery", store=True)
    called_off = fields.Boolean(readonly=True, copy=False)
    picking_count = fields.Integer(compute="_compute_picking_count")

    @api.depends("line_ids.quantity", "line_ids.delivered", "called_off")
    def _compute_delivery(self):
        for request in self:
            lines = request.line_ids
            request.delivery = "none" if not any(lines.mapped("delivered")) else "full" if not any(less(line.delivered, line.quantity) for line in lines) else "short" if request.called_off else "part"

    def _compute_picking_count(self):
        for request in self:
            request.picking_count = len(request.sudo().line_ids.move_ids.picking_id)

    @api.model_create_multi
    def create(self, vals_list):
        requests = super().create(vals_list)
        for request in requests:
            request.sudo().name = self.env["ir.sequence"].sudo().with_company(request.company_id).next_by_code("construction.request")
        return requests

    def _check_open(self, names=None):
        for request in self:
            if names and "id" in names:
                request.project_id.sudo()._need_state("running", "finished")
            if request.state != "draft" and (names is None or names - {"message_follower_ids", "activity_ids"}):
                raise UserError(self.env._("%s was sent and can't be changed. Set it back to draft first.", request.name))

    def _move_on(self, old, new, **values):
        for request in self:
            compat.check_access(request, "write")
            if request.state not in old:
                raise UserError(self.env._("%s is not in the right state for this step.", request.name))
            request.sudo().write(dict(values, state=new))
        return True

    def action_submit(self):
        for request in self:
            if not request.line_ids:
                raise UserError(self.env._("Add the material you need first."))
        return self._move_on(("draft",), "submitted")

    def action_draft(self):
        return self._move_on(("submitted", "rejected", "cancelled"), "draft", called_off=False)

    def action_reject(self):
        self._need(ENGINEER)
        return self._move_on(("submitted",), "rejected")

    def action_approve(self):
        """The store gets an ordinary Odoo transfer to the site."""
        self._need(ENGINEER)
        self._lock_rows()
        self._move_on(("submitted",), "approved", approved_by_id=self.env.uid)
        for request in self._system():
            project = request.project_id
            project._need_state("running", "finished")
            if not project.warehouse_id:
                raise UserError(self.env._("Choose the store that supplies %s first.", project.name))
            kind, uom = request._transfer_type(), compat.move_uom_field(self.env)
            source, target = project.warehouse_id.lot_stock_id, project.location_id
            rows = []
            for line in request.line_ids:
                values = {"product_id": line.product_id.id, "product_uom_qty": line.quantity, uom: line.product_id.uom_id.id, "location_id": source.id, "location_dest_id": target.id,
                          "construction_request_line_id": line.id, "company_id": request.company_id.id}
                if "name" in self.env["stock.move"]._fields:
                    values["name"] = line.product_id.display_name
                rows.append((0, 0, values))
            picking = self.env["stock.picking"].sudo().with_context({}).with_company(request.company_id).create({
                "picking_type_id": kind.id, "location_id": source.id, "location_dest_id": target.id, "origin": "%s, %s" % (request.name, project.display_name),
                "scheduled_date": request.date_needed, "company_id": request.company_id.id, "move_ids" if "move_ids" in self.env["stock.picking"]._fields else "move_lines": rows})
            picking.action_confirm()
            picking.action_assign()
        return True

    def _transfer_type(self):
        """A kind of transfer of its own for each store, so that deliveries to sites show up as one tile in Inventory. Odoo's internal type is often switched off."""
        store, Kind = self.project_id.warehouse_id, self.env["stock.picking.type"]
        found = Kind.search([("construction_supply", "=", True), ("warehouse_id", "=", store.id)], limit=1)
        return found or Kind.create({
            "name": self.env._("Deliveries to Sites"), "code": "internal", "sequence_code": "SITE", "warehouse_id": store.id, "company_id": store.company_id.id,
            "default_location_src_id": store.lot_stock_id.id, "default_location_dest_id": self.project_id.location_id.id, "reservation_method": "at_confirm", "construction_supply": True})

    def action_cancel(self):
        for request in self:
            if request.state == "approved":
                self._need(ENGINEER)
                moves = request.sudo().line_ids.move_ids.filtered(lambda move: move.state not in ("done", "cancel"))
                if not moves:
                    raise UserError(self.env._("%s is delivered. Use a return in Inventory to send material back.", request.name))
                moves._action_cancel()
                request.sudo().called_off = True
                if any(request.sudo().line_ids.mapped("delivered")):
                    continue  # what was delivered stays; only the rest is called off
        return self.filtered(lambda request: request.delivery == "none")._move_on(("draft", "submitted", "approved"), "cancelled")

    def action_transfers(self):
        self.ensure_one()
        return self._open(self.line_ids.move_ids.picking_id, self.env._("Transfers"))


class ConstructionRequestLine(models.Model):
    _name = "construction.request.line"
    _inherit = "construction.guard"
    _description = "Requested material"
    _order = "request_id, id"
    _fixed = ("request_id",)

    request_id = fields.Many2one("construction.request", required=True, ondelete="cascade", index=True)
    project_id = fields.Many2one(related="request_id.project_id", store=True, index=True)
    company_id = fields.Many2one(related="request_id.company_id", store=True, index=True)
    state = fields.Selection(related="request_id.state", store=True)
    product_id = fields.Many2one("product.product", string="Material", required=True, ondelete="restrict",
                                 domain="[('type', '!=', 'service'), '|', ('company_id', '=', False), ('company_id', '=', company_id)]")
    uom_id = fields.Many2one(related="product_id.uom_id", string="Unit")
    quantity = fields.Float(digits=QTY_DIGITS, required=True, default=1)
    note = fields.Char()
    in_store = fields.Float(string="In the Store", compute="_compute_in_store", digits=QTY_DIGITS)
    move_ids = fields.One2many("stock.move", "construction_request_line_id", groups="stock.group_stock_user")
    delivered = fields.Float(compute="_compute_delivered", store=True, digits=QTY_DIGITS)

    @api.depends("product_id", "project_id")
    def _compute_in_store(self):
        for line in self:
            stock = line.sudo().project_id.warehouse_id.lot_stock_id
            line.in_store = self.env["stock.quant"].sudo()._get_available_quantity(line.product_id, stock) if stock and line.product_id else 0.0

    @api.depends("move_ids.state", "move_ids.quantity", "move_ids.returned_move_ids.state", "move_ids.returned_move_ids.quantity")
    def _compute_delivered(self):
        for line in self:
            done = lambda moves: sum(move.quantity for move in moves if move.state == "done")
            line.delivered = done(line.move_ids) - done(line.move_ids.returned_move_ids)

    @api.constrains("quantity", "product_id")
    def _check_line(self):
        for line in self:
            if line.quantity <= 0:
                raise ValidationError(self.env._("Enter how much %s you need.", line.product_id.display_name))
            if line.product_id.type == "service":
                raise ValidationError(self.env._("%s is a service, not material.", line.product_id.display_name))

    def _check_open(self, names=None):
        self.request_id._check_open({"line_ids"})


class StockMove(models.Model):
    _inherit = "stock.move"

    construction_request_line_id = fields.Many2one("construction.request.line", string="Requested by a Site", readonly=True, copy=False, index="btree_not_null", ondelete="set null")

    def _prepare_move_split_vals(self, qty):
        return dict(super()._prepare_move_split_vals(qty), construction_request_line_id=self.sudo().construction_request_line_id.id)

    def _prepare_merge_moves_distinct_fields(self):
        return super()._prepare_merge_moves_distinct_fields() + ["construction_request_line_id"]


class StockLocation(models.Model):
    _inherit = "stock.location"

    construction_used = fields.Boolean(string="Used on Construction Sites", readonly=True, copy=False)


class StockPickingType(models.Model):
    _inherit = "stock.picking.type"

    construction_supply = fields.Boolean(string="For Construction Sites", readonly=True, copy=False)
