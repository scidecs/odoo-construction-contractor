# -*- coding: utf-8 -*-
import csv
import io
import re

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.compat import ENGINEER, make_unit

UNITS = {
    "uom.product_uom_cubic_meter": "m3 m³ cum cu.m cu.m. cbm cubicmetre cubicmeter", "uom.product_uom_square_meter uom.uom_square_meter": "m2 m² sqm sq.m sq.m. squaremetre squaremeter",
    "uom.product_uom_meter": "m rm rmt r.m. r.m lm metre meter runningmetre runningmeter", "uom.product_uom_unit": "no nos no. nos. each ea unit units number pc pcs", "uom.product_uom_kgm": "kg kgs kilogram",
    "uom.product_uom_ton": "t mt ton tons tonne tonnes", "uom.product_uom_square_foot uom.uom_square_foot": "ft2 sqft sq.ft sq.ft. sft squarefeet squarefoot",
    "uom.product_uom_cubic_foot": "ft3 cft cu.ft cu.ft. cubicfeet cubicfoot", "uom.product_uom_foot": "ft rft r.ft r.ft. feet foot", "uom.product_uom_day": "day days", "uom.product_uom_hour": "hr hrs hour hours",
    "uom.product_uom_litre": "l ltr litre litres liter liters"}


def parse_number(text):
    """1,250.50, 1.250,50, 1 250 and 12.5 as numbers; None when it is not one."""
    text = re.sub(r"[\s\u00a0']", "", text or "")
    if not re.fullmatch(r"\d[\d.,]*", text):
        return None
    dot, comma = text.rfind("."), text.rfind(",")
    if dot >= 0 and comma >= 0:
        text = text.replace("," if dot > comma else ".", "").replace(",", ".")
    elif text.count(",") == 1 and (len(text) - comma - 1 != 3 or comma > 3 or text.startswith("0")):
        text = text.replace(",", ".")
    else:
        text = text.replace(",", "")
        if text.count(".") > 1:
            text = text.replace(".", "")
    return float(text)


class ConstructionPaste(models.TransientModel):
    _name = "construction.paste"
    _description = "Paste items from a spreadsheet"

    project_id = fields.Many2one("construction.project", required=True)
    text = fields.Text(string="Rows")

    @api.model
    def _unit(self, name):
        key = name.lower().replace(" ", "")
        for xmlids, names in UNITS.items():
            if key in names.split():
                for xmlid in xmlids.split():
                    unit = self.env.ref(xmlid, raise_if_not_found=False)
                    if unit:
                        return unit
        return self.env["uom.uom"].search([("name", "=ilike", name.replace("%", "").replace("_", " ").strip())], limit=1)

    def _rows(self):
        """[(row number, code, name, unit, quantity, rate)]; a section has no unit."""
        rows, wrong = [], []
        text = self.text or ""
        mark = "\t" if "\t" in text else ";"
        try:  # a description of several lines stands between quotation marks
            table = list(csv.reader(io.StringIO(text, newline=""), delimiter=mark))
        except csv.Error as error:
            raise UserError(self.env._("The rows can't be read: %s", error)) from error
        for place, cells in enumerate(table, 1):
            cells = [cell.strip() for cell in cells]
            if not any(cells):
                continue
            if any(mark in cell for cell in cells):
                raise UserError(self.env._("Row %s: a quotation mark is open and never closed, so several rows run together.", place))
            cells += [""] * (5 - len(cells))
            code, name, unit, quantity, rate = cells[:5]
            if not unit and not quantity and not rate:
                rows.append((place, code, name or code, None, 0, 0))
                continue
            amounts = parse_number(quantity), parse_number(rate) if rate else 0.0
            if None in amounts:
                if not rows and not any(char.isdigit() for char in quantity + rate):
                    continue  # the heading
                wrong.append(self.env._("Row %(row)s: quantity %(quantity)s and rate %(rate)s are not both numbers.", row=place, quantity=quantity or "-", rate=rate or "-"))
            elif not unit or not name:
                wrong.append(self.env._("Row %s: the description or the unit is missing.", place))
            else:
                rows.append((place, code, name, unit, *amounts))
        if wrong:
            raise UserError("\n".join(wrong[:15]))
        if not any(row[3] for row in rows):
            raise UserError(self.env._("No item was found. Each row needs: item number, description, unit, quantity, rate."))
        return rows

    def action_add(self):
        self.ensure_one()
        project = self.project_id
        project._need(ENGINEER)
        project._need_state("estimate")
        sections = {section.name: section for section in project.section_ids}
        units, section, values = {}, self.env["construction.section"], []
        start = max(project.line_ids.mapped("sequence") or [0])
        for place, code, name, unit, quantity, rate in self._rows():
            if unit is None:
                title = " ".join(filter(None, (code if code != name else "", name)))
                section = sections.get(title) or section.create({"name": title, "project_id": project.id, "sequence": 10 * (len(sections) + 1)})
                sections[title] = section
                continue
            if unit not in units:
                units[unit] = self._unit(unit) or make_unit(self.env(su=True), unit)
            values.append({"project_id": project.id, "section_id": section.id, "code": code, "name": name, "uom_id": units[unit].id, "quantity": quantity, "rate": rate, "sequence": start + place})
        self.env["construction.boq.line"].create(values)
        return {"type": "ir.actions.act_window_close"}
