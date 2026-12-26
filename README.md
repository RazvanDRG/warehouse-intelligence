# Warehouse Intelligence

An AI layer that attaches to the Warehouse Operations Service (System 1) and makes it easier to understand, operate and debug. Not a chatbot on top of data: every answer will have a full trace, and its quality will be measured automatically.

The flow it is built for:
System 1 events → Kafka → index and projections → question or incident → answer with citations or a proposed action → human approval

**Status:** week 3 of 10. The repo skeleton is done (API with health checks, the local stack, tests and CI), and the Kafka event reader is built, with a duplicate check that handles each event once, projections and a full replay, tested against a local Kafka broker (not yet against Aiven). WI identity through System 1 and the digital twin tables are in (Week 3 Mon), then order details from System 1 and the map endpoints (Week 3 Tue), a seed command that fills the simulated layout, and the first page: a warehouse map colored by stock health (Week 3 Wed), and an operator filter and an exact product search on it (Week 3 Thu). The AI modules come next (see Future Improvements).

## 🌐 Live Demo

- Not deployed yet. Planned on free tiers (Render, Vercel, Supabase, Aiven) in week 10.

---

## ✅ Key Capabilities

- Liveness and readiness endpoints: the API reports whether Postgres and Redis answer, within a timeout
- The whole local stack starts with one command: API, Postgres with pgvector, Redis, Kafka, Prometheus, Grafana
- Runs side by side with System 1 on the same machine (different ports)
- Reads System 1's Kafka events and handles each one only once, even when Kafka delivers it again or a new consumer group replays everything
- A bad message never blocks the rest: unreadable messages and events whose handler keeps failing are kept in a dead-letter table with their error, and the reader moves on
- Keeps its own copy of the warehouse from those events: the current status of each order, the current stock of each product, and the history of every order
- Full replay: that copy can be thrown away and rebuilt from the events Kafka still holds, with the same result
- Every push is checked by CI: lint, format, tests (database tests on a real Postgres), the one-door boundary check, the page's tests and build, and a Docker build
- A simulated warehouse layout: one command creates the zones, racks and bins and places every System 1 product in one, and the map endpoints show each zone with its products and active orders
- A warehouse map in the browser: sign in with a System 1 account, see each zone colored by stock health, and hover over one for its products, stock and active orders
- On the map, find a product by SKU or name and see which zones hold it, or choose an operator and see the zones they pick from
- One door to System 1: only the adapter's client files may call it, checked in CI

---

## 🧱 Tech Stack

**Backend**
- Python 3.11, FastAPI, SQLAlchemy 2 (async) with asyncpg, Redis, pydantic-settings
- aiokafka (Kafka consumer for System 1 events)
- PostgreSQL 16 with pgvector (vector search inside Postgres), schema managed with Alembic (versioned migrations)
- Docker (multi-stage image, non-root user) and Docker Compose, with a single local Kafka broker (apache/kafka) for development and the integration tests
- Pytest (407 tests), Ruff (lint and format)
- GitHub Actions (CI)

**Frontend**
- React 19, TypeScript, Vite, Redux Toolkit with RTK Query; the map is plain SVG
- Vitest, Testing Library and jsdom (47 tests)

**Observability**
- Prometheus and Grafana in the local stack; Prometheus scrapes the API's `/metrics` (prometheus-client)

**Planned:** LLM gateway, LangChain, hybrid search, MCP, PyTorch and Transformers for an embeddings model

---

## 🚀 Features

