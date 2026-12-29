# -*- coding: utf-8 -*-
{
    "name": "Construction Contractor",
    "summary": "Bill of quantities, measurement book, running bills and retention",
    "description": """
Construction Contractor
=======================
Bill of quantities with rate analysis, measurement book, running bills with retention and advance recovery, variations, subcontractors,
material on site, daily reports with photos, and cost and profit of each project. One measurement bills the client and pays the subcontractor.
Free, for Odoo 17, 18, 19 and 20, Community and Enterprise.
""",
    "version": "18.0.1.0.0",
    "category": "Services",
    "author": "Scidecs",
    "maintainer": "Scidecs",
    "website": "https://www.scidecs.com/contact?source=odoo-store-construction-contractor",
    "support": "hello@scidecs.com",
    "license": "LGPL-3",
    "depends": ["base", "web", "mail", "product", "account", "stock"],
    "data": [
        "security/construction_groups.xml",
        "security/ir.model.access.csv",
        "security/ir_rule_data.xml",
        "data/construction_data.xml",
        "report/construction_reports.xml",
        "views/project_views.xml",
        "views/boq_views.xml",
        "views/measurement_views.xml",
        "views/variation_views.xml",
        "views/work_order_views.xml",
        "views/bill_views.xml",
        "views/site_views.xml",
        "views/request_views.xml",
        "views/setup_views.xml",
        "views/menus.xml",
        "data/scidecs_usage_data.xml",
    ],
    "demo": ["demo/construction_demo.xml"],
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
