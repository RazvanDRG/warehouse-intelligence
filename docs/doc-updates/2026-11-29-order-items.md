# Doc updates 2026-11-29: order items

Source: second /docs-check after the week 3 identity and map updates. Applied directly to both Word files at the user's request (backups: plan .backup-3.docx, architecture .backup-2.docx). System 1 fields checked read-only in fastapi-auth-orders (Backend/app/schemas/integrations.py: IntegrationOrderItemOut, IntegrationOrderDetailOut).

| # | Plan says (section) | Architecture says (section) | Why it matters | Proposed fix |
| --- | --- | --- | --- | --- |
| 1 | Tue to Fri: /map/orders/{order_id}, blue zones in PICKING, per-user filter, pick route (Week 3) | The zone of an order follows from its products (5); no table holds order products (data model); the list read has no items (4) | None of these features can find an order's zones | Both: order_items_projection (order_id, product_id, qty) from GET /integrations/orders/{id} |

## Edits: 10-Week Plan v2 Warehouse Intelligence.docx

P1. Week 3, Mon, Code cell.
- Now: "... bins and product_slots (WI migration) and allocation ..."
- New: "... bins and product_slots, plus order_items_projection (WI migration) and allocation ..."

P2. Week 3, Tue, Code cell.
- Now: "... from GET /integrations/orders (service account). Endpoints ..."
- New: "... from GET /integrations/orders (service account), and order_items_projection from GET /integrations/orders/{id}. Endpoints ..."

## Edits: Warehouse Intelligence AI System Architecture.docx

A1. Section 4, channels table, row "REST with a service account".
- Now: "... give reference, source_company and assigned_operator_id; product reads ..."
- New: "... give reference, source_company and assigned_operator_id; the order detail also gives items[{product_id, sku, qty}]; product reads ..."

A2. Data model table, new row after product_slots.
- Now: (none)
- New: "order_items_projection | Products in each order, from the order detail read | order_id, product_id, qty"

## Prompt for Claude in the browser

Not needed: the edits were applied directly to both Word files.
