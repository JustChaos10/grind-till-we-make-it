# IndoFlow — API Contract, Metric Dictionary and Frontend Truth Rules

Reviewed against `main.py`, `provenance.py`, `planner_web.py` and `schedule_utils.py` on 2026-12-01. Screen names and labels were checked against `frontend/src` on 2026-12-22. The API schema and source define the complete response shapes.

This is not a manufacturing system specification or a guarantee about actual Indo-MIM operations. It is the **current example backend contract** to help a frontend engineer avoid accidentally inventing data or promising things the solver cannot establish.

---

## A. Deployment modes and permission model

- **Local development:** Python 3.12+; `APP_ENV=development`; SQLite default `indoflow.db`. Prefer isolated `DATABASE_URL=sqlite+aiosqlite:///./indoflow-demo.db` for all synthetic demo activity.
- **Local frontend:** the Vite dev server and `vite preview` forward `/api` and `/health` to `http://127.0.0.1:8000`, or to `INDOFLOW_API_URL` when it is set. `scripts/start_demo.py` runs the synthetic demo this way on a temporary database.
- The production API requires `APP_ENV=production`, PostgreSQL and distinct API and administrator tokens. Its seed endpoint is disabled by default.
- The [planner gateway](../../docs/PLANNER_WEB_ACCESS.md) authenticates named users over HTTPS and supplies the API token server-side. Keep both backend tokens out of browser code, `VITE_*`, and browser storage. Administrator imports use the API directly through the trusted integration boundary.

### Existing endpoints

