# IndoFlow

IndoFlow is a production-planning and execution-evidence API for a configurable Metal Injection Molding flow. It does not update source ERP work-order state. Its supported stage set is:

`Molding → Debinding → Sintering → CNC Machining → Finishing`

Each part can use an ordered subset of those stages; records without a route retain the legacy route controlled by `requires_machining`. It compares a FIFO baseline with an OR-Tools CP-SAT schedule and saves schedule runs. Optimization does not change work-order state, quantities, due dates, or current stages.

## Local development

Requires Python 3.12 or newer.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m uvicorn main:app --reload
```

The API is at `http://127.0.0.1:8000`; interactive docs are at `/docs`. SQLite is created automatically for local development.

### Run the frontend review locally

Use the [PowerShell review commands](frontend/docs/FRONTEND_IMPLEMENTATION_HANDOFF.md#local-run-commands-powershell) to start the frontend with an isolated database and seeding disabled. For a demo with synthetic data, use the next section.

### Optional synthetic MIM-style demo

Start the whole demo with one command from the repository root:

```powershell
.\.venv\Scripts\python.exe scripts\start_demo.py
```

It checks that ports 8000 and 4173 are free, builds the frontend when its sources changed, starts the API on a new temporary database, loads the `compact` synthetic data and serves the app at `http://127.0.0.1:4173`. Every solve uses the repeatable search, so each run shows the same plans unless a very busy computer reaches the search's safety stop; the app then says that another run may differ. Press Ctrl+C to stop both servers and delete the database. It needs the `.venv` above, Node.js 20.19+ or 22.12+, and one `npm ci` in `frontend`.

The pages are **Flow board**, **Needs decision**, **Schedule optimizer**, **Scenario lab** (tabs **Check a delivery date** and **Plan for a disruption**), **Order trace** and **Factory data**. The label **Synthetic demo data · assumed values** stays at the top of every page. The [CEO runbook](docs/CEO_DEMO.md) says what to show, and the [video script](docs/VIDEO_SCRIPT.md) has the narration and the expected numbers.

To develop the frontend with the same data, run the two servers yourself on a dedicated demo database, so loading synthetic records cannot replace `indoflow.db`:

```powershell
# Terminal 1, repository root
$env:DATABASE_URL = "sqlite+aiosqlite:///./indoflow-demo.db"
python -m uvicorn main:app --reload

# Terminal 2
cd frontend
npm ci
$env:VITE_ENABLE_DEMO_SEED = "true"
npm run dev
```

Open the address that Vite prints (usually `http://localhost:5173`) and choose **Load synthetic demo data**. The button appears only when `VITE_ENABLE_DEMO_SEED=true` was set before Vite started and the database is empty or holds verified synthetic data. The app asks before it replaces demo records and saved schedules, and the API checks database safety again. To send the same guarded request directly in development, run:

```powershell
curl.exe -X POST "http://127.0.0.1:8000/api/seed?only_safe=true&profile=compact"
```

Do not point the local app at a production database. It is a local demo client and does not store or expose a production API token.

Two synthetic profiles exist. Both use the neutral plant labels `Plant-A` and `Plant-B` and the same 18 resources:

- `compact`, loaded by `scripts/start_demo.py` and the browser demo button: 40 orders. This size is the largest multiple of ten for which the exact CP-SAT model still returned a schedule with half its search time on the development machine. The rule keeps the demo on the solver that packs furnace batches. Due dates are remaining route work multiplied by a random flow factor between 2.5 and 7. The profile adds three quality holds, one order locked to its press for in-progress work, one CNC transfer to the other plant, and two maintenance closures (F-2 and CNC-3). These values are illustrative and come from no plant. The profile was not tuned against optimizer results.
- `standard`, the default when `profile` is omitted: 150 orders, used by the test suite. Its size usually exceeds the CP-SAT model budget, so it schedules with the dispatch heuristic.

`GET /api/factory/metadata` reports the loaded profile as `dataset_profile`.

The browser demo labels this as **Synthetic demo data · assumed values** and states that every value is an illustrative assumption. The values are not Indo MIM records or calibrated process settings. Use the demo to show constraint handling and trade-offs, not savings claims.

**The seed endpoint deletes existing factory and schedule rows before inserting synthetic demo data. It is disabled in production by default. Never enable it on a production database containing real data.**

### Public benchmark suite

The runner compares FIFO with every IndoFlow objective and independently validates each returned schedule. It supports two public sources that exercise different parts of the product:

- [Mendeley injection-molding production data](https://data.mendeley.com/datasets/gtnb4j7bfx/1), CC BY 4.0. This is measured plastic injection-molding production, not MIM. It has cycle, cavity, output and reject observations, but no customer due dates, complete route or setup records. The runner therefore models only Molding and lists its due-date, priority and machine-eligibility assumptions in the report.
- [Zenodo real industrial textile scheduling instance](https://zenodo.org/records/15487235). This tests due dates, processing times and family changes on a single stage. IndoFlow uses the maximum observed setup value for every family change because the source has a pair-specific setup matrix and the current machine model has one fixed setup duration.

Download the source files from their records; raw datasets are not stored in this repository. On Windows, install `openpyxl` for the Mendeley workbook. The textile adapter uses the built-in `tar.exe` command.

```powershell
python -m pip install openpyxl
python scripts/run_public_benchmarks.py `
  --injection-xlsx C:\data\injection-molding-production.xlsx `
  --textile-rar C:\data\textile-dataset.rar `
  --time-limit-seconds 3 `
  --output benchmarks\latest-report.json
```

The checked-in [`latest-report.json`](benchmarks/latest-report.json) records one run made before furnace sharing became a solver decision and before the FIFO reference served lots in arrival order, including each source checksum, observed counts, assumptions, solver status, business metrics and independent validation receipt. In that run, the plastic injection on-time profile tied FIFO at 12 late orders; the due-date profile had fewer weighted late hours but one more late order. The textile fallback reduced weighted tardiness versus FIFO but increased late jobs from 82 to 87. All reported schedules passed independent validation. These mixed results are useful trade-off evidence, not an across-the-board improvement claim or evidence of Indo MIM performance. Check solver status (`OPTIMAL` versus a feasible/fallback result) before treating any plan as proven best.

The generated [`scale-stress-report.json`](benchmarks/scale-stress-report.json) runs synthetic multi-SKU, multi-alloy workloads at 100, 300 and 1,000 orders across 45 resources. It reports wall time, all objective profiles, FIFO deltas, dispatch policy and candidate count, plus an independent validator receipt for each result. In this run the 1,000-order fallback took 4–7 seconds per objective. The balanced profile cut priority-weighted late hours from FIFO's 3.25 million to 2.17 million, with 34 more late orders (973 against 939); the on-time profile cut late orders to 913. The fallback scores several deterministic sequences and keeps the best plan under the selected objective; the scenario generator is deterministic and includes overdue plus future-due work. This is solver stress evidence, not production evidence. Re-run it with `python scripts/run_scale_benchmarks.py --orders 100,300,1000 --output benchmarks/scale-stress-report.json`.

### Factory readiness and local shadow review

**Factory data → Readiness** checks the loaded snapshot without changing it. It reports blockers and missing coverage for active machines, calendars, physical mold IDs, and the record source. A `ready` status means only that these checks found no current gaps; it does not mean the model is calibrated or that outcomes match the floor. The same report is available at `GET /api/factory/readiness`.

After the plant has recorded execution receipts against a released schedule, create an offline report from a local SQLite copy:

```powershell
python scripts/export_shadow_replay.py `
  --database C:\data\indoflow.db `
  --dispatch-id 42 `
  --output C:\data\shadow-review.json `
  --redact-orders
```

The script opens SQLite in read-only mode, makes no network requests, and writes only the chosen JSON report. It compares released operation times with MES execution receipts already stored in that local database. It does not replay an alternative plan against historical inputs; use saved schedule replay for solver reproducibility. Keep the database and generated report under the factory's own access controls.

After optimization, **Details behind this plan → Saved version and report → Download planning review** saves an HTML page with the FIFO reference and proposed plan side by side, solver status, validation receipt, and late-order explanations. It is disabled if the loaded factory snapshot has changed since the schedule was produced. The report labels projections and requires planner approval before release.

## API

- `GET /health` checks database readiness; `GET /health/live` checks process liveness.
- `GET /api/flow-board` returns current WIP queues.
- `GET /api/factory/metadata` identifies the current dataset and reports seed safety.
- `GET /api/work-orders`, `GET /api/schedules` and `GET /api/schedules/{id}` provide order and saved schedule details. `GET /api/provenance/metrics` describes the metric formulas and time origin.
- `GET /api/schedules?status=active|archived|all` filters schedule history. An administrator can archive or restore a version with `PUT /api/schedules/{id}/archive` and a JSON `archived` boolean. Existing links and operations remain available.
- Administrators can review archived versions with `GET /api/admin/schedule-retention`. Supply `archived_through` as an ISO 8601 date and time with a time zone. The report includes the cutoff itself and returns oldest archives first. Use `offset`, `limit` and `has_more` to page through results. The report is read-only.
- Administrators can preview a retention batch with `POST /api/admin/schedule-retention` and `{"created_through":"2026-01-02T00:00:00Z"}`. Use the cutoff approved by the plant owner. To archive one batch, repeat the request with `"apply":true`. The action includes versions created at the cutoff, works oldest first, and keeps the newest active version in each scheduling mode. Set `limit` from 1 to 200 to control the batch size. If `has_more` is true, review the next batch before applying it. Saved operations stay available and administrators can restore a version individually. A restored version is eligible again on a later run if its creation time meets the cutoff.
- Set `INDOFLOW_RETENTION_DAYS` and `INDOFLOW_RETENTION_INTERVAL_HOURS` together to apply the site owner's approved policy automatically. The API checks retention on startup and then at the stated interval. Each pass uses one UTC cutoff and archives up to 1,000 schedules in batches of 50. A larger backlog continues on the next pass. Leave both values empty to keep manual retention.
- `GET /api/admin/schedule-lifecycle` lists archive, restore and expiration events in event ID order. Use `schedule_id` to view a single version and pass the returned `next_after_id` as `after_id` for the next page. Events include their UTC time, action, source, retention cutoff when applicable, and account ID when a named administrator or the retention worker performed the action.
- Set `INDOFLOW_SCHEDULE_EXPIRATION_DAYS` to the factory-approved minimum age of an archive, from 1 to 36,500 days, to enable permanent deletion. From `/admin`, a named administrator previews a batch of up to 50 schedules and confirms that exact batch. The API uses `POST /api/admin/schedule-expiration` with `archived_through` in ISO 8601 with an explicit time zone. To apply, submit the same cutoff with the returned `preview_token`. Released schedules, plans with a recorded planner decision and plans that a saved scenario still references stay available. A captured factory snapshot is deleted when the last schedule using it expires. Deletion preserves the lifecycle audit and makes affected solve retries return HTTP 410. Migration `0025` can be rolled back only before the first deletion or by restoring a database backup.
- To enable automatic permanent expiration, also set `INDOFLOW_SCHEDULE_EXPIRATION_INTERVAL_HOURS` to the approved cadence from 1 to 8,760 hours. Setting only the age enables manual confirmation. With both settings, the worker starts on API startup and each pass deletes up to 20 batches of 50 eligible archives. It uses the same protections as the manual action and records `system:expiration` in lifecycle history.
- `POST /api/schedule/optimize` compares baseline and optimized schedules and persists both runs.
- `POST /api/schedule/promise` checks a prospective order against current capacity without creating a work order or persisting a schedule.
- `POST /api/schedule/simulate` evaluates a downtime, rush-order, or demand scenario without persisting it.
- `POST /api/import/erp-csv` imports valid work orders from a `text/csv` request body and reports rejected rows with row numbers and reasons.
- `POST /api/import/erp-csv/preview` checks the same body and source timestamp against the current factory data. It reports counts and row errors without writing work orders, parts or batch history.
- `POST /api/import/production-events` appends normalized ERP/MES execution and inspection events (administrator token required).
- `GET /api/work-orders/{wo_number}/traceability` returns a work-order plan, actual-event history, and recorded inspection readings.

Example local request:

```powershell
curl.exe -X POST http://127.0.0.1:8000/api/schedule/optimize `
  -H "Content-Type: application/json" `
  -d '{"time_limit_seconds":5}'
```

The simulation endpoint accepts `down_resource_ids`, `rush_order_ids`, `demand_spike_pct`, and `time_limit_seconds`. Use IDs returned by the API. To retry an optimization request, send the same `Idempotency-Key` header and request body. A changed request with the same key returns HTTP 409.

For optimization, `freeze_window` accepts `source_schedule_id` and `before_hour` in increments that match the source run's planning step. Each operation that starts before the cutoff keeps its machine, start and end. A window can preserve up to 3,000 operations. Selecting a sintering operation with `pin_operation_ids` includes its entire saved furnace cycle, and every member counts toward the 100-operation selection limit. Use either option with a saved FIFO or optimized schedule from the current input snapshot. Runs that exceed the CP-SAT model budget or request more than 20 placements use bounded dispatch and can also preserve operations that a requested placement depends on.

The order-promise endpoint accepts a registered `sku_code`, `quantity`, `priority`, `requested_due_hours` and an optional `plant` (otherwise the one plant that can run the whole route). It schedules the existing order book both with and without the prospective order, then reports the planned completion hour, whether the target is met, the lots an oversize order is split into, and existing orders that finish later or become late. This is an internal capacity-planning estimate: the API does not model price, material availability, inspection or certification requirements, shipping, or calendar dates, and it does not create or persist an order. Do not present it as a customer delivery commitment.

Production event imports use a canonical JSON body with `events` (1–200 events). Each event requires `source`, `external_event_id`, `wo_number`, `stage`, `event_type`, and a timezone-aware ISO timestamp in `event_at`. Source timestamps more than five minutes in the future are rejected to catch likely clock errors; the server separately records `received_at`. Supported event types are `STARTED`, `COMPLETED`, `BLOCKED`, `QUALITY_HOLD`, `QUALITY_RELEASED`, and `INSPECTION_RECORDED`. Optional fields are `resource_id`, `lot_id`, `batch_id`, `quantity`, and `readings` (up to 50 named measurements with value, unit, and optional nominal/tolerance limits). The `(source, external_event_id)` pair is an idempotency key: exact replays are counted and ignored; reuse with different content returns `409`. Imports validate the work-order route and plant/resource stage, then append events without mutating the ERP work-order state. The trace endpoint compares observed start/completion timestamps with the latest persisted optimized schedule using its recorded planning-origin timestamp. Measurement limits are evidence supplied by the source; IndoFlow does not decide conformance, release product, or adjust process settings.

Production CSV imports use the administrator bearer token. Missing recipe IDs are inferred from the normalized alloy family; invalid rows are isolated from valid rows. The import history keeps every rejected row with its reasons; the log shows the first five and the total. Files must have unique headers and explicit `plant` and `segment` values, and are limited to 5 MiB and 10,000 rows. Supported columns include `wo_number`, `sku_code`, `plant`, `part_name`, `segment`, `alloy_family`, `sintering_recipe_id`, `quantity`, `due_date_hours`, `priority`, `current_stage`, `process_route`, `molding_cycle_mins`, `debinding_cycle_mins`, `sintering_cycle_mins`, `cnc_machining_cycle_mins`, `finishing_cycle_mins`, `wip_age_hours`, `requires_machining`, and `tool_id`. New SKUs must include valid positive cycle times for every stage in their route; existing SKUs use the registered part master and reject conflicting supplied values. `process_route` is optional and uses `>` between ordered stage names, such as `Molding > Debinding > Sintering > Finishing`.

Use the optional `queue_entered_at` column for the observed time the order entered its current stage queue. Supply an ISO 8601 timestamp with a timezone offset at or before the batch source timestamp when one is provided. The service converts the value to UTC. A blank cell clears it. If the column is omitted, the service keeps the prior value while the plant and stage are unchanged and clears it when either changes. Apply migration `0011_order_queue_entry` to existing databases before using this field.

To schedule inspection, import a resource at the `Quality Inspection` stage with the relevant alloy qualifications. Add `Quality Inspection` to the SKU's `process_route`, and supply its per-part `quality_inspection_cycle_mins`. Site-defined operations can follow inspection. The stage appears on the flow board when the factory uses it. Existing routes keep their original steps.

Use `Site: CODE` to add a discrete work center such as `Site: LASER-MARK`. Import at least one qualified resource at the plant that will perform the operation. Place the stage where it belongs in the SKU's `process_route` and provide a JSON object in the `site_cycle_times_mins` CSV column for a new SKU, for example `{"Site: LASER-MARK": 2}`. The value is minutes per part. Apply regular CSV quoting when the JSON contains quotes. A route can use each stage once and must keep the built-in stages in their standard order. The flow board displays queues without route arrows when site stages are in use.

After importing work orders, administrators or the configured queue collector can send completed queue visits to `POST /api/import/stage-queue-visits`. Planners can read them in an order's details under **Factory data → Work orders**. Use stable visit IDs from the named source and ISO 8601 times with explicit offsets.

```json
{"source":"Plant MES","rows":[{"visit_id":"Q-123","wo_number":"WO-123","stage":"Molding","entered_at":"2026-10-15T14:00:00Z","exited_at":"2026-10-15T15:30:00Z"}]}
```

Each batch accepts up to 500 visits. An identical retry leaves the original visits in place. Reusing a source and visit ID for a different record rejects the batch. Visits are displayed individually, including overlapping records reported by the source. The ERP current-stage queue entry remains the way to report an open queue visit.

Administrators can import measured resource use with `POST /api/import/resource-utilization` and the administrator bearer token. For each window, send `resource_id`, a named `source`, a stable `window_id`, and a `calendar_reference` that identifies the approved historical calendar export. Send `coverage_start` and `coverage_end` for the completed observation period. Set `telemetry_complete` to `true` only after confirming the machine log covers that entire period. `scheduled_windows` and `running_windows` each accept up to 1,000 intervals with `starts_at` and `ends_at` inside the coverage period. Use ISO 8601 timestamps with explicit offsets.

The service combines overlapping intervals. It reports the share of scheduled hours with observed activity and lists runtime outside scheduled hours separately. With zero scheduled hours the percentage is unavailable. Retrying the same source and window with equivalent intervals preserves the original record. A conflicting retry returns HTTP 409.

For direct uploads from a factory collector, set `INDOFLOW_MACHINE_ACTIVITY_TOKEN` and `INDOFLOW_MACHINE_ACTIVITY_SOURCE` for utilization or `INDOFLOW_QUEUE_VISITS_TOKEN` and `INDOFLOW_QUEUE_VISITS_SOURCE` for completed queue visits. Use a distinct random 64-character lowercase hexadecimal token for each collector. The collector sends it as its bearer credential to its matching backend route and sets the JSON `source` to the configured value. Administrators retain their manual import access. Give the collector an approved HTTPS connection and send completed windows and visits with stable IDs.

Planners can read the latest records first with `GET /api/resource-utilization?resource_id=...&offset=0&limit=10`, or open **Measured machine use** under **Factory data → Imports**. Each result shows the reported source and calendar reference. The authorized importer confirms the calendar matches the resource and coverage dates.

## Tests and lint

```powershell
python -m pytest -q -n 4 --dist loadfile
python -m ruff check .
```

`-n 4` runs the test files in four processes, each with its own temporary database. Leave both options out to run everything in one process, for example to debug a single test.

## Production deployment (Render)

The repository includes a Render Blueprint (`render.yaml`), Dockerfile, PostgreSQL configuration, and Alembic migration. To deploy:

1. Push this repository to GitHub.
2. In Render, create a new Blueprint instance and connect `JustChaos10/grind-till-we-make-it` (or your fork).
3. Review the service and managed PostgreSQL plans and region in the Blueprint before applying it. Render may charge for these resources.
4. Render generates separate `INDOFLOW_API_TOKEN` and `INDOFLOW_ADMIN_TOKEN` secrets. Keep them private; do not place either token in frontend JavaScript, source control, or logs.
5. The container runs database migrations before starting the API. Render uses `/health` as the readiness check.
6. The API starts with an empty database. Connect a trusted production data import before using it for scheduling. Both `/api/seed` and `python seed.py` block demo seeding when `APP_ENV=production`. The included seed records are synthetic and are only for local development.

The Render Blueprint starts with only local development CORS origins. Set `CORS_ORIGINS` to the exact trusted frontend or proxy origin when you deploy that layer. A browser app cannot safely hold the shared API bearer token: put a trusted server-side proxy or proper user authentication in front of browser requests before exposing the API to a public frontend.

The [planner gateway](docs/PLANNER_WEB_ACCESS.md) serves the built frontend and allowlisted API routes on the same origin. It authenticates named planners and keeps backend credentials on the server. `main:app` takes the planner name on a recorded decision from the `X-IndoFlow-User` header and does not verify it, so anyone who holds the API token and can reach `main:app` can record any name. If the names matter, do not expose `main:app` directly: keep it private behind the gateway, which sets the header from the signed-in account. Before shop-floor use, verify approved accounts, import approved production data, and validate plant routings, calendars and model outputs with a plant planner.

## Configuration

See [.env.example](.env.example) for local settings. Production requires:

- `APP_ENV=production`, which the Docker image sets by default. A container started without credentials and a PostgreSQL URL refuses to start instead of running open. Pass `-e APP_ENV=development` only for an isolated local demo.
- PostgreSQL `DATABASE_URL`
- `INDOFLOW_API_TOKEN` for read/scheduling API access, at least 32 characters
- `INDOFLOW_ADMIN_USERS_FILE` for named administrative API access, or `INDOFLOW_ADMIN_TOKEN` (at least 32 characters, different from the API token) for existing shared-token clients
- Optional `INDOFLOW_REVIEWER_TOKEN` (at least 32 characters, distinct): a read-only planner credential that the API refuses on optimize, simulate and replay. See [planner access](docs/PLANNER_WEB_ACCESS.md).

`ENABLE_PRODUCTION_SEED` is ignored. Demo seeding is always blocked in production.

Optional settings include:

- `INDOFLOW_RETENTION_DAYS` sets the minimum age in days for automatic archival (1–36,500)
- `INDOFLOW_RETENTION_INTERVAL_HOURS` sets the time between automatic archival passes (1–8,760)
- `INDOFLOW_SCHEDULE_EXPIRATION_DAYS` enables confirmed permanent deletion and sets the minimum age in days since archival (1–36,500)
- `INDOFLOW_SCHEDULE_EXPIRATION_INTERVAL_HOURS` enables automatic permanent expiration when the expiration age is also configured (1–8,760)
- `CORS_ORIGINS` set to known frontend origins only

Do not commit `.env` files, database credentials, or API tokens.

For named administrators, create one independent random bearer token per operator with Python's
`secrets.token_hex(32)` and put its lowercase SHA-256 digest in a protected UTF-8 JSON object.
Use the operator's stable account ID as the key. IDs can contain up to 64 ASCII letters, digits, periods,
underscores and hyphens and must start with a letter or digit. Set `INDOFLOW_ADMIN_USERS_FILE` to
that file and restart the API after adding, rotating or removing an account. Give each operator
only their own bearer token. Remove the shared credential after clients have switched.
The lifecycle API attributes archive, restore and on-demand retention events to the authenticated
named account. Events from automatic retention use `system:retention`. Shared-token and older
events have a null actor. The import freshness API and **Factory data → Imports** show the same account ID for
factory resource, calendar, ERP CSV and ERP feed imports. Admin accounts use the trusted API access path.

If automatic retention is enabled in multiple API processes, each process attempts a pass.
The factory write lock serializes individual batches.

## Scheduling model notes

- CP-SAT searches for at most 1.8 seconds and handles models up to an estimated 30,000 units by default. Set `INDOFLOW_MAX_SOLVER_SECONDS` (0.5 to 60) and `INDOFLOW_CP_SAT_MODEL_BUDGET` (1,000 to 300,000) to trade response time for plan quality on larger factories, and raise `INDOFLOW_SOLVE_DEADLINE_SECONDS` to at least `12 × seconds + 5`; startup checks this. Steps finer than one minute are not offered: MIM cycle and changeover times are recorded in minutes.
- Set `INDOFLOW_DETERMINISTIC_SEARCH=true` to make every solve repeatable: the same inputs then give the same plan and numbers on every run. CP-SAT then searches on one worker and stops on a work limit instead of the clock. A safety clock at six times the cap can still end a search on an overloaded computer; that run reports `reproducible: false`. Startup requires `INDOFLOW_SOLVE_DEADLINE_SECONDS` of at least `30 × seconds + 5` (59 with the default cap) to cover the five solves of an objective comparison. Saved scenarios always use deterministic search. Use the setting for recorded demos (see [docs/VIDEO_SCRIPT.md](docs/VIDEO_SCRIPT.md)) and wherever planners need reproducible plans.
- The API keeps the best plan of each goal in memory while the factory data and planning settings stay the same, so optimizing a goal just compared does not search again. A plan whose search was not repeatable answers each button once; pressing the same button again starts a new search and gives the better of the two plans. Such a plan is not kept when two of these searches ran at once, because sharing the computer can make it worse. Runs with pins or a freeze window, scenarios and replays always search. A restart forgets the kept plans.
- Set `INDOFLOW_EARLY_PLANNING=true` to plan the other four goals in the background after an optimize without pins, so that a goal comparison has its plans ready. It is off by default because it uses processor time after every optimize, whether or not anyone compares goals. Early searches never run beside a planner's own search: none starts while a planning request is open, and a planner's search waits for the one already running. The transport check of a release does not wait. Pages answer more slowly while early planning runs. They are skipped when a search takes longer than five seconds, or when `INDOFLOW_MAX_SOLVER_SECONDS` lets the two buttons ask for different time limits.
- The solver uses 15-minute steps by default. Set `INDOFLOW_PLANNING_STEP_MINUTES=1` or `5` for finer steps. Saved runs record their resolution, and replay keeps the original resolution. Pins require a source run at the current resolution. Gantt values are decimal hours from simulation hour zero.
- Molding, CNC, finishing, quality inspection, and site-defined operation cycle times are per-part. Debinding and sintering times are per-lot.
- Furnace loads are packed by compatible recipe and capacity. The model enforces part-specific stage precedence, resource non-overlap, and sequence-dependent setup times on discrete machines. Explicit routes can omit unsupported/unneeded stages from the current supported stage set.
- Debinding vessel capacity and sintering furnace capacity are treated as lot limits. For a new queued ERP order, use `split_oversize=true` to create separate lot records during import. The import uses the smallest of the maximum active qualified resource capacities across the remaining batch stages. The preview reports the number of lots, with a limit of 100 per source order. Work-order search finds each lot by its source order number. Send the generated lot numbers for status and due-date changes. Repeating the original split row confirms the source quantity and leaves the lots as recorded. A named administrator can split an order or re-split its lots after import while the entire group is queued and unstarted. An administrator can also split a single in-progress order that is locked to its resource at a non-batch stage: they state the in-process quantity, which stays one lot with the lock, and the remaining units become queued lots at the same stage. IndoFlow refuses the split for loaded debinding or sintering batches, quality holds, unlocked orders, orders with queue, quality or released-schedule records, and earlier split lots. Quantities always sum to the original, the split is previewed and confirmed, and the genealogy records the administrator. IndoFlow never writes the genealogy back to ERP; the plant ERP or MES stays the authority for its own lot records.
- `Part.tool_id` represents a shared physical mold. `Resource.blackout_windows` contains offline intervals in hours from the planning origin. Administrators can [preview a recurring shift calendar](#shift-calendar-preview). Locked WIP uses `WorkOrder.locked_resource_id` and `locked_until_hour`. `COMPLETED` and `QUALITY_HOLD` orders are excluded from scheduling.
- Each active work order needs a current plant. Each planned handoff reserves travel time and approved handling time and changes the plant for that stage and the following stages until the next handoff. When `INDOFLOW_TRANSPORT_CAPACITY` is configured and CP-SAT schedules the plan, each cross-plant move becomes a trip in the same model: it holds a vehicle (with positioning and return for shared fleets) and a dock slot at each plant between the two stages, under the configured closures, so the solver delays manufacturing where vehicles or docks are busy. Metrics report `transport_constrained` and `transport_trips_modeled`; a lane without configured capacity or closures without a model hour zero leave transport unmodeled with a `transport_note`. The dispatch heuristic used for larger plans books each move on the fleet and docks under the same rules, at the earliest slot after the previous stage, and the next stage waits for the delivery; pinned dispatch plans keep fixed transfer times. The FIFO reference still uses fixed transfer times. In every case the transport capacity check assigns vehicles and dock slots around the returned manufacturing schedule, independently, at optimize time and again at release. Existing active orders without a plant must be backfilled before scheduling.
- A deterministic feasible schedule is used as a fallback if CP-SAT reaches its time limit without finding an incumbent. Check the returned solver status and validate results on plant data; a fallback schedule is not a guarantee of globally optimal production performance.
- IndoFlow estimates the cost of building the CP-SAT model from the route and resource choices, blackouts, batch packing and changeover constraints. Simple workloads can use CP-SAT above 300 orders. When dispatch applies, IndoFlow scores deterministic due-date, priority slack, shortest-work and FIFO-order schedules against the selected objective. Each operation takes the first gap on a machine where it fits, and work in progress keeps its place at the front. Dispatch places a sintering lot in an existing furnace run when the recipe matches, the lot is ready before the run starts, capacity remains and the lot's cycle fits the run. Otherwise it starts a new run. For up to 600 orders it also scores variants of each ranking that hold a new run's start by 2, 4 or 8 hours when a not-yet-placed lot of the same recipe could reach the furnace inside that window and fit its capacity. A hold keeps every calendar, WIP lock, capacity and recipe rule, never delays lots already in sintering, and wins only if it improves the objective. It then combines furnace runs of the same recipe while the selected objective keeps improving, rebuilding the plan for each trial. CP-SAT starts from this plan and decides itself which lots share a run, so its result never scores worse. For continuous sintering it also tests a due-date sequence that groups compatible recipes and residence times. The result records the winning policy, score, route-based lower bound, and maximum relative gap.
- Optimization persists `ScheduleVersion` and `ScheduledOperation` records only. It leaves source work orders unchanged.
- What-if runs retain each work order's status and locked-resource commitment. Every generated baseline, optimized, and scenario schedule is checked against raw operations and master data before it is returned or persisted; a failed check blocks the response.

`validator.py` independently checks raw persisted operation rows against orders, parts, and resources. It validates remaining route order, cycle-time duration, non-overlap, shared mold contention, setup gaps, furnace recipe/capacity, active-resource use, and blackout windows without reading solver status flags or summary metrics.

This backend is a scheduling prototype, not a validated Indo-MIM production execution system. Public Indo-MIM materials describe additional operations and both batch and continuous furnace technologies; this version models only the stages/resources present in its master data. Validate actual routing, process parameters, calendars, quality release rules, and resource qualifications with plant engineering before using a schedule operationally.

### Factory imports and freshness

Use **Change registered master data** in `/admin` or `POST /api/admin/master-data-change` with a named admin account. Preview the change before applying it with the returned `preview_token`. A SKU process revision requires closed work orders and finished dispatch operations for that SKU. A resource move preserves the source ID for history, retires it, and creates a new inactive ID at the destination. Add destination qualifications and a calendar before activation. The audit records the administrator, reason, and before and after values.

Factory imports require the admin token. In production, send an `X-Source-Timestamp` header containing the source snapshot time as ISO 8601 with a timezone. For each source (`resources`, `erp`, or `calendar`), a successful batch must have a strictly newer timestamp than the previous successful batch. Equal or older timestamps return HTTP 409. In development only, an unstamped batch is allowed until a stamped batch is accepted. If a stamped batch follows an unstamped batch, its timestamp must be later than the unstamped batch's receipt time. Batches with only rejected rows do not advance the watermark. All import types are serialized across PostgreSQL workers; SQLite uses an immediate write transaction.

Bootstrap an empty database with `POST /api/import/resources`, sending `application/json` like:

```json
{"rows":[{"resource_id":"press-1","name":"Press 1","plant":"Plant-A","stage":"Molding","capacity_units":1,"alloy_compatibility":["MIM-17-4PH"],"recipe_compatibility":[],"setup_changeover_mins":10,"status":"ACTIVE"}]}
```

Use actual resource IDs, names, plants, stage, capacity, alloy and recipe qualifications, and setup times for each plant. Factory alloy and recipe IDs accept letters, digits, hyphens, underscores and periods. Register qualifications through the resource import before uploading new SKUs. For a custom sintering recipe, include its ID in the ERP row and list it on a furnace qualified for that alloy and plant. The built-in alloys keep their default recipes. Existing resource plant and stage cannot be changed through import. This endpoint keeps omitted resources and existing calendars. Upload absolute blackout windows separately through `POST /api/import/calendar`, for example `{"rows":[{"resource_id":"press-1","blackout_windows":[[8,16]]}]}`. An empty windows array clears the resource calendar. ERP CSV adds or updates work orders by work-order number and keeps omitted orders. Import responses list accepted counts and rejected rows.

For a continuous line, import a `Debinding` or `Sintering` resource with `continuous_feed_mins` set to the site's minimum whole-minute interval between lot starts. `capacity_units` limits the total quantity inside the line at any time. Use the full residence time for `debinding_cycle_mins` or `sintering_cycle_mins`. When you register a new SKU for continuous Debinding from ERP CSV, set `debinding_recipe_id` to the approved recipe on a qualified Debinding line. SKUs without this field use batch Debinding. A later ERP row may omit the field to keep the registered recipe. For one qualified recipe, set `setup_changeover_mins` to zero. For multiple qualified recipes, set it to the minimum safe whole-minute changeover time that applies to every pair. The lane must empty before the recipe or residence time changes. The changeover must finish before the next lot starts, and the changeover and lots must fit outside resource blackouts. CP-SAT schedules continuous debinding and sintering lines directly, including sintering lots that could use either a batch furnace or a line, where the model chooses per lot and a batch left empty does not run: it enforces feed spacing, the line's unit capacity, draining before a residence time or recipe change, and changeovers outside blackouts, using pairwise rules that are stricter than the validator. Every such plan is checked by the independent validator inside the solver, and the dispatch lane plan is also scored; if the CP-SAT plan fails validation or scores worse, the dispatch plan is returned with a `continuous_note`. Pins, locks on a line and more than 60 candidate lots on one line keep the dispatch path. Metrics report `continuous_lanes_modeled` when CP-SAT plans the lines. Omitting `continuous_feed_mins` keeps the current setting. Explicit `null` selects batch mode. Validate these values and the process fit with the plant planner before enabling the setting.

To cancel an order, send its row in a newer ERP CSV with `status=CANCELLED` or `status=CANCELED`. The work-order detail remains available with the canonical `CANCELLED` status. New schedules, active queues, and scenario picks exclude the order. A blank or omitted status preserves the recorded status of an existing order.

Set `INDOFLOW_QUALITY_RELEASE_CODES` to the plant's approved release codes to enforce quality release on CSV and ERP feed imports. To move a held order to a new production status, include `quality_release_code` and `quality_released_at` in the ERP row. The release time must include a timezone, follow any recorded hold time, and be at or before the export's `X-Source-Timestamp`. Cancelling an order is allowed during a hold and the release rule still applies if the ERP reopens it. Import preview reports invalid evidence. **Factory data → Work orders** shows the latest accepted release and the API links it to its import batch. Use an empty setting to keep the existing ERP-managed release behavior. A hold recorded before this feature may have an unknown start time until observed in an import.

A named administrator can use **Quality inspections** in `/admin` to find a held order at the Quality Inspection stage and record a pass or fail with an evidence reference. A release requires the latest inspection in the current hold to pass and uses one of the approved codes. IndoFlow records the administrator and release receipt, then advances to the next stage at the same site or completes the order. If the next stage requires a cross-plant transfer, approval authorizes movement and the order remains on hold until a named administrator records arrival at the approved destination. Provide a receipt reference and an ISO 8601 arrival time with its UTC offset. Arrival queues the next operation at the destination, and IndoFlow retains both actors and references. ERP changes to the order must wait for the receipt and use a source timestamp later than its recording time. The factory must validate its approved codes, arrival evidence, and quality process before use.

To schedule an order across plants, add the optional `stage_transfers` CSV column. The cell contains a JSON object such as `{"Sintering":{"plant":"Plant-B","hours":1.1}}`. Use the normal CSV quoting for cells that contain commas or quotes. The `plant` column still identifies the current location. A transfer must name a future stage on the SKU route and a different registered plant, with a lead time greater than zero and up to 168 hours. Scheduling rounds the lead time up to the next step on the configured planning grid. After a move is complete, report the destination as the current plant and leave the transfer cell blank to preserve the remaining plan. While a lot recorded at the stage after a move still waits to leave, keep reporting the origin plant: the transfer stays on the order. An empty object clears the remaining plan. If planning stops because an order still has a transfer for a stage it has already passed, import `{}` with its recorded plant, then import its real plant. **Factory data → Work orders** shows future transfers for each work order. A named administrator can use **Cross-plant routes** in `/admin` to preview, set, or clear a route for an unstarted, unsplit order. IndoFlow checks active resource qualifications and capacity at every remaining stage, and records each confirmed change with the administrator's identity. A blank transfer field in a later ERP import preserves the current route. An explicit ERP plan replaces it. Manage split orders in ERP. Transfer times are fixed inputs.

Add optional `loading_minutes` and `unloading_minutes` to each approved transfer in the CSV object or route form. Each value is a whole number from 1 to 720. The scheduler rounds loading, transit, and unloading up separately on the planning grid and reserves their total between manufacturing operations. The saved schedule captures these values. Existing routes with no handling times keep their original transit-only gap.

Set `INDOFLOW_APPROVED_TRANSFER_LANES` to a JSON array such as `[{"from":"Plant-A","to":"Plant-B","minutes":90}]` to enable **Recommend route**. The lanes are directional. IndoFlow checks remaining stages and recommends the route with the lowest total travel time, using fewer transfers to break ties. The administrator reviews and confirms the recommendation. The same API accepts `{"wo_number":"WO-123","recommend":true}` and requires its returned `preview_token` for application. The route uses fixed transit times and active equipment qualifications. Fleets, loading capacity, and equipment queues are outside the route recommendation.

Set `INDOFLOW_TRANSPORT_CAPACITY` to enable **Transport capacity** in `/admin`. For example, `{"docks":[{"plant":"Plant-A","slots":1},{"plant":"Plant-B","slots":2}],"lanes":[{"origin":"Plant-A","destination":"Plant-B","vehicles":2,"loading_minutes":15,"unloading_minutes":15}]}`. Dock slots are shared by pickups and deliveries at that plant. A directional lane with `vehicles` has a dedicated vehicle pool, with one lot per vehicle from the start of loading to the end of unloading. For each handling step the check uses the longer of the saved transfer duration and the configured lane duration, then rounds up on the saved grid.

To share vehicles across lanes, add `"fleets":[{"name":"Depot A","home_plant":"Plant-A","vehicles":2}]`. On the example lane, replace `"vehicles":2` with `"fleet":"Depot A","positioning_minutes":0,"return_minutes":90`. Each trip reserves one vehicle from departure from its home plant to its return after unloading. Supply approved travel times in minutes. Use zero when the pickup or drop-off is at home, and a positive duration otherwise. The preview includes both ends of this reservation.

Docks, dedicated vehicle lanes, and shared fleets accept up to 100 full closures each. For example, add `"closures":[{"start":"2026-12-03T08:00:00-06:00","end":"2026-12-03T12:00:00-06:00"}]` to the resource. A closure blocks every slot or vehicle for the interval. Use an operational schedule with a saved calendar origin. The preview aligns these times to that origin, rounds out to the saved grid, and considers them when it places each trip. Use approved closure dates and times. Book vehicles in the plant transport system.

Paste a saved schedule ID to check up to 500 transfers against its original route data and fixed manufacturing windows. The preview shows possible loading, departure, arrival, and unloading times, or explains when the windows and available capacity cannot support the transfers. It reports an inconclusive result if the solver reaches the three-second search limit. Generate a new plan for older schedules without stored route data.

Use the admin preview endpoint before submitting an unfamiliar file. A successful preview returns `preview: true`, `accepted`, `created`, `updated`, `unchanged`, `rejected` and `rejected_rows`. The import checks the data and timestamp again at submission. A newer source batch can change the outcome between preview and import.

To connect an ERP that provides a CSV export, set `INDOFLOW_ERP_FEED_URL` to its HTTPS URL and set `INDOFLOW_ERP_FEED_TOKEN` to its read-only bearer credential. The URL accepts a host and path without embedded credentials, query parameters or fragments. Keep the token in the backend environment. The feed must respond to `GET` with status `200`, an uncompressed UTF-8 `text/csv` body of at most 5 MiB, and an `X-Source-Timestamp` header with the actual export time. IndoFlow verifies TLS certificates and disables redirects.

Set `INDOFLOW_ERP_SYNC_INTERVAL_MINUTES` to a whole number from 1 to 1440 to fetch and import the export at startup and at that interval after each attempt. Imports use the same validation and freshness check as manual imports. Repeated or older accepted export timestamps are skipped. PostgreSQL permits one scheduled poll at a time per database. Import history records successful batches under `system:erp-sync`. Leave the interval unset to import on demand.

Use the administrator API to call `POST /api/import/erp-feed/preview` and `POST /api/import/erp-feed` without a body. Each call fetches the available export again. Feed imports and uploaded ERP files share one freshness watermark and the same row processing. The normal batch history and rejection endpoints also cover the feed.

`GET /api/import/freshness` shows batch IDs, source and receipt times, and counts. It returns the latest 100 batches by default. Use `source=erp`, `source=calendar`, or `source=resources` to filter, and `limit` and `offset` to page through results. Administrators can use `GET /api/import/batches/{batch_id}/rejections` with `limit` and `offset` to retrieve up to 100 row errors per page. Import timestamps are source watermarks. Check them against the expected delivery time for each source.

### Schedule dispatch and execution updates

Set `INDOFLOW_DISPATCH_SOURCE` to the destination identifier and `INDOFLOW_DISPATCH_TOKEN` to a unique lowercase 64-character hexadecimal bearer credential. The factory ERP or MES adapter uses this credential on the integration endpoints. Keep it separate from the planner, administrator, telemetry, and ERP import credentials.

A named administrator can release a saved optimizer schedule from `/admin`. IndoFlow checks that the plan is active and feasible and that its factory inputs still match. Enter the UTC offset with the planning start. If the saved plan has a calendar origin, enter that same instant. If the latest planner decision on the plan is *Rejected* or *Needs changes*, the release is refused with HTTP 409 until the administrator gives an `override_reason`, which is stored with the release and not sent to the ERP or MES. `GET /api/admin/schedule-dispatch/preview?schedule_version_id=<id>` returns that decision, and `/admin` shows it. IndoFlow permits one release with unfinished operations at a time. Repeating an approval for the same schedule, destination, and planning start returns its existing release.

Cross-plant releases also need a feasible fleet and dock plan. IndoFlow checks the saved transfers against the configured capacities and closure dates at the release planning origin. Missing capacity, infeasible trips, and inconclusive checks block release. Adjust the schedule or approved transport inputs before retrying.

The adapter polls `GET /api/integration/schedule-dispatch?after_id=0`, then fetches each manifest with `GET /api/integration/schedule-dispatch?dispatch_id=<id>`. Use `next_after_id` as a cursor after saving each page to the receiving system. The manifest contains ordered operations and the planning origin. Add each operation's `start_hour` and `end_hour` to that origin to obtain its planned times. The optional `transport_trips` array includes loading, departure, arrival, and unloading times relative to the same origin. Shared fleet trips also include vehicle reservation times.

Planners can check a delivery date for a prospective order in **Scenario lab** (planned finish and the orders it would delay; oversize orders are planned as lots), compare all five planning goals side by side on the optimizer, and record a decision with a reason on each proposed plan; the gateway supplies the signed-in name. Optimize also reports how a proposed plan differs from the last released plan. Administrators can compare a release's plan with its execution receipts under **Plan versus actual**. See [Planning tools](frontend/docs/API_CONTRACT_AND_METRICS.md#planning-tools).

Send execution receipts to `POST /api/integration/schedule-execution` with `dispatch_id`, `event_id`, `operation_id`, `status`, and `occurred_at` with a UTC offset. An operation can start with `IN_PROGRESS` and finish with `COMPLETED` or `CANCELED`. It can also report a terminal status directly. Retry a receipt with the same ID and payload. Receipt history remains available after schedule archive. Receipts report execution against the release, while ERP imports continue to update work order state. A named administrator can turn receipts into work-in-progress updates with **Update work in progress from execution receipts** in `/admin` (`POST /api/admin/execution-wip` with `dispatch_id`, then again with the returned `preview_token`). For each order, the furthest receipted operation decides: `IN_PROGRESS` sets the order in progress at that stage, locked to the operation's resource until its planned end on the current model clock; `COMPLETED` queues it at the next route stage with the receipt time as its queue entry, or completes it after the last stage. Closed orders, quality holds, orders already past the stage, routes that do not contain the stage, and locks whose planned end has passed are left unchanged with the reason. Moves between plants up to the receipted stage count as done: the order is recorded at that stage's plant and those transfers are dropped. A move to the next stage stays on the order as pending, and every plan counts its full travel time from hour zero until a receipt or an ERP import reports the lot at the destination. Each confirmed update is recorded with the administrator in the master-data audit. Verify the receiving adapter and its timestamps with the factory before dispatching live work.

### Shift calendar preview

Send `POST /api/import/calendar/preview` with the admin token. The request describes weekly shifts in the resource's local time and dated closures with their UTC offsets. Weekdays run from `0` for Monday to `6` for Sunday. An end time earlier than the start crosses midnight. A full-day shift uses `00:00` to `24:00`.

```json
{
  "timezone": "America/Chicago",
  "model_hour_zero": "2026-12-07T00:00:00-06:00",
  "coverage_end": "2026-12-14T00:00:00-06:00",
  "shifts": [{"weekday": 0, "start": "22:00", "end": "06:00"}],
  "closures": [{"start": "2026-12-08T02:00:00-06:00", "end": "2026-12-08T03:00:00-06:00"}]
}
```

The response includes normalized UTC bounds, available hours, and blackout windows in model hours from `model_hour_zero`. The preview allows up to 1,000 hours at 15-minute resolution and leaves stored calendars and import history intact. The flat calendar import accepts relative windows and carries no coverage end.

### Install recurring shift calendars

Send `POST /api/import/calendar/recurring` with the admin token and the calendar source timestamp. Put `model_hour_zero` and `coverage_end` at the top level. Put `resource_id`, `timezone`, `shifts`, and optional `closures` on each item in `rows`. An invalid or unknown resource rejects the full batch. Each installed resource uses the same UTC planning origin and coverage end. Include every installed recurring resource when changing the coverage end.

Use that same origin when preparing relative ERP due dates, work-in-process locks, flat blackout windows, and timestamped comparison plans. IndoFlow blocks a result if either schedule in an optimization or scenario extends beyond the coverage. Saved runs record `model_hour_zero` and `calendar_coverage_end`. The origin is fixed while a recurring calendar is installed. To switch an individual resource to flat windows, explicitly send `"replace_recurring": true` for that resource through `POST /api/import/calendar`. Coordinate any planning clock change with the factory sources before running optimization again.
