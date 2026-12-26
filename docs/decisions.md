# Decisions
Why the project is built the way it is. One entry per decision, newest last. A changed decision gets a new entry, never an edit.

## 2026-10-21 D-001: /ops/ready checks Postgres and Redis
- Decision: GET /ops/ready answers 200 only when both Postgres and Redis respond, otherwise 503 naming the one that is down.
- Why: the app needs both from week 2; a missing dependency shows up in seconds instead of as confusing errors later.
- Not chosen: Postgres only - Redis outages would go unnoticed; no checks yet - readiness would mean nothing.
- Affects: api/routers/ops.py, core/health.py, tests/test_ops.py
- Context: T-001

## 2026-10-21 D-002: Libraries listed in pyproject.toml
- Decision: runtime fastapi, uvicorn, sqlalchemy, asyncpg, redis, pydantic-settings; dev pytest, httpx, ruff, pyyaml; all in one pyproject.toml, installed with `pip install -e .[dev]`.
- Why: one modern file for dependencies and tool settings (ruff, pytest).
- Not chosen: requirements.txt + requirements-dev.txt (System 1 style) - two files, tool config elsewhere.
- Affects: pyproject.toml, Dockerfile, .github/workflows/ci.yml, README.md
- Context: T-001

## 2026-10-21 D-003: CI uses actions/checkout@v5 and actions/setup-python@v6
- Decision: bump both actions to the versions that run on Node.js 24.
- Why: v4/v5 target the deprecated Node.js 20 and GitHub warned on every run.
- Not chosen: keep v4/v5 - warnings now, breakage when Node.js 20 is removed.
- Affects: .github/workflows/ci.yml
- Context: T-001

## 2026-10-21 D-004: Compose ports bound to 127.0.0.1
- Decision: every service in infra/docker-compose.yml publishes its port on 127.0.0.1 only.
- Why: Redis has no password; nothing in the local stack should be reachable from the network (risk review LOW 1).
- Not chosen: 0.0.0.0 (Docker default) - anyone on the same wifi could reach Redis and Postgres.
- Affects: infra/docker-compose.yml, tests/test_compose.py
- Context: T-001

## 2026-10-21 D-005: Database URL built from separate settings
- Decision: Settings builds the URL from POSTGRES_USER, _PASSWORD, _HOST, _PORT and _DB with SQLAlchemy URL.create, which encodes the password; a non-empty DATABASE_URL still wins.
- Why: a password with @ / : # ? broke the hand-built URL and made /ops/ready report Postgres down (risk review LOW 2).
- Not chosen: require a URL-safe password - a rule people forget.
- Affects: core/config.py, api/main.py, infra/docker-compose.yml, .env.example, tests/test_config.py
- Context: T-001

## 2026-10-21 D-006: Remaining low review findings left for later
- Decision: unpinned versions and image tags, public /ops/ready load and default Postgres names stay open, listed in PR #1 and the handoff.
- Why: none blocks a local skeleton; each is small and fits its own task.
- Not chosen: fix them in T-001 - grows the task past its contract.
- Affects: PR #1 description, docs/progress.md open questions
- Context: T-001

## 2026-11-21 D-007: Read-only commands skip the guard prompt
- Decision: .claude/guard.json allow_commands lets git diff / rev-parse / branch --show-current, gh run view / list and python -m pytest run without asking.
- Why: the 90-day guard audit showed these asks repeat and never change code, data or GitHub.
- Not chosen: allowing git push, add or commit, alembic upgrade or CLAUDE.md edits - the kit rules require asking for them.
- Affects: .claude/guard.json
- Context: /kit-doctor --audit

## 2026-11-21 D-008: aiokafka reads System 1 events
- Decision: aiokafka is a runtime dependency in pyproject.toml, used only behind the EventSource in adapters/warehouse/.
- Why: the plan names it; it is async like FastAPI and free.
- Not chosen: confluent-kafka - sync C client, harder to install on Windows and in the slim image.
- Affects: pyproject.toml, adapters/warehouse/
- Context: T-002

