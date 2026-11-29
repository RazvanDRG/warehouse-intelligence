# Doc updates 2026-11-29: Week 3 identity and map

Source: /docs-check after D-038 and D-039. Both documents change. System 1 fields below were checked read-only in fastapi-auth-orders (Backend/app/schemas/integrations.py, models/product.py, api/routes/auth.py).

| # | Plan says (section) | Architecture says (section) | Why it matters | Proposed fix |
| --- | --- | --- | --- | --- |
| 1 | Mon: /metrics admin only (Week 3) | Prometheus scrapes /metrics from WI, no login (Grafana) | Prometheus gets refused after Mon; lag graphs and alerts go blank | Both: /metrics also accepts a scrape token (METRICS_TOKEN, bearer header) |
| 2 | Mon: /ops/ready admin only (Week 3) | Only GET /metrics is (admin) (API table) | The documents disagree on the rule | Architecture: mark /ops/ready (admin), /ops/live public |
| 3 | Mon: short in-process cache (Week 3) | "short cache" only (4, Identity) | D-038 and D-039 rules are in neither document | Architecture 4: add the D-039 rules |
| 4 | Tue, Thu, Fri: route by operator_id, per-user filter (Week 3) | orders_projection has assigned_operator_id (data model); events do not carry it (4) | No day loads the operator, so Tue to Fri cannot be built | Plan Tue: load it from GET /integrations/orders; architecture 4: name that read and its fields |
| 5 | Wed: colors by occupancy (Week 3) | Colors by stock health, threshold per product (5) | Different maps; no place stores the threshold | Plan Wed: stock health; architecture data model: threshold on product_slots |
| 6 | Mon: allocation by product category (Week 3) | Assign by category (5); events have no category (4) | System 1 products have no category field at all | Both: category mapping kept in WI, declared as simulated |

## Edits: 10-Week Plan v2 Warehouse Intelligence.docx

P1. Week 3, Mon, Code cell.
- Now: "... Model for zones, racks, bins and product_slots (WI migration) and allocation by product category"
- New: "... Model for zones, racks, bins and product_slots (WI migration) and allocation by a category mapping kept in WI (System 1 products have no category, declared as simulated); /metrics also accepts a scrape token for Prometheus"

P2. Week 3, Tue, Code cell, add at the start.
- Now: "Endpoints GET /map, ..."
- New: "Fill source_company, reference and assigned_operator_id in orders_projection from GET /integrations/orders (service account). Endpoints GET /map, ..."

P3. Week 3, Wed, Code cell.
- Now: "SVG map in React: zones, colors by occupancy, tooltip on hover"
- New: "SVG map in React: zones, colors by stock health (architecture section 5), tooltip on hover"

## Edits: Warehouse Intelligence AI System Architecture.docx

A1. Section 4, paragraph "Identity", add after the first sentence about GET /auth/me.
- Now: "WI validates the token with GET /auth/me (short cache) and uses the role it gets back."
- New: "WI validates the token with GET /auth/me and uses the role it gets back. The answer is cached in the API process by a small TokenCache class: the key is a hash of the token, never the token; TTL 60 s; at most 1000 entries, oldest evicted first. Refusals (401/403) and errors are never cached. If System 1 does not answer, access is refused (fail closed). Redis is reconsidered only if several API processes overload /auth/me or instant revocation is needed."

A2. Section 4, channels table, row "REST with a service account", column "What it carries".
- Now: "reads (orders, events, products) and, after approval, actions (release, cancel, retry)"
- New: "reads (orders, events, products) and, after approval, actions (release, cancel, retry). Order reads (GET /integrations/orders, GET /integrations/orders/{id}) give reference, source_company and assigned_operator_id; product reads (GET /integrations/products) give id, sku, name and stock_qty, with no category."

A3. API endpoints table, row "Ops".
- Now: "GET /ops/live, GET /ops/ready, GET /metrics (admin)"
- New: "GET /ops/live (public), GET /ops/ready (admin), GET /metrics (admin, or the Prometheus scrape token)"