| Verb/path | Input | Output / important behavior | Frontend note |
|---|---|---|---|
| `GET /health` | none | `{ status: 'ready', service: 'IndoFlow' }` or HTTP 503 | Readiness includes DB query |
| `GET /health/live` | none | `{ status: 'alive', service: 'IndoFlow' }` | Process liveness only, not DB readiness |
| `GET /api/flow-board` | none | WIP counters, queue data, alerts | May return valid zero-filled board with empty database |
| `GET /api/catalog` | none | Planning step, resource IDs and schedulable order IDs | Used by scenario controls |
| `GET /api/factory/metadata` | none | Dataset type, ID, `dataset_profile` (`standard`, `compact` or null), order presence and seed safety | Controls demo availability and shows the dataset label |
| `GET /api/import/freshness` | optional `source=erp`, `calendar` or `resources`, `limit` and `offset` | Recent imports with IDs, source and receipt times, and counts | Source timestamps come from the importer. Planners can share a batch ID with an administrator. |
| `GET /api/import/batches/{batch_id}/rejections` | batch ID, `limit` up to 100, `offset` | Row numbers, relevant source IDs, error reasons, and total rejected rows | Administrator API only |
| `GET /api/work-orders` | `limit`, `offset`, and optional `query` up to 128 characters | Orders, route stages and observed current-stage queue entry across all statuses | `query` matches part of an order number or SKU, ignoring letter case. `total` counts all matches before paging. `queue_entered_at` is UTC or null. `latest_quality_release` is null or contains the approved `code`, UTC `released_at`, `resulting_status` and `import_batch_id`. |
| `GET /api/stage-queue-history` | `work_order_id`, `limit` and `offset` | Completed visits with stage, source, visit ID, UTC entry and exit, and elapsed hours | An empty list means no completed visits have been imported. Durations are shown per visit. |
| `POST /api/import/stage-queue-visits` | `source` and `rows` containing up to 500 completed visits | Counts of new and unchanged rows. Conflicting visit IDs reject the batch. | Administrator API only |
| `GET /api/resource-utilization` | `resource_id`, `limit` and `offset` | Latest imported windows first, with source, calendar reference, coverage, scheduled and observed hours, and utilization | An empty page means no observations have been imported for that resource. |
| `POST /api/import/resource-utilization` | Registered resource, source and window ID, calendar reference, completed coverage bounds, scheduled and running intervals, and `telemetry_complete: true` | Acknowledges a new record or an identical retry. A conflicting retry returns HTTP 409. | Administrator API only |
| `GET /api/schedules` and `GET /api/schedules/{id}` | `limit`, `offset` and `status=active`, `archived` or `all` for the list | Saved schedule versions, archive timestamp and per-version modeled operation detail. The list defaults to `all`. | Planners can switch between active and archived history. Direct links, exports and comparison still work. |
| `PUT /api/schedules/{id}/archive` | JSON `{"archived": true}` or `{"archived": false}` | Sets or clears the archive timestamp on one version. Retrying an archive returns the original timestamp. | Administrator API only |
| `GET /api/admin/schedule-retention` | Required `archived_through` date and time with a time zone, plus optional `offset` and `limit` | Lists archived versions through the inclusive cutoff. Each item includes its ID, mode, creation time and archive time. Results are ordered by archive time and ID, with `has_more` for paging. | Read-only administrator API |
| `POST /api/admin/schedule-retention` | Required `created_through` date and time with a time zone, optional `limit` (1–200, defaults to 50) and `apply` (defaults to `false`) | Previews or archives one batch through the inclusive creation cutoff. The most recent active version per mode is kept. The response includes the normalized cutoff, the archive timestamp for each applied item, and `has_more` for subsequent batches. Apply checks eligibility again against the current archive state. | Administrator API. Apply requires `apply: true`. |
| `GET /api/admin/schedule-lifecycle` | Optional `schedule_id`, `after_id` (defaults to 0) and `limit` (1–200, defaults to 50) | Lists state changes in event ID order. Items include `schedule_version_id`, `occurred_at` in UTC, `action` (`archive` or `restore`), `source` (`manual` or `retention`) and the optional UTC `retention_cutoff`. Pass `next_after_id` as `after_id` when `has_more` is true. | Read-only administrator API. Repeated requests for the same state, previews and archives that predate the migration have no events. |
| `GET /api/provenance/metrics` | none | Metric definition version, formulas, population and reference time | Describes model-relative hours |
| `POST /api/schedule/optimize` | JSON `time_limit_seconds` and optional `Idempotency-Key` header | Comparison, timelines, late-order explanations and run provenance | Persists both schedule versions together |
| `POST /api/schedule/simulate` | JSON scenario | Scenario metrics, due-impact list, scenario timeline | Saves the paired results when the request supplies a name and retry key |
| `POST /api/schedule/promise` | `sku_code`, `quantity`, `priority`, `requested_due_hours`, optional `plant`, `objective_profile`, `time_limit_seconds` | Planned finish of a prospective order and the existing orders it delays | Saves nothing. See [Planning tools](#planning-tools) |
| `POST /api/schedule/objectives` | Optional `time_limit_seconds` | Metrics of one plan per objective plus the FIFO reference | Saves nothing |
| `GET`/`POST /api/schedules/{id}/decisions` | `decision` (`accepted`, `rejected`, `needs_changes`) and `reason` (3–500 characters) | The plan's recorded decisions | Planners record; reviewers read |
| `GET /api/admin/execution-adherence` | `dispatch_id` | Planned versus recorded start and finish per released operation | Named administrators |
| `GET /api/exceptions` | None | Up to 200 exceptions that need a planner's decision, `total`, `counts_by_kind`, `dataset_type` | Read-only; planners and reviewers. See [Exception inbox](#exception-inbox) |
| `POST /api/schedule/replay` | Saved scenario ID, optional `source` and `time_limit_seconds` | A fresh scenario comparison and the source scenario | Defaults to the original factory inputs when recorded |
| `POST /api/seed?only_safe=true&profile=compact` | no body; `profile` is `standard` (default) or `compact` | Replaces factory and schedule rows after a transactional safety check | Available from explicitly enabled local demo mode; the browser loads `compact` |
| `POST /api/import/erp-csv` | CSV as `text/csv` body | imported/rejected counts and row-level reasons | Admin auth; not safe as direct browser production upload |
| `POST /api/import/resources` and `POST /api/import/calendar` | JSON rows | Row-level results for machine capability and calendar imports | Admin authentication. Production imports require `X-Source-Timestamp`. |
| `POST /api/import/calendar/preview` | IANA time zone, planning range, weekly shifts, and closures | UTC range, available hours, and relative blackout windows | Admin authentication. Read-only. |
| `POST /api/import/calendar/recurring` | Shared `model_hour_zero` and `coverage_end`, with weekly shifts and closures per resource | Normalized UTC planning range, updated and unchanged counts, and import batch ID | Admin authentication. Uses the calendar import watermark. Schedule pairs extending past coverage return HTTP 409. |

## B. `GET /api/flow-board`

Representative structural shape (numeric values below are **examples**, not claims):

```json
{
  "total_wip_orders": 150,
  "avg_wip_age_hours": 28.4,
  "queues": [
    {"stage": "Molding", "queue_depth": 50, "avg_wip_age_hours": 30.3},
    {"stage": "Debinding", "queue_depth": 25, "avg_wip_age_hours": 22.8}
  ],
  "active_bottleneck_alerts": ["CNC Machining queue has 30 work orders"],
  "alerts": [
    {
      "kind": "stage_queue",
      "title": "Largest stage queue",
      "message": "CNC Machining has 30 open work orders waiting. Queue depth shows where work waits; it does not prove a bottleneck.",
      "subject_id": "CNC Machining"
    }
  ]
}
```

`alerts` is the typed form of `active_bottleneck_alerts`, one entry per legacy string, in the same order. `kind` is `resource_down`, `stage_queue` or `modeled_busy_hours`; `subject_id` is the resource ID or stage name. Clients should prefer `alerts`. The legacy strings are kept unchanged for existing integrations, including the older "active bottleneck" wording, which means only the most modeled busy hours.

Actual stage list from `domain.py`:

1. `Molding`
2. `Debinding`
3. `Sintering`
4. `CNC Machining`
5. `Finishing`

`flow_board()` excludes `COMPLETED` and `CANCELLED` work orders from the WIP count and queues. The **open WIP orders** KPI can include `QUALITY_HOLD` orders. The solver excludes those orders.

Queue alerts are rules on static data; e.g. queue depths >=20, machine status `DOWN`, and a remembered schedule's `bottleneck_resource_id`. They are **not** telemetry-verified root cause analysis. A valid zero-order flow-board object is possible: don't rely only on `board === null` to show an empty factory state.

## C. `GET /api/catalog`

```ts
type Resource = {
  id: string
  name: string
  plant: string
  stage: string
  status: string
}

type CatalogWorkOrder = {
  id: string
  wo_number: string
  sku_code: string
  stage: string
  status: string
  due_date_hours: number
  priority: number
}

type CatalogResponse = {
  planning_step_minutes: 1 | 5 | 15
  resources: Resource[]
  work_orders: CatalogWorkOrder[]
}
```

The catalog excludes orders with status `COMPLETED`, `CANCELLED` or `QUALITY_HOLD` from `work_orders`. It does **not** currently include quantities, exact process route, full part metadata, real plant time zones, calendars, customer identity, order stage timestamps or actual ERP schedule.

Some demo `resource.id` values include `F-1`, `F-2`, `F-3`, `F-4` (sintering) and `CNC-1` through `CNC-4`; always read real ID options from the current catalog rather than hardcoding them.

## D. `POST /api/schedule/optimize`

Example request accepted by the strict Pydantic model:

```json
{"time_limit_seconds": 3}
```

The request also accepts `objective_profile`, `pin_operation_ids`, and `freeze_window`. Use pins or a freeze window, not both; see [Operation pins](#operation-pins).

Valid interval: `0.1 <= time_limit_seconds <= 60`; default 5. The CP-SAT search itself is capped at 1.8 seconds by default (`MAX_SOLVER_SECONDS` in `solver.py`) to leave time for model construction and serialization. Operators can raise the cap with `INDOFLOW_MAX_SOLVER_SECONDS` (0.5 to 60) and the CP-SAT model-size budget with `INDOFLOW_CP_SAT_MODEL_BUDGET` (1,000 to 300,000; default 30,000; larger models use dispatch). Startup fails unless `INDOFLOW_SOLVE_DEADLINE_SECONDS` (default 30) is at least `12 × cap + 5`, because a scenario runs two solves and a deterministic solve may take six times the cap. With `INDOFLOW_DETERMINISTIC_SEARCH=true` it must be at least `30 × cap + 5`, because a goal comparison runs five solves. `solver_config.time_limit_seconds` in provenance reports the effective limit. When the proposed plan comes from an earlier search of the same inputs, its provenance has `reused: true` and `solved_at` (UTC); `captured_at` is still this request, and `solve_elapsed_ms` is the time of the original search. The API may return HTTP 409 for an empty factory, HTTP 422 on scheduler/constraint errors. It computes baseline and proposed schedule and saves both schedule versions, but **does not update source orders' quantity, stage, due date or status**.

#### Validation receipt

Every returned and saved schedule has passed the independent validator in `validator.py`. A schedule that fails returns HTTP 500 and is not saved. Each run's provenance carries the result:

```ts
type ValidationReceipt = {
  passed: true
  validator_version: number
  operations_checked: number
  orders_checked: number            // schedulable orders; held and cancelled orders are counted separately
  rule_families: {
    id: string                      // e.g. "routes_precedence", "furnace_batches", "wip_locks"
    label: string                   // display label
    description: string
    checked: number                 // items examined; 0 means the rule had nothing to check in this schedule
  }[]
}
```

`provenance.feasible` is `true` only when that receipt passed. The receipt describes feasibility checks, not the quality of the plan. Runs saved before validator version 2 have no receipt; show "not recorded". The receipt is stored in provenance, not in metrics, so it does not change result fingerprints used by verified replay.

Response shape:

```ts
type Metrics = {
  late_orders: number
  avg_wip_age_hours: number
  throughput: number
  throughput_horizon_hours: number       // 168 in current model
  furnace_batch_efficiency_pct: number
  makespan_hours: number
  bottleneck_resource_id: string | null
  resource_busy_hours: Record<string, number>
  weighted_tardiness_hours: number
  schedule_version_id?: string           // added on optimize comparison metrics
}

type ScheduledOperation = {
  operation_id?: string
  operation_key?: string | null
  work_order_id: string
  wo_number: string
  sku_code: string
  resource_id: string
  resource_name: string
  plant: string
  stage: string
  start_hour: number
  end_hour: number
  batch_id: string | null
  is_late: boolean
  delay_reason: string | null
}

`operation_key` identifies the same logical operation across timeline refreshes and is independent of its assigned resource and times. Repeated stages require distinct operation keys from their producer. Older saved scenarios may omit this field. It is 16 hexadecimal characters (64 in older retry receipts). Use saved operation IDs for pinning and dispatch. `operation_id` is that ID on the rows of `POST /api/schedule/optimize`; scenario and promise rows have none, and older retry receipts omit it, so read `GET /api/schedules/{id}` then.

type LateOrder = {
  work_order_id: string
  wo_number: string
  due_date_hours: number
  completion_hours: number
  delay_hours: number
  priority: number
  explanation: string
}

type OptimizeResponse = {
  comparison: {
    baseline: Metrics & {schedule_version_id: string}
    optimized: Metrics & {schedule_version_id: string}
    delta: {
      late_orders: number
      avg_wip_age_hours: number
      throughput: number
      furnace_batch_efficiency_pct: number
    }
    // Present only when at least one work order has a saved cross-plant transfer.
    transport?: {
      status: 'feasible' | 'over_capacity' | 'not_configured' | 'not_checked' | 'no_transfers'
      detail: string | null
      trips: number
    }
  }
  gantt: { baseline: ScheduledOperation[]; optimized: ScheduledOperation[] }
  why_late: { baseline: LateOrder[]; optimized: LateOrder[] }
}
```

`comparison.transport` is an additive, optional check of the proposed plan's cross-plant trips against the configured fleet and dock capacity (`INDOFLOW_TRANSPORT_CAPACITY`), using the same planner as release. `feasible` means the check ran and every trip fits (`trips` is the count); `over_capacity` means it ran and the trips cannot fit, with the reason in `detail`; `no_transfers` means no cross-plant trip was scheduled; `not_configured` means fleet and dock capacity are not configured; `not_checked` means the check could not run or finish (a lane without capacity, closures without a model hour zero, or a solver time limit), with the reason in `detail`. It is advisory: release gating is unchanged and still runs its own check, and the field is not part of `metrics` or the replay fingerprint. Never present a missing, `not_configured` or `not_checked` value as a pass.

The baseline is an illustrative `NAIVE_ERP` FIFO reference: every stage serves lots in the order they arrive, and lots share a furnace run only when they are already waiting for the same recipe. It ignores due dates and priorities. The proposed solve reports its actual method and status. If the estimated CP-SAT model exceeds its construction budget, the solver uses a dispatch heuristic. The estimate covers routes, compatible assignments, blackout windows, furnace packing, and changeover sequencing. Use `Proposed plan` for the result and keep solver status scoped to the model that produced it.

## E. `POST /api/schedule/simulate`

Request:

```ts
type ScenarioRequest = {
  down_resource_ids: string[]
  resource_outages?: { resource_id: string; start_hour: number; end_hour: number }[]
  rush_order_ids: string[]
  order_overrides?: {
    work_order_id: string
    quantity?: number
    due_date_hours?: number
    priority?: number
  }[]
  demand_spike_pct: number      // 0 to 300
  time_limit_seconds: number    // 0.1 to 5
  save_name?: string           // 1 to 80 characters after trimming
}
```

Example safe no-change request:

```json
{
  "down_resource_ids": [],
  "rush_order_ids": [],
  "demand_spike_pct": 0,
  "time_limit_seconds": 3
}
```

The backend multiplies scenario quantities by `1 + demand_spike_pct/100` and rounds up. Eligible rush orders become priority 5 and get a due time capped at 24 relative hours. The API returns HTTP 422 for unknown, completed and quality-hold rush order IDs. It excludes down resources and preserves resource assignment and lock time for locked work in progress.

Use `resource_outages` for temporary downtime. For example, `{"resource_id":"PRESS-01","start_hour":8,"end_hour":10.5}` makes the press unavailable from hour 8 up to hour 10.5 on the model clock. Use the catalog's `planning_step_minutes` to align outage times within hours 0 to 1,000. A replay uses the original run's planning step. Send elapsed hours at every resolution. For example, `0.083333333` represents five minutes. Each interval must reference an active resource. A resource cannot have both a timed outage and a full-horizon outage in the same request. The API combines the time windows with the resource's existing calendar for the modified run. It leaves the reference run and stored calendar intact. The request accepts up to 50 timed intervals. In **Scenario lab → Plan for a disruption**, a planner can add up to 50 rows containing full or timed outages. A machine can have several timed intervals.

Use `order_overrides` to change an eligible work order's modeled quantity, due time, or priority. Submit the order ID and one or more values. Quantity is a positive integer and replaces the quantity after applying the global demand increase. Due time follows the same planning step as outages and accepts −1,000 to 1,000 relative hours. A negative value means the order is already due. Priority is an integer from 1 to 5. Requests can contain up to 50 distinct overrides. An order can use either a manual override or the rush preset in one request. The original factory order and reference run retain their values. On the same tab, a planner can add up to 50 work-order rows containing rush presets or manual overrides. Duplicate work orders and conflicting outage types are flagged before submission.

Response:

```ts
type DueDateImpact = {
  work_order_id: string
  wo_number: string
  due_date_before_hours: number
  due_date_scenario_hours: number
  completion_before_hours: number
  completion_scenario_hours: number
  completion_delta_hours: number
  late_before: boolean
  late_scenario: boolean
  delay_delta_hours: number
}

type ScenarioResponse = {
  scenario_inputs: {
    down_resource_ids: string[]
    resource_outages?: { resource_id: string; start_hour: number; end_hour: number }[]
    rush_order_ids: string[]
    order_overrides?: {
      work_order_id: string
      quantity?: number
      due_date_hours?: number
      priority?: number
    }[]
    demand_spike_pct: number
  }
  reference_metrics: Metrics
  scenario_metrics: Metrics
  delta: {
    late_orders: number
    avg_wip_age_hours: number
    throughput: number
    bottleneck_before: string | null
    bottleneck_after: string | null
  }
  due_date_impact: DueDateImpact[]
  why_late: LateOrder[]
  gantt: ScheduledOperation[]
  saved_scenario?: { id: string; name: string; reference_id: string }
}
```

An unnamed simulation returns a temporary timeline. Display its own input summary. If users edit draft inputs after running, label output as belonging to the **last submitted scenario** until rerun.

Send `save_name` with an `Idempotency-Key` header to record both timelines in schedule history. Reusing the key with the same request returns the same pair of IDs. The scenario version contains the submitted modifiers and the paired reference ID. The link opens that recorded result for a user who has schedule access.

To replay, send `schedule_id` to `POST /api/schedule/replay`. The endpoint restores the saved modifiers, objective, input snapshot, planning time, and solve budget when available. Send `source: "current"` to replay against current factory inputs, or `"saved"` to require the original inputs. Older scenarios default to current inputs. An explicit request for a missing snapshot returns an error. The response reports `replayed_scenario.source` and whether the input fingerprint matches the saved run. Replay leaves schedule history intact, and archival retains the input snapshot.

Use `source: "verified"` or the Verify exact replay button to require the saved inputs and solve budget, a matching solver runtime, and matching results for both plans. Result fingerprints cover operation assignments, metrics, completion times, late orders, and explanations. Timing telemetry is excluded. The API reports `verified_result: true` after both results match. It returns HTTP 409 if the runtime changed, the results differ, or the record predates verified replay. Open the saved version to see its stored operations and metrics.

Saved scenarios solve with deterministic CP-SAT search: one interleaved worker stops on a work limit (`max_deterministic_time`) in proportion to the time limit, so the same inputs and runtime give the same plans. Unsaved runs keep the faster wall-clock parallel search unless `INDOFLOW_DETERMINISTIC_SEARCH=true`, which makes optimize, objective comparison and scenario runs deterministic too; replays of version 1 records keep their original search. A deterministic run has a wall-clock safety stop at six times the time limit, and never below six seconds. A run that reaches it is recorded with `replay_verification.reproducible: false`, and verified replay of it returns HTTP 409 instead of a spurious mismatch. Dispatch plans never read the clock and are always reproducible. Metrics report `search_mode` (`deterministic`, `parallel_time_limit` or `dispatch`) and `reproducible`. Records from before this change carry `replay_verification.version: 1` and replay with the old search. The runtime fingerprint hashes each scheduling module's syntax tree without docstrings, comments or formatting, so edits to those no longer invalidate saved runs. Any code change still does.

Named administrators can download a JSON replay bundle for a retained scenario, including archived versions, through Factory administration or `GET /api/admin/schedule-replay-bundle?schedule_id=<id>`. The bundle includes the original factory inputs, scenario modifiers, planning grid, solve budget, and verification fingerprints. Limit access to approved operators because the bundle contains factory data. Store the source revision and matching solver environment for each runtime that must remain verifiable. Copy `verify_replay_bundle.py` into that revision if it predates this export, then run `python verify_replay_bundle.py path/to/bundle.json` there. The command checks the original runtime and both results without reading a database.

Saving a scenario also archives the backend code of the runtime that produced it: every top-level backend module, stored once per file content, with the Python, OR-Tools, system and machine it ran on. The replay bundle carries that archive as `runtime_archive`. `python verify_replay_bundle.py --use-archived-runtime bundle.json` checks each archived file's SHA-256, refuses to run unless the Python, OR-Tools, system and machine match (and names the versions needed), then runs the archived code's own verifier from a temporary folder. Saved scenarios therefore stay verifiable after later code changes without keeping old checkouts. The option runs Python code carried in the bundle, so use it only with bundles exported from your own IndoFlow by a named administrator. When in-app verified replay reports a different runtime, its message points to this command.

## F. `POST /api/seed` and CSV import

`POST /api/seed` accepts `profile=standard` (default, 150 orders) or `profile=compact` (40 orders sized for the exact CP-SAT model; see the README for its assumptions). Both use the neutral plants `Plant-A` and `Plant-B`. An unknown profile returns HTTP 422. Response:

```ts
type SeedResponse = {
  message: string
  resources: number
  parts: number
  work_orders: number
}
```

At inspected revision, seed creates **18 resources, 50 parts, 150 work orders** with reproducible random seed. It deletes existing `ScheduledOperation`, `ScheduleVersion`, `WorkOrder`, `Part`, `Resource` rows. It is safe only for a **dedicated local demo DB** deliberately selected in the backend environment. It is NOT a harmless refresh action.

`POST /api/import/erp-csv` requires administrator access and a CSV request body. It returns `imported`, `rejected`, `rejected_rows`; validation can reject individual records. **Never implement a public browser upload that exposes an administrator bearer token.** Factory administration provides an ERP CSV import flow with preview and confirmation.

Site-defined stages use the canonical form `Site: CODE` in resources, the ERP order's current stage and part route, schedule rows, and observed queue history. A new SKU supplies a JSON map of minutes per part in `site_cycle_times_mins`. Each remaining site step requires a qualified resource at its assigned plant. The flow board lists the stages as separate queues because the route can vary by SKU.

### Registered master data changes

`POST /api/admin/master-data-change` requires a named administrator and a `reason`. Send one of these requests.

- `kind: "sku_process"` with `sku_code`, ordered `process_route`, and `cycle_times_mins` keyed by route stage. Supply `sintering_recipe_id` for Sintering and `debinding_recipe_id` when using an approved continuous Debinding recipe. Close active work orders and finish or cancel their released operations before changing the process.
- `kind: "resource_move"` with `resource_id`, `successor_id`, `successor_name`, `plant`, and `stage`. A move retires the source ID and creates an inactive successor. The destination requires its own qualifications and calendar. Active locks, unfinished released operations, or an invalid remaining factory plan block the move.

Send the request without `preview_token` to inspect the `before` and `after` values. To apply the change, repeat the request with the returned `preview_token`. A stale or mismatched preview returns HTTP 409. The applied response includes `change_id` and `actor_id` for the audit record.

### Factory-published plan comparison

- `POST /api/import/published-schedules` requires the administrator token. Send `schedule_id` from a saved optimized run, `source_system`, `source_revision`, `planning_origin` and `operations`. Each operation has `wo_number`, `stage`, `starts_at` and `ends_at`. Send timestamps with a UTC offset. A source revision can be imported once per input fingerprint.
- The person preparing the import must supply the actual calendar time that corresponds to model hour zero. Use the same work-order identifiers and stage names as the selected model run.
- `GET /api/published-schedules?schedule_id=…` lists plans for the run’s input fingerprint. `GET /api/published-schedules/{plan_id}/compare?schedule_id=…` returns coverage counts and paginated order results. Both routes accept `offset` and `limit`.
- Completion is the last operation end per order. The delta subtracts the published completion hour from the optimized completion hour. A delta is available only when the stage counts match for the order. Orders with missing or mismatched coverage have separate statuses.

`GET /api/flow-board` also returns `orders_on_hold`, `due_within_72h` and `due_next` (both leave out held orders) and `needs_decision`, the total, counts and first three items of `GET /api/exceptions`. Its `dataset` is the body of `GET /api/factory/metadata`; the page calls that route only when an older API sends no `dataset`. Exception items about an order carry `due_date_hours`, `priority` and `quantity`; `action.target` is null when the next step happens outside IndoFlow. Run provenance, quotes and objective comparisons report `reproducible`: false means the clock ended the search, so the same inputs may give another plan. `due_date_impact` lists every order whose completion or due date moves by 0.25 h or more, with its plant and priority.

### Solver objective and optimality gap

Both solver requests accept `objective_profile`. The default `balanced` preserves
the previous objective. `due_dates` gives priority-weighted tardiness more
weight. `earlier_completion` gives total completion time and makespan more
weight. `on_time_delivery` minimizes the count of late orders, without trading
an additional late order for fewer late hours. `fewer_furnace_runs` accepts
waiting and some lateness to fill furnaces: a run saved is worth the
lowest-priority order finishing one day late. `balanced` and `due_dates` also
price a furnace run, at 40 order-hours of waiting, and never at the cost of
lateness. `earlier_completion` treats furnace runs as free. The reference and
modified scenario use the same profile. Due hours between planning steps round
down, so an order counted on time by the solver is on time in the metrics.

Run provenance includes the requested profile and the CP-SAT objective weights.
When CP-SAT finds a solution, provenance includes the weighted model score,
its lower bound, and the percentage gap. Dispatch plans also report a lower
bound. It respects route durations and transfers and allows each order to start
at zero on an unconstrained resource. The percentage is an upper bound on the
gap from the dispatch score to the optimum. Compare model scores only with the
same objective, planning interval, and inputs. FIFO plans and the fallback for
a CP-SAT run with no feasible solution omit the gap. Saved schedules retain
their original solver provenance.

The weighted model score is computed from the returned plan's completion times,
with the same function for CP-SAT and dispatch. CP-SAT 9.15 can report an
objective from an earlier solution than the one it returns, so the API does not
use the solver's reported value. Runs saved before this change may show that
higher value.

`POST /api/schedule/optimize` also returns `comparison.objective`: the FIFO
reference and the proposed plan scored on the requested profile
(`reference_value`, `proposed_value`, lower is better) and `proposed_worse`.
The FIFO reference is not an input to the solver, so a proposed plan can score
worse, for example with pins or a short time limit. The optimizer shows
a caution when `proposed_worse` is true. The field is optional for older
backends.

### Operation pins

`POST /api/schedule/optimize` accepts `pin_operation_ids` with up to 100 distinct
IDs from one saved FIFO or optimized schedule. The saved run must have the same
input fingerprint as the current factory. Pins keep the machine and both hours
for the selected operations in the proposed schedule. Selecting any sintering
operation includes all members of its saved furnace cycle. The proposed run
keeps the cycle's membership, furnace, start and end. Each member counts toward
the 100-operation limit. The FIFO comparison run uses its regular rules.
A rejected run saves neither schedule. Saved proposed schedules record the
source run and the requested operation IDs, including expanded furnace cycles,
under `operation_pins`.

The same endpoint accepts `freeze_window` with `source_schedule_id` and
`before_hour`. Send elapsed hours using the source schedule's 1-, 5-, or 15-minute
increments. The cutoff must be positive and at most 1,000 hours. The optimizer pins every operation
whose start hour is strictly below the cutoff. A batch whose start falls before
the cutoff is preserved in full. The window must contain 1 to 3,000 operations.
The same input fingerprint requirement applies. Send either `freeze_window` or a
nonempty `pin_operation_ids` array. Saved proposed schedules also record the cutoff
as `operation_pins.freeze_before_hour`.

If the estimated model exceeds the CP-SAT budget or the request pins or freezes more than 20 operations, a run uses
bounded dispatch. It reserves the requested placements, their route predecessors,
and any furnace cycles they depend on. The optimizer validates the saved source
against the current inputs and scores it alongside new dispatch candidates. The
response reports the number of scored candidates and reserved operations in
`dispatch_candidates` and `dispatch_retained_operations`.

### Saved schedule comparison and export

- `GET /api/schedules/{schedule_id}/compare?reference_id=…` compares order coverage across two saved runs. It accepts `offset` and `limit`. A completion delta subtracts the reference completion from the selected completion. The API supplies the delta for orders with the same stage counts when both runs have the same verified input fingerprint and model-relative time origin.
- `GET /api/schedules/{schedule_id}/operations.csv` downloads the selected run’s operations. The export includes the run ID, creation timestamp, mode, saved input fingerprint and time origin when available, and modeled operation hours and wait times. Both routes require planner access.

### Planning tools

- **Check a delivery date** (`POST /api/schedule/promise`, on the Scenario lab page): adds a prospective order for a registered SKU at its first route stage and solves the current work with and without it, using deterministic search. The response gives `planned_completion_hours`, `on_time`, `late_by_hours`, and for existing orders the late count and priority-weighted late hours before and after, plus every order that finishes later (`delayed`, with `becomes_late`). An order larger than the furnace or vessel capacity is quoted as lots (`lots`), like an ERP split, and finishes with its last lot. The quote stays at one plant: only plants where every route stage has a qualified active resource are accepted, and without `plant` the API uses the single such plant or asks for a choice. `search_noise_possible` is true unless both solves were proven optimal. Both plans pass the independent validator. Nothing is saved.
- **Compare planning goals** (`POST /api/schedule/objectives`, on the optimizer): takes one plan per objective profile, searching only for those the API does not already keep for the same factory data and settings, and returns each plan's metrics, solver status, objective value and plan fingerprint, with `distinct_plans` and the FIFO reference metrics. Nothing is saved. Plans are the same when every operation has the same machine, start and end, whatever goal produced them.
- **Planner decision** (`/api/schedules/{id}/decisions`): a planner records `accepted`, `rejected` or `needs_changes` with a reason on a proposed or scenario plan. The actor is the gateway sign-in name, forwarded in `X-IndoFlow-User` (the gateway strips any client-supplied value); direct API callers are recorded as `api-client`. Releasing a plan remains a named administrator's step.
- **Change from the last release** (`comparison.release_change` on optimize): when a schedule has been released, the proposed plan is compared with it operation by operation, after converting the release's planning origin to the current model clock: unchanged, retimed (by at least one planning step), reassigned to another resource, added, and no longer planned, with the ten largest moves.
- **Plan versus actual** (`GET /api/admin/execution-adherence`): for each operation of a release, the planned start and finish against the MES receipts, with counts of operations started and completed within one planning step of plan and of operations past their planned start without a receipt.

### Exception inbox

`GET /api/exceptions` lists conditions that need a human decision, built only from stored records: resources marked `DOWN` (high), orders on `QUALITY_HOLD` (high when past due, otherwise medium), approved cross-plant quality transfers without a receipt (high when past due, otherwise medium), open orders past due on the model clock (`due_date_hours < 0`, high) or flagged `LATE_RISK` (medium for priority 4-5, otherwise low), and shift calendars whose coverage has ended (medium). Import age is not judged, because a receipt time does not establish the age of the source data. Items sort by severity, then by known age (oldest first), and each carries an action link to an existing screen. The rules live in `exception_inbox.py`. The endpoint never writes and never decides; the **Needs decision** screen labels severity as a rule, not a prediction, and shows administrator-only actions as such to other roles.

## G. Metrics: precise definitions and recommended copy

The titles below are the ones on screen. `src/format.ts` (`measureNames`) holds the plan measures.

| Backend field | Actual definition in code | Title on screen | Common misinterpretation to prevent |
|---|---|---|---|
| Flow `total_wip_orders` | Count of orders with statuses other than `COMPLETED` or `CANCELLED` | `Open orders` | Not part count; may include quality holds |
| Flow `avg_wip_age_hours` | Mean `WorkOrder.wip_age_hours` over open orders | `Average age` | Not lead time, not days of inventory |
| Flow `queue_depth` | Number of open orders whose `current_stage` matches | `At Molding` for the largest stage; counts under `Where open orders are now` | Largest queue ≠ proven bottleneck |
| Metrics `late_orders` | Count with modeled completion hour > relative due hour | `Late orders` | Not historically missed customer orders |
| Metrics `avg_wip_age_hours` | Mean over scheduled orders of `order.wip_age_hours + modeled completion_hour` | `Average order age at completion` | Different from flow board current WIP age; not measured physical residence |
| Metrics `throughput` | Count orders with modeled completion <= 168h | `Orders completed` | Not parts/hour or annual throughput |
| Metrics `furnace_batch_efficiency_pct` | Sum quantities in batch sintering runs / sum rated capacity across those runs ×100 | `Average furnace fill` | Continuous loads are excluded. This measures batch fill only. |
| Metrics `furnace_runs` | Number of batch sintering runs in the plan | `Furnace loads` | Not furnace hours or measured use; continuous furnaces are not counted |
| Metrics `makespan_hours` | Maximum modeled order completion hour | `Last order finishes` | Not customer lead time |
| Metrics `weighted_tardiness_hours` | Sum over orders of max(0, finish - due) × priority | `Priority-weighted late hours` | Not simply late hours or money |
| Metrics `resource_busy_hours` | Covered duration of modeled operations per resource. Each batch cycle and each occupied period of a continuous furnace count once. | `Machine busy hours`, under Factory data → Definitions | Not uptime/OEE |
| Metrics `bottleneck_resource_id` | Resource with maximum busy-hours sum | `Most modeled busy hours`, a signal on the Flow board | Not mathematically proven throughput-limiting bottleneck |
| Timeline `start_hour`, `end_hour` | Decimal hours since planning origin | `Hour 24.5 to 30` | Not a verified wall-clock date/time |

### Presentation requirements

- Preserve `null`, unavailable or omitted values; don't turn every absent value into `0`.
- Show percent points rather than percent growth when comparing percentage KPIs: 60% → 75% is +15 **percentage points**.
- Show correct direction for negative deltas. Define baseline/proposed subtraction clearly.
- If `before=0`, avoid nonsensical percent change denominators.
- Some metrics are not unconditionally good in one direction; e.g. batch fill can improve while lateness worsens. Make trade-offs visible.
- The ordering of 'optimized' and 'baseline' names is backend syntax; UI language should be explicit about modeled meaning.

## H. Modeled production assumptions to teach users

- Part routes can omit unused built-in stages and place site-defined work centers between built-in steps.
- `Molding`, `CNC Machining`, `Finishing`, `Quality Inspection` and site-defined work centers multiply per-part cycle time by work-order quantity.
- `Debinding` and batch `Sintering` durations are per lot or batch. For continuous `Sintering`, each lot has its own full residence interval and no batch ID. A planner can pin a single lot. Continuous furnaces use approved recipes, minimum feed spacing, a maximum quantity inside the furnace, and a fully empty furnace before changing recipes or residence times. CP-SAT plans continuous lines. Pins, locked work on a line, or too many candidate lots on one line move the run to dispatch (`HEURISTIC_CONTINUOUS_FURNACE`). Dispatch also tests a recipe-grouped sequence and selects it when its schedule improves the objective. The run records the winning policy and lists the configured continuous resources in `continuous_furnace_resource_ids`.
- Furnace compatibility uses alloy and recipe permissions. Same alloy doesn't universally mean same approved production recipe.
- Machine status, resource blackout windows, shared tooling and locked WIP can affect feasibility.
- Solver granularity defaults to 15 minutes. Set `INDOFLOW_PLANNING_STEP_MINUTES` to `1` or `5` for finer steps. Run provenance includes `planning_step_minutes`. Scenario replay keeps the saved resolution and uses 15 minutes for older runs. Pins and freeze windows require a source schedule at the current resolution. The API represents timeline values as decimal hours, so one minute is `0.016666667`.
- Scenario calculations represent a planning counterfactual on simulated assumptions, not an industrial digital twin that has been calibrated to plant logs.
- For workloads that exceed the model construction budget, the solver uses heuristic dispatch. A dispatch result gives no proof of optimality.

## I. Example safe explanatory UI copy

**Data provenance:** `Synthetic demo data · assumed values`

**Reference:** `The FIFO reference is deliberately simple. It does not describe how any plant runs today.`

**Proposed:** `Valid plan, not proven best`

**Furnace fill:** `Average fill 16.3% to 31.9%` (share of rated capacity in planned loads; it does not measure furnace use)

**Largest queue:** `A long queue does not prove a bottleneck.`

**Scenario:** `See what a new order or a lost machine would do to the plan. This does not change factory data.`

**Footer:** `Plans are model results for decision support. Scheduling never changes source work orders.`

## J. Audit limits

Schedule creation timestamps describe when a run was saved. Modeled operations and gaps use hours relative to the start of planning. Calendar-backed runs can record the UTC planning origin and coverage end. New runs also record `resource_calendar_timezones` for resources with a recurring calendar. Timeline operation details and saved schedule details display those resources' local dates and UTC offsets. Work orders can record the observed entry time for their current stage and can display past completed visits supplied by the plant. See the [implemented requests and release checks](BACKEND_REQUESTS.md).

Measured resource utilization uses imported historical observations. The percentage is 100 times the duration where running and scheduled windows overlap, divided by total scheduled duration. Overlaps within either input are counted once. Observed runtime outside scheduled hours is reported separately. If scheduled duration is positive and observed runtime never overlaps it, utilization is zero. If scheduled duration is zero, `utilization_pct` is null. The importer attests complete telemetry coverage and supplies the matching historical calendar export reference. Plant acceptance requires checking both against the source records.

---

## Source links

- [GitHub repository](https://github.com/JustChaos10/grind-till-we-make-it)
- [API source](https://github.com/JustChaos10/grind-till-we-make-it/blob/main/main.py)
- [Metrics calculation](https://github.com/JustChaos10/grind-till-we-make-it/blob/main/schedule_utils.py)
- [Baseline](https://github.com/JustChaos10/grind-till-we-make-it/blob/main/baseline.py)
- [Synthetic seed](https://github.com/JustChaos10/grind-till-we-make-it/blob/main/seed.py)
- [Scheduling solver](https://github.com/JustChaos10/grind-till-we-make-it/blob/main/solver.py)
- [Existing frontend](https://github.com/JustChaos10/grind-till-we-make-it/blob/main/frontend/src/App.tsx)

The exact current Python source and generated OpenAPI schema take precedence if any of these implementation details change.
