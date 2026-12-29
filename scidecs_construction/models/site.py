# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from . import compat
from .compat import ENGINEER, MANAGER, QTY_DIGITS, aggregator, sql_constraints


class ConstructionTrade(models.Model):
    _name = "construction.trade"
    _inherit = "construction.guard"
    _description = "Trade"
    _order = "sequence, name"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, index=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    day_hours = fields.Float(string="Hours in a Day", default=8)
    day_rate = fields.Monetary(string="Cost per Day", groups=ENGINEER)
    overtime_rate = fields.Monetary(string="Overtime Cost per Hour", groups=ENGINEER)

    sql_constraints(locals(), ("positive", "CHECK(day_hours > 0 AND COALESCE(day_rate, 0) >= 0 AND COALESCE(overtime_rate, 0) >= 0)", "Hours must be above zero and rates can't be negative."))

    @api.model
    def _make_first_trades(self):
        for company in self.env["res.company"].sudo().search([]):
            if not self.sudo().with_context(active_test=False).search_count([("company_id", "=", company.id)]):
                self.sudo().create([{"name": name, "company_id": company.id, "sequence": 10 * place} for place, name in enumerate(
                    ("Mason", "Helper", "Carpenter", "Steel Fixer", "Plasterer", "Painter", "Plumber", "Electrician", "Operator", "Supervisor"), 1)])


class ConstructionMachine(models.Model):
    _name = "construction.machine"
    _inherit = "construction.guard"
    _description = "Machine"
    _order = "name"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, index=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    number = fields.Char(string="Number Plate or Serial No.")
    owner = fields.Selection([("own", "Own"), ("hired", "Hired")], default="own", required=True)
    hour_rate = fields.Monetary(string="Cost per Working Hour", groups=ENGINEER,
                                help="Leave at 0 when the vendor's bill is entered on the project, or the cost counts twice.")
    idle_rate = fields.Monetary(string="Cost per Idle Hour", groups=ENGINEER)

    sql_constraints(locals(), ("positive", "CHECK(COALESCE(hour_rate, 0) >= 0 AND COALESCE(idle_rate, 0) >= 0)", "Rates can't be negative."))