### Built
- `GET /ops/live`: answers 200 without touching any dependency
- `GET /ops/ready`: checks Postgres and Redis at the same time, with a timeout; 200 when both answer, 503 naming the one that is down, and no error text that could expose hosts or passwords. It also reports `ingest`: the reader's status and its total lag, for example `{"status": "ok", "lag": 12}`. The status is `ok`, `lagging` (more than `INGEST_LAG_THRESHOLD` unread events, default 1000), `down` (Kafka did not answer in time) or `not_configured` (no `KAFKA_GROUP_ID`). Ingest is reported only: it never turns 200 into 503, because the API still serves the data it has (D-035)
- Consumer lag: `adapters/warehouse/lag.py` reads, for each partition of the 4 topics, the last offset Kafka holds and the offset the reader's group saved, without joining the group, so measuring never disturbs a running reader. A partition never read, or whose saved offset Kafka has already dropped, counts from where the reader would start
- `GET /metrics`: Prometheus text with `wi_kafka_consumer_lag{topic,partition}` and `wi_ingest_up` (1 when the lag could be read)
- Identity: users log in to System 1, and WI checks their Bearer token with System 1's `GET /auth/me` (`adapters/warehouse/identity_client.py`), keeping only the user id and role (D-041). Answers stay in memory for 60 s, keyed by a hash of the token, at most 1000 (`core/security/token_cache.py`); refused tokens and errors are never kept. `require_role` (`core/security/auth.py`) answers 401 with no or a refused token, 403 for a wrong role, and 503 when System 1 cannot be asked, so an outage never lets anyone in (D-038, D-039)
- `/ops/ready` is admin only; `/metrics` takes an admin or Prometheus with the scrape token (`METRICS_TOKEN`, compared in constant time; empty means admins only). In compose, Prometheus reads it from a secret file, so it is never in git (D-045)
- Digital twin tables (migration 0004): `zones`, `racks`, `bins`, `product_slots` (one bin per product, D-043), `order_items_projection` and `category_rules`. `adapters/warehouse/twin/mapping.py` picks a product's zone category from a keyword in its SKU or name, highest priority then longest keyword first, and Ambient when nothing matches (D-044). A bin that still holds products cannot be deleted (migration 0006, D-055)
- Layout seed: `python -m adapters.warehouse.twin.seed` fills the simulated layout (`adapters/warehouse/twin/layout.py`): six zones (Fresh, Dairy chilled, Ambient, Household, Beverages heavy, Dispatch), 4 racks of 6 bins in each except Dispatch, and the default keyword rules. It reads every product from System 1 (`GET /integrations/products`) and gives each one the emptiest bin of its zone. Running it again adds only what is missing: placed products, edited rules and thresholds stay (D-053, D-054, D-056). Everything is written in one transaction, or nothing is
- Order details from System 1 (migration 0005): `python -m adapters.warehouse.order_sync` logs in with WI's service account (`adapters/warehouse/read_client.py`, renewed 60 s before the token expires, once more after a 401, D-047), reads the orders changed since its last good run from `GET /integrations/orders` and each one from `GET /integrations/orders/{id}`, then writes `source_company`, `reference` and `assigned_operator_id` to `orders_projection` and the products to `order_items_projection`. The status changes only when System 1's answer is newer (D-048). The last run is kept in `sync_state` and moves only after a run with no errors, never past the time the run started; each run reads again from 5 minutes before it, so orders changed during a run are not lost. A full replay clears it, so the next run reads every order again (D-046, D-050, D-052). Answers that do not match the documented fields stop the run before anything is written
- Map endpoints for admins and operators: `GET /map` (zones with their product and active order counts), `GET /map/zones/{id}` (racks, bins and the products in them with their stock), `GET /map/orders/{order_id}` (items and the zone of each) and `GET /map/route?operator_id=` (the zones of that operator's active orders). An operator sees only their own orders: another operator's order is 404, another operator's route 403 (D-049). Active means not shipped, cancelled or failed (D-051)
- Stock health on the map endpoints: a product is `out` (0 or less), `low` (1 up to its own limit, or `LOW_STOCK_THRESHOLD`, default 10), `ok`, or `unknown` when WI has no stock number. A zone has the health of its worst product, or `empty` with no products, and `has_picking` says whether it has orders in PICKING; an operator's flag counts only their own (D-058, D-059)
- Stock from System 1: `python -m adapters.warehouse.stock_sync` copies every product's stock from `GET /integrations/products` into `stock_projection`, with the time the read started, so a number from a later event is kept. Everything is written in one transaction, or nothing is (D-057)
- Sign-in: `POST /auth/login` passes the email and password to System 1's login and returns only the access token, and only to an admin or operator. WI stores neither and never logs them (D-060)
- Map page (`frontend/`): zones drawn at their stored positions, gray (empty or no stock data), green, yellow or red by stock health, with a blue outline for orders in PICKING and a legend. Hovering over a zone, or reaching it with the keyboard, shows its products (worst first, at most 8), stock and active order count. The token is kept for the browser tab only
- Operator filter: `GET /map/operators` lists the operators with active orders, by number, and how many each has; an operator gets only their own entry (D-064). Choosing one puts an orange frame on the zones of their active orders
- Exact search: `GET /map/search?q=` finds products by the start of the SKU or of any word in the name, upper and lower case alike, with special characters taken as plain text (D-065). It returns at most 50 products with their stock, zone, rack and bin, plus the total and every zone with a match. The page asks 0.25 s after the last letter and fills those zones purple; the stock state stays written in the zone (D-066)
- Local stack on 127.0.0.1 only, so nothing is reachable from the network
- Database settings passed as separate parts, so any password works
- Event reader: `EventSource` interface in `core/events.py`, with a Kafka implementation in `adapters/warehouse/`. It reads the 4 System 1 topics in its own consumer group (`KAFKA_GROUP_ID`, required, no default), checks every message against the event envelope (a time without a timezone counts as UTC), and marks a message done only after it has been handled. Connects to a local broker or to Aiven (SASL_SSL, settings from `KAFKA_*` environment variables)
- Each event handled once: `core/idempotency.py` records every event_id in the `processed_events` table, in the same transaction as the handler's writes, and skips an event it has already seen. The Kafka offset is committed only after that transaction commits
- Dead letters: `core/deadletter.py` keeps a message that cannot be read (broken JSON, a wrong or missing field, an empty tombstone) in the `dead_letters` table with its topic, partition, offset, raw bytes and error. A handler that fails is tried 3 times (waits of 0.5 s and 1 s), then its message goes there too. The offset is committed only after the dead letter is saved, and each Kafka position is kept once. When WI's database cannot be reached, the reader stops instead, so an outage does not turn every event into a dead letter. An event that would fail the same way on every try (a broken payload, an unknown event type) goes there at once, without the 3 tries. Each try has a 30 s limit, and a try that runs out of time stops the reader like an outage
- Projections: `adapters/warehouse/projections/` turns the 4 System 1 topics into 3 tables. `wms.order.audit` sets the order's status in `orders_projection` (stored as `NEW`, not `OrderStatus.NEW`); stock events set sku, name and stock per product in `stock_projection`; every event on an order adds one row to `order_events_log`. System 1 sends without a Kafka key, so events can arrive out of order: a current row changes only when the event is newer than the one that set it
- The reader assembled: `adapters/warehouse/ingest.py` builds the Kafka reader with the dead-letter store, the duplicate check and the projections. Handlers get a writer that runs statements but cannot commit, so a write and its `processed_events` row are always saved together
- Full replay: `adapters/warehouse/replay.py` deletes the rows of the 3 projection tables and `processed_events`, keeps `dead_letters`, then reads every topic again from the start and rebuilds the projections. Before deleting anything it refuses a consumer group that has already read, or `KAFKA_AUTO_OFFSET_RESET` other than `earliest`, since either would skip events. It also refuses when a topic no longer starts at offset 0 (Kafka has already dropped its oldest messages), unless it is called with `allow_partial=True` (D-033), and always refuses when Kafka does not report one of the configured topics (D-037)

### Replays are safe
Kafka delivers at least once, so the same event can arrive again: a commit lost during a rebalance, or a new `KAFKA_GROUP_ID`, which starts from the earliest kept message and delivers every one of them again. `processed_events` makes both harmless: a repeated event_id is skipped, nothing is written twice, and its offset is still committed so the reader moves on. Changing `KAFKA_GROUP_ID` is therefore safe, only slower while the old messages are skipped.

A full replay goes further and rebuilds the projections from nothing. The integration test checks that the rebuilt tables are identical to the ones built the first time, and that the same events in another order give the same current rows. Stop the live reader before a replay: a reader still running would write into the tables while they are rebuilt.

### Event contract
What WI expects from System 1 on Kafka (architecture section 4). The topic names and these fields are a contract: changing them is a decision for both projects.

Every message is a JSON envelope:

| Field | Type | Meaning |
| --- | --- | --- |
| `event_id` | UUID | The id of System 1's outbox row; WI uses it to skip duplicates |
| `event_type` | text | The topic name, for example `wms.order.audit` |
| `occurred_at` | date and time | When it happened; a time without a timezone counts as UTC |
| `order_id` | number or text | The order it is about |
| `request_id` | text or null | The request in System 1 that caused it |
| `payload` | object | Depends on the topic, below |

| Topic | Payload | What WI does with it |
| --- | --- | --- |
| `wms.order.audit` | `action`, `from_status`, `to_status`, `actor_role` (the last three may be null) | Sets the order's status and adds a history row |
| `wms.stock.reserved` | `products[{product_id, sku, name, stock_qty}]` | Sets sku, name and stock per product |
| `wms.stock.released` | same as reserved | Same as reserved |
| `wms.pick.completed` | `items[{product_id, qty}]` | Checks the items, adds a history row |

- Unknown extra fields are ignored, so System 1 can add fields without breaking WI. A missing or wrongly typed field sends the message to `dead_letters`.
- Statuses may come as `OrderStatus.NEW`; WI stores `NEW`.
- `wms.pick.completed` is sent at PICKED, not SHIPPED. SHIPPED comes from `wms.order.audit` with `to_status = SHIPPED`.
- Delivery is at least once and without a Kafka key, so duplicates and out-of-order events are normal (see above).

### Planned modules
- **A. Warehouse Map:** live digital twins of zones, racks and orders
- **B. Process Topology:** a graph of what each action in System 1 really does
- **C. RAG Copilot:** questions answered with hybrid search and citations, safe text-to-SQL
- **D. Incident Inbox + agent:** detects problems, proposes a fix, a human approves before anything changes
- **E. Vector Space Explorer:** a visual map of the knowledge base
- **F. Quality Lab:** simulator, golden set and automatic evaluation of the answers
- **G. GenAI features:** free-text orders, a daily warehouse report with verified numbers

---

## 🎯 Design Decisions

- `/ops/ready` checks both Postgres and Redis, so a missing dependency shows up in seconds instead of as confusing errors later (D-001)
- Libraries and tool settings live in one `pyproject.toml`, installed with `pip install -e ".[dev]"` (D-002)
- Every local port binds to 127.0.0.1: Redis has no password, so nothing should be reachable from the network (D-004)
- The database URL is built from separate settings, so a password with `@` or `:` cannot break it (D-005)
- `core/` never imports `adapters/`: the AI parts stay generic, everything specific to System 1 lives in one place
- The core reads events through a generic `EventSource`; Kafka lives only in the adapter (D-009)
- A Kafka message is marked done only after it has been handled or saved as a dead letter, so nothing is lost silently (D-010)
- Dead letters keep the exact Kafka position and raw bytes, once per position; a failing handler gets 3 tries; a database outage stops the reader instead of filling the dead-letter table; the dead-letter store is passed to the event reader, so the generic `EventSource` interface did not change (D-018 to D-022)
- Projections keep plain status names, let the newest event win on current rows, keep a history row for every event on an order, and leave out order columns no event carries (source company, reference, operator) until the REST reads add them; broken payloads and unknown event types are dead-lettered at once; a handler try is limited to 30 s and a timeout stops the reader (D-023 to D-029)
- The integration tests run on a real local Kafka broker, in compose and in CI; a full replay rebuilds the projections and keeps the dead letters, and refuses when Kafka has dropped old events unless asked to rebuild a part; two events with the same time keep the first applied (D-030 to D-033)
- Consumer lag is read from Kafka's saved group offsets, not from inside the reader, so it works wherever the reader runs; `/ops/ready` reports it without failing on it; `/metrics` uses prometheus-client (D-034 to D-036)
- WI has no users of its own: it asks System 1 who a token belongs to, keeps the answer 60 s in memory, and refuses access when System 1 cannot answer (D-038, D-039)
- The warehouse layout is simulated and kept in WI: products are placed by keyword rules, a second seed run only adds what is missing, and a bin that holds products cannot be deleted (D-044, D-053 to D-056)
- A zone shows its worst product, so one product out of stock is never hidden, and picking is an outline, so it does not hide the stock color (D-058, D-059)
- Users sign in through WI, so System 1 needs no change and is still called only from the client files; the page uses Redux Toolkit with RTK Query (D-060, D-061)
- The server decides who is listed in the operator filter, so an operator never learns about others; the search matches word starts, so results stay exact (D-064, D-065)
- Every deployment and local run sets its own `KAFKA_GROUP_ID`, so a local run never takes messages from the deployed reader (D-012)
- Schema changes go through Alembic migrations with a working downgrade, on WI's own database only (D-013)
- The duplicate check wraps the handler, so its writes and the processed_events row are saved together or not at all, and the event reader holds no database code (D-014, D-015)
- Database tests use a separate local `wi_test` database and refuse any other address; CI runs them on a throwaway Postgres (D-016, D-017)
- System 1 is touched only through read channels (Kafka events, the schema, read endpoints) and one controlled write channel, used by the agent only after a human approves

Every decision, with the alternative not chosen: `docs/decisions.md`.

---

## 📊 Architecture Overview

```mermaid
flowchart LR
  subgraph S1["System 1: Warehouse Operations Service"]
    DB1[("Postgres")]
    OB["Outbox worker"]
    API1["REST API"]
  end
  K[["Kafka (Aiven)<br/>stock reserved / released<br/>pick completed, order audit"]]
  subgraph WI["Warehouse Intelligence"]
    subgraph AD["adapters/warehouse/ (everything specific to System 1)"]
      ES["EventSource<br/>(Kafka consumer)"]
      SS["SchemaSource<br/>(schema snapshot)"]
      AC["ActionClient<br/>(service account, idempotency key)"]
    end
    subgraph CORE["core/ (generic, no warehouse terms)"]
      SR["Hybrid search"]
      GW["LLM gateway"]
      AG["Agent: proposes"]
      OBS["Observability"]
    end
    OUT["Answers with citations,<br/>incidents, proposals"]
    API["api/ (FastAPI routers)"]
    PL["pipelines/ (background jobs)"]
    PG[("Postgres + pgvector")]
    R[("Redis: cache, rate limit, token budget")]
  end
  H(["Human approves"])

  DB1 --> OB --> K -->|"1. events"| ES --> PL --> PG
  DB1 -.->|"2. schema JSON, from CI"| SS --> PG
  API --> SR --> PG
  SR --> GW --> AG --> H -->|"3. approved action only"| AC --> API1
  GW --- R
  GW --> OUT
  AG --> OUT
```

Target design. Built so far: see Features > Built.

System 1 stays the owner of its data. WI reads it through events, a schema snapshot and read endpoints, never its database. The only write path back is `ActionClient`, after a human approves. `core/` never imports `adapters/`.

### Project structure
The backend and the frontend are two separate programs in one repo: the page talks to the API only over HTTP, never to the database or to System 1.

```text
warehouse-intelligence/
├── frontend/               The web page: React, TypeScript, Vite
│   └── src/features/       One folder per feature: sign-in, warehouse map
│
├── api/                    Backend: the FastAPI app and its endpoints
├── core/                   Backend: the generic part, with no warehouse terms (events, dead letters, security, health)
├── adapters/warehouse/     Backend: everything specific to System 1
│   ├── projections/        WI's own copy of orders and stock, built from Kafka events
│   └── twin/               The simulated layout and the map queries
├── pipelines/              Backend: background jobs (placeholder, nothing here yet)
├── alembic/                Backend: database migrations
│
├── tests/                  Backend tests; the page's tests sit next to its code
├── infra/                  Docker Compose, Prometheus and Grafana settings
├── tools/                  The check that only the client files call System 1
└── docs/                   Architecture, plan, decisions, one file per task
```

The backend folders sit at the root on purpose: the split between the generic `core/` and the System 1 `adapters/` is the main design idea, so it is the first thing you see (D-063).

---

## 🧪 Running Locally

```sh
cp .env.example .env          # then set POSTGRES_PASSWORD and GRAFANA_ADMIN_PASSWORD to any local values
docker compose --env-file .env -f infra/docker-compose.yml up -d
.venv/Scripts/python -m alembic upgrade head   # creates WI's tables in the local wi database
# /ops/ready and /metrics need an admin token from System 1 (log in there; System 1 runs on localhost:8000)
curl -H "Authorization: Bearer <admin token>" localhost:8001/ops/ready # 200 when Postgres and Redis answer
curl -H "Authorization: Bearer <METRICS_TOKEN>" localhost:8001/metrics # consumer lag, as Prometheus reads it (http://localhost:9090)
# with WI_SERVICE_EMAIL and WI_SERVICE_PASSWORD set in .env (a System 1 user with the service role)
.venv/Scripts/python -m adapters.warehouse.order_sync   # copies order details and items from System 1; run it again after a full replay
.venv/Scripts/python -m adapters.warehouse.twin.seed    # fills the simulated zones, racks and bins, and places System 1's products
.venv/Scripts/python -m adapters.warehouse.stock_sync   # copies each product's stock from System 1; run it again after a full replay
curl -H "Authorization: Bearer <admin or operator token>" localhost:8001/map
# the map page (Node 22.12 or newer), with the API on 8001 and System 1 running
npm --prefix frontend install
npm --prefix frontend run dev                           # http://localhost:5174, sign in with a System 1 admin or operator
docker compose --env-file .env -f infra/docker-compose.yml down
```

After a code change, add `--build` to `up -d` so the API container runs the new code.

Ports avoid System 1 (5432, 8000, 5173): API 8001, map page 5174, Postgres 5433, Redis 6379, Kafka 9092, Prometheus 9090, Grafana 3000.

### Run tests
```sh
python -m venv .venv && .venv/Scripts/python -m pip install -e ".[dev]"   # bin/ instead of Scripts/ on Linux and macOS
.venv/Scripts/python -m ruff check . && .venv/Scripts/python -m pytest -q && .venv/Scripts/python tools/boundary_check.py
npm --prefix frontend test && npm --prefix frontend run build   # the page: tests, type check and build
```

The database tests need a separate test database. Without one they are skipped locally (CI always runs them):
```sh
docker compose --env-file .env -f infra/docker-compose.yml up -d postgres
docker compose --env-file .env -f infra/docker-compose.yml exec postgres createdb -U wi wi_test
# then in .env: TEST_DATABASE_URL=postgresql+asyncpg://wi:<password>@localhost:5433/wi_test
```
The tests refuse any database that is not local or whose name does not end in `_test`, because they drop and recreate tables.

The Kafka integration tests need the local broker. Without it they are skipped locally (CI always runs them):
```sh
docker compose --env-file .env -f infra/docker-compose.yml up -d postgres kafka
# then in .env: TEST_KAFKA_BOOTSTRAP_SERVERS=127.0.0.1:9092 (localhost works too, but is slower on Windows)
```
They refuse any broker that is not local, and each test uses topics of its own, deleted at the end.

---

## ⚙️ CI

GitHub Actions on every push and pull request: `ruff check`, `ruff format --check`, `pytest` (with a throwaway Postgres and a throwaway Kafka broker as services), the boundary check, the page's tests, type check and build on Node 22 (D-067), and a `docker build` of the image. No secrets and no LLM keys in CI.

---

## 📋 API Endpoints

| Method | Path | What it does | Who may call it |
|---|---|---|---|
| GET | `/ops/live` | The API process is up | Public |
| GET | `/ops/ready` | Postgres and Redis answer (200) or which one is down (503), plus the ingest status and lag | Admin (System 1 token) |
| GET | `/metrics` | Consumer lag per topic partition and ingest up, in Prometheus text | Admin, or Prometheus with `METRICS_TOKEN` (D-045) |
| POST | `/auth/login` | Signs in through System 1 and returns the access token; 401 wrong email or password, 403 role without access, 429 too many tries, 503 System 1 not answering | Public (D-060) |
| GET | `/map` | Zones with their shape, product count, active order count, stock health and picking flag | Admin; operator (counts only their orders) |
| GET | `/map/zones/{id}` | One zone with its racks, bins and the products in them with their stock and stock health; 404 if unknown | Admin, operator |
| GET | `/map/orders/{order_id}` | One order with its items and the zone of each; 404 if unknown or not the operator's | Admin; operator (own orders) |
| GET | `/map/route?operator_id=` | The zones of that operator's active orders, by zone id (`method: "unordered"`) | Admin; operator (own id, else 403) |
| GET | `/map/operators` | Operators with active orders and how many each has | Admin; operator (only their own entry) |
| GET | `/map/search?q=` | Products whose SKU, or any word in the name, starts with the text (1 to 100 characters), with stock and place; at most 50, plus the total and every matching zone | Admin, operator |

---

## 🧪 Testing Strategy

- 407 Python tests (the live System 1 test skips in CI) and 47 page tests, all run in CI on every push
- The readiness checks are tested with faked dependencies: no real Postgres or Redis needed
- Replay refusals without a broker: `latest` offset reset, a group that already read, a trimmed topic, and a configured topic Kafka does not report (none or only some found, with or without `allow_partial`), each before the database is touched
- Lag: the count per partition (saved offset, never read, trimmed by Kafka, `latest`), the ingest status (ok, lagging above the threshold, down on an error or a timeout with no error text, not configured) that never changes 200 or 503, and `/metrics` parsed as Prometheus text; on the real broker, 3 sent events give lag 3 and 0 after the reader runs; a lag read cut off by the timeout while connecting still closes its Kafka connections
- The Kafka reader is tested with a fake consumer: valid and broken messages, commit only after the handler, no commit when the handler or parsing fails
- Integration, on a real local Kafka broker and a real Postgres: events sent to the broker fill the 3 projections and their offsets are committed; the same events sent twice change nothing; a broken message is dead-lettered and the reader carries on; a full replay with a new consumer group rebuilds identical tables; a replay with a group that has already read, or from a topic Kafka has already trimmed, is refused before anything is deleted
- The same events in 3 orders (as sent, reversed, shuffled) give the same current rows
- The migration is tested up, down and up again, and the duplicate check runs on a real Postgres: first delivery, a repeated event skipped, a failing handler saving nothing, a replay through a new consumer group handling each event once
- The offset is committed only after the database transaction, checked with a fake engine that logs the order
- Dead letters: broken JSON, wrong fields and tombstones are saved and the reader moves on; a handler retried once, or dead-lettered after 3 tries; a database outage or a failed dead-letter write stops the reader with nothing committed; on a real Postgres, one row per Kafka position and a failing event dead-lettered while the next one is saved; a broken payload dead-lettered without retries, a missing-file error not taken for an outage, a hanging handler stopped after its time limit, deeply nested JSON dead-lettered
- Projections, on a real Postgres: audit, stock and pick events fill the 3 tables; an older event never overwrites a newer row; the same event twice writes once; broken payloads (10 cases) and unknown types write nothing; the assembled reader dead-letters a bad message and projects the next
- The handler's writer has no commit, rollback or begin, and a skipped duplicate is logged with both Kafka positions
- Identity with a fake System 1 (httpx mock transport): 401/403 refused, a timeout, connection error, other status or a body without id and role refused as unavailable; the cache (60 s, 1000 entries, hashed keys); `require_role` and the ops endpoints for no token, operator, admin, System 1 down and the scrape token
- System 1 order reads with a fake System 1: service login, renewal 60 s before exp (every 10 minutes when exp cannot be read), one new login after a 401, no secret in logs or errors, cursor pages, the product list, and broken answers refused; the order sync on a real Postgres: details and items written, a second run changes nothing, an older answer keeps the newer status, an error leaves the last-run mark unchanged, an order created during a run is read by the next one; the map endpoints for admin and operators (own orders only, 404 and 403); a live test against a local System 1, skipped when it is not running
- The layout seed: racks and bins inside their parent with nothing overlapping, the default keyword rules, and on a real Postgres every product in one bin of the right zone, a second run that changes nothing, edited rules and thresholds kept, nothing written when System 1 is down or a rule names a zone without bins, and the seeded zones on `/map`; a bin that holds products cannot be deleted
- Stock sync, on a real Postgres: every product filled, an older row replaced, a newer number from an event kept, nothing written when System 1 cannot be read. Stock health: each level and its edges, a product's own limit, the worst product deciding, and an operator's picking flag
- Sign-in with a fake System 1: each refusal has its own status, only the access token comes back, and no password, token or email reaches the logs or an error
- The page, with a fake API: position, color, outline and legend of the zones; the tooltip by mouse and keyboard, product names shown as plain text; sign-in, loading, empty, expired and error messages; signing out drops the loaded data; the operator filter and the search color only the right zones, also together, and an old answer never replaces a newer one
- Operator list and product search, on a real Postgres: who sees which operators, word starts, special characters as plain text, products with no place, more than 50 matches, and refused text
- A test makes sure `core/` never imports `adapters/`
- Tests read `docker-compose.yml` and check every port binds to 127.0.0.1 and avoids System 1's ports
- The database URL is tested with passwords that contain `@`, `:` and `/`

---

## 🧠 What This Project Demonstrates

- Building an AI system on top of a real, existing system, without changing it to fit
- Clean boundaries: generic AI core, one adapter, one door to the other system
- Production habits from day one: health checks, CI, a non-root image, nothing exposed by default
- Decisions written down with their reasons and the options not chosen

---

## ⚠️ Limits

- No AI features yet: search by meaning and the LLM gateway come in week 5
- `/ops/live` is public, like System 1's health ping
- A token revoked in System 1 keeps working in WI for up to 60 s (the identity cache); each API process has its own cache
- When System 1 is down, every protected call answers 503, except `/metrics` with the scrape token
- The zones, racks, bins and the product to category mapping are simulated: System 1 has no locations and no product categories. Keywords match anywhere in the SKU or name, so an odd name can land in the wrong zone; rules can be edited in `category_rules`, but products already placed do not move
- The seed runs by hand: a product added to System 1 is on the map only after the next run, and one removed from System 1 keeps its bin
- A default rack, bin or keyword rule that you delete or rename comes back at the next seed run; a renamed rack or bin, or a zone with both its name and category changed, then overlaps the one that came back on the map. To switch a rule off, change its category instead of deleting it
- The tables are `processed_events`, `dead_letters`, the 3 projections, the 6 digital twin tables and `sync_state`; migrations run by hand (`alembic upgrade head`), not at startup
- Each `/ops/ready` and `/metrics` call opens new connections to Kafka to read the lag; within the 2 s readiness timeout for a local broker, slower over TLS to Aiven (then it shows `down`)
- In compose the api container cannot reach the local broker (it advertises 127.0.0.1 only), so there ingest shows `down`; run the API on the host to see the lag
- `/metrics` has only the lag and ingest up so far: no latency per endpoint, no alert on lag, no Grafana dashboard yet
- Library versions and image tags are not pinned yet
- The Kafka reader has run against a local broker in the tests, not against Aiven yet; `run_ingest` and `replay` assemble it, but no command or service starts them yet
- A replay rebuilds only what Kafka still keeps. It refuses once a topic has dropped old messages (tested on a real broker); with `allow_partial=True` it runs anyway and the older events are gone from the rebuilt tables
- Nothing in the code stops a replay while the live reader is running; stop the reader first
- Two events with the same `occurred_at` keep the one applied first (D-032); System 1 stamps events under a row lock, so this should not happen
- Source company, reference, assigned operator and order items come only from the order sync, which runs by hand: until it runs, new orders have none and do not show on an operator's map
- After a full replay, run the order sync again: the replay rebuilds orders without those fields, so operators see no orders until then
- Each order sync reads again from 5 minutes before its last mark. That overlap is the only cover for System 1's clock running behind WI's, or a change saved late: an order delayed by more than that is missed until it changes again
- System 1 stores order times without a time zone, so the times WI reads are right only while System 1's database session runs in UTC
- The stock sync runs by hand: until it runs, a product with no stock event shows "No stock data". After a full replay, run it again. If System 1's clock runs behind WI's, an event sent just after a sync can be ignored until that product's next event or the next sync. A product removed from System 1 keeps its last number
- A stock number edited by hand in System 1 sends no event, so the map keeps the old one until that product's next order event or the next stock sync, with no sign that it is old
- System 1 limits logins per caller address and counts every try, good or bad. Every WI sign-in, and WI's own service login when it runs from the same address, comes from one caller, so many tries by one person can block sign-in and the syncs for everyone for a while; WI has no limit of its own yet
- A sign-in lasts as long as System 1's access token; then the user signs in again. WI drops the refresh token System 1 issues at each sign-in without cancelling it, so it stays valid there, held by nobody, until it expires
- The map page is not live: colors change after a reload, and a zone's products are read again on a later hover. It runs on the dev server only
- The operator filter shows numbers, not names: WI stores no names. The search finds only products with a stock number in WI, and only by exact word starts; search by meaning comes in week 5
- The map page draws each zone as a plain box: its racks and bins are in the API but not drawn yet, so it does not look like a warehouse floor plan
- The map route is a list of zones by id, not an ordered walk yet; the zone, rack and bin tables stay empty until the seed command runs
- The order status depends on System 1's text: a status that does not start with `OrderStatus.` is stored exactly as sent
- Picked quantities from `wms.pick.completed` are checked but not stored; only a history row is kept
- Dead letters can only be read in the table: nothing replays them yet, and there is no alert or metric for them yet
- A database outage is recognised by its error: connection, network and pool-timeout errors, a TLS error, a network or host that cannot be reached, a dropped connection, or a Postgres error code of class 08 (connection), 53 (too many connections, no resources) or 57 (shutdown, still starting). A timeout also counts as an outage, so a handler that hangs for a bad event stops the reader on every restart until it is fixed. Any other error counts as a bad event and goes to dead letters after 3 tries
- `processed_events` grows by one row per event and is never cleaned up yet

---

## 🔧 Future Improvements

- Rest of week 3: the pick route and live updates on the map
- Week 4: process topology
- Week 5: indexing, hybrid search and the LLM gateway
- Week 6: copilot, router and safe text-to-SQL
- Week 7: incident inbox, agent and MCP
- Week 8: UMAP explorer and the Quality Lab simulator
- Week 9: evaluation, observability and security
- Week 10: deploy, demo
- Also: pin versions and image tags, pass the Postgres user and database names to the API explicitly

---

## 👤 About

Built solo by **Razvan-Gabriel Dornea**, Backend Developer (Python/FastAPI), as the second project of a two-system warehouse platform, next to the Warehouse Operations Service.

- LinkedIn: [linkedin.com/in/razvan-gabriel-dornea-697579184](https://www.linkedin.com/in/razvan-gabriel-dornea-697579184/)
- GitHub: [@RazvanDRG](https://github.com/RazvanDRG)
