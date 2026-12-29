# -*- coding: utf-8 -*-
"""Small shims so one code base installs on Odoo 17, 18, 19 and 20."""
from odoo import _
from odoo import models, release
from odoo.exceptions import AccessError
from odoo.tools import float_compare

APP = "scidecs_construction."
SITE, ENGINEER, MANAGER = APP + "group_construction_site", APP + "group_construction_engineer", APP + "group_construction_manager"

ODOO_MAJOR = int(str(release.version_info[0]).split("~")[-1].split(".")[0])

# Odoo 19+ ignores ``_sql_constraints``; ``models.Constraint`` does not exist on
# Odoo 18. Both forms yield the same PostgreSQL constraint name.
HAS_CONSTRAINT = hasattr(models, "Constraint")

# ``type='json'`` is a deprecated alias of ``jsonrpc`` since Odoo 19.
JSON_ROUTE = "jsonrpc" if ODOO_MAJOR >= 19 else "json"


def sql_constraints(namespace, *specs):
    """Declare ``(key, definition, message)`` constraints in a model body."""
    if HAS_CONSTRAINT:
        for key, definition, message in specs:
            namespace["_%s" % key] = models.Constraint(definition, message)
    else:
        namespace["_sql_constraints"] = [tuple(spec) for spec in specs]


def has_field(env, model, field):
    return field in env[model]._fields


# All groups of a user, implied ones included.
USER_GROUPS_FIELD = "all_group_ids" if ODOO_MAJOR >= 19 else "groups_id"

# The groups given to a user directly.
OWN_GROUPS_FIELD = "group_ids" if ODOO_MAJOR >= 19 else "groups_id"

# List views were called "tree" up to Odoo 17.
LIST_VIEW = "list" if ODOO_MAJOR >= 18 else "tree"

def check_access(records, operation):
    """Raise ``AccessError`` when the user may not do ``operation`` on ``records``."""
    if ODOO_MAJOR >= 18:
        records.check_access(operation)
    else:
        records.check_access_rights(operation)
        records.check_access_rule(operation)


def tax_totals(base_lines, partner, currency, company):
    """(untaxed, tax, total) of ``(record, product, taxes, price, quantity)`` lines, from Odoo's own invoice tax engine."""
    Tax = company.env["account.tax"].sudo().with_company(company)
    if ODOO_MAJOR < 18:
        # Odoo 17 adds the taxes up under the record of each line, so every line needs a key of its own.
        lines = [Tax._convert_to_tax_base_line_dict(
            number, partner=partner, currency=currency, product=product, taxes=taxes, price_unit=price, quantity=quantity,
            discount=0.0, rate=1.0) for number, (_record, product, taxes, price, quantity) in enumerate(base_lines, 1)]
        totals = Tax._compute_taxes(lines)["totals"][currency]
        untaxed, tax = currency.round(totals["amount_untaxed"]), currency.round(totals["amount_tax"])
        return untaxed, tax, currency.round(untaxed + tax)
    extra = {"document_tax_mode": "tax_excluded"} if ODOO_MAJOR >= 20 else {}
    lines = [Tax._prepare_base_line_for_taxes_computation(
        record, tax_ids=taxes, quantity=quantity, price_unit=price, currency_id=currency, partner_id=partner,
        product_id=product, discount=0.0, rate=1.0, **extra) for record, product, taxes, price, quantity in base_lines]
    Tax._add_tax_details_in_base_lines(lines, company)
    Tax._round_base_lines_tax_details(lines, company)
    totals = Tax._get_tax_totals_summary(lines, currency, company)
    return totals["base_amount_currency"], totals["tax_amount_currency"], totals["total_amount_currency"]


def aggregator(value):
    """How lists add a column up: ``aggregator`` was called ``group_operator`` on Odoo 17."""
    return {"aggregator" if ODOO_MAJOR >= 18 else "group_operator": value}


