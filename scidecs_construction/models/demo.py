# -*- coding: utf-8 -*-
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models

from . import compat

M3, M2, KG, UNIT = "uom.product_uom_cubic_meter", "uom.product_uom_square_meter uom.uom_square_meter", "uom.product_uom_kgm", "uom.product_uom_unit"


class ConstructionDemo(models.Model):
    """Example data, loaded only into databases created with demo data. Every name is invented."""
    _inherit = "construction.project"

    @api.model
    def _load_demo(self):
        env, company, today = self.env, self.env.company, fields.Date.context_today(self)
        books = env["account.journal"].search_count([("company_id", "=", company.id), ("type", "in", ("sale", "purchase"))]) >= 2 and company.chart_template
        if books:
            env["construction.settings"].create({}).action_make_accounts()

        def day(ago):
            return today - relativedelta(days=ago)

        def unit(xmlids, name):
            found = next(filter(None, (env.ref(xmlid, raise_if_not_found=False) for xmlid in xmlids.split())), None)
            return found or env["uom.uom"].search([("name", "=ilike", name)], limit=1) or compat.make_unit(env, name)
        cum, sqm, kilo, piece = unit(M3, "m\u00b3"), unit(M2, "m\u00b2"), unit(KG, "kg"), unit(UNIT, "Units")
        lump = compat.make_unit(env, "Lump Sum")
        partners = {name: env["res.partner"].create({"name": name, "is_company": True, "city": city}) for name, city in (
            ("Orchard Lane Homes", "Lakeside"), ("Riverbend School Trust", "Riverbend"), ("Northgate Dental Clinic", "Northgate"), ("Steady Hands Brickwork", "Lakeside"),
            ("Clearline Concrete Gang", "Lakeside"), ("Brightspark Electrical", "Northgate"))}

        # Material in the store
        material = {}
        store = env["stock.warehouse"].search([("company_id", "=", company.id)], limit=1)
        for name, measure, cost, quantity in (("Cement, Loose", kilo, 0.14, 60000), ("River Sand", cum, 32, 240), ("Crushed Stone 20 mm", cum, 38, 260), ("Steel Bars", kilo, 0.95, 24000),
                                              ("Clay Brick", piece, 0.32, 90000)):
            values = dict(compat.storable_values(env), name=name, standard_price=cost, list_price=cost * 1.2, uom_id=measure.id)
            if "uom_po_id" in env["product.template"]._fields:
                values["uom_po_id"] = measure.id
            material[name] = env["product.product"].create(values)
            if store:
                env["stock.quant"].sudo()._update_available_quantity(material[name], store.lot_stock_id, quantity)

        # What a day of work and an hour of a machine cost
        trades = {trade.name: trade for trade in env["construction.trade"].search([("company_id", "=", company.id)])}
        for name, rate in (("Mason", 95), ("Helper", 60), ("Carpenter", 90), ("Steel Fixer", 88), ("Operator", 105), ("Supervisor", 140)):
            if name in trades:
                trades[name].write({"day_rate": rate, "overtime_rate": round(rate / 6, 2)})
        excavator, mixer = env["construction.machine"].create([
            {"name": "Excavator 14 t", "number": "EX-02", "hour_rate": 62, "idle_rate": 25}, {"name": "Concrete Mixer", "number": "MX-05", "hour_rate": 14, "idle_rate": 4}])

        # The villa: a project half way
        villa = self.create({
            "name": "Lake View Villa", "partner_id": partners["Orchard Lane Homes"].id, "contract_ref": "OLH-114", "address": "Plot 14, Lake View Road, Lakeside", "date_start": day(75),
            "date_end": day(-120), "retention_percent": 10, "retention_limit": 5, "recovery_percent": 20, "defects_months": 12, "warehouse_id": store.id})
        part = lambda kind, name, quantity, uom, price, product=None: (0, 0, {"kind": kind, "name": name, "quantity": quantity, "uom_name": uom, "price": price, "product_id": product and material[product].id})
        items = {}
        for place, (section, rows) in enumerate((
            ("1 Earthwork", (("1.1", "Excavation for foundations in ordinary soil", cum, 420, 14.5, [part("machine", "Excavator", 0.09, "hour", 62), part("labour", "Helper", 0.05, "day", 60)]),
                             ("1.2", "Backfilling with excavated soil in layers", cum, 260, 7.8, [part("machine", "Excavator", 0.04, "hour", 62), part("labour", "Helper", 0.05, "day", 60)]))),
            ("2 Concrete", (("2.1", "Reinforced concrete C25 in footings", cum, 118, 168, [
                part("material", "Cement", 350, "kg", 0.14, "Cement, Loose"), part("material", "Sand", 0.45, "m3", 32, "River Sand"), part("material", "Stone", 0.85, "m3", 38, "Crushed Stone 20 mm"),
                part("subcontract", "Concrete gang", 1, "m3", 26)]),
                            ("2.2", "Reinforced concrete C25 in columns, beams and slabs", cum, 164, 192, [
                part("material", "Cement", 360, "kg", 0.14, "Cement, Loose"), part("material", "Sand", 0.45, "m3", 32, "River Sand"), part("material", "Stone", 0.85, "m3", 38, "Crushed Stone 20 mm"),
                part("subcontract", "Concrete gang", 1, "m3", 34)]),
                            ("2.3", "Steel bars, cut, bent and fixed", kilo, 21500, 1.42, [part("material", "Steel", 1.03, "kg", 0.95, "Steel Bars"), part("labour", "Steel fixer", 0.0015, "day", 88)]))),
            ("3 Masonry", (("3.1", "Brick wall 230 mm in cement mortar", cum, 196, 208, [
                part("material", "Bricks", 420, "pcs", 0.32, "Clay Brick"), part("material", "Cement", 65, "kg", 0.14, "Cement, Loose"), part("material", "Sand", 0.3, "m3", 32, "River Sand"),
                part("subcontract", "Brickwork gang", 1, "m3", 31)]),
                           ("3.2", "Cement plaster 12 mm, inside walls", sqm, 1480, 11.2, [part("subcontract", "Plaster gang", 1, "m2", 4.6), part("material", "Cement and sand", 1, "m2", 2.1)]))),
            ("4 Services", (("4.1", "Electrical work, complete", lump, 1, 28500, [part("subcontract", "Electrician", 1, "job", 22400)]),))), 1):
            group = env["construction.section"].create({"name": section, "project_id": villa.id, "sequence": 10 * place})
            for number, (code, name, uom, quantity, rate, parts) in enumerate(rows, 1):
                items[code] = env["construction.boq.line"].create({"project_id": villa.id, "section_id": group.id, "code": code, "name": name, "uom_id": uom.id, "quantity": quantity, "rate": rate,
                                                                   "sequence": 10 * place + number, "component_ids": parts, "overhead_percent": 8, "profit_percent": 10})
        villa.action_start()

        def order(partner, title, rows, **terms):
            result = env["construction.work.order"].create(dict({"project_id": villa.id, "partner_id": partners[partner].id, "title": title, "date": day(70), "line_ids": [
                (0, 0, {"boq_line_id": items[code].id, "quantity": quantity, "rate": rate}) for code, quantity, rate in rows]}, **terms))
            result.action_confirm()
            return result
        concrete = order("Clearline Concrete Gang", "Concrete, labour only", (("2.1", 118, 26), ("2.2", 164, 34)), retention_percent=5)
        bricks = order("Steady Hands Brickwork", "Brickwork, labour only", (("3.1", 196, 31), ("3.2", 1480, 4.6)), retention_percent=5, recovery_percent=25)
        order("Brightspark Electrical", "Electrical work, complete", (("4.1", 1, 22400),), retention_percent=10)

        def measure(ago, witness, *rows):
            sheet = env["construction.measurement"].create({"project_id": villa.id, "date": day(ago), "witness": witness, "line_ids": [
                (0, 0, dict({"boq_line_id": items[code].id, "place": place, "work_line_ids": [(6, 0, items[code].work_line_ids.ids)]}, **dict(zip(("number", "length", "width", "depth"), sizes))))
                for code, place, sizes in rows]})
            return sheet

        def bill(terms, ago, kind="running", invoice=True, **values):
            result = env["construction.bill"].create(dict(terms._bill_values(), kind=kind, date=day(ago), **values))
            result.action_confirm()
            if books and invoice:
                result.action_invoice()
                result.move_ids.action_post()
            return result
        client = "Ines Moreau"
        bill(villa, 72, "advance", amount_given=15000)
        measure(52, client, ("1.1", "Main house", (1, 18, 14, 1.5)), ("2.1", "Footings F1 to F12", (12, 1.8, 1.8, 0.6)), ("2.1", "Strip footings", (4, 13.2, 0.9, 0.5)), ("2.3", "Footings", (3850,))).action_check()
        bill(villa, 50)
        bill(concrete, 48)
        bill(bricks, 40, "advance", amount_given=1200)
        measure(24, client, ("2.1", "Raft of the lift pit", (1, 6.4, 5.1, 0.65)), ("2.2", "Columns, ground floor", (18, 0.4, 0.4, 3.3)), ("2.2", "Slab, first floor", (1, 17.4, 13.2, 0.18)),
                ("2.3", "Ground floor", (7400,)), ("1.2", "Around the footings", (1, 18, 14, 0.7)), ("3.1", "Ground floor, outer walls", (2, 31.2, 0.23, 3.1))).action_check()
        bill(villa, 21)
        bill(concrete, 19)
        measure(6, client, ("3.1", "Ground floor, inner walls", (6, 8.4, 0.23, 3.1)), ("2.3", "First floor", (2600,)), ("2.2", "Beams, first floor", (8, 13.2, 0.25, 0.45))).action_check()
        bill(bricks, 4, invoice=False)
        measure(1, False, ("3.2", "Ground floor, living room", (2, 9.6, 1, 3.1)), ("3.2", "Ground floor, kitchen", (2, 6.2, 1, 3.1)))

        extra = env["construction.variation"].create({"project_id": villa.id, "name": "Larger water tank under the driveway", "client_ref": "Email of the client", "date": day(30), "extra_days": 6, "line_ids": [
            (0, 0, {"boq_line_id": items["1.1"].id, "quantity": 38}), (0, 0, {"code": "V1.1", "name": "Water tank 30 m3, waterproof concrete", "uom_id": cum.id, "quantity": 16.4, "rate": 236,
                                                                            "section_id": items["2.1"].section_id.id})]})
        extra.action_submit()
        extra.action_approve()
        env["construction.variation"].create({"project_id": villa.id, "name": "Stone cladding at the entrance", "client_ref": "Site meeting", "date": day(3), "line_ids": [
            (0, 0, {"code": "V2.1", "name": "Stone cladding on the entrance wall", "uom_id": sqm.id, "quantity": 42, "rate": 64, "section_id": items["3.1"].section_id.id})]}).action_submit()

        # Material to the site, and the days on site
        def request(ago, *rows, deliver=True):
            result = env["construction.request"].create({"project_id": villa.id, "date_needed": day(ago), "line_ids": [(0, 0, {"product_id": material[name].id, "quantity": quantity}) for name, quantity in rows]})
            result.action_submit()
            if deliver:
                result.action_approve()
                for move in result.line_ids.move_ids:
                    move.quantity = move.product_uom_qty
                    move.picked = True
                result.line_ids.move_ids.picking_id._action_done()
        if store:
            request(60, ("Cement, Loose", 42000), ("River Sand", 60), ("Crushed Stone 20 mm", 110), ("Steel Bars", 15000), ("Clay Brick", 36000))
            request(-3, ("Clay Brick", 20000), ("Cement, Loose", 8000), deliver=False)
        for ago, weather, work, people, machines, uses in (
            (54, "dry", "Excavation finished, footings F1 to F6 poured.", (("Helper", 6, None, "1.1"), ("Operator", 1, None, "1.1"), ("Steel Fixer", 6, None, "2.3")), ((excavator, 8, 1, "1.1"),),
             (("Cement, Loose", 21500, "2.1"), ("River Sand", 27, "2.1"), ("Crushed Stone 20 mm", 53, "2.1"), ("Steel Bars", 3960, "2.3"))),
            (26, "hot", "First floor slab poured in one go, from 6:00 to 15:30.", (("Mason", 2, concrete, "2.2"), ("Helper", 10, concrete, "2.2"), ("Steel Fixer", 8, None, "2.3"), ("Supervisor", 1, None, None)),
             ((mixer, 9, 0, "2.2"),), (("Cement, Loose", 18400, "2.2"), ("River Sand", 23, "2.2"), ("Crushed Stone 20 mm", 44, "2.2"), ("Steel Bars", 7620, "2.3"))),
            (2, "rain", "Inner walls of the ground floor finished. Plaster started in the living room.", (("Mason", 5, bricks, "3.1"), ("Helper", 5, bricks, "3.1"), ("Supervisor", 1, None, None)), ((excavator, 3, 4, "1.2"),),
             (("Clay Brick", 33500, "3.1"),))):
            report = env["construction.daily"].create({
                "project_id": villa.id, "date": day(ago), "weather": weather, "work_done": work, "plan": "Continue as planned.", "hours_lost": 2 if weather == "rain" else 0,
                "delay": "Rain from 14:00, outside work stopped." if weather == "rain" else False,
                "labour_ids": [(0, 0, {"trade_id": trades[name].id, "people": count, "work_order_id": gang and gang.id, "boq_line_id": code and items[code].id}) for name, count, gang, code in people if name in trades],
                "machine_ids": [(0, 0, {"machine_id": machine.id, "hours": hours, "idle_hours": idle, "fuel": hours * 6, "boq_line_id": items[code].id}) for machine, hours, idle, code in machines],
                "use_ids": [(0, 0, {"product_id": material[name].id, "quantity": quantity, "boq_line_id": items[code].id}) for name, quantity, code in uses] if store else []})
            report.action_confirm()

        # Two more, to fill the board
        for name, partner, start, rows in (
            ("School Boundary Wall", "Riverbend School Trust", True, (("1", "Trench excavation", cum, 86, 15), ("2", "Brick wall 230 mm, 2 m high", sqm, 410, 47.5), ("3", "Steel gate 4 m", piece, 1, 2850))),
            ("Clinic Fit-Out", "Northgate Dental Clinic", False, (("1", "Gypsum board partition", sqm, 320, 38), ("2", "Suspended ceiling", sqm, 265, 29.5), ("3", "Vinyl floor", sqm, 265, 33)))):
            project = self.create({"name": name, "partner_id": partners[partner].id, "retention_percent": 5, "defects_months": 6, "line_ids": [
                (0, 0, {"code": code, "name": text, "uom_id": uom.id, "quantity": quantity, "rate": rate, "cost_rate": round(rate * 0.78, 2)}) for code, text, uom, quantity, rate in rows]})
            if start:
                project.action_start()
                sheet = env["construction.measurement"].create({"project_id": project.id, "date": day(5), "witness": "Tomas Berg", "line_ids": [
                    (0, 0, {"boq_line_id": project.line_ids[0].id, "number": 86}), (0, 0, {"boq_line_id": project.line_ids[1].id, "place": "Side of the road", "number": 1, "length": 62, "depth": 2})]})
                sheet.action_check()