class ConstructionDaily(models.Model):
    _name = "construction.daily"
    _inherit = ["construction.guard", "mail.thread", "mail.activity.mixin"]
    _description = "Daily site report"
    _order = "date desc, id desc"
    _steps = ("state", "name")
    _fixed = ("project_id",)

    name = fields.Char(string="Number", readonly=True, copy=False)
    project_id = fields.Many2one("construction.project", required=True, index=True, ondelete="restrict", domain="[('state', 'in', ('running', 'finished'))]",
                                 default=lambda self: self._default_project())
    company_id = fields.Many2one(related="project_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="project_id.currency_id")
    location_id = fields.Many2one(related="project_id.location_id")
    date = fields.Date(required=True, default=fields.Date.context_today, copy=False)
    shift = fields.Selection([("day", "Day"), ("night", "Night")], default="day", required=True)
    user_id = fields.Many2one("res.users", string="Reported by", default=lambda self: self.env.user, domain=[("share", "=", False)])
    state = fields.Selection([("draft", "Draft"), ("confirmed", "Confirmed")], default="draft", required=True, readonly=True, copy=False, tracking=True, index=True)
    weather = fields.Selection([("dry", "Dry"), ("hot", "Hot"), ("rain", "Rain"), ("storm", "Storm"), ("wind", "Wind"), ("cold", "Cold")])
    work_done = fields.Text(string="Work Done Today")
    plan = fields.Text(string="Plan for Tomorrow")
    hours_lost = fields.Float()
    delay = fields.Text(string="Delays and Reasons")
    safety = fields.Text(string="Safety and Visitors")
    labour_ids = fields.One2many("construction.labour", "daily_id", string="People")
    machine_ids = fields.One2many("construction.machine.log", "daily_id", string="Machines")
    use_ids = fields.One2many("construction.use", "daily_id", string="Material Used")
    photo_ids = fields.One2many("construction.photo", "daily_id", string="Photos")
    people = fields.Integer(string="People on Site", compute="_compute_people", store=True)
    cost = fields.Monetary(string="Cost of the Day", compute="_compute_cost", store=True, groups=ENGINEER)

    sql_constraints(locals(), ("one_a_shift", "UNIQUE(project_id, date, shift)", "There is already a report for this project, day and shift."))

    @api.model
    def _default_project(self):
        projects = self.env["construction.project"].search([("state", "=", "running")], limit=2)
        return projects if len(projects) == 1 else False

    @api.depends("project_id.name", "date", "shift")
    def _compute_display_name(self):
        for daily in self:
            daily.display_name = "%s%s" % (", ".join(str(part) for part in (daily.project_id.name, daily.date) if part), self.env._(" (night)") if daily.shift == "night" else "")

    @api.depends("labour_ids.people")
    def _compute_people(self):
        for daily in self:
            daily.people = sum(daily.labour_ids.mapped("people"))

    @api.depends("labour_ids.amount", "machine_ids.amount", "use_ids.amount")
    def _compute_cost(self):
        for daily in self:
            daily.cost = sum(daily.labour_ids.mapped("amount")) + sum(daily.machine_ids.mapped("amount")) + sum(daily.use_ids.mapped("amount"))

    @api.model_create_multi
    def create(self, vals_list):
        reports = super().create(vals_list)
        for daily in reports:
            daily.sudo().name = self.env["ir.sequence"].sudo().with_company(daily.company_id).next_by_code("construction.daily")
        return reports

    def _check_open(self, names=None):
        for daily in self:
            if names and "id" in names:
                daily.project_id.sudo()._need_state("running", "finished")
            if daily.state != "draft" and (names is None or names - {"message_follower_ids", "activity_ids", "photo_ids"}):
                raise UserError(self.env._("The report of %s is confirmed. An engineer can open it again.", daily.display_name))

    def action_confirm(self):
        for daily in self:
            daily._check_open({"date"})
            compat.check_access(daily, "write")
            daily._lock_rows()
            daily._check_open({"date"})
            daily.project_id.sudo()._need_state("running", "finished")
            if daily.use_ids:  # two reports at the same time must not take the same material
                self.env.cr.execute("UPDATE stock_location SET write_date = write_date WHERE id = %s", [daily.sudo().project_id.location_id.id])
            if daily.date > fields.Date.context_today(daily):
                raise UserError(self.env._("A report can't be confirmed before its day."))
            if not (daily.work_done or daily.labour_ids or daily.machine_ids or daily.use_ids or daily.delay):
                raise UserError(self.env._("The report is empty."))
            for use in daily.use_ids:
                use._take_from_site()
            daily.sudo().state = "confirmed"
        return True

    def action_open_again(self):
        """For a correction: used material goes back to the site stock until the report is confirmed again."""
        self._need(ENGINEER)
        for daily in self:
            if daily.state != "confirmed":
                raise UserError(self.env._("The report is not confirmed."))
            daily._lock_rows()
            for use in daily.use_ids:
                use._put_back()
            daily.sudo().state = "draft"
        return True

    def action_copy_yesterday(self):
        """People and machines are mostly the same as the day before."""
        self.ensure_one()
        self._check_open({"labour_ids"})
        last = self.search([("project_id", "=", self.project_id.id), ("shift", "=", self.shift), ("date", "<", self.date)], limit=1)
        if not last:
            raise UserError(self.env._("There is no earlier report of this project."))
        if not self.labour_ids:
            self.env["construction.labour"].create([{"daily_id": self.id, "trade_id": row.trade_id.id, "people": row.people, "hours": row.hours, "boq_line_id": row.boq_line_id.id,
                                                     "work_order_id": row.work_order_id.id} for row in last.labour_ids])
        if not self.machine_ids:
            self.env["construction.machine.log"].create([{"daily_id": self.id, "machine_id": row.machine_id.id, "hours": row.hours, "boq_line_id": row.boq_line_id.id} for row in last.machine_ids])
        return True


class ConstructionDayRow(models.AbstractModel):
    """What the rows of a daily report have in common."""
    _name = "construction.day.row"
    _inherit = "construction.guard"
    _description = "Row of a daily report"
    _fixed = ("daily_id",)

    daily_id = fields.Many2one("construction.daily", required=True, ondelete="cascade", index=True)
    project_id = fields.Many2one(related="daily_id.project_id", store=True, index=True)
    company_id = fields.Many2one(related="daily_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="daily_id.currency_id")
    date = fields.Date(related="daily_id.date", store=True, index=True)
    state = fields.Selection(related="daily_id.state", store=True)
    boq_line_id = fields.Many2one("construction.boq.line", string="Item", index=True, ondelete="restrict", domain="[('project_id', '=', project_id)]", help="Optional: for the cost of each item.")

    @api.constrains("boq_line_id", "daily_id")
    def _check_item(self):
        for row in self.sudo():
            work = row.work_order_id.project_id if "work_order_id" in row._fields else self.env["construction.project"]
            if (row.boq_line_id.project_id | work) - row.project_id:
                raise ValidationError(self.env._("The item or the work order belongs to another project."))

    def _check_open(self, names=None):
        self.daily_id._check_open({"labour_ids"})


class ConstructionLabour(models.Model):
    _name = "construction.labour"
    _inherit = "construction.day.row"
    _description = "People on site"
    _order = "daily_id, id"

    trade_id = fields.Many2one("construction.trade", required=True, ondelete="restrict", domain="[('company_id', '=', company_id)]")
    work_order_id = fields.Many2one("construction.work.order", string="Subcontractor", ondelete="restrict", domain="[('project_id', '=', project_id), ('state', '=', 'confirmed')]",
                                    help="Empty for your own people. People of a subcontractor are counted, but their cost comes with the subcontractor's bill.")
    people = fields.Integer(default=1, required=True)
    hours = fields.Float(string="Hours Each", compute="_compute_hours", store=True, readonly=False, precompute=True)
    overtime = fields.Float(string="Overtime Each")
    day_rate = fields.Monetary(string="Cost per Day", compute="_compute_day_rate", store=True, readonly=False, precompute=True, groups=ENGINEER, **aggregator(None))
    overtime_rate = fields.Monetary(string="Overtime Cost per Hour", compute="_compute_overtime_rate", store=True, readonly=False, precompute=True, groups=ENGINEER, **aggregator(None))
    amount = fields.Monetary(string="Cost", compute="_compute_amount", store=True, groups=ENGINEER)
    total_hours = fields.Float(compute="_compute_total_hours", store=True)

    @api.depends("trade_id")
    def _compute_hours(self):
        for row in self:
            row.hours = row.trade_id.day_hours or 8

    @api.depends("trade_id")
    def _compute_day_rate(self):
        for row in self:
            row.day_rate = row.trade_id.sudo().day_rate

    @api.depends("trade_id")
    def _compute_overtime_rate(self):
        for row in self:
            row.overtime_rate = row.trade_id.sudo().overtime_rate

    @api.depends("people", "hours", "overtime")
    def _compute_total_hours(self):
        for row in self:
            row.total_hours = row.people * (row.hours + row.overtime)

    @api.depends("people", "hours", "overtime", "day_rate", "overtime_rate", "work_order_id", "trade_id")
    def _compute_amount(self):
        for row in self:
            each = row.hours / (row.trade_id.day_hours or 8) * row.day_rate + row.overtime * row.overtime_rate
            row.amount = 0.0 if row.work_order_id else row.people * each

    @api.constrains("people", "hours", "overtime", "trade_id", "work_order_id", "day_rate", "overtime_rate")
    def _check_row(self):
        for row in self.sudo():
            if row.people < 1 or min(row.hours, row.overtime, row.day_rate, row.overtime_rate) < 0 or row.hours + row.overtime > 24:
                raise ValidationError(self.env._("Enter at least one person, and between 0 and 24 hours each."))
            if row.trade_id.company_id != row.company_id:
                raise ValidationError(self.env._("The trade belongs to another company."))
        self._check_item()


class ConstructionMachineLog(models.Model):
    _name = "construction.machine.log"
    _inherit = "construction.day.row"
    _description = "Machine hours"
    _order = "daily_id, id"

    machine_id = fields.Many2one("construction.machine", required=True, ondelete="restrict", domain="[('company_id', '=', company_id)]")
    hours = fields.Float(string="Working Hours")
    idle_hours = fields.Float()
    reading = fields.Float(string="Meter Reading")
    fuel = fields.Float(string="Fuel (Litres)")
    note = fields.Char()
    hour_rate = fields.Monetary(compute="_compute_hour_rate", store=True, readonly=False, precompute=True, groups=ENGINEER, **aggregator(None))
    idle_rate = fields.Monetary(compute="_compute_idle_rate", store=True, readonly=False, precompute=True, groups=ENGINEER, **aggregator(None))
    amount = fields.Monetary(string="Cost", compute="_compute_amount", store=True, groups=ENGINEER)

    @api.depends("machine_id")
    def _compute_hour_rate(self):
        for row in self:
            row.hour_rate = row.machine_id.sudo().hour_rate

    @api.depends("machine_id")
    def _compute_idle_rate(self):
        for row in self:
            row.idle_rate = row.machine_id.sudo().idle_rate

    @api.depends("hours", "idle_hours", "hour_rate", "idle_rate")
    def _compute_amount(self):
        for row in self:
            row.amount = row.hours * row.hour_rate + row.idle_hours * row.idle_rate

    @api.constrains("hours", "idle_hours", "fuel", "machine_id", "hour_rate", "idle_rate")
    def _check_row(self):
        for row in self.sudo():
            if min(row.hours, row.idle_hours, row.fuel, row.hour_rate, row.idle_rate) < 0 or row.hours + row.idle_hours > 24:
                raise ValidationError(self.env._("A machine has between 0 and 24 hours a day, and fuel can't be negative."))
            if row.machine_id.company_id != row.company_id:
                raise ValidationError(self.env._("The machine belongs to another company."))


class ConstructionPhoto(models.Model):
    _name = "construction.photo"
    _inherit = "construction.day.row"
    _description = "Site photo"
    _order = "date desc, id desc"

    image = fields.Image(max_width=1920, max_height=1920, required=True)
    image_256 = fields.Image(string="Small Image", related="image", max_width=256, max_height=256, store=True)
    name = fields.Char(string="What It Shows")

    def _check_open(self, names=None):
        """Photos may still be added to a confirmed report, but not taken away."""
        if names is None or "id" not in names:
            super()._check_open(names)


class ConstructionUse(models.Model):
    """Material that leaves the stock of the site: built in, or handed to a subcontractor."""
    _name = "construction.use"
    _inherit = "construction.day.row"
    _description = "Material used on site"
    _order = "daily_id, id"
    _steps = ("move_id", "unit_cost")

    product_id = fields.Many2one("product.product", string="Material", required=True, ondelete="restrict",
                                 domain="[('type', '!=', 'service'), '|', ('company_id', '=', False), ('company_id', '=', company_id)]")
    uom_id = fields.Many2one(related="product_id.uom_id", string="Unit")
    quantity = fields.Float(digits=QTY_DIGITS, required=True)
    on_site = fields.Float(string="On Site", compute="_compute_on_site", digits=QTY_DIGITS)
    work_order_id = fields.Many2one("construction.work.order", string="Given to", ondelete="restrict", index=True, domain="[('project_id', '=', project_id), ('state', '=', 'confirmed')]")
    recover = fields.Boolean(string="Deduct from Their Bill", groups=ENGINEER)
    recover_price = fields.Float(string="Price per Unit", digits="Product Price", compute="_compute_recover_price", store=True, readonly=False, groups=ENGINEER, **aggregator(None))
    recover_amount = fields.Monetary(compute="_compute_recover_amount", store=True, groups=ENGINEER)
    deduction_ids = fields.One2many("construction.bill.deduction", "use_id", groups=ENGINEER)
    unit_cost = fields.Float(digits="Product Price", readonly=True, groups=ENGINEER, **aggregator(None))
    amount = fields.Monetary(string="Cost", compute="_compute_amount", store=True, groups=ENGINEER)
    move_id = fields.Many2one("stock.move", readonly=True, copy=False, ondelete="restrict", index=True, groups=ENGINEER)

    @api.depends("product_id", "project_id")
    def _compute_on_site(self):
        for use in self:
            use.on_site = use.sudo()._stock_on_site() if use.product_id else 0.0

    def _stock_on_site(self):
        return self.env["stock.quant"]._get_available_quantity(self.product_id, self.project_id.location_id) if self.project_id.location_id else 0.0

    @api.depends("product_id", "recover")
    def _compute_recover_price(self):
        for use in self:
            use.recover_price = use.recover_price or use._cost_price()

    def _cost_price(self):
        return self.product_id.sudo().with_company(self.company_id).standard_price if self.recover else 0.0

    @api.onchange("product_id")
    def _onchange_product_id(self):
        use = self.sudo()
        use.recover_price = use._cost_price()

    def write(self, vals):
        result = super().write(vals)
        if "product_id" in vals and "recover_price" not in vals:
            for use in self.sudo():
                use.recover_price = use._cost_price()
        return result

    @api.depends("recover", "recover_price", "quantity")
    def _compute_recover_amount(self):
        for use in self:
            use.recover_amount = use.quantity * use.recover_price if use.recover else 0.0

    @api.depends("unit_cost", "quantity")
    def _compute_amount(self):
        for use in self:
            use.amount = use.unit_cost * use.quantity

    @api.constrains("quantity", "recover", "work_order_id", "recover_price")
    def _check_use(self):
        for use in self.sudo():
            if use.quantity <= 0 or use.recover_price < 0:
                raise ValidationError(self.env._("Enter how much %s was used.", use.product_id.display_name))
            if use.recover and not use.work_order_id:
                raise ValidationError(self.env._("Choose the subcontractor whose bill pays for %s.", use.product_id.display_name))
        self._check_item()

    def _recovered_on(self):
        """The bill that deducts this material, a draft included."""
        return self.sudo().deduction_ids.bill_id.filtered(lambda bill: bill.state == "draft" or bill.counts)[:1]

    def _recover_text(self):
        return self.env._("Material supplied on %(date)s: %(name)s, %(quantity)s %(unit)s x %(price)s", date=self.date, name=self.product_id.display_name, quantity="%g" % self.quantity,
                          unit=self.uom_id.name, price="%g" % self.recover_price)

    def _check_open(self, names=None):
        """An engineer may decide on the deduction later, when the report is confirmed already."""
        if names and names <= {"recover", "recover_price", "work_order_id"} and all(use.state == "confirmed" for use in self):
            self._need(ENGINEER)
            for use in self:
                if use._recovered_on():
                    raise UserError(self.env._("%s is already deducted on a bill.", use.product_id.display_name))
            return
        super()._check_open(names)

    # ------------------------------------------------------------------ stock
    def _take_from_site(self):
        self.ensure_one()
        use = self._system()
        product = use.product_id
        cost = 0.0  # goods without stock count as cost on the vendor bill, not here a second time
        if compat.is_stocked(product):
            if product.tracking in ("lot", "serial"):
                raise UserError(self.env._("%s is tracked by lot or serial number. Use a transfer in Inventory for it.", product.display_name))
            there = use._stock_on_site()
            if compat.more(product.uom_id, use.quantity, there):
                raise UserError(self.env._("Only %(there)s %(unit)s of %(name)s are on site. Receive the delivery first, or correct the quantity.", there="%g" % there,
                                           unit=product.uom_id.name, name=product.display_name))
            use.move_id = use._move(use.project_id.location_id, use._used_location())
            cost = product.with_company(use.company_id).standard_price
        use.unit_cost = cost

    def _put_back(self):
        self.ensure_one()
        use = self._system()
        if use._recovered_on():
            raise UserError(self.env._("%(name)s is deducted on %(bill)s. Take that bill back first.", name=use.product_id.display_name, bill=use._recovered_on().name))
        if use.move_id:
            use._move(use._used_location(), use.project_id.location_id)
        use.write({"move_id": False, "unit_cost": 0.0})

    def _used_location(self):
        """Not a location of the type inventory: from Odoo 19 that means scrap. Not production: Manufacturing takes the first one as its own."""
        Location = self.env["stock.location"]
        found = Location.search([("construction_used", "=", True), ("company_id", "=", self.company_id.id)], limit=1)
        return found or Location.create({"name": self.env._("Used on Construction Sites"), "usage": "customer", "company_id": self.company_id.id, "location_id": False, "construction_used": True})

    def _move(self, source, target):
        env = self.env
        values = {"product_id": self.product_id.id, "product_uom_qty": self.quantity, compat.move_uom_field(env): self.product_id.uom_id.id, "location_id": source.id,
                  "location_dest_id": target.id, "company_id": self.company_id.id, "origin": self.daily_id.name}
        if "name" in env["stock.move"]._fields:
            values["name"] = "%s %s" % (self.daily_id.name, self.product_id.display_name)
        move = env["stock.move"].with_company(self.company_id).create(values)
        move._action_confirm(merge=False)
        move._action_assign()
        move.quantity = self.quantity
        move.picked = True
        move._action_done()
        if move.state != "done":
            raise UserError(self.env._("The stock of %s could not be updated.", self.product_id.display_name))
        return move