## 2026-11-21 D-009: EventSource and Event live in core/events.py
- Decision: the generic Event type and EventSource Protocol sit in core/events.py; the Kafka implementation sits in adapters/warehouse/.
- Why: architecture section 19, the core uses events without knowing they come from Kafka or System 1.
- Not chosen: the interface inside adapters/warehouse/ - core would have to import the adapter.
- Affects: core/events.py, adapters/warehouse/
- Context: T-002

## 2026-11-21 D-010: An unreadable message stops the consumer until dead-letter exists
- Decision: a message with broken JSON or a missing envelope field raises an error and is not committed.
- Why: nothing is lost silently; Week 2 Wed replaces this with the dead-letter table.
- Not chosen: log and skip - the message would be marked done and lost.
- Affects: adapters/warehouse/ consumer
- Context: T-002

## 2026-11-21 D-011: Kafka login defaults to SASL PLAIN, like System 1
- Decision: KAFKA_SASL_MECHANISM defaults to PLAIN, the mechanism System 1's producer uses on the same Aiven cluster (Backend/app/services/kafka_producer.py).
- Why: one Aiven setup for both systems; the password is still sent inside TLS (SASL_SSL).
- Not chosen: SCRAM-SHA-256 as default - would need SCRAM enabled for the WI principal; still selectable through the variable.
- Affects: adapters/warehouse/kafka_config.py
- Context: T-002

## 2026-11-21 D-012: KAFKA_GROUP_ID is required, with no default
- Decision: the consumer refuses to start without KAFKA_GROUP_ID; every deployment and local run sets its own group.
- Why: a shared default lets a local run on Aiven take messages from the deployed reader (T-002 risk review).
- Not chosen: a default such as warehouse-intelligence - easy to reuse by accident.
- Affects: adapters/warehouse/kafka_config.py, .env.example
- Context: T-002 review loop 1

## 2026-11-22 D-013: Alembic for WI's database migrations
- Decision: every WI schema change is an Alembic migration with a working downgrade, run against WI's own Postgres only.
- Why: the project rules require versioned schema changes; Alembic is the standard tool next to SQLAlchemy.
- Not chosen: tables created by code at startup - no history, no downgrade.
- Affects: alembic.ini, alembic/, pyproject.toml
- Context: T-003

## 2026-11-22 D-014: Event carries an optional typed position
- Decision: Event gets an optional `position` (topic, partition, offset), set by the event source.
- Why: processed_events stores where each event came from; a typed field is checked, a metadata key is not.
- Not chosen: keys inside Event.metadata - untyped and easy to misspell.
- Affects: core/events.py, adapters/warehouse/kafka_source.py
- Context: T-003

## 2026-11-22 D-015: Duplicate check as a generic wrapper around the handler
- Decision: core/idempotency.py wraps a handler that receives (event, connection); one transaction holds the processed_events insert and the handler's writes.
- Why: both are saved or neither, and the event source stays free of database code.
- Not chosen: the transaction inside KafkaEventSource - ties the reader to the database.
- Affects: core/idempotency.py, every future event handler
- Context: T-003

## 2026-11-22 D-016: Database tests use TEST_DATABASE_URL, skipped locally when unset
- Decision: database tests run on a separate wi_test database; unset locally they skip with a visible reason, in CI they must run.
- Why: the local check works without Docker, while CI still proves the database behavior.
- Not chosen: always required - every local run would need Docker up.
- Affects: tests/, .env.example
- Context: T-003

## 2026-11-22 D-017: CI runs a Postgres service
- Decision: GitHub Actions starts pgvector/pgvector:pg16 with a throwaway password for the test step.
- Why: the database tests must run on every push; the service is free and lives only during the run.
- Not chosen: no database in CI - the migration and duplicate tests would never run there.
- Affects: .github/workflows/ci.yml
- Context: T-003