# The decimal precision of quantities was renamed in Odoo 19.
QTY_DIGITS = "Product Unit" if ODOO_MAJOR >= 19 else "Product Unit of Measure"


def storable_values(env):
    """Values of a stocked product; up to Odoo 17 it was a product type of its own."""
    if has_field(env, "product.template", "is_storable"):
        return {"type": "consu", "is_storable": True}
    return {"detailed_type": "product"}


def is_stocked(product):
    return product.is_storable if "is_storable" in product._fields else product.type == "product"


def more(unit, one, other):
    """one > other, as exact as the unit; its rounding became a setting of the database in Odoo 19."""
    return (unit.compare(one, other) if hasattr(unit, "compare") else float_compare(one, other, precision_rounding=unit.rounding)) > 0


def move_uom_field(env):
    """``product_uom`` on stock.move was renamed ``uom_id`` in Odoo 20."""
    return "product_uom" if "product_uom" in env["stock.move"]._fields else "uom_id"


def is_added_tax(tax):
    """A tax that is added to the amount. Odoo 20 decides it for each document unless the tax says so itself."""
    return not tax._is_price_included("tax_excluded") if ODOO_MAJOR >= 20 else not tax.price_include


def in_groups(user, groups):
    return any(user.has_group(group.strip()) for group in groups.split(","))


# Odoo 20 draws icons with another font, under other names.
NEW_ICONS = {
    "fa-list": "format_list_bulleted", "fa-pencil-square-o": "edit_square", "fa-file-text-o": "description", "fa-exchange": "swap_horiz", "fa-truck": "local_shipping",
    "fa-calendar-check-o": "event_available", "fa-users": "group", "fa-money": "payments", "fa-book": "menu_book"} if ODOO_MAJOR >= 20 else {}


def use_new_icons(arch):
    for button in arch.xpath("//button[@icon]"):
        button.set("icon", NEW_ICONS.get(button.get("icon"), button.get("icon")))


def refuse_values(records, vals, protected=()):
    """Odoo lets anyone with write access store a value in a field that is normally worked out, such as a total.
    Refuse those, and the ones only the app's own steps may set."""
    for name in vals:
        field = records._fields.get(name)
        if field and (name in protected or field.related or (field.compute and field.readonly)):
            raise AccessError(_("%s can't be typed in. The app fills it in.", field._description_string(records.env)))


def without_defaults(records, names):
    """``default_...`` keys in the context of a call are values too: drop those for ``names`` and for worked out fields."""
    def allowed(key):
        field = records._fields.get(key[8:]) if key.startswith("default_") else None
        return not field or not (key[8:] in names or field.related or (field.compute and field.readonly))
    return records.with_context({key: value for key, value in records.env.context.items() if allowed(key)}) if any(
        not allowed(key) for key in records.env.context) else records


def make_unit(env, name):
    """A unit of its own, for rows such as "bag" or "lump sum". Up to Odoo 18 a unit belongs to a category."""
    vals = {"name": name}
    if "category_id" in env["uom.uom"]._fields:
        vals.update(category_id=env["uom.category"].create({"name": name}).id, uom_type="reference")
    return env["uom.uom"].create(vals)


def make_account(company, name, kind):
    """A new account after the last one of the same type."""
    Account = company.env["account.account"].sudo().with_company(company)
    own = "company_ids" if "company_ids" in Account._fields else "company_id"
    codes = Account.search([(own, "in" if own == "company_ids" else "=", company.id)]).mapped("code")
    near = [c for c in Account.search([(own, "in" if own == "company_ids" else "=", company.id), ("account_type", "=", kind)]).mapped("code") if c and c.isdigit()]
    code = max(near, key=lambda c: (len(c), c)) if near else "100000" if kind.startswith("asset") else "200000"
    while code in codes:
        code = str(int(code) + 1).zfill(len(code))
    return Account.create({"name": name, "code": code, "account_type": kind, "reconcile": False, own: [(6, 0, company.ids)] if own == "company_ids" else company.id})