A4. Section on Grafana, bullet about Prometheus.
- Now: "Prometheus scrapes /metrics from WI."
- New: "Prometheus scrapes /metrics from WI with a scrape token (METRICS_TOKEN, sent as a bearer header); people need the admin role."

A5. Section 5, paragraph "Location model".
- Now: "A seed script generates the grid layout and assigns products to zones by category (dairy in the chilled zone, beverages in the heavy zone)."
- New: "A seed script generates the grid layout and assigns products to zones through a category mapping kept in WI, because System 1 products have no category (dairy in the chilled zone, beverages in the heavy zone). The mapping is simulated and declared as such in the README."

A6. Data model table, row "product_slots".
- Now: "product_id, bin_id"
- New: "product_id, bin_id, low_stock_threshold (empty means the default from config)"

## Prompt for Claude in the browser

```
I have attached two documents (also in the project knowledge): "10-Week Plan v2 Warehouse Intelligence.docx" and "Warehouse Intelligence AI System Architecture.docx". Please make the edits below and nothing else.

Plan, "10-Week Plan v2 Warehouse Intelligence.docx", Week 3 table, Code column:
1. Mon: replace "and allocation by product category" with "and allocation by a category mapping kept in WI (System 1 products have no category, declared as simulated); /metrics also accepts a scrape token for Prometheus". Reason: System 1 products have no category field, and Prometheus must still read /metrics once it is admin only.
2. Tue: add at the start "Fill source_company, reference and assigned_operator_id in orders_projection from GET /integrations/orders (service account). ". Reason: the operator filter and route (Tue to Fri) need assigned_operator_id, which no event carries.
3. Wed: replace "colors by occupancy" with "colors by stock health (architecture section 5)". Reason: match the color table in the architecture.

Architecture, "Warehouse Intelligence AI System Architecture.docx":
4. Section 4, paragraph "Identity": replace "WI validates the token with GET /auth/me (short cache) and uses the role it gets back." with "WI validates the token with GET /auth/me and uses the role it gets back. The answer is cached in the API process by a small TokenCache class: the key is a hash of the token, never the token; TTL 60 s; at most 1000 entries, oldest evicted first. Refusals (401/403) and errors are never cached. If System 1 does not answer, access is refused (fail closed). Redis is reconsidered only if several API processes overload /auth/me or instant revocation is needed." Reason: decisions D-038 and D-039.
5. Section 4, channels table, row "REST with a service account", column "What it carries": after the existing text add " Order reads (GET /integrations/orders, GET /integrations/orders/{id}) give reference, source_company and assigned_operator_id; product reads (GET /integrations/products) give id, sku, name and stock_qty, with no category." Reason: these are the System 1 fields WI relies on, checked in System 1's code.
6. API endpoints table, row "Ops": replace "GET /ops/live, GET /ops/ready, GET /metrics (admin)" with "GET /ops/live (public), GET /ops/ready (admin), GET /metrics (admin, or the Prometheus scrape token)". Reason: the plan makes /ops/ready admin only too.
7. Grafana section, bullet "Prometheus scrapes /metrics from WI.": replace with "Prometheus scrapes /metrics from WI with a scrape token (METRICS_TOKEN, sent as a bearer header); people need the admin role." Reason: otherwise Prometheus is refused.
8. Section 5, paragraph "Location model": replace "assigns products to zones by category (dairy in the chilled zone, beverages in the heavy zone)." with "assigns products to zones through a category mapping kept in WI, because System 1 products have no category (dairy in the chilled zone, beverages in the heavy zone). The mapping is simulated and declared as such in the README." Reason: System 1 has no category field.
9. Data model table, row "product_slots", key columns: replace "product_id, bin_id" with "product_id, bin_id, low_stock_threshold (empty means the default from config)". Reason: the yellow "low stock" color needs a per-product threshold stored somewhere.

Keep everything else exactly as it is: structure, headings, tables, week and day numbering, style and formatting. Do not use em dashes. Give me back both complete updated documents as .docx files with the same file names.
```