## 2026-11-28 D-018: dead_letters keeps the Kafka position and the raw bytes
- Decision: dead_letters has id, topic, partition, offset, payload (raw bytes, NULL for a tombstone), error, created_at.
- Why: partition and offset point to the exact Kafka message, like processed_events; raw bytes keep even non-UTF-8 messages.
- Not chosen: the architecture's 5 columns only (cannot find the message again); stage and attempts columns (not needed yet).
- Affects: core/db/tables.py, alembic/versions
- Context: T-004

## 2026-11-28 D-019: A failing handler gets 3 tries, then dead-letter
- Decision: 3 tries with waits of 0.5s then 1s; after the last failure the message goes to dead_letters, the offset is committed and the consumer continues.
- Why: one bad event must not block every event behind it.
- Not chosen: stop after 3 tries (one event blocks all); try count and wait as settings (no need yet).
- Affects: adapters/warehouse/kafka_source.py, core/deadletter.py
- Context: T-004

## 2026-11-28 D-020: A database outage stops the consumer, never dead-letters
- Decision: a database connection error, or a failed dead_letters write, stops the consumer without committing.
- Why: during an outage every event would fail; stopping keeps them in Kafka to be handled when the database is back.
- Not chosen: treat it like any other error (an outage would dead-letter every event that arrived meanwhile).
- Affects: adapters/warehouse/kafka_source.py, core/deadletter.py
- Context: T-004

## 2026-11-28 D-021: Dead-letter sink is passed to the event source
- Decision: a generic DeadLetterSink in core/deadletter.py, given to KafkaEventSource when it is built; EventSource.consume(handler) stays the same.
- Why: keeps the core contract unchanged for every future source.
- Not chosen: consume(handler, dead_letter) on every source (changes a core contract).
- Affects: core/deadletter.py, adapters/warehouse/kafka_source.py
- Context: T-004

## 2026-11-28 D-022: Each Kafka position is dead-lettered once
- Decision: dead_letters has a unique rule on (topic, partition, offset); a message delivered again keeps the existing row.
- Why: delivery is at-least-once, so the same broken message can arrive twice; duplicate rows would inflate the incident inbox.
- Not chosen: no unique rule (a repeated message gets a second row).
- Affects: alembic/versions/0002_dead_letters.py, core/db/tables.py, core/deadletter.py
- Context: T-004

## 2026-11-29 D-023: Order status stored without the "OrderStatus." prefix
- Decision: System 1 sends statuses as "OrderStatus.NEW"; WI stores "NEW", accepts plain names too, and stores any other value as sent.
- Why: queries and the copilot use plain status names; the projection keeps working if System 1 fixes the text later.
- Not chosen: store as sent (every query needs the prefix); fix System 1 first (blocks this task).
- Affects: adapters/warehouse/projections/
- Context: T-005

## 2026-11-29 D-024: Newest event wins on current rows
- Decision: orders_projection and stock_projection change only when the event's occurred_at is newer than the stored one; order_events_log always gets its row.
- Why: System 1 sends without a Kafka key, so events of one order or product can arrive out of order.
- Not chosen: last arrival wins (a late old event leaves a wrong status or stock).
- Affects: adapters/warehouse/projections/
- Context: T-005

## 2026-11-29 D-025: Order columns no event carries are left out for now
- Decision: orders_projection has order_id, status, updated_at; source_company, reference and assigned_operator_id come with the REST reads, in their own migration.
- Why: no event carries them; empty columns would look filled in.
- Not chosen: add them empty now (saves one migration).
- Affects: alembic/versions/, adapters/warehouse/projections/
- Context: T-005

## 2026-11-29 D-026: Every event on an order adds a history row
- Decision: each order event adds one order_events_log row (the audit action, or the event type for stock and pick events); stock events also update stock_projection; pick.completed changes no stock.
- Why: a complete order timeline for "explain this order"; stock drops at reservation, not at pick.
- Not chosen: history mirrors only wms.order.audit; a new picked-items table.
- Affects: adapters/warehouse/projections/
- Context: T-005

