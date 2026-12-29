# Construction Contractor

Bill of quantities with rate analysis, measurement book, running bills with retention and advance recovery, variations, subcontractors,
material on site, daily reports with photos, and cost and profit of each project, inside Odoo. Free, LGPL-3, for Odoo 17, 18, 19 and 20,
Community and Enterprise. Published by [Scidecs](https://www.scidecs.com).

**Measure once.** One line in the measurement book goes on the client's bill and on the subcontractor's bill. The app shows items where
subcontractors have billed more than you billed to the client.

## Install

Copy `scidecs_construction` into your addons folder, restart Odoo, update the apps list and install **Construction Contractor**.
Invoicing and Inventory are installed with it. Set up a chart of accounts first.
The user *Administrator* gets the role *Construction Manager*; give roles to others in their user form.

## Set up

1. **Settings > Accounts.** Accounts for retention and advances. One button makes the missing ones; ask your accountant.
2. **Settings > Trades and Machines.** What a day of work and an hour of a machine cost you.
3. **Projects > New.** Client, retention, advance recovery and taxes under *Terms*. Paste the bill of quantities from a spreadsheet.
4. **Site Team** on the project. People with the role *Site* see only the projects where they are listed.
5. **Contract Won, Start.** From then on quantities and rates change through a variation only.

## How it works

- **Items.** Sections, items, units and rates. The rate analysis of an item gives its cost, the budget and a suggested rate.
- **Measurement book.** Number, length, width, height and deductions. An engineer checks a sheet; then it is locked and counts.
- **Running bill.** *New Running Bill* takes measured quantities less what was billed before. Retention, advance recovery and deductions are worked out.
- **Invoice.** *Create Invoice* makes a draft in Odoo with the same total. An invoice that was changed can't be posted.
- **Subcontractors.** A work order with their own rates and terms. Their running bills become vendor bills.
- **Variations.** More, less or new items, and extra days. They count after a manager approves them.
- **Material.** An approved request is an Odoo transfer from the store to the site. The daily report takes used material from the site stock.
- **Daily report.** Work, people, machines, material, delays and photos.
- **Cost and profit.** Budget, allowed for the work done, and actual cost by material, labour, machine, subcontract and other.

## Rules worth knowing

| Subject | Rule |
|---|---|
| Amount of a bill | Amount to date less the amounts before, so roundings of many bills never add up |
| Quantities on the invoice | Written in the text of the line. The line itself has quantity 1, because Odoo rounds invoice quantities to two decimals |
| Beyond the contract | Measured but not billed until a variation is approved. The project can also bill everything measured |
| Less than before | A bill below zero becomes a credit note |
| Invoice credited in full | The bill no longer counts. Quantities, retention and advance come back on the next bill |
| Invoice credited in part | Lowers the money, not the quantities |
| Reverse and Create Invoice, Duplicate | Refused for the invoice of a running bill: the same work would be billed twice. Credit it, then make a new running bill |
| Deductions of the contract | On every bill as a percentage. Delete the row on a draft to leave it out; *Refresh from Measurement Book* brings it back |
| Retention limit | A percentage of the contract with its variations. After that nothing more is held back |
| Taxes | Yours. On the full work by default; tax on retention and advance can be chosen separately |
| A deduction on an asset or liability account | For example tax withheld. It is not a cost of the project |
| Material handed to a subcontractor | Can be deducted from their next bill, once |
| Goods without *Track Inventory* | Count as cost on the vendor bill, not in the daily report, and are not compared with the stock on site |
| Vendor bills of a project | The person who chooses the project on a vendor bill needs the role Engineer and an Invoicing role |
| Payment terms with an early payment discount that lowers the tax | Refused for running bills, because the tax would not be the same as on the bill |
| Machine with a cost per hour | Leave the cost at 0 when the vendor's bill is entered on the project, or it counts twice |

## Who can do what

| | Site | Engineer | Manager |
|---|---|---|---|
| Projects | their own, no money | all | all |
| Measurement sheets | write | write and check | cancel |
| Daily reports, material requests | write | write and approve | write and approve |
| Items, rates, variations | read items | write | approve variations |
| Bills and work orders | read work orders, no rates | write and confirm | cancel, release retention |
| Cost and profit | no | no | yes |
| Accounts | no | no | yes |

## Limits to know about

- Bills are in the currency of the company.
- Taxes that are included in the price are refused; choose taxes that are added.
- No tax rate and no legal form of any country is built in.
- No time schedule (Gantt), no drawings, no tender comparison and no price index formula.
- Material with lot or serial numbers can't be used from the daily report; use a transfer in Inventory.
- Needs a connection. The daily report works in a phone's browser, but not offline.
- Pasting works from a spreadsheet; files are not read.

## Development

`scripts/make_series.py <17|18|19|20> <dest>` writes the module for one Odoo version. The tests need no demo data.

## Usage reporting and update alerts

After an install or upgrade from Apps, an administrator is asked once for an email or phone number for update alerts and
set-up help. *Skip* sends no contact details and is not asked again.

The app checks once a day for updates and critical fixes and shows them in *Construction > Updates & Alerts*. The daily
report contains an install ID, the Odoo address, company names and country, Odoo and app versions, user counts, record counts
for this app and an alert contact if you entered one. Never clients, subcontractors, items, measurements, photos, rates or amounts.
Turn it off on the same screen. Each administrator gets one to-do per new version, removed after the upgrade.
