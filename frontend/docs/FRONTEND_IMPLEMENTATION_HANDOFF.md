# Frontend implementation handoff

## Pages and names (checked 2026-12-22)

The interface was redesigned after most of this file was written. The pages are now:

| Page | What is on it | Older names in this file |
| --- | --- | --- |
| **Flow board** | Open orders by plant and stage under **Where open orders are now**, **Needs a decision**, **Due next** | Route map |
| **Needs decision** | Holds, late risks, stopped machines and missing receipts that need a person | Exception inbox |
| **Schedule optimizer** | FIFO reference and proposed plan, **Production timeline**, **Compare planning goals**, **Planner decision**, **Details behind this plan** | Decision Summary, Compare objectives |
| **Scenario lab** | Tabs **Check a delivery date** and **Plan for a disruption** | Quote a new order, Order quote |
| **Order trace** | Planned steps of one order beside the recorded shop-floor events | |
| **Factory data** | Tabs **Work orders**, **Saved schedules**, **Readiness**, **Imports**, **Definitions** | Data details, Work order details |
| `/admin` | Imports, quality release, release to ERP or MES, history | |

Visual rules are in [DESIGN.md](../DESIGN.md). To start the synthetic demo, run `scripts/start_demo.py` from the repository root. [VIDEO_SCRIPT.md](../../docs/VIDEO_SCRIPT.md#numbers-to-expect) holds the current demo numbers. Entries below are dated history: their names, counts and results describe the code at that time.

## Takeover status (Claude Code, 2026-12-03)

- **Branch:** `feat/frontend-experience`, commits on top of `ea5d811` (`git log ea5d811..HEAD`), pushed to `origin/feat/frontend-experience` with the owner's approval. CI runs on the branch. `render.yaml` has no branch field, so Render deploys the branch set in its dashboard; check it before merging to `main`. The `real-api-*.png` screenshots were regenerated from the current UI.
- **Objective:** a credible founder demo on clearly labelled synthetic data, positioned as a MIM-aware planning and decision-support layer. See [PRODUCT_STRATEGY.md](../../docs/PRODUCT_STRATEGY.md).
- **Completed:**
  - Correctness and safety:
    - Validator checks debinding-vessel overlap and WIP lock intrusion, and returns a receipt stored in provenance.
    - Gateway routes cover every admin feature, with a parity test.
    - Docker defaults to production mode, with minimum token lengths.
    - An optional reviewer token enforces read-only access in the API, not only the gateway.
  - Demo data: neutral `Plant-A` / `Plant-B` plants and a 40-order `compact` profile that runs on CP-SAT.
  - Decision support:
    - A summary at the top of the optimizer and scenario results: both lateness measures, method and gap, order changes, trade-off table, checks passed.
    - Capacity-only noise warning, same-objective notice and cross-plant transport caveat.
    - Typed flow-board alerts with honest wording.
    - Pinning from the timeline.
  - Scheduling:
    - Dispatch shares furnace runs and also scores the FIFO order.
    - The reported model score is the score of the plan actually returned. CP-SAT 9.15 could report the objective of an earlier, worse solution.
    - Optimize scores the FIFO reference on the same objective, and the optimizer warns when the proposed plan scores worse.
  - Engineering:
    - CI runs on feature branches and runs frontend tests.
    - Model/migration drift test.
    - Admin page grouped with navigation.
    - `App.tsx` split from 2,310 to 1,566 lines (ScenarioResults, OptimizerResults, MetricCards, ObjectiveSelect, appHelpers).
    - Founder-demo preflight script.
    - Revived fixture scripts `browser_flow.py`, `keyboard_acceptance.py` and `contrast_states.py`.
  - Accessibility: timeline bar names start with their visible label (WCAG 2.5.3). An axe 4.14.1 WCAG 2.2 AA scan of board, optimizer, scenario and admin at 1440 and 390 px leaves only timeline `target-size`, which the operation list covers.
  - Founder ask: [DATA_REQUEST.md](../../docs/DATA_REQUEST.md) lists the files and fields for an offline historical review.
  - An independent review of these commits found no critical or high issues. Its two valid findings were fixed: stale timeline pin requests, and a startup warning when reviewers run without a reviewer token.
  - Roadmap gaps (see the table in PRODUCT_STRATEGY.md section 6):
    - **Replay (gap 7, narrow):** saved scenarios solve with deterministic CP-SAT search and record whether they are reproducible; the runtime fingerprint ignores comments, docstrings and formatting.
    - **Limits (gap 6):** `INDOFLOW_MAX_SOLVER_SECONDS` and `INDOFLOW_CP_SAT_MODEL_BUDGET`, with a startup check on the request deadline.
    - **Transport (gap 2):** CP-SAT plans cross-plant trips against fleet and dock capacity; optimize also runs the independent transport check and the optimizer reports it.
    - **Continuous lines (gap 5):** CP-SAT plans continuous debinding lines, and sintering lots whose only option is a line, with an in-solver validator check and a never-worse-than-dispatch guard.
    - **Lot splits (gap 1):** an administrator can split a locked, in-progress order at a non-batch stage, with genealogy.
    - **WIP from receipts (gap 9):** an administrator previews and confirms work-order updates implied by MES execution receipts.
    - **Workspaces (gap 8):** `provision_workspace.py` generates and validates a new workspace's credentials and config offline.
    - Dispatch can hold a new furnace run for up to 8 hours to fill a batch; it wins only when it improves the objective (it does not on the standard seed).
    - The reported CP-SAT objective is the score of the returned plan; optimize flags a proposed plan that scores worse than FIFO on its own objective.
  - Planner screens: **Needs decision** inbox (`GET /api/exceptions`) and **Where open orders are now**, a table of open orders by plant and stage, on the Flow board.
  - Planning tools: **Check a delivery date** in Scenario lab, **Compare planning goals** and **Planner decision** on the optimizer, change from the last released plan on the optimizer, and **Plan versus actual** in admin. See API_CONTRACT_AND_METRICS.md, Planning tools.
- **Architectural decisions:**
  - The validation receipt lives in provenance, not metrics, so result fingerprints are unchanged.
  - The seed profile is recorded in the marker batch ID (`demo-<profile>-<uuid>`), so no migration was needed.
  - "What changed" is derived on the client from both timelines.
  - The compact size was chosen by a solver-robustness rule, not by results.
  - Typed alerts sit beside the unchanged legacy strings.
  - The reviewer token is optional and backward compatible.
- **Tests:**
  - Backend: `.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider` and `ruff check .`.
  - Frontend (in `frontend/`): `npx vitest run`, `npm run lint`, `npm run build`.
  - `python scripts/browser_real_api.py --synthetic --screenshots <outside repo>` runs the synthetic browser checks. Add `--only pins` or another part to repeat just that part while you work; `--help` lists them. Without `--screenshots` it overwrites the tracked PNGs.
  - `python frontend/scripts/founder_demo_check.py --screenshots <outside repo>` checks the main demo pages.
  - The fixture scripts run against Vite (`INDOFLOW_FRONTEND_URL`) and write screenshots relative to the working directory. Run them from a scratch directory unless you mean to refresh `docs/screenshots`.
- **Known limits:**
  - After a code change, in-app verified replay of earlier runs reports a different runtime; the replay bundle's archived code (`verify_replay_bundle.py --use-archived-runtime`) verifies them offline, provided the Python and OR-Tools versions match.
  - Unsaved runs use wall-clock parallel search and are not reproducible, unless `INDOFLOW_DETERMINISTIC_SEARCH=true` is set, as `scripts/start_demo.py` does. Saved scenarios are reproducible, unless they hit the wall-clock safety stop.
  - On the compact profile, CP-SAT usually gives a valid plan that is not proven best within its default 1.8 s search. The Balanced demo plan reports a gap of 37.7%.
  - Pinned dispatch plans keep fixed transfer times; the transport check still verifies them.
  - Pins and locks on continuous lines stay on dispatch.
  - Vendor-specific ERP/MES adapters need a customer's systems; IndoFlow never writes to them.
- **Open decisions:**
  - Which branch Render deploys, before anything merges to `main`.
- **Next action:** start the demo with `scripts/start_demo.py`, then rehearse [VIDEO_SCRIPT.md](../../docs/VIDEO_SCRIPT.md) aloud with a timer. Customer-dependent gaps wait for the founder conversation.

## Current state (Codex history)

Named administrators can preview and apply registered SKU process revisions and move resources between plants or stages. A SKU revision requires closed work. A move preserves the old identity and starts the new resource inactive without inherited qualifications or calendars. The audit records the approved change. [Master data controls](../../README.md#factory-imports-and-freshness)

The Edge walkthrough used an isolated synthetic database to verify preview, confirmation, and a resource move. It checked that the successor stayed inactive and the audit saved the named administrator. The full backend suite passed 190 tests and the frontend suite passed 97. Ruff, frontend lint, and the production build passed. Factory acceptance still requires approved plant data and procedures. [Master data API](API_CONTRACT_AND_METRICS.md#registered-master-data-changes)

Quality approval can authorize a cross-plant transfer. The order stays on hold until a named administrator records arrival at the approved destination through **Quality inspections** in `/admin`. The receipt queues the next operation at that plant, preserves later transfers, and records both approval and arrival evidence. ERP updates to that order resume with a timestamp newer than the recorded receipt. The plant must validate its approval and arrival procedures. [Quality workflow](../../README.md#factory-imports-and-freshness)

The Gantt keeps the selected operation when a new result changes its resource or scheduled times. The scheduling API returns an operation key for unique stage instances and can use a producer key to distinguish repeated instances. If a legacy result has ambiguous matches, the Gantt clears the selection. The synthetic Edge walkthrough, 187 backend tests, 95 frontend tests, Ruff, frontend lint, and the production build passed. [Operation keys](API_CONTRACT_AND_METRICS.md)

Cross-plant schedule release now checks fleet and dock capacity against the saved manufacturing plan. The check uses the release planning origin for closures and blocks approval until transport is feasible. The immutable dispatch manifest includes the planned trips for the ERP or MES adapter. The integration test covers missing capacity, a blocked dock, a successful release, and retry after configuration changes. Verify the manifest with the factory adapter before releasing live work. [Dispatch contract](../../README.md#schedule-dispatch-and-execution-updates)

Named administrators can check a saved schedule under **Transport capacity** in `/admin`. The check uses the original cross-plant routes, saved operation times, and configured dock slots. For loading and unloading it uses the longer of the saved transfer time and the configured lane time. Directional lanes can use dedicated vehicles or draw from a shared depot fleet. A shared vehicle is reserved through positioning, loading, transit, unloading, and return. Absolute dock and vehicle closures use the calendar origin saved with the schedule. The preview reports feasible trip and reservation times, insufficient capacity, or an inconclusive search. The factory owner must approve capacities, travel and handling times, and closure dates. [Transport configuration](../../README.md#factory-imports-and-freshness)

On 2026-12-03, PostgreSQL 16.16 upgraded from a populated legacy revision through `0027_debinding_recipe`. The dump and restore preserved all 18 application tables, the migration revision, and the lifecycle event sequence. The same milestone passed 167 backend tests, 93 frontend tests, Ruff, frontend lint, and the frontend production build. The recovery fixture uses synthetic records. [PostgreSQL recovery check](../../docs/POSTGRES_RECOVERY_CHECK.md)

Continuous Debinding uses a separate approved recipe. Register the qualified Debinding line first, then supply `debinding_recipe_id` when importing a SKU or revising its process. The scheduler applies feed cadence, residence time, load limits, calendars, and recipe changes. Saved scenarios retain the recipe and lane configuration for replay. SKUs without a registered Debinding recipe use batch resources. [Configuration](../../README.md#factory-imports-and-freshness)

Named administrators can download a portable scenario replay from Factory administration. The offline verifier checks the captured input snapshot, original runtime, and both saved result fingerprints. Retain the matching source and solver environment for runs that require later verification. [Replay export](API_CONTRACT_AND_METRICS.md)

Continuous Sintering lanes can accept multiple approved recipes with a configured changeover. The scheduler drains the lane before changing recipes and places the full setup outside blackouts. It also scores a recipe-grouped sequence and keeps the best result under the selected objective. A focused regression verified fewer changes on an alternating two-recipe workload. The plant planner must confirm recipe qualifications and changeover times. [Scheduling model](../../README.md#scheduling-model-notes)

Named administrators can open **Cross-plant routes** in `/admin` to enter a route or preview a route recommended from approved directional lanes. The recommendation minimizes total transit time through eligible sites. The route form and ERP import accept optional loading and unloading minutes. All schedulers reserve these per-order times between manufacturing operations, and the captured schedule retains them. Confirming a stale preview is rejected, and an applied route records its actor. Only unstarted, unsplit orders without released operations can change routes. The factory owner must approve the lane inputs. [Route inputs](../../README.md#factory-imports-and-freshness)

- Factory operators can configure managed Google IAP sign-in for a workspace. The gateway checks Google's signed assertion and maps the approved account subject to an IndoFlow role. Factory account enrollment, MFA policy, recovery, and the HTTPS ingress check still need the factory identity administrator. [Managed sign-in](../../docs/PLANNER_WEB_ACCESS.md)

- Named administrators can permanently delete an eligible archived batch from `/admin` when the factory enables an expiration age. Confirmation applies only to the previewed batch. A separate interval setting enables scheduled expiration in bounded batches and records `system:expiration` in lifecycle history. Both paths protect released plans and referenced scenario comparisons. Expiration also removes captured factory inputs once the last plan referencing them expires. Tests cover opt-in, invalid settings, multiple batches, safe repeats, and the lifetime of shared snapshots. The factory owner still needs to approve the age and cadence before enabling the worker. [Retention and expiration](../../README.md#api)

- Named administrators can preview and apply a lot split from `/admin` for an imported order or existing set of lots that has not started production. The operation keeps the total quantity and previous order references, records the administrator, and rejects a stale preview. Verified with 158 backend and 90 frontend tests, Ruff, frontend lint and build, and an isolated SQLite migration upgrade, downgrade, and re-upgrade. In-progress work still requires a plant-approved process for handling consumed material and lot genealogy.

- Bounded dispatch now reports a route-based objective lower bound and the largest possible gap from the delivered score to the optimum. Tests compare the bound to an exact solve with shared capacity for all three objective profiles. [Solver objective](API_CONTRACT_AND_METRICS.md#solver-objective-and-optimality-gap)

- Planners can now pin up to 100 operations or freeze up to 3,000 operations. Requests with more than 20 placements use bounded dispatch. API checks preserved a full 3,000-operation plan and 100 explicit placements, and rejected oversized requests. [Operation pin and freeze contract](API_CONTRACT_AND_METRICS.md#operation-pins)

- Signed-in planners, reviewers, and administrators can switch to the HTTPS workspaces explicitly linked to their local account. Each destination still checks its own account and permissions. Verified with 153 backend tests, 89 frontend tests, Ruff, frontend lint, and the production build. Factory ingress acceptance remains open. [Workspace access](../../docs/PLANNER_WEB_ACCESS.md)

- Named administrators can release a current optimizer schedule to a configured ERP or MES adapter and review execution receipts. The feed serves an immutable operation manifest, and source-bound adapters can submit idempotent updates. Migration `0023_schedule_dispatch` keeps release history when a plan is archived. Verified with 147 backend tests, 88 frontend tests, Ruff, frontend lint, and the production build. The live adapter and end-to-end dispatch still need factory acceptance. [Dispatch setup](../../README.md#schedule-dispatch-and-execution-updates)

- Saved scenarios can now verify that rerunning the original snapshot and solve budget reproduces both saved plans. The app checks the solver runtime and result fingerprints, and surfaces a conflict if a run differs. Older runtimes still need a separate versioned runtime store to support verified reruns after an upgrade. Verified with 146 backend tests, 87 frontend tests, Ruff, frontend lint, and the production build. [Replay contract](API_CONTRACT_AND_METRICS.md#e-post-apischedulesimulate)

- Factories can opt into one-minute planning. The scenario editor and saved-schedule freeze control follow the configured or saved grid. FIFO, CP-SAT, dispatch, pins, and replay passed focused checks on the new resolution. The representative plant workload still needs timing on its approved grid. [Planning settings](../../README.md#scheduling-model-notes)

- Named administrators can record pass or fail evidence for held orders and release the latest passing inspection with a factory-approved code. IndoFlow records the administrator and release receipt. The next stage must be at the same site, or the order completes at the end of its route. Migration `0022_quality_inspections` stores the inspection history. Factory quality process acceptance remains open. [Quality setup](../../README.md#factory-imports-and-freshness)

- Machine-activity and completed queue-visit collectors can post directly with separate, source-bound credentials. The API rejects cross-feed and administrator access with collector credentials and keeps the existing duplicate protection. The focused feed, gateway, and ERP checks passed. The factory must verify its senders and map their timestamps and resource identifiers to the approved calendars. [Collector setup](../../README.md#factory-imports-and-freshness)

- Scheduled ERP CSV sync can run at startup and on an operator-configured interval. It shares the manual import freshness check, attributes the batch to `system:erp-sync`, and uses a PostgreSQL lock to prevent overlapping scheduled polls. The startup and duplicate-export tests passed with an isolated database and a test feed. Live feed acceptance requires the factory's connection and export. [ERP configuration](../../README.md#factory-imports-and-freshness)

- On 2026-12-03, the named administrator workspace added ERP and resource import previews, calendar management, rejected rows, and archive and restore controls. The gateway scopes each admin API request to the signed-in account and workspace. The planner and reviewer API tests cover blocked writes. Frontend tests cover preview confirmation and retention. [Operator setup](../../docs/PLANNER_WEB_ACCESS.md#operator-setup-not-executed-as-deployment)

- On 2026-12-02, Edge passed login and planner checks against the production-mode gateway over local HTTPS and isolated PostgreSQL 16.16. A 600-order synthetic load also passed concurrent optimization, duplicate submission, history, outage, and reset checks. Each comparison plan held 2,096 operations and used the dispatch fallback. [Production review](FRONTEND_AUDIT.md#production-review)

- PostgreSQL 16.16 upgraded a populated legacy database through `0021_continuous_furnace`. A backup restored all 13 application tables and the migration revision. A lifecycle event took the next ID after restore. The check covers replay snapshots, quality releases, administrator IDs, ERP lots, plant transfers, and continuous furnace settings. [Recovery check](../../docs/POSTGRES_RECOVERY_CHECK.md)

- Timed outages and order due-date changes follow the plant planning grid. The five-minute form uses elapsed minutes, while 15-minute sites continue to use elapsed hours. The API validates and stores the exact grid values. Saved scenario replays use the original grid after the plant setting changes. Verified with 136 backend tests, 84 frontend tests, Ruff, frontend lint, the production build, synthetic Edge runs on both grids, and the five-minute [100-order public Edge run](PUBLIC_DATA_VALIDATION.md).

- The saved schedule sets the freeze cutoff increment. Five-minute schedules accept elapsed minutes and legacy schedules accept elapsed hours in 15-minute steps. An operation that starts at the cutoff stays outside the freeze window. Verified with three targeted API tests, 84 frontend tests, Ruff, frontend lint, a production build, and the populated synthetic Edge flow at five-minute resolution.

- Plants can import a continuous Sintering lane with one approved recipe, a minimum feed interval, and a maximum in-furnace quantity. The dispatcher can overlap compatible lots and waits for the lane to empty before changing residence time. It respects outages, validates returned schedules, and retains the furnace configuration in replay snapshots. Data Details identifies continuous feeds. Verified with 136 backend tests, including API save, pin, outage, and replay checks, plus 84 frontend tests, Ruff, frontend lint, a production build, a SQLite migration round trip, and the 100-order public Edge regression. The public run used discrete resources. The plant must confirm its recipe, capacity, feed interval, and residence times before use.

- Plants can opt in to five-minute scheduling with `INDOFLOW_PLANNING_STEP_MINUTES=5`. The app records the grid for saved runs and scenarios, uses it for replay, and checks pins against the current grid. The default remains 15 minutes. Verified with 133 backend and 84 frontend tests, Ruff, frontend lint, a production build, and the populated Edge comparison, outage, and reset at five-minute resolution. The public run scheduled all 100 orders and passed axe and the measured contrast follow-up.

- The optimizer selects CP-SAT by estimated model size. Simple 301-order workloads use CP-SAT, and dense changeover cases can use bounded dispatch below 300 orders. Both paths retain the schedule feasibility checks. The 100-order public textile Edge run returned CP_SAT and passed the outage, comparison, reset and accessibility checks. All 126 backend tests and Ruff passed, including a 1,000-order stress case.

- Factory planners can add site-defined discrete steps to SKU routes. Imports validate per-part cycle times and plant and alloy qualifications. Scheduling applies route order, availability and current work locks to these steps. The flow board and Gantt show the configured stages. Verified with 124 backend tests, 84 frontend tests, Ruff, frontend lint, the production build and an isolated real-API Edge run that imported a new work center and checked its queue and keyboard help.

- Sites can require an approved release code and source timestamp before an ERP CSV or feed import moves an order out of quality hold. Data Details shows the latest release receipt. Migration `0020_quality_release` adds the hold timestamp and release history. The site must configure its approved codes and map its ERP evidence fields before turning on enforcement. Verified with 123 backend tests, 84 frontend tests, a fresh SQLite migration and downgrade/upgrade, and the real-API Edge flow on isolated synthetic data.

- Planners can pin saved operations on large workloads and freeze up to 1,000 operations. Bounded dispatch validates the source, reserves placements and their dependencies, and scores alternative plans. Explicit selections can still include up to 20 operations, including furnace cycle members.
- The API regression preserved pinned predecessors and a freeze on a 300-order workload. All 122 backend and 84 frontend tests passed, along with Ruff, frontend lint, and the production build. The existing Edge flow passed with 100 adapted public textile orders.

- Factory planners can schedule Quality Inspection as the last step in a SKU route. Import qualified inspection resources and provide the per-part cycle time. The flow board and timeline show the stage when the site uses it. The ERP import, schedule precedence, resource assignment, and stage help checks passed. Release evidence can come from ERP imports or named administrators in IndoFlow.

- Factory import history records the authenticated administrator for ERP CSV, ERP feed, resource, and calendar imports. Data Details shows the account ID, with older and shared-token batches marked unknown. Migration `0019_import_actor`, 26 backend tests, Ruff, frontend lint, and the production build passed.

- ERP orders can specify future transfers between plants. FIFO, CP-SAT, and large-workload dispatch reserve the transit time and use qualified resources at the destination. Work order details show the plan. Migration `0018_stage_transfers` preserves existing orders and adds transfer data to new replay snapshots. Targeted routing, qualification, and import tests passed with frontend lint, build, and 83 frontend tests.

- Large schedules score three deterministic dispatch policies against the requested objective and record the winning policy and score. All 12 scheduling stress tests and Ruff passed, including a 1,000-order workload and a 300-order case where changing the objective changes the selected schedule.

- ERP imports can split a new queued order into capacity-bound lots when the CSV row opts in. Preview reports the number of lots, and work-order search exposes the shared source order. Repeat imports preserve the lot state. Schedule metrics count each lot as a work order. Migration `0017_erp_split_lots` adds the source reference. Twenty-six backend checks and the frontend lint and production build passed.

- Factory imports accept site-defined alloy and furnace recipe IDs. An ERP row for a new sintered SKU checks the recipe against the plant's furnace qualifications. Existing code spellings and default recipes carry forward. Sixteen factory import tests and Ruff passed. Sintering uses the furnace batch model.

- A separate planner gateway entry point routes each approved factory hostname to its own private API and database. Each workspace has its own accounts, roles and API token. Twelve gateway tests passed. In a separate local smoke test, one real API returned its 150 work orders, the other returned zero, and each rejected the other site's account. See the [workspace configuration](../../docs/PLANNER_WEB_ACCESS.md#multiple-customer-workspaces).

- Administrators can preview and import a configured ERP HTTPS CSV feed from the trusted API. The feed uses a separate read-only bearer credential and the same row rules, history and freshness watermark as CSV uploads. The plant ERP must supply a matching endpoint, credential and export timestamp. The integration check uses a simulated ERP endpoint.

- New saved scenarios replay against the original factory inputs, planning time and solve budget even after an import changes live data. Older scenarios replay against the current inputs. Saved detail labels show which source will be used. Reopen a saved schedule to see the exact stored result. Migration `0016_factory_snapshots` adds the input store. The API, migration, provenance and frontend checks passed.

- The trusted API accepts separate administrator bearer credentials through `INDOFLOW_ADMIN_USERS_FILE`. Schedule archive, restore and on-demand retention events record the verified operator ID. Automatic retention records a system actor. Shared credentials remain available for the transition. The named accounts, retention, history and startup tests passed.

- The API can archive schedule history automatically using an approved age and interval. The job runs at startup and in bounded batches. It protects the newest active version for each mode and records each archive in lifecycle history. Seven focused retention tests and Ruff passed. The site owner still needs to approve the age and cadence before the job is enabled.

- Production mode blocks demo resets from both the API and the seed command, including when the legacy override is present. All 95 backend tests and Ruff passed. An isolated PostgreSQL 16.16 production-mode check confirmed that both reset paths refused the request and preserved the schedule and audit rows. Concurrent archive and restore requests each recorded one transition.

- Administrators can read archive and restore history through `/api/admin/schedule-lifecycle`. Each change records its source and UTC time. Retention changes also record the applied cutoff. History starts with migration `0014_schedule_lifecycle`. The shared administrator credential does not identify individual operators. All 93 backend tests and Ruff passed. A PostgreSQL 16.16 recovery drill restored the audit row and all 11 application tables exactly.

- The factory gateway supports read-only reviewer accounts alongside planners. Reviewers can inspect and download saved schedules. The gateway denies reviewer writes and the app disables editing controls. Verified with 93 backend tests, 83 frontend tests, Ruff, frontend lint, the production build, and a local HTTPS Edge check with separate accounts and synthetic records. Verify the approved accounts through the factory's ingress before release.

- Administrators can preview and archive schedule history in batches using an explicit UTC cutoff. The newest active schedule in each mode is protected. Archived runs keep their operations and can be restored individually. All 91 backend tests and Ruff passed. An isolated PostgreSQL production-mode check verified that concurrent applies archive each candidate only once. The site owner still needs to approve the cutoff and review cadence.

- Planners can search all work orders by part of an order number or SKU from **Data details**. The list reports the total number of matches across pages. Clearing the search restores the full list. Verified with 90 backend tests, 82 frontend tests, Ruff, frontend lint, a production build, and isolated Edge checks with synthetic records and 100 published textile orders. See the [public browser check](PUBLIC_DATA_VALIDATION.md#populated-browser-check-with-public-orders).

- Planners can select a machine under **Data details** and review its measured resource utilization, the imported UTC coverage, scheduled and observed hours, and the reported calendar and data source. Administrators send matching historical calendar and activity windows and attest complete telemetry coverage. Verified with 89 backend tests, 82 frontend tests, Ruff, frontend lint, a production build, and a populated Edge run against the real API with synthetic records. A public CNC trace independently verified the calculation of observed runtime. Confirm the telemetry coverage and calendar against plant records before accepting utilization figures. See the [public runtime check](PUBLIC_DATA_VALIDATION.md#observed-machine-runtime).

- Work-order details now show completed stage queue visits with observed entry and exit times, elapsed duration, and import provenance. Administrators import visits through the API. Repeated imports preserve the original rows, and conflicting imports fail as a batch. The current queue observation remains available separately. Verified with 79 backend tests, 82 frontend tests, Ruff, frontend lint, a production build, and an isolated Edge run against the real API with synthetic data.

- Timeline filter lists with more than 50 resources or work orders support search by name or ID. Each list shows up to 50 matches and keeps the active choice available. All 82 frontend tests, lint and the production build passed. The public Edge benchmark checked search, keyboard focus, selection and reset at four viewport sizes with 6,046 intervals. The populated real-API browser check exercised search and reset with 100 public work orders. See the [benchmark results](PUBLIC_DATA_VALIDATION.md#browser-measurement).
- Planners can pin a saved furnace cycle by selecting one of its members. All members select and clear together and keep their furnace, start and end in the proposed run. A freeze preserves complete cycles that start before the cutoff. Each member counts toward the applicable operation cap. Pins require the current input snapshot.
- Verified batch selection, removal, preservation, and freeze in Edge on an isolated database. All 76 backend and 81 frontend tests passed, along with lint and the frontend production build.
- The optimizer keeps the selected operation open when it moves to a different machine or time in the comparison schedule. It clears details if the operation disappears or the match is ambiguous. Closing details restores focus to the operation in the current schedule. Lint, the production build, all 81 frontend tests, and the synthetic and public textile Edge checks passed.
- Scenario Lab supports multiple machine outages and work order changes in one run or saved scenario. Planners can mix full and timed outages, rush orders, and manual quantity, due date, or priority changes. The input limit is 50 rows per section. The lab flags duplicates and shows which row needs attention. Lint, the production build, 79 frontend tests and the synthetic and public textile Edge flows passed. The public phone scan verified equivalent timeline targets and had zero unresolved axe violations. Solid-color text measurements covered all 803 flagged contrast targets in the combined view and passed at 5.33:1 or higher.

- The PostgreSQL 18.6 recovery check upgraded a populated legacy database to `0013_resource_utilization` and verified an exact restore of all ten application tables and the schema revision, including completed queue visits and utilization evidence. See the [recovery check](../../docs/POSTGRES_RECOVERY_CHECK.md).

- Planners can freeze all operations that start before a cutoff in a saved schedule on the current input snapshot. The optimizer preserves the machine, start and end for up to 1,000 operations and records the cutoff and source on the saved run.

- Administrators can preview ERP CSV imports with the same validation and row outcomes as a live import. The preview leaves factory data and import history intact. Both endpoints enforce the same file and row limits. All 74 backend tests and Ruff passed.

- ERP cancellation updates retain the work-order record and remove it from active WIP, queue, FIFO, optimization and scenario inputs. Omitted status retains the current order state. All 73 backend tests and Ruff passed.

- Timeline operation details and saved schedule operations show local start and end dates when the run records the resource's calendar time zone. The UTC planning clock remains available. All 72 backend and 78 frontend tests, lint, production build, and the populated Edge check passed.

- Administrators can review archived schedules through a read-only retention report. The report takes an inclusive cutoff with a timezone offset and returns paged archive records. All 72 backend tests passed, including authorization, pagination, cutoff boundaries and preservation of saved runs.

- The planner import view shows batch IDs and counts. Administrators can page through detailed error rows by batch ID. Filter and page controls are available in the freshness API. The real-API Edge check verified the planner response and UI with one rejected fixture row. All 71 backend tests, 77 frontend tests, Ruff, frontend lint and the production build passed.

- Work-order details show the imported current-stage queue entry in UTC or indicate when it is unavailable. The ERP importer validates timestamp offsets and keeps the observation tied to the reported stage. Verified with 70 backend tests, 77 frontend tests, Ruff, frontend lint and build, and an isolated populated Edge check.

- The Optimizer, Scenario Lab and Saved Schedule details show the UTC planning origin and calendar coverage end when a run records them. The populated Edge check verified the same dates in all three views. All 77 frontend tests, lint and the production build passed.

- Administrators can install recurring calendars with a common planning clock. Optimization and scenarios reject schedule pairs that run past calendar coverage. Saved runs record the UTC planning origin and coverage end. A factory-published plan must match a saved run's recorded origin. The admin API requires source due dates and other relative hours to use the same origin. All 69 backend tests passed, including coverage enforcement, import retries and migration from existing history. See [recurring calendar import](../../README.md#install-recurring-shift-calendars).

- Administrators can preview weekly working shifts, overnight work and dated closures on the planning clock before a calendar import. The API returns UTC coverage and blackout windows without changing stored calendars. All 68 backend tests passed, including spring and fall clock transitions and the read-only API contract.

- Administrators can archive and restore individual saved schedules through the API. Planners can switch between active and archived history, and archived schedules retain their links, comparisons, and CSV downloads. The migration preserves existing history. Verified with 64 backend tests, 77 frontend tests, lint, build, and an isolated Edge check against the real API with temporary synthetic data.


- Planners can replay a saved named scenario with its saved objective and adjustments on the current factory snapshot. Scenario Lab reports whether the input fingerprint changed and links to the saved source. Replay leaves schedule history intact. Verified with 61 backend tests, 77 frontend tests, lint, build, and an Edge replay against the real API and temporary synthetic data.

- Scenario Lab saves named scenarios with a paired reference. Planners can reopen saved results from history or share a link within the planner workspace. An exact rerun requires the original factory inputs. The [API contract](API_CONTRACT_AND_METRICS.md) covers save and retry behavior. Verified with 60 backend tests, 77 frontend tests, lint, and the production-build Edge check with temporary synthetic data.

- Scenario Lab can change the quantity, due hour, or priority of an individual active work order. The reference run retains the original inputs, and the result shows the applied values and due-hour change. Verified with 59 backend tests, 77 frontend tests, and a populated Edge run against the real API with temporary synthetic data.
- Scenario Lab can simulate a timed outage on an active machine in 15-minute steps. The modified run respects the outage, existing machine calendar, and resource locks. The reference run uses the original snapshot. Verified with 58 backend tests, 77 frontend tests, and a production build exercised in Edge against the API and temporary synthetic data.
- Optimize and Scenario Lab offer three solver objectives. Run details and saved history show the objective weights, CP-SAT score and best bound, and the relative gap when the solver produced a schedule. Scenario reference and modified runs use the same objective. The populated Edge check passed with an alternate objective, along with 58 backend and 77 frontend tests.

- A planner can select a saved run as the comparison reference and download a run’s operations as CSV. The comparison shows order and stage coverage across both runs. It reports completion differences for matching stages on the same verified snapshot and time origin. Older runs can still be downloaded. The populated Edge check passed for selecting two versions and downloading the selected run’s CSV.

- The saved schedule panel can compare a proposed IndoFlow run with an imported factory-published plan for the same input fingerprint. The comparison shows the source revision, time origin, order coverage, and completion differences. Administrators import plans through the API. The populated Edge check passed against a temporary synthetic dataset, along with 55 backend tests and 77 frontend tests. Production acceptance needs a factory-published plan with a known model hour-zero timestamp. See the [API contract](API_CONTRACT_AND_METRICS.md#factory-published-plan-comparison).

- The populated Edge check passed against the real local API and 100 public textile orders in a temporary SQLite database. FIFO, the proposed schedule, the outage and reset each covered all orders. Reset restored the proposed timeline. Edge exposed the scenario error and the completion message after a successful retry. The timeline filters now expose a named group. The follow-up contrast check passed for all 944 nodes that axe flagged across the optimizer and outage views. See the [data mapping, verification and limits](PUBLIC_DATA_VALIDATION.md#populated-browser-check-with-public-orders).

- The [founder walkthrough](../../docs/CEO_DEMO.md#five-minute-practice-with-public-orders) now includes a public-data practice session in a temporary workspace. The [published MIM evidence](PUBLIC_DATA_VALIDATION.md#published-mim-process-evidence) supports planner review of debinding and sintering routes and furnace reservations. Approved plant browser and Narrator checks, and the presenter rehearsal, remain open.

- The populated Flow Board accessibility scan found that the stage Help buttons omitted their visible label from their accessible names. The buttons now expose names such as “Help for Molding.” The populated board scan, seven stage-flow tests and frontend lint passed.

- A production-mode test on isolated PostgreSQL 16.16 processed 600 synthetic orders. Two concurrent requests with the same retry key returned identical results and saved one comparison. With 2,096 operations per plan, the optimizer reported heuristic fallback. The outage avoided the disabled machine and clearing the inputs restored the optimized timeline. The comparison response was 1.36 MB before HTTP compression. See [results and reproduction steps](FRONTEND_AUDIT.md#loaded-scheduling-check).

- Added a same-origin planner gateway with named HTTPS access and server-side API credentials. The board now shows the dataset reported by the backend, import freshness, work orders, saved operations and metric definitions. The optimizer and scenario lab report the solver used. Edge passed a local production-mode run against PostgreSQL 16.16 with a temporary named user, including the authentication challenge, dataset reads, schedule comparison, history, metrics and denied seed access. The synthetic browser flow also passed comparison, keyboard timeline controls, outage and reset. The unseeded Edge review passed 21 axe scans after fixing tablet overflow. See the [access configuration](../../docs/PLANNER_WEB_ACCESS.md) and [acceptance checklist](UI_ACCEPTANCE_CHECKLIST.md).

- Added bounded imports for orders, resources and calendars with audit counts, source timestamps and stale-batch rejection. Schedule generation now has load limits and safe retry keys, and stores the input fingerprint, metrics version, and method and result for each saved run. Added protected factory metadata, work-order details and schedule history. The backend passed 54 tests and Ruff. The populated PostgreSQL upgrade and restore check compared all seven application tables. See the [API contract](API_CONTRACT_AND_METRICS.md) and the [PostgreSQL recovery check](../../docs/POSTGRES_RECOVERY_CHECK.md).

- API responses carry a generated request ID. The application request log records the route template, HTTP status and elapsed time. Production startup rejects identical API and administrator tokens. Two new regression tests passed. The published manufacturing ERP archive was downloaded again and its SHA-256 matched the local copy. The public timeline check passed across 6,046 intervals and 87 rows.

- Integrated the scheduling backend from `d9ae616` into the frontend branch. The integration baseline passed all 30 backend and 75 frontend tests. This gives both applications one revision for the remaining production checks.

- Factory board and catalog reads bypass the browser cache and share a 20-second limit. A failed read retains the last successful snapshot and re-enables Refresh. The built app passed an Edge check against backend `d9ae616` in production mode with an empty PostgreSQL 16.16 database and a temporary local API relay. Migrations, access controls, the production seed guard, a stalled catalog request and recovery passed. The approved user access policy and a representative load test are still required. See the [production review](FRONTEND_AUDIT.md#production-review).
- The public Gantt checks covered 6,046 observed intervals across 87 rows after adding a published manufacturing ERP log. Edge reached the last page and verified zoom, resource filtering, filter reset and missing due-date status at desktop, laptop, tablet and phone widths. Median initial render was 86 to 99 ms, with a maximum of 234 ms. These checks use the Gantt component with local records. See [sources, timings and reproduction steps](PUBLIC_DATA_VALIDATION.md).
- Completed the source audit of shared spacing, corner radii, typography and colors. The spacing and corner variables resolve to the previous values across all five stylesheets. Strict TypeScript is explicit in the app and Vite configs. All 75 frontend tests, lint, the production build and all 30 upstream backend tests passed. The unseeded Edge review found zero violations in 21 axe scans.
- Three acceptance checks remain open. Use the approved snapshot and active resource ID to run the populated comparison, outage and reset checks and review the populated screens with Narrator. The presenter must rehearse the populated five-minute walkthrough. See the [acceptance checklist](UI_ACCEPTANCE_CHECKLIST.md).

### Earlier verification

- The frontend uses the API data label until it confirms a seed and loads the catalog. The demo label stays when refresh returns the same catalog, and clears when the catalog changes or the page reloads. Persistent provenance still requires an API field. The historical browser runner rejects screenshot paths inside the frontend and backend checkouts. All 74 frontend tests, lint, the production build and the unseeded Edge checks passed. The public Gantt regression also passed on 1,512 observed intervals.
- The Edge acceptance runner defaults to an unseeded API. It can copy an approved historical SQLite file into a temporary database for the populated comparison, outage and reset workflows, and optionally scan those views with axe. Populated scan output includes rule IDs and counts only. The unseeded path passed on desktop, tablet and phone. A separate check verified that the copy includes committed WAL changes and leaves the source files intact. The populated path awaits approved records. See the [historical validation command](PUBLIC_DATA_VALIDATION.md#verify-an-approved-historical-snapshot).
- Windows Narrator in Edge read the three screen headings, refresh progress and gateway recovery message against the isolated, unseeded API. The shared API client now gives recovery steps for HTTP 502, 503 and 504 when the proxy gives no error detail. All 74 frontend tests, lint and the production build passed. The populated screen-reader checks still need approved historical data. See the [Narrator results](FRONTEND_AUDIT.md#manual-screen-reader-check).
- axe-core 4.14.1 reported zero violations across 21 unseeded Edge states at desktop, tablet and phone sizes against backend `d9ae616`. Edge's accessibility tree exposed loading, refresh and retained-data messages as polite live regions, and the connection error as an assertive alert. Headed Edge honored the native Windows reduced-motion setting at all three sizes. The alert dismiss icon keeps its accessible button name and keyboard focus returns to Refresh. See the [phone connection error](screenshots/unseeded-api-error-phone.png) and [scan instructions](FRONTEND_AUDIT.md#reproduce-the-unseeded-accessibility-scan).
- A 300-second Edge rehearsal followed the unseeded narration in [CEO_DEMO.md](../../docs/CEO_DEMO.md). Windows text-to-speech rendered a matching audio track. The board, optimizer and scenario lab loaded at their planned times against the GET-only API. The populated rehearsal and the presenter's spoken run still require approved records.
- The unseeded Edge smoke confirms main landmarks, named navigation destinations and readable hover states. All 600 solid-background text samples met 4.5:1. Nine hover samples met 6.09:1. Review instructions now use an isolated database and disable demo seeding.
- Compact and secondary typography, spacing and corner radii now share the existing design scale across the app and timeline. All 71 frontend tests, the production build and lint passed. Edge forced-colors emulation confirmed visible keyboard focus, navigation, onboarding and disabled run actions across desktop, tablet and phone against the unseeded API.

- On 2026-11-27, Google Dataset Search and source searches led to published bottling, CNC and textile records. The shared Gantt layout passed checks on 1,512 observed intervals. The textile scheduling input was checked separately. See [public data validation](PUBLIC_DATA_VALIDATION.md) for the sources, checksums and field limits.
- Phone users can see when API data is loading, refreshing, or stale. Edge checks passed at 1440 × 900, 768 × 1024 and 390 × 844 against an isolated, unseeded API. Checks cover each empty screen, the 44 px refresh target, keyboard focus, retained data during refresh and after failure, and recovery after an initial connection failure. The lowest contrast ratio among 591 solid-background text samples was 4.69:1. See the [desktop board](screenshots/unseeded-board-desktop.png), [tablet optimizer](screenshots/unseeded-optimizer-tablet.png) and [phone scenario lab](screenshots/unseeded-scenario-phone.png).
- The Gantt clears stale operation details while preserving focus for an unchanged selection. All 71 frontend tests passed. The production build and lint passed with zero warnings.
- Populated factory checks require an approved historical metal injection molding dataset with orders, routes, resources and calendars. Public bottling and CNC records are used for timeline geometry validation. API ingestion or optimizer results based on these files would require unsupported field mappings.

- Scenario validation alerts summarize errors shown beside fields and keep other API messages without exposing field paths. Tests cover mapped, unmapped and late responses. The synthetic 390 px Edge validation flow passed and the updated screenshot was visually reviewed. All 71 frontend tests, build and lint passed; lint retains the existing Gantt effect warning.

- Scenario API validation errors now have visible field messages and error borders, with the existing focus treatment retained. Synthetic Edge checks at 1280 x 800 and 390 x 844 verified invalid controls, text contrast and clearing errors after edits; the mobile screenshot is `screenshots/scenario-validation-errors.png`. All 70 frontend tests, build and lint passed; lint retains the existing Gantt effect warning. This is not a full accessibility audit.

- The flow board and Gantt now share the five-stage MIM configuration in `src/stages.ts`, including the optional CNC label. Stage colors and the route note still assume the current five-stage contract; changing the contract needs a coordinated UI and backend review. All 70 tests, build, lint and the synthetic Edge walkthrough passed; lint retains the existing Gantt effect warning.
- When the API is unavailable, navigation now identifies the selected optimizer or scenario screen, explains what it needs, and moves focus to the destination heading. Edge checks covered both destinations at 390, 768 and 1280 px without document overflow; the 390 px scenario screenshot was visually reviewed. See `screenshots/offline-scenario-390.png`. All 70 frontend tests, build and lint passed; lint retains the existing Gantt effect warning.
- Branch: `feat/frontend-experience`.
- Scope: React frontend and frontend documentation only. No backend logic was changed. The feature branch is pushed to origin.
- The frontend has a clear Flow Board, Schedule Optimizer, and Scenario Lab, with synthetic/demo and read-only messaging.
- Scenario controls submit only supported API inputs. The result view reports API values and compares them with the reference metrics returned by the same scenario request; it does not present modeled deltas as realized savings.
- The Gantt view shows returned operations with proportional durations, resource labels, baseline/optimized selection, and operation details.
- Seed controls require API readiness and user confirmation. The README uses a dedicated `indoflow-demo.db` SQLite database.
- `DESIGN.md` records the design workflow and the use of focused patterns from Taste, Unslop, UI UX Pro Max, Awesome Design MD, and Ant Design references. Ant Design itself was not added as a dependency.

## Verification completed

- The synthetic contrast script now checks hover text on four key board, optimizer, and scenario controls. Edge runs at 1280 and 390 px found no supported solid-color text failures in the sampled states. This does not cover all controls or non-text contrast.

- When a selected Gantt list item is removed by pagination or hidden by collapsing the list, closing its details now returns focus to the list summary. `scripts/gantt_list_focus.py` checked both paths with synthetic data in Edge at 390 px. The 14 Gantt tests and lint passed after the collapsed-list fix; lint retains the existing Gantt effect warning. Before that fix, all 68 frontend tests and the build passed.

- The synthetic contrast check now also covers stage help, scenario failure, and the retained scenario-result notice at 1280 and 390 px. No supported solid-color text pairs failed; this is not a complete contrast or screen-reader audit.

- The scenario impact table keeps work-order identifiers visible during horizontal scrolling. The synthetic Edge walkthrough checks the row header at the right edge at 1280 and 390 px; both screenshots were visually reviewed. All 67 frontend tests, build, and lint passed, with the existing Gantt effect warning.

- Scenario due-date impact now shows the API's delay change as well as completion change. A component regression covers a changed due date and delay with unchanged completion; 67 frontend tests, build, and lint passed. Lint retains the existing Gantt effect warning. The synthetic Edge walkthrough checked the rendered values and keyboard scrolling at 1280 and 390 px; the right edge was visually reviewed in `screenshots/scenario-impact-1280.png` and `screenshots/scenario-impact-390.png`.

- Furnace batch fill comparison values now use percent, while the change uses percentage points. A component regression checks 72%, 77%, and +5 pp; the synthetic Edge walkthrough checks the rendered card. All 67 frontend tests, the production build, and lint passed; lint retains the existing Gantt effect warning.

- Scenario Lab selectors now fill a minimum 44 px touch height. The synthetic Edge mobile check verifies both selectors and keyboard clearance in normal and forced colors; the production build passed.

- The board labels `total_wip_orders` as open work orders and states that quality holds are included, matching the API definition. The contrast script now compares full-precision ratios to the threshold; synthetic initial and empty-state checks at 1280 × 800 and 390 × 844 found no supported solid-color failures. The full frontend suite passed 67 tests and the production build passed. Other contrast states and assistive-technology checks remain open.

- Mobile keyboard focus could be hidden behind the fixed bottom navigation. Mobile scroll padding now keeps focused controls clear. `scripts/mobile_focus_visibility.py` passed at 390×844 for optimizer and scenario timeline controls in normal and forced colors; removing the padding reproduced the failure. Lint passed with the existing Gantt effect warning. This does not replace a full assistive-technology review.

- Throughput captions now use both reported horizons. When a horizon is missing or differs, the UI withholds the change and optimizer comparison bar. Scenario copy describes modeled quantities. Component checks cover matching and differing horizons; the synthetic Edge walkthrough passed before the final bar-only adjustment. Frontend tests: 63 passed; build passed; lint passed with the existing Gantt effect warning.

- The optimizer now describes an empty late-order explanation list without claiming that no orders are late. Its count is labeled as explanations. A fixture with one late order and no explanations passed the component and Edge browser checks. The frontend suite passed 63 tests, build passed, and lint passed with the existing Gantt effect warning.

- The timeline renders at most 100 operations per page. Its count and time axis cover the full filtered schedule, and a notice warns that overlaps may occur on other pages. Page changes clear the selected detail and preserve usable navigation focus. Tests cover 1,200 operations, filtering and shrinking data. Synthetic Edge checks covered 120 operations and the last page at 1280 and 390 px; see `screenshots/gantt-pages-mobile.png`. The full suite passed 61 tests, the build passed, and lint passed with one Gantt effect warning. Screen-reader speech and a founder rehearsal remain open.

- A missing or null WIP age now displays as unavailable without an hours suffix; zero remains a valid measured value. The board response types match the validator's optional fields. A component test and synthetic Edge checks at 390 and 1280 px cover the missing-age state. Frontend tests: 57 passed; build passed; lint passed with the existing Gantt effect warning.
- Gantt selection remains visible when the same operation is supplied as a cloned object. If the selected operation changes or disappears, the selection is cleared and a status message explains why; focus returns to Stage only when it was inside the removed details. Component tests cover both focus paths. The API has no stable operation ID, so selection continuity across changed data is not available. A synthetic Edge component check also verified focus return and the status message when the operation disappears.
- Added the missing screen-reader-only utility used by existing labels and the new status message. The synthetic Edge walkthrough passed, and the refreshed 320 px board and mobile Gantt screenshots were inspected. Screen-reader speech still needs a manual review.
- The error, empty and loading state colors were reviewed in source; sampled normal text meets 4.5:1 and sampled select and machine icons meet 3:1. This is not a full rendered-state contrast audit.

- Headings and metric values use the documented sans font stack. The synthetic Edge walkthrough passed after the font change. The 320 px board and mobile Gantt captures were inspected, and a singular timeline count label was corrected and tested.
- A failed optimization or scenario rerun now leaves a persistent notice beside the last successful result, even after the error is dismissed. A successful rerun clears the notice. Component tests and the synthetic Edge browser flow cover both recovery paths.
- A failed refresh now changes the header status to identify the previous snapshot; a successful retry clears it. The empty Scenario Lab now links back to Flow Board and moves focus to its heading. Component tests and the synthetic Edge flow passed, including failure/recovery and empty-state navigation at 390 and 1280 px.
- Scenario late-order explanations now stay in a bounded, keyboard-focusable scroll area. An Edge fixture with 30 synthetic explanations verified keyboard access to the final item at 390 px; `screenshots/scenario-late-list-mobile.png` shows the reviewed result.
- Network failures now explain that the API connection failed, while request cancellation is preserved. Synthetic Edge checks covered loading and offline states at 1440, 1280 and 390 px, including retry focus; actual screen-reader speech remains unverified.
- Workspace navigation now moves focus to the destination heading, including repeated activation. A component regression and `scripts/keyboard_acceptance.py` passed with synthetic fixtures in headless Edge at 1280 × 800. When the board cannot be loaded, its content heading is unavailable; screen-reader review remains open.
- The scenario accent, repeated 8 px and 12 px gaps and padding, and 8–12 px radii use shared tokens with their original values.
- Optimization now announces progress and completion on every run through a persistent status region; failures use the existing alert. The API error dismiss control has 4.94:1 text contrast against its banner. Synthetic component tests and the Edge fixture flow cover these changes; actual screen-reader speech remains unverified.

- Frontend unit tests: `npm test -- --run` — 52 tests passed across six files.
- Production build: `npm run build` — passed.
- Lint and formatting: `npm run lint` — passed.
- `git diff --check` — passed.
- Backend regression suite: `.venv\Scripts\python.exe -m pytest -q` — 23 passed. `.venv\Scripts\python.exe -m ruff check .` — passed. Backend source was not changed. Global Python 3.13 lacks `aiosqlite`; use the repository `.venv` (Python 3.12).
- Local API health returned `ready`. The read-only Flow Board response and rendered UI showed 150 synthetic work orders, a 31.53h average WIP age, stage queues 56/25/26/24/19, and two API-returned alerts. The startup command used `DATABASE_URL=sqlite+aiosqlite:///./indoflow-demo.db`, `APP_ENV=development`, and refused to start if that DB file already existed. That demo database was read only during this review. The isolated browser smoke confirmed seeding in its temporary database.
- Local browser review exercised the Flow Board with 150 synthetic work orders, the optimizer with 524 returned operations, and a CNC-1 downtime scenario. The Flow Board was visually reviewed at 1920×1080, 1280×800, 768×1024, and 390×844; screenshots are `screenshots/flow-desktop-1920.png`, `flow-laptop-1280.png`, `flow-tablet-768.png`, and `flow-mobile-390.png`. At all four CSS viewport widths the document had no horizontal overflow; tablet and phone client widths are 753 px and 375 px after the vertical scrollbar. Dense Gantt content stays in its own scroll region. Browser review also covered the optimizer and Scenario Lab; the scenario request completed after about 20 seconds in this local run, which should be reviewed with the backend owner.
- A keyboard-only Edge walkthrough exercised onboarding, seed confirmation, optimization, timeline scrolling and details, scenario inputs and submission. Scenario input labels and linked help resolved in the browser. Sampled text on the fixture board, optimizer and scenario results met 4.5:1 at 1440 px.

- Compatibility smoke used the backend at `origin/main` commit `d9ae616` in an isolated worktree with a temporary SQLite database. Empty onboarding rendered, and confirmed seed (150 orders), optimization, and a CNC-1 outage simulation each returned HTTP 200 and rendered. The smoke used the working frontend checkout. Alert classification was corrected and tested separately after that run.

## Final implementation update

- Corrected the timeline to describe hours from the model planning origin. Gantt details now show duration, batch or no batch, and modeled-operation provenance, including in the accessible description. Starting optimization moves focus to its heading so focus is not lost when the initiating control is disabled or removed. Component tests and the synthetic Edge browser flow passed; screen-reader speech remains unverified.

- Reworked the stage flow, planning hierarchy, and responsive schedule layout. The Gantt keeps the timeline and resource labels together, with keyboard selection, focus restoration, filters, zoom, and a text view of returned operation details. Queue and late-order actions connect the board, timeline, and Scenario Lab. A component test inspects the last operation in a schedule of 1,200 operations on one resource.
- Classified board alerts by message content, with distinct labels for stage queues and modeled busy-hours signals and a general label for other alerts (`fe3ad6b`).
- Added shared typed API response definitions in `src/types.ts` and hardened the Flow Board, optimizer, and scenario interactions around supported response data.
- Expanded regression tests for empty-database onboarding, seed confirmation, demand bounds, disabled empty scenarios, dense/long-horizon Gantt operations, operation details and Escape focus restoration, submitted scenario snapshots, Pydantic error arrays, and unavailable metric formatting.
- At 1280×800 in Edge with synthetic fixtures, the refresh notices were rendered and inspected on both model result screens; mixed pointer and focus use of stage help was also checked. Screenshots are `C:/IndoFlow/stale-optimizer-review.png` and `C:/IndoFlow/stale-scenario-review.png`.
- Scenario field errors clear when their values change; late validation errors do not attach to edited values. A successful board refresh marks earlier model results for rerun, including when refresh overlaps a model request. Stage help remains available across mixed pointer and keyboard use.
- Refresh now announces its progress while retaining the prior snapshot. Secondary text contrast was improved in several empty and result states, the scenario border uses the shared token, and unavailable controls no longer show a wait cursor. A headless Edge check at 1280×800 with a delayed synthetic response confirmed the refresh status and the empty-board disabled cursor.
- Gantt operation details now also open on hover, without moving focus or replacing an activated selection. Escape and timeline scrolling dismiss the hover card. Select and secondary-button borders use a darker control token; sampled borders measured 3.91:1 against white.
- Hover details now close when the pointer leaves the operation and its card, while remaining available when the pointer moves between them. A fixture browser flow checked those transitions, Escape, zoom, and scroll dismissal. Stage help now uses the shared keyboard focus ring, scenario onboarding guidance uses 14 px text, and disabled Gantt controls use the shared unavailable cursor.
- Model responses no longer change the current page after a user navigates away; results remain available on their respective screens. Stage help can be dismissed and reopened by keyboard, and a focused late Gantt operation retains its dashed status marker alongside a focus ring. Unit tests and an Edge fixture flow cover these behaviors.
- Stage help remains open on the first touch and toggles on later taps. A touch-enabled Edge fixture flow checked opening, closing, and reopening at 390 × 844. A separate computed text-contrast sample found no definite failures on populated, empty, unavailable, validation-error, and optimization-error screens at 1280 × 800; it did not cover all control, focus, or assistive-technology states.
- Successful board, catalog, optimization, and scenario responses now receive structural validation before use. Invalid data or JSON reports a recoverable error; a malformed refresh preserves the previous snapshot. Missing metrics remain unavailable rather than becoming zero.
- Scenario results distinguish API-returned inputs from submitted inputs, with names and IDs where known and ID fallback for unknown entries. A regression test covers a response that differs from the request.
- Focusing a Gantt operation scrolls it clear of the sticky resource label. `python scripts/gantt_focus_check.py` passed with Edge at 390 × 844 after horizontal scrolling, including selection and Escape. The shared focus color measured at least 4.34:1 against sampled backgrounds; this is not a full focus audit.
- Reused shared color tokens for matching surface, divider and positive-status values.
- The flow board's View schedule action now opens the optimizer without starting a solver run. The empty board visibly explains when demo seeding is disabled, and disabled secondary buttons no longer change on hover. Fixture browser and unit tests cover the navigation and seeding message.
- Board shortcuts now move focus to the destination heading. Selecting a Gantt operation moves focus to the named details region, whose description includes the operation fields; Escape or Clear selection returns focus to the control used to open it. Automated checks cannot establish screen-reader announcement quality.
- The timeline offers a paginated operation list with text labels and 44 px minimum-height controls. It follows the timeline filters and provides a practical target for short bars without changing timeline geometry. Component tests cover pagination, filtering and focus return; the fixture browser flow checks selection at phone width.
- A skip control moves keyboard focus past all timeline operations. The 1,200-operation component test and an Edge fixture flow check focus movement; the mobile list screenshot includes the new control.
- Scenario runs announce progress and successful completion in a persistent status region. Tests cover repeat runs and failure feedback; an Edge fixture checks the completion message in the rendered app. Screen-reader speech still needs manual review.
- Named Gantt stage surface and text tokens reuse the existing colors.
- A desktop Edge sample of the scenario due-date table measured 5.33:1 for its caption and 16.51:1 for its text against white. This does not establish full-app contrast compliance.
- Extended shared tokens to stage and Gantt labels, tracks and subtle dividers while preserving their color values.
- Updated the UI acceptance ledger, implementation audit, backend request list, and founder demo copy to match observed behavior and remaining verification limits.

## Original frontend Git record

- Feature branch: `feat/frontend-experience`.
- Branch base: `6bd4c7e80dff7a2449a71f67fdc2ab290b239e34` (`main` at task setup); the design and browser verification continuation started from `6cce593`.
- Frontend implementation commit: `d2a9ace74bbd3f942a3a66a940069c371d6ef429`.
- The production-readiness work that followed includes frontend and backend changes on `feat/frontend-experience`. Use `git status --short --branch` and `git log -1` for the current working-tree status and commit.

## Local run commands (PowerShell)

From the repository root, use one terminal for the API:

```powershell
$env:DATABASE_URL = "sqlite+aiosqlite:///./indoflow-review.db"
$env:APP_ENV = "development"
.\.venv\Scripts\python.exe -m uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

Use a second terminal for the frontend:

```powershell
cd frontend
$env:VITE_ENABLE_DEMO_SEED = "false"
npm.cmd ci
npm.cmd run dev -- --host 127.0.0.1
```

Open the Vite URL, usually `http://127.0.0.1:5173`. A new review database opens on the empty Flow board. For the required populated review, use an isolated database prepared by the backend owner from approved records. See [backend requests](BACKEND_REQUESTS.md).

## Repeatable browser verification

From the repository root, `python frontend/scripts/fixture_checks.py --screenshots <outside repo>` runs all seven fixture checks and starts its own Vite server. Add names, such as `gantt_focus_check`, to run only those.

From `frontend`, with Vite running at `127.0.0.1:5173`, run `python scripts/browser_flow.py`. The script uses Microsoft Edge, Python Playwright, and synthetic API fixtures. It passed schedule navigation without an optimization request, optimization, Gantt hover and horizontal-scroll dismissal, keyboard details and Escape focus restoration, and scenario inputs. The automated fixture walkthrough took 1.57 seconds with reduced motion emulated; it is not a timed spoken rehearsal.

With Vite on `127.0.0.1:5187`, run `python scripts/gantt_focus_check.py` to repeat the mobile keyboard focus check.

For the keyboard navigation check, start Vite on port 5189 and run `python scripts/keyboard_acceptance.py`. Set `INDOFLOW_FRONTEND_URL` to use another local port. The script uses synthetic API fixtures and exercises navigation, a timeline selection, and Escape focus restoration.

Run `python frontend/scripts/browser_real_api.py --empty-only --screenshots "$env:TEMP\IndoFlow-review"` from the repository root. It starts its own local API and Vite processes and uses a temporary unseeded SQLite database. Install backend dependencies in the root `.venv` and Python Playwright in the outer Python environment. The script uses Microsoft Edge. Prior seeded workflow checks are recorded in the acceptance checklist.

The final responsive pass checked all three populated screens at 320, 390, 768, and 1440 px. The optimizer comparison cards stack on narrow phones, and the timeline scrolls inside its panel. All four widths fit the document without horizontal overflow.

## Screenshots

- `screenshots/baseline-board.png` records the board before the current design pass.
- `screenshots/{board,optimizer,scenario}-{desktop,tablet,mobile}.png` record all three screens at desktop, tablet and mobile sizes.
- `screenshots/gantt-list-mobile.png` shows the operation list with synthetic fixture data at 390 × 844.
- `screenshots/board-320-help.png` shows the board and enlarged stage Help controls at 320 px with synthetic fixture data.
- `screenshots/real-api-{board,optimizer,scenario}.png` document the isolated API flow.
- `screenshots/gantt-hover-desktop.png` shows the inspected hover card with synthetic fixture data at 1280×800.
- `screenshots/flow-*.png` preserve the earlier Flow Board viewport review.

## Factory acceptance and operating limits

- **Historical acceptance.** Provide an approved metal injection molding snapshot and an active outage resource ID. Use an isolated copy for the populated comparison, outage and reset, then record the screen-reader check and five-minute founder rehearsal. The public benchmark exercises a 100-order textile workload and records the populated browser and keyboard results. [Acceptance checklist](UI_ACCEPTANCE_CHECKLIST.md) · [Public-data validation](PUBLIC_DATA_VALIDATION.md)
- **Factory systems and access.** Verify approved accounts, role mapping, MFA and recovery through the factory's HTTPS entry point. Use the factory ERP, MES and collectors to verify import freshness, machine and queue events, the dispatch manifest, and execution receipts. [Access setup](../../docs/PLANNER_WEB_ACCESS.md) · [Dispatch contract](../../README.md#schedule-dispatch-and-execution-updates)
- **Planner and owner signoff.** Time a representative factory workload. Validate routes, transport capacity, calendars, furnace and quality settings, and scheduling assumptions with a plant planner. The factory owner approves the retention and expiration ages and intervals before enabling automated deletion. [Production review](FRONTEND_AUDIT.md#production-review)
- **In-progress lots.** Split and re-split apply to queued lots with no production activity. Extending this to work in progress requires the plant's rules and records for consumed quantities, material balance, operation state, and lot genealogy in ERP or MES.
- **Scheduling and replay limits.** Continuous scheduling covers qualified Debinding and Sintering lines. Transport reservations are solved against a fixed manufacturing plan. Dispatch retains finite pin and freeze limits. Reproducing a saved solve requires its captured inputs and matching solver runtime. For a legacy run without captured inputs, the saved output remains available. [Scheduling model](../../README.md#scheduling-model-notes) · [Replay contract](API_CONTRACT_AND_METRICS.md)

## Earlier follow-up

- Stage Help preserves a keyboard dismissal when the pointer enters another stage. Seven StageFlow component tests, the full 69-test frontend suite, and an Edge synthetic-fixture check at 1280 × 800 passed; lint and build passed, with the existing Gantt effect warning. This mixed pointer/keyboard case has not been checked with a screen reader.

- `scripts/contrast_states.py` measures solid text/background pairs across the populated board, optimizer and scenario results, plus selected error and detail states. Synthetic Edge runs at 1280 × 800 and 390 × 844 found no measured failures; the lowest supported ratios were 4.69:1 and 4.74:1 respectively. This does not cover every state, non-text contrast, images, or assistive technology.
- The empty Schedule optimizer explains that work orders are required and offers a link to the Flow board. Component tests verify the disabled run action and no optimization request; synthetic Edge checks covered navigation and overflow at 390 × 844 and 1280 × 844. See `screenshots/empty-optimizer-390.png` and `screenshots/empty-optimizer-1280.png`.
- Screen navigation now uses `#board`, `#optimizer`, and `#scenario`, so a direct link or reload opens the selected screen and browser Back/Forward restores it with heading focus. Unknown hashes fall back to the board. The synthetic Edge flow checked reload and browser history; all 63 frontend tests, lint, and build passed. Lint reports an existing Gantt effect warning.
- Stage Help now hides its detail region when no help is active, matching the controls' collapsed state. Component tests and the synthetic browser flow passed; screen-reader speech remains unverified.
- Timeline range calculation now handles large operation arrays without exceeding the JavaScript argument limit. A regression checks 200,000 synthetic operations; the fixture browser flow covers normal optimization and scenario timelines. Large-chart rendering speed is not verified.
- The disconnected welcome screen explains why demo loading is disabled and associates that help with the button. The isolated real-API smoke checks the disabled state and help association.

- If a refresh removes a selected scenario machine or work order, the draft retains and labels the unavailable ID, explains the problem, and blocks simulation until the selection is corrected. A component test and synthetic Edge flow cover both fields and recovery.
- A failed refresh now leaves a persistent notice that the last successfully loaded snapshot is shown, even after the detailed error is dismissed. The notice clears after a successful refresh. Component tests and the synthetic Edge flow checked failure, dismissal, and recovery; the browser flow checked phone and desktop widths.
- The board warning icon was darkened to 6.09:1 against its background. The isolated real-API smoke passed and the updated `screenshots/real-api-board.png` was inspected. This does not complete the full-state contrast review.
- Key explanatory copy on the board, optimizer and scenario screens now uses 13 px text. The 320 px board and 390 px operation list screenshots were refreshed and inspected; the fixture browser flow passed its viewport overflow checks. Other labels and states still need the full legibility review.
- Operation-list buttons now expose their expanded state and link to the selected details region, matching timeline bars. The Gantt component test covers selection and Escape; screen-reader speech still needs a manual check. The isolated real API walkthrough passed again after the navigation changes.
- See `BACKEND_REQUESTS.md` for requests and `UI_ACCEPTANCE_CHECKLIST.md` for the open acceptance items.
- Have a plant planner validate routings, order data, calendars, and model assumptions before using the results for shop-floor decisions.
- Production use requires a trusted authentication/proxy design. Keep shared API credentials on the server.
- The populated screen-reader check includes scenario field errors, optimizer outcomes and Gantt operation details. See the [manual check](FRONTEND_AUDIT.md#manual-screen-reader-check) and [founder walkthrough](../../docs/CEO_DEMO.md).
- Stage Help controls now have a 44 px minimum target. The fixture browser flow checks their dimensions and document width at 320, 390, 768, and 1440 px. Text buttons show an underline on hover; an Edge fixture check confirmed the hover and focus states. These checks do not cover every state or replace screen-reader review.

- The synthetic browser flow now checks document width on populated optimizer and scenario results at 320, 390, 768, and 1440 px, after viewport layout settles. The chart retains its intentional internal scroll.
- Gantt operation-list pagination retains keyboard focus when the first or last page disables its navigation button. Component tests and an Edge check with 51 synthetic operations passed.
- Changing or clearing Gantt filters closes stale operation details; clearing filters returns keyboard focus to Stage. Dismissing an API error returns focus to Refresh data. Component tests and the synthetic Edge walkthrough cover these flows; all 53 frontend tests, lint, and the build passed.
- Repeated surface, text, border and accent colors use shared CSS tokens with their original values. Lint, build and the synthetic Edge walkthrough passed.

- Disabled primary and secondary actions now use a muted surface with readable text instead of fading the whole control. The synthetic Edge walkthrough covered an invalid scenario and saved `screenshots/scenario-disabled-mobile.png`; the screenshot was inspected. Other disabled control types still need the full-state contrast review.
- Gantt filter and pagination buttons now share the readable disabled-control colors. The synthetic Edge walkthrough passed, and the updated `screenshots/gantt-list-mobile.png` was inspected.

- Timeline bars now include the stage in their visible label. Narrow bars expose the full stage in hover and selected details and in the operation list. The Gantt component tests and synthetic Edge flow passed; the hover screenshot was inspected. Full non-color status and contrast coverage remains open.
- Removed an unexplained green dot from Flow board navigation; it had no defined status. The synthetic Edge flow and forced-colors keyboard walkthrough passed. `scripts/contrast_states.py` measured 76 rendered text nodes in selected failure, stale-result, operation-detail and scenario states at 1280 × 800; none fell below the applicable threshold (lowest 4.94:1). This covers solid text and backgrounds only, not all states or assistive technology.

- At tablet widths from 621 to 820 px, the header keeps the demo and update status legible by hiding the redundant breadcrumb and avatar. Synthetic Edge checks covered 621, 700, 768, 820 and 821 px; the status lines fit and the document did not overflow. See `screenshots/topbar-tablet-review.png`. The fixture flow, 69 tests, lint and build passed; lint retains the existing Gantt effect warning.

- The footer messages stack at widths up to 820 px to preserve their reading order. Edge layout checks at 320, 390, 621, 768, 820 and 821 px found no page overflow; the production build passed.