## 2026-11-29 D-027: A broken payload goes straight to dead-letter
- Decision: a handler raises a bad-payload error that skips the retries and is dead-lettered at once; other handler errors are still tried 3 times (D-019).
- Why: a broken payload fails the same way on every try; retrying only delays the reader.
- Not chosen: retry it like any error (1.5s lost per bad event).
- Affects: core/deadletter.py, adapters/warehouse/projections/
- Context: T-005

## 2026-11-29 D-028: An unknown event type is dead-lettered
- Decision: an event_type WI has no handler for goes to dead_letters with its error.
- Why: nothing is lost; it can be replayed once WI handles the new type.
- Not chosen: skip it with a log line (a later replay needs a new consumer group).
- Affects: adapters/warehouse/projections/
- Context: T-005

## 2026-11-29 D-029: A handler try is limited to 30 seconds and a timeout is an outage
- Decision: each handler try runs with a 30s limit; a timeout stops the reader without commit or dead letter, like a database outage (D-020).
- Why: a hung database must never send good events to dead_letters.
- Not chosen: treat a timeout as a normal failure (a hung database could dead-letter every event); a 10s limit.
- Affects: core/deadletter.py, adapters/warehouse/kafka_source.py
- Context: T-005

## 2026-11-29 D-030: A real local Kafka broker for the integration tests
- Decision: apache/kafka (one broker, no login) in docker compose on 127.0.0.1:9092 and as a CI service; tests reach it through TEST_KAFKA_BOOTSTRAP_SERVERS, localhost only.
- Why: proves the real consumer group and the manual offset commit, which the fake consumer cannot.
- Not chosen: the fake consumer only (cheaper, proves nothing new).
- Affects: infra/docker-compose.yml, .github/workflows/ci.yml, tests/test_integration.py
- Context: T-006

## 2026-11-29 D-031: Full replay rebuilds the projections
- Decision: replay deletes the rows of orders_projection, order_events_log, stock_projection and processed_events, keeps dead_letters, then rereads every topic from the start with a new consumer group.
- Why: a rebuild from the events is the proof that the projections hold nothing the events do not.
- Not chosen: replay only inside the test (no tool to rebuild); reread without delete (proves only that duplicates are skipped).
- Affects: adapters/warehouse/replay.py
- Context: T-006

## 2026-11-29 D-032: Ties on occurred_at keep the first event applied
- Decision: when two events carry the same occurred_at, the current row keeps the one applied first (the strict < of D-024 stays).
- Why: System 1 stamps events under a row lock, so ties are very unlikely; a tie-breaker needs a new column and a migration.
- Not chosen: tie-breaker on event_id (schema change for a case that should not happen).
- Affects: adapters/warehouse/projections/handlers.py
- Context: T-006

## 2026-11-29 D-033: Replay refuses when Kafka has dropped the oldest events
- Decision: before deleting, replay checks that every partition still starts at offset 0; otherwise it refuses, unless called with allow_partial=True.
- Why: Kafka keeps messages for a limited time; a rebuild from a trimmed topic would lose older history and stock for good, without a warning.
- Not chosen: refuse with no switch (no way to rebuild on purpose); only a warning in the docs (data lost silently).
- Affects: adapters/warehouse/replay.py
- Context: T-006 review loop 1

## 2026-11-29 D-034: prometheus-client serves /metrics
- Decision: prometheus-client is a runtime dependency; GET /metrics renders its text format.
- Why: the official Python client, small, with no dependencies of its own.
- Not chosen: prometheus-fastapi-instrumentator - adds endpoint latency automatically, but one more dependency before it is needed.
- Affects: pyproject.toml, core/metrics.py, api/
- Context: T-007

## 2026-11-29 D-035: Ingest status in /ops/ready is report only
- Decision: /ops/ready shows ingest status (ok, lagging, down, not_configured) and the total lag, read from Kafka's saved group offsets; only Postgres and Redis decide 200 or 503.
- Why: the API still serves the data it has when Kafka is down or behind; a 503 would take it out of traffic for no gain.
- Not chosen: 503 when Kafka is down; 503 when lag is above the threshold.
- Affects: api/routers/ops.py, core/health.py, adapters/warehouse/lag.py
- Context: T-007

