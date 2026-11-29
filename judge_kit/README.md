# Try the Work Order Planner

Each zip is one factory's documents for one planning day: customer purchase orders, bill of materials,
stock report, routing / operation bulletin, shift plan, maintenance log, supplier invoices and POs,
and the factory's working-hours policy. The factories are fictional and the data is synthetic.

| Zip | Factory | What's going on |
|---|---|---|
| `1_apparel_material_shortage.zip` | Garment exporter (Odoo exports) | Not enough fabric/trims for the order. Watch it size the shortage and suggest a purchase order. **Start here.** |
| `2_steel_furniture_machine_breakdown.zip` | Steel furniture maker (SAP B1 exports) | A machine is down for repair. Watch it reschedule around it. |
| `3_tea_packing_supplier_delay.zip` | Tea packer (Tally exports) | A supplier emailed a late delivery. Watch it catch the email and the risk to the due date. |
| `4_apparel_messy_scans_machine_breakdown.zip` | Garment exporter | Messy, scanned documents. Tests reading real-world paperwork. |

## How to use

1. Open the app and click **New plan**.
2. Unzip one file and drop all its documents in (or drop the .zip itself).
3. Click **Generate work order plan** and wait 1 to 4 minutes.
4. Read the plan: Work orders, Machine schedule, Materials, Issues (every issue cites the document it came from).
5. Try giving feedback with **Request changes**, for example:
   - "Don't use overtime on Saturday."
   - "Order the shortage from a faster supplier even if it costs more."
   - "The customer wants delivery 3 days earlier."
   The plan is revised and you can compare versions.
6. When you're happy, click **Approve plan**.

Technical view (agent hand-offs, trace, cost, timing) is under **Details** in the header.
