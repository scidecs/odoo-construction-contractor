# -*- coding: utf-8 -*-
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .compat import ENGINEER, MANAGER

KINDS = [("material", "Material"), ("labour", "Labour"), ("machine", "Machine"), ("subcontract", "Subcontract"), ("other", "Other")]
STATES = [("estimate", "Estimate"), ("running", "Running"), ("finished", "Defects Period"), ("closed", "Closed"), ("cancelled", "Cancelled")]


class ConstructionProject(models.Model):
    _name = "construction.project"
    _inherit = ["construction.terms", "mail.thread", "mail.activity.mixin"]
    _description = "Construction project"
    _order = "state_order, id desc"
    _steps = ("state", "location_id", "code", "finished_on")
    _fixed = ("company_id",)
    _side = "client"

    name = fields.Char(required=True, tracking=True)
    code = fields.Char(string="Number", readonly=True, copy=False, index=True)
    active = fields.Boolean(default=True)
    state = fields.Selection(STATES, default="estimate", required=True, readonly=True, copy=False, tracking=True, index=True)
    state_order = fields.Integer(compute="_compute_state_order", store=True)
    partner_id = fields.Many2one("res.partner", string="Client", tracking=True)
    contract_ref = fields.Char(string="Contract Number", copy=False)
    address = fields.Text(string="Site Address")
    user_id = fields.Many2one("res.users", string="Project Manager", default=lambda self: self.env.user, domain=[("share", "=", False)], tracking=True)
    member_ids = fields.Many2many("res.users", "construction_project_member_rel", "project_id", "user_id", string="Site Team", domain=[("share", "=", False)],
                                  help="People with the role Site see only the projects where they are listed here.")
    date_start = fields.Date(string="Start", copy=False)
    date_end = fields.Date(string="Planned End", copy=False)
    extension_days = fields.Integer(string="Extra Days", compute="_compute_extension", store=True, help="From approved variations.")
    date_end_new = fields.Date(string="End with Extra Days", compute="_compute_extension", store=True)
    finished_on = fields.Date(string="Work Finished On", readonly=True, copy=False)
    defects_months = fields.Integer(string="Defects Period (Months)", help="Counted from the day the work is finished. After that the retention is due.")
    retention_due_on = fields.Date(compute="_compute_retention_due", store=True)

    tax_ids = fields.Many2many("account.tax", "construction_project_tax_rel", "project_id", "tax_id", string="Taxes on Work", groups=ENGINEER,
                               domain="[('type_tax_use', '=', 'sale'), ('company_id', 'parent_of', company_id)]")
    retention_tax_ids = fields.Many2many("account.tax", "construction_project_retention_tax_rel", "project_id", "tax_id", string="Taxes on Retention", groups=ENGINEER,
                                         domain="[('type_tax_use', '=', 'sale'), ('company_id', 'parent_of', company_id)]",
                                         help="Empty: tax is charged on the full work value. Choose the tax to charge it on the retention only when that is released.")
    advance_tax_ids = fields.Many2many("account.tax", "construction_project_advance_tax_rel", "project_id", "tax_id", string="Taxes on Advance", groups=ENGINEER,
                                       domain="[('type_tax_use', '=', 'sale'), ('company_id', 'parent_of', company_id)]",
                                       help="Charged with the advance, and taken back with every recovery.")
    term_deduction_ids = fields.One2many("construction.term.deduction", "project_id", string="Deductions on Every Bill", copy=True, groups=ENGINEER)
    analytic_account_id = fields.Many2one("account.analytic.account", string="Analytic Account", copy=False, groups=ENGINEER, help="Optional. Written on the work lines of invoices and vendor bills.")
    warehouse_id = fields.Many2one("stock.warehouse", string="Store", compute="_compute_warehouse_id", store=True, readonly=False, precompute=True,
                                   domain="[('company_id', '=', company_id)]", help="Material requests of the site are supplied from here.")
    location_id = fields.Many2one("stock.location", string="Site Stock", readonly=True, copy=False)

    section_ids = fields.One2many("construction.section", "project_id")
    line_ids = fields.One2many("construction.boq.line", "project_id", string="Bill of Quantities")
    variation_ids = fields.One2many("construction.variation", "project_id", groups=ENGINEER)
    measurement_ids = fields.One2many("construction.measurement", "project_id")
    work_order_ids = fields.One2many("construction.work.order", "project_id")
    bill_ids = fields.One2many("construction.bill", "project_id", domain=[("side", "=", "client")], groups=ENGINEER)
    daily_ids = fields.One2many("construction.daily", "project_id")
    request_ids = fields.One2many("construction.request", "project_id")

    item_count = fields.Integer(compute="_compute_counts")
    variation_count = fields.Integer(compute="_compute_variation_count", groups=ENGINEER)
    measurement_count = fields.Integer(compute="_compute_counts")
    work_order_count = fields.Integer(compute="_compute_counts")
    daily_count = fields.Integer(compute="_compute_counts")
    request_count = fields.Integer(compute="_compute_counts")

    amount_contract = fields.Monetary(string="Contract", compute="_compute_value", store=True, groups=ENGINEER)
    amount_variation = fields.Monetary(string="Variations", compute="_compute_value", store=True, groups=ENGINEER)
    amount_revised = fields.Monetary(string="Contract with Variations", compute="_compute_value", store=True, groups=ENGINEER)
    amount_done = fields.Monetary(string="Work Done", compute="_compute_value", store=True, groups=ENGINEER, help="Measured quantity at contract rates, as far as it can be billed.")
    amount_beyond = fields.Monetary(string="Done Beyond the Contract", compute="_compute_value", store=True, groups=ENGINEER, help="Measured but not billable until a variation is approved.")
    amount_ahead = fields.Monetary(string="Billed Ahead of the Client", compute="_compute_value", store=True, groups=ENGINEER,
                                   help="Work billed by subcontractors that was not yet billed to the client, at the subcontractors' rates.")
    amount_to_bill = fields.Monetary(string="Done, Not Billed", compute="_compute_to_bill", compute_sudo=True, groups=ENGINEER)
    progress = fields.Float(string="Progress %", compute="_compute_value", store=True, digits=(5, 1), help="Work done by value.")

    budget_total = fields.Monetary(string="Budget", compute="_compute_cost", compute_sudo=True, groups=MANAGER)
    earned_total = fields.Monetary(string="Allowed for Work Done", compute="_compute_cost", compute_sudo=True, groups=MANAGER)
    cost_total = fields.Monetary(string="Actual Cost", compute="_compute_cost", compute_sudo=True, groups=MANAGER)
    profit_done = fields.Monetary(string="Profit on Work Done", compute="_compute_cost", compute_sudo=True, groups=MANAGER, help="Work done less client deductions and actual cost.")
    profit_billed = fields.Monetary(string="Billed Less Cost", compute="_compute_cost", compute_sudo=True, groups=MANAGER)
    profit_planned = fields.Monetary(string="Planned Profit", compute="_compute_cost", compute_sudo=True, groups=MANAGER, help="Contract with variations less budget.")
    client_deductions = fields.Monetary(string="Deducted by the Client", compute="_compute_cost", compute_sudo=True, groups=MANAGER)

    # The cost table: one row for each kind of cost
    for _kind, _label in KINDS:
        for _what, _title in (("budget", "Budget"), ("earned", "Allowed for Work Done"), ("actual", "Actual"), ("difference", "Difference")):
            locals()["%s_%s" % (_what, _kind)] = fields.Monetary(string="%s: %s" % (_label, _title), compute="_compute_cost", compute_sudo=True, groups=MANAGER)
    del _kind, _label, _what, _title

    # ------------------------------------------------------------------ computed
    @api.depends("state")
    def _compute_state_order(self):
        order = [state[0] for state in STATES]
        order[0], order[1] = order[1], order[0]
        for project in self:
            project.state_order = order.index(project.state or "estimate")

    @api.depends("name", "code")
    def _compute_display_name(self):
        for project in self:
            project.display_name = " ".join(filter(None, (project.code, project.name)))

    _rec_names_search = ["name", "code"]

    @api.depends("company_id")
    def _compute_warehouse_id(self):
        for project in self:
            if not project.warehouse_id or project.warehouse_id.company_id != project.company_id:
                project.warehouse_id = self.env["stock.warehouse"].sudo().search([("company_id", "=", project.company_id.id)], limit=1)

    @api.depends("variation_ids.state", "variation_ids.extra_days", "date_end")
    def _compute_extension(self):
        for project in self:
            project.extension_days = sum(project.variation_ids.filtered(lambda variation: variation.state == "approved").mapped("extra_days"))
            project.date_end_new = project.date_end and project.date_end + relativedelta(days=project.extension_days)

    @api.depends("finished_on", "defects_months")
    def _compute_retention_due(self):
        for project in self:
            project.retention_due_on = project.finished_on and project.finished_on + relativedelta(months=project.defects_months)

    def _compute_counts(self):
        for project in self:
            for name, field in (("item_count", "line_ids"), ("measurement_count", "measurement_ids"), ("work_order_count", "work_order_ids"),
                                ("daily_count", "daily_ids"), ("request_count", "request_ids")):
                project[name] = len(project[field])

    def _compute_variation_count(self):
        for project in self:
            project.variation_count = len(project.variation_ids)

    @api.depends("line_ids.amount", "line_ids.amount_revised", "line_ids.amount_done", "line_ids.amount_beyond", "line_ids.amount_ahead")
    def _compute_value(self):
        for project in self:
            lines = project.line_ids
            project.amount_contract = sum(lines.mapped("amount"))
            project.amount_revised = sum(lines.mapped("amount_revised"))
            project.amount_variation = project.amount_revised - project.amount_contract
            project.amount_done = sum(lines.mapped("amount_done"))
            project.amount_beyond = sum(lines.mapped("amount_beyond"))
            project.amount_ahead = sum(lines.mapped("amount_ahead"))
            project.progress = 100.0 * project.amount_done / project.amount_revised if project.amount_revised else 0.0

    @api.depends("amount_done", "line_ids.billed_amount")
    def _compute_to_bill(self):
        for project in self:
            project.amount_to_bill = project.amount_done - sum(project.line_ids.mapped("billed_amount"))

    def _compute_cost(self):
        for project in self:
            heads = project._cost_heads()
            for kind, vals in heads.items():
                project.update({"%s_%s" % (key, kind): value for key, value in vals.items()})
                project["difference_%s" % kind] = vals["earned"] - vals["actual"]
            project.budget_total, project.earned_total, project.cost_total = (sum(vals[key] for vals in heads.values()) for key in ("budget", "earned", "actual"))
            project.client_deductions = -sum(project.bill_ids.filtered("counts").mapped("net_deduction"))
            project.profit_done = project.amount_done - project.client_deductions - project.cost_total
            project.profit_billed = project.work_billed - project.client_deductions - project.cost_total
            project.profit_planned = project.amount_revised - project.budget_total

    def _cost_heads(self):
        """{kind: budget, earned, actual}: the budget comes from the rate analysis, the actual cost from what was used, logged and billed."""
        self.ensure_one()
        heads = {kind: {"budget": 0.0, "earned": 0.0, "actual": 0.0} for kind, _label in KINDS}
        for line in self.line_ids:
            for kind, cost in line._cost_by_kind().items():
                heads[kind]["budget"] += cost * line.quantity_revised
                heads[kind]["earned"] += cost * line.quantity_done
        for cost in self.env["construction.cost"].search([("project_id", "=", self._origin.id)]):
            heads[cost.kind]["actual"] += cost.amount
        return {kind: {key: self.currency_id.round(value) for key, value in vals.items()} for kind, vals in heads.items()}

    # ------------------------------------------------------------------ steps
    @api.constrains("date_start", "date_end")
    def _check_dates(self):
        for project in self:
            if project.date_start and project.date_end and project.date_end < project.date_start:
                raise ValidationError(self.env._("The planned end is before the start."))

    @api.constrains("warehouse_id", "company_id")
    def _check_store(self):
        for project in self.sudo():
            if project.warehouse_id and project.warehouse_id.company_id != project.company_id:
                raise ValidationError(self.env._("The store belongs to another company."))

    @api.model_create_multi
    def create(self, vals_list):
        projects = super().create(vals_list)
        for project in projects:
            project.sudo().code = self.env["ir.sequence"].sudo().with_company(project.company_id).next_by_code("construction.project")
        return projects

    def _check_open(self, names=None):
        for project in self:
            if names is None and project.state != "estimate":
                raise UserError(self.env._("%s has started and can't be deleted. Archive it instead.", project.name))
            if names and project.state == "closed" and names - {"active", "user_id", "member_ids", "message_follower_ids", "activity_ids"}:
                raise UserError(self.env._("%s is closed.", project.name))

    def copy(self, default=None):
        """The items, rates and rate analysis go along, the history does not."""
        if len(self) != 1:
            return self.browse([project.copy(default).id for project in self])
        copies = super().copy(dict(default or {}, name=(default or {}).get("name") or self.env._("%s (copy)", self.name)))
        sections = {section.id: section.copy({"project_id": copies.id}).id for section in self.section_ids}
        for line in self.line_ids:
            if line.quantity or not line.is_extra:
                line.copy({"project_id": copies.id, "section_id": sections.get(line.section_id.id, False)})
        return copies

    def _need_state(self, *states):
        labels = dict(self._fields["state"]._description_selection(self.env))
        for project in self:
            if project.state not in states:
                raise UserError(self.env._("%(project)s is in the state %(state)s. This step needs: %(states)s.", project=project.display_name,
                                           state=labels[project.state], states=", ".join(labels[state] for state in states)))

    def action_start(self):
        self._need(ENGINEER)
        self._need_state("estimate")
        for project in self:
            if not project.partner_id:
                raise UserError(self.env._("Choose the client first."))
            if not project.line_ids:
                raise UserError(self.env._("Add the items of the bill of quantities first."))
            if not project.location_id:
                project.sudo().location_id = self.env["stock.location"].sudo().create({
                    "name": self.env._("Site %s", project.display_name), "usage": "internal", "company_id": project.company_id.id, "location_id": False})
            project.sudo().write({"state": "running", "date_start": project.date_start or fields.Date.context_today(project)})
        return True

    def action_back_to_estimate(self):
        self._need(MANAGER)
        self._need_state("running")
        for project in self.sudo():
            used = [records for records in (project.measurement_ids, project.bill_ids, project.variation_ids, project.work_order_ids) if records.filtered(lambda r: r.state != "cancelled")]
            if used:
                raise UserError(self.env._("%s already has measurements, bills, variations or work orders. Use a variation to change the contract.", project.name))
            project.state = "estimate"
        return True

    def action_finish(self):
        self._need(ENGINEER)
        self._need_state("running")
        for project in self:
            project.sudo().write({"state": "finished", "finished_on": fields.Date.context_today(project)})
        return True

    def action_resume(self):
        self._need(MANAGER)
        self._need_state("finished", "closed", "cancelled")
        for project in self.sudo():
            state = {"finished": "running", "closed": "finished", "cancelled": "running" if project.location_id else "estimate"}[project.state]
            project.write({"state": state, "finished_on": project.finished_on if state == "finished" else False})
        return True

    def action_close(self):
        self._need(MANAGER)
        self._need_state("finished")
        for project in self.sudo():
            open_bills = self.env["construction.bill"].sudo().search([("project_id", "=", project.id), ("state", "!=", "cancelled"), ("status", "in", ("draft", "confirmed", "invoice_draft"))])
            if open_bills:
                raise UserError(self.env._("These bills are not invoiced yet: %s.", ", ".join(open_bills.mapped("display_name"))))
            if not project.currency_id.is_zero(project.retention_held) or project.work_order_ids.filtered(lambda order: not order.currency_id.is_zero(order.retention_held)):
                raise UserError(self.env._("Retention of the client or of a subcontractor is not released yet."))
            if not project.currency_id.is_zero(project.advance_open) or project.work_order_ids.filtered(lambda order: not order.currency_id.is_zero(order.advance_open)):
                raise UserError(self.env._("An advance of the client or of a subcontractor is not recovered yet. Tick Last Bill on a running bill, or credit the advance."))
            project.work_order_ids._check_recovered()
            project.state = "closed"
        return True

    def action_cancel(self):
        self._need(MANAGER)
        self._need_state("estimate", "running")
        for project in self.sudo():
            if self.env["construction.bill"].sudo().search_count([("project_id", "=", project.id), ("counts", "=", True)]):
                raise UserError(self.env._("%s has confirmed bills. Finish and close it instead.", project.name))
            project.state = "cancelled"
        return True

    def _sections(self):
        """For the printed bill of quantities."""
        self.ensure_one()
        groups = []
        for line in self.line_ids.filtered(lambda line: line.quantity_revised or not line.is_extra).sorted(lambda line: (not line.section_id, line.section_sequence, line.section_id.id, line.sequence, line.id)):
            if not groups or groups[-1]["section"] != line.section_id:
                groups.append({"section": line.section_id, "name": line.section_id.name, "lines": self.env["construction.boq.line"]})
            groups[-1]["lines"] |= line
        return groups

    # ------------------------------------------------------------------ windows
    def _contract_value(self):
        return self.sudo().amount_revised

    def _window(self, model, name, view_mode="list,form", **context):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": name, "res_model": model, "view_mode": view_mode, "domain": [("project_id", "=", self.id)],
                "context": dict({"default_project_id": self.id}, **context)}

    def action_items(self):
        return self._window("construction.boq.line", self.env._("Bill of Quantities"), "list,form,pivot", search_default_by_section=1)

    def action_paste(self):
        self._need(ENGINEER)
        return dict(self._window("construction.paste", self.env._("Paste Items"), "form"), target="new", domain=[])

    def action_variations(self):
        return self._window("construction.variation", self.env._("Variations"))

    def action_measurements(self):
        return self._window("construction.measurement", self.env._("Measurement Book"))

    def action_work_orders(self):
        return self._window("construction.work.order", self.env._("Work Orders"))

    def action_daily(self):
        return self._window("construction.daily", self.env._("Daily Reports"), "list,kanban,form")

    def action_requests(self):
        return self._window("construction.request", self.env._("Material Requests"))

    def action_costs(self):
        self._need(MANAGER)
        return self._window("construction.cost", self.env._("Costs"), "list,pivot,graph", search_default_by_kind=1)

    def action_ahead(self):
        action = self._window("construction.boq.line", self.env._("Billed Ahead of the Client"))
        return dict(action, domain=action["domain"] + [("quantity_ahead", ">", 0)], views=[(self.env.ref("scidecs_construction.boq_line_view_ahead").id, "list"), (False, "form")])

    def action_site_stock(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Stock on Site"), "res_model": "stock.quant", "view_mode": "list", "domain": [("location_id", "=", self.location_id.id)],
                "context": {"create": False, "edit": False}}


class ConstructionSection(models.Model):
    _name = "construction.section"
    _inherit = "construction.guard"
    _description = "Section of a bill of quantities"
    _order = "project_id, sequence, id"
    _fixed = ("project_id",)

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    project_id = fields.Many2one("construction.project", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="project_id.company_id", store=True, index=True)
    line_ids = fields.One2many("construction.boq.line", "section_id")