## 2026-11-29 D-036: /metrics is public until deploy
- Decision: GET /metrics is open for now, like /ops/ready, and reachable only on 127.0.0.1; both get protected before deploy.
- Why: WI has no login yet; the architecture's admin-only rule comes with it.
- Not chosen: a header check now - more work for a local-only service.
- Affects: api/, README.md limits
- Context: T-007

## 2026-11-29 D-037: Replay refuses a topic Kafka does not report
- Decision: before deleting, replay checks that Kafka reports every topic in KAFKA_TOPICS; a missing one (typo, no access, not ready) refuses the replay, even with allow_partial=True.
- Why: without the topic the rebuild would delete rows it cannot bring back; same fail-open gap as the T-008 bug.
- Not chosen: let allow_partial skip it too (a typo would still wipe the tables); leave it as is (risk review MEDIUM).
- Affects: adapters/warehouse/replay.py
- Context: T-008 review loop 1

## 2026-11-29 D-038: WI identity checks tokens with System 1, cached in memory
- Decision: WI validates the System 1 token with GET /auth/me from adapters/warehouse/identity_client*.py (new System 1 call site, marked critical), caches the answer briefly in the API process, and guards routes with require_role; /metrics and /ops/ready become admin only. Planned for Week 3 Mon.
- Why: the architecture's Identity section; the README limit "protect /ops/ready and /metrics before deploy".
- Not chosen: cache in Redis (Redis stays limited to semantic cache, rate limiting and token budget); put the call in action_client (that file is for writes by the service account).
- Affects: CLAUDE.md (Calls System 1, Critical), Word plan Week 3 Mon, later core/security/ and adapters/warehouse/
- Context: plan update before Week 3

## 2026-11-29 D-039: Token cache rules (builds on D-038)
- Decision: a small TokenCache class holds the /auth/me answers, keyed by a hash of the token (never the token itself), TTL 60 s, at most 1000 entries with the oldest evicted first; refusals (401/403) and errors are never cached; if System 1 does not answer, access is refused (fail closed).
- Why: one class means moving to Redis later is a change in one place; hashing keeps raw tokens out of memory dumps; not caching refusals means a fixed login works at once; failing closed means an outage never lets anyone in.
- Not chosen: Redis now (revisit only if several API processes overload /auth/me, or if instant revocation is needed); fail open when System 1 is down (an outage would bypass roles).
- Affects: Week 3 Mon, core/security/ (TokenCache, require_role), adapters/warehouse/identity_client*.py
- Context: plan update before Week 3

## 2026-11-29 D-040: Service-account reads live in read_client
- Decision: all service-account reads from System 1 (orders, products) go through a new adapters/warehouse/read_client*.py, added to "Calls System 1 only from" in CLAUDE.md but not to Critical.
- Why: Week 3 Tue loads assigned_operator_id, reference and source_company from GET /integrations/orders; reads cannot change System 1's data.
- Not chosen: put the reads in action_client (that file is for approved writes); mark read_client critical (a read bug cannot change System 1).
- Affects: CLAUDE.md, adapters/warehouse/read_client*.py, Week 3 Tue
- Context: /docs-check 2026-11-29, docs/doc-updates/2026-11-29-week3-identity-map.md

## 2026-12-01 D-041: WI keeps only id and role from /auth/me
- Decision: identity_client reads id and role from System 1's GET /auth/me (roles admin, operator, service) and drops email and names.
- Why: WI holds no personal data (architecture section 14); the role is all the guards need, the id serves the operator filter later.
- Not chosen: keep the email too - personal data with no use yet.
- Affects: adapters/warehouse/identity_client.py, core/security/
- Context: T-009, Week 3 Mon

## 2026-12-01 D-042: httpx is a runtime dependency
- Decision: httpx moves from the dev extras to the main dependencies.
- Why: identity_client (and later read_client) call System 1 over HTTP; httpx is free, async and already used by the tests.
- Not chosen: aiohttp or the standard library - more code, a second HTTP stack.
- Affects: pyproject.toml, adapters/warehouse/*_client.py
- Context: T-009, Week 3 Mon

## 2026-12-01 D-043: One bin per product in the twin
- Decision: product_slots is keyed by product_id, so each product sits in exactly one bin.
- Why: System 1 has one stock number per product, so split bins would only repeat colors; routes stay simple.
- Not chosen: several bins per product - more realistic, but nothing to fill them with.
- Affects: product_slots (migration 0004), the seed script and map (Week 3)
- Context: T-009, Week 3 Mon

## 2026-12-01 D-044: Category mapping is a rules table in WI
- Decision: a category_rules table maps a keyword found in a product's SKU or name to a zone category; unmatched products go to Ambient. The mapping is simulated and declared in the README.
- Why: System 1 products have no category; a table can change without a deploy.
- Not chosen: a fixed list in Python - every change needs a deploy.
- Affects: category_rules (migration 0004), adapters/warehouse/twin/
- Context: T-009, Week 3 Mon

## 2026-12-01 D-045: Prometheus scrape token through a compose secret
- Decision: /metrics also accepts Authorization: Bearer METRICS_TOKEN; docker compose hands the value from .env to Prometheus as a secret file, read with credentials_file in prometheus.yml. Unset means no scrape token is accepted.
- Why: the token never lands in git, and Prometheus supports bearer credentials from a file.
- Not chosen: token in the URL - it ends up in logs.
- Affects: api/routers/ops.py, infra/docker-compose.yml, infra/prometheus/prometheus.yml, .env.example
- Context: T-009, Week 3 Mon

## 2026-12-03 D-046: Order sync runs as a command, incremental
- Decision: `python -m adapters.warehouse.order_sync` reads orders changed since its last good run from GET /integrations/orders and each order's detail; run by hand for now.
- Why: simple to test and reason about; a live trigger can be added later without changing the sync itself.
- Not chosen: a background loop (timer and failure handling today); a read on every Kafka event (ties reads to the event pipeline and its retries).
- Affects: adapters/warehouse/order_sync.py, adapters/warehouse/read_client.py
- Context: T-010, Week 3 Tue

## 2026-12-03 D-047: Service token by login, renewed early
- Decision: WI logs in to System 1 at POST /auth/login with the service account's email and login secret from the local settings, renews the access token 60 s before it expires and logs in again once on a 401. Nothing secret is ever logged.
- Why: the architecture asks for a dedicated service account with the token renewed before it expires.
- Not chosen: a fixed token in the settings - it expires and must be replaced by hand.
- Affects: adapters/warehouse/read_client.py, later the ActionClient
- Context: T-010, Week 3 Tue

## 2026-12-03 D-048: Order sync sets status only when newer
- Decision: the sync always writes source_company, reference and assigned_operator_id, inserts missing orders, and sets status only when System 1's updated_at is newer than WI's (same rule as events, D-024).
- Why: events and the sync both write orders_projection; one rule keeps an older answer from undoing a newer one.
- Not chosen: never touching status - orders with no event yet would stay off the map.
- Affects: adapters/warehouse/order_sync.py, orders_projection
- Context: T-010, Week 3 Tue

## 2026-12-03 D-049: Operators see only their own orders on the map
- Decision: for an operator, zone counts include only orders assigned to them; another operator's order answers 404 and another operator's route 403. Admins see everything.
- Why: the architecture rule "an operator only sees their own orders", and 404 does not reveal that an order exists.
- Not chosen: all zone counts with own-only details - shows a little about others' work.
- Affects: api/routers/map.py
- Context: T-010, Week 3 Tue

## 2026-12-03 D-050: sync_state table for the last sync run
- Decision: migration 0005 adds sync_state(name, last_updated_at), one row per sync; it moves forward only after a run with no errors.
- Why: survives restarts and containers, so each run reads only newer changes.
- Not chosen: no memory with a --since flag - a full read gets slower as orders grow.
- Affects: sync_state (migration 0005), adapters/warehouse/order_sync.py
- Context: T-010, Week 3 Tue

## 2026-12-03 D-051: Active orders on the map
- Decision: an order is active unless it is SHIPPED, CANCELLED or FAILED_RESERVATION; zone order counts and the operator route use active orders only.
- Why: the map should show work still in progress.
- Not chosen: only RESERVED and PICKING - hides new orders that will soon need picking.
- Affects: adapters/warehouse/twin/map_queries.py, api/routers/map.py
- Context: T-010, Week 3 Tue

## 2026-12-03 D-052: The order sync mark never passes the run's start (replaces part of D-050)
- Decision: after a run with no errors, the mark moves to the newest order time read, but never past the time the run started; each run reads from 5 minutes before the mark.
- Why: an order created or changed while a run reads could fall behind a mark taken from later orders and never be read again (T-010 risk review).
- Not chosen: the newest time read as the mark (D-050) - loses those orders; the newest time from the list pages - same gap for orders changed between pages.
- Affects: adapters/warehouse/order_sync.py
- Context: T-010, Week 3 Tue, review loop 1

## 2026-12-25 D-053: The seed reads products from System 1's API
- Decision: the twin seed takes its product list from GET /integrations/products, with WI's service account.
- Why: it knows every product; stock_projection only has products with a stock event, and was empty locally.
- Not chosen: stock_projection - works with System 1 off, but misses products.
- Affects: adapters/warehouse/read_client.py, adapters/warehouse/twin/seed.py
- Context: T-011, Week 3 Wed

## 2026-12-25 D-054: A second seed run only adds what is missing
- Decision: placed products keep their bin, edited rules and thresholds stay; only new products and missing rows are added.
- Why: running it again is always safe and never undoes a change made by hand.
- Not chosen: placing every product again from the current rules - products would move between bins.
- Affects: adapters/warehouse/twin/seed.py; a changed rule applies only to products placed later
- Context: T-011, Week 3 Wed

## 2026-12-25 D-055: A bin that holds products cannot be deleted
- Decision: product_slots.bin_id changes from CASCADE to RESTRICT (migration 0006).
- Why: deleting a bin, rack or zone silently deleted the places of its products.
- Not chosen: keeping CASCADE - no migration, but one wrong delete empties part of the map.
- Affects: product_slots, alembic/versions/0006
- Context: T-011, Week 3 Wed, T-009 follow-up

## 2026-12-25 D-056: Keep the six planned zones
- Decision: the map has Fresh, Dairy chilled, Ambient, Household, Beverages heavy and Dispatch; the user adds grocery products by hand in local System 1.
- Why: they match the architecture; only the demo data is missing (local System 1 has 6 products, none of them groceries).
- Not chosen: zones for electronics - fit today's products, but change the architecture.
- Affects: adapters/warehouse/twin/ layout and category rules
- Context: T-011, Week 3 Wed

## 2026-12-26 D-057: Stock on the map is first filled from System 1's API
- Decision: `python -m adapters.warehouse.stock_sync` copies every product's stock from GET /integrations/products; the time stored is when the read started, so a newer event wins.
- Why: events only cover products whose stock moved; the rest would have no number.
- Not chosen: Kafka events only - untouched products would show no stock data.
- Affects: adapters/warehouse/stock_sync.py, stock_projection
- Context: T-012, Week 3 Wed

## 2026-12-26 D-058: The default low-stock limit is 10
- Decision: a product with no limit of its own is low from 1 to 10 units and out at 0 or less (`LOW_STOCK_THRESHOLD`).
- Why: product_slots.low_stock_threshold may be empty and needs a default.
- Not chosen: 5 - warns later; 20 - turns more zones yellow.
- Affects: core/config.py, adapters/warehouse/twin/map_queries.py
- Context: T-012, Week 3 Wed

## 2026-12-26 D-059: A zone shows its worst product, with a blue outline for PICKING
- Decision: one product out of stock makes the zone red, otherwise one low product makes it yellow; orders in PICKING add a blue outline.
- Why: a zone can be low on stock and in picking at once, and both must stay visible.
- Not chosen: blue fill - hides the stock color; most common color - hides a single product out of stock.
- Affects: GET /map, frontend/src/features/map
- Context: T-012, Week 3 Wed

## 2026-12-26 D-060: Users sign in through WI
- Decision: WI's POST /auth/login passes the email and password to System 1's login and returns only the access token; the page keeps it for that tab only.
- Why: it works locally and deployed with no System 1 change, and only the client files call System 1.
- Not chosen: pasting a token - awkward for a demo; browser calling System 1 - a deployed page needs a System 1 change.
- Affects: api/routers/, adapters/warehouse/identity_client.py, frontend/src/features/auth
- Context: T-012, Week 3 Wed; passwords pass through WI and must never be logged

## 2026-12-26 D-061: Frontend libraries
- Decision: React, TypeScript, Vite, Redux Toolkit with RTK Query; Vitest, Testing Library and jsdom for tests; plain CSS and SVG.
- Why: the architecture names Redux Toolkit with RTK Query, and later pages reuse it.
- Not chosen: no state library - caching and reloads written by hand; Tailwind - two more packages.
- Affects: frontend/
- Context: T-012, Week 3 Wed

## 2026-12-26 D-062: The low-stock limit lives in the warehouse adapter (replaces the place named in D-058)
- Decision: `LOW_STOCK_THRESHOLD` is read by `MapSettings` in adapters/warehouse/twin/map_queries.py, not by core/config.py; the limit stays 10.
- Why: core/ holds no warehouse terms, and a test checks it.
- Not chosen: keeping it in core/config.py - breaks that rule.
- Affects: adapters/warehouse/twin/map_queries.py, api/main.py
- Context: T-012, Week 3 Wed

## 2026-12-26 D-063: Backend folders stay at the repo root, next to frontend/
- Decision: api/, core/ and adapters/ stay at the root; the README gets a Project structure section that shows which folders are backend and which are frontend.
- Why: the split between generic core and System 1 adapters stays visible at first sight, and nothing has to move.
- Not chosen: a backend/ folder, as in System 1 - a tidier root, but the Docker, CI, Alembic and guard paths all change with no gain for the app.
- Affects: README.md
- Context: after T-012, Week 3 Wed

## 2026-12-26 D-064: Two read-only map endpoints for the filter and the search
- Decision: GET /map/operators (operator numbers and active order counts) and GET /map/search?q= (products, stock and place, at most 50); an operator gets only their own entry in the first.
- Why: the server keeps the rule about who sees which orders (D-049), and the page asks one address for each list.
- Not chosen: highlighting an operator's zones from the start - more on screen before they ask; no filter for operators - they lose the view of their own zones.
- Affects: api/routers/map.py, adapters/warehouse/twin/map_queries.py
- Context: T-013, Week 3 Thu; WI knows operators only by number

## 2026-12-26 D-065: Exact search matches the start of the SKU or of any word in the name
- Decision: "milk" finds "Milk 1L" and "Organic Milk", not "Buttermilk"; upper and lower case are the same.
- Why: people often remember a word from the middle of a product name.
- Not chosen: start of the whole name only - misses "Organic Milk"; anywhere in the text - too many results for an exact search.
- Affects: GET /map/search
- Context: T-013, Week 3 Thu

## 2026-12-26 D-066: Purple fill for search matches, orange inner frame for the chosen operator's zones
- Decision: a match replaces the zone's stock color with purple, the stock state stays written in the zone; the operator's zones get an orange frame inside the edge; blue still means picking.
- Why: all of them can show on the same zone at once.
- Not chosen: frames for both - up to three frames on one zone; fading the other zones - the architecture keeps the rest of the map as it was.
- Affects: frontend/src/features/map
- Context: T-013, Week 3 Thu

## 2026-12-26 D-067: CI checks the page
- Decision: a separate `frontend` job runs npm ci, the page's tests and the build (with type check) on every push.
- Why: page errors were visible only on the developer's computer.
- Not chosen: leaving CI as it was - a broken page could be merged.
- Affects: .github/workflows/ci.yml
- Context: T-013, Week 3 Thu
