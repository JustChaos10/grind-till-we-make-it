# Frontend implementation handoff

## Pages and names (checked 2026-12-22)

The current pages are:

| Page | What is on it |
| --- | --- |
| **Flow board** | Open orders by plant and stage under **Where open orders are now**, **Needs a decision**, **Due next** |
| **Needs decision** | Holds, late risks, stopped machines and missing receipts that need a person |
| **Schedule optimizer** | FIFO reference and proposed plan, **Production timeline**, **Compare planning goals**, **Planner decision**, **Details behind this plan** |
| **Scenario lab** | Tabs **Check a delivery date** and **Plan for a disruption** |
| **Order trace** | Planned steps of one order beside the recorded shop-floor events |
| **Factory data** | Tabs **Work orders**, **Saved schedules**, **Readiness**, **Imports**, **Definitions** |
| `/admin` | Imports, quality release, release to ERP or MES, history |

Visual rules are in [DESIGN.md](../DESIGN.md). To start the synthetic demo, run `scripts/start_demo.py` from the repository root. [VIDEO_SCRIPT.md](../../docs/VIDEO_SCRIPT.md#numbers-to-expect) holds the current demo numbers.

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

- **Accessibility and provenance.** Complete the populated screen-reader and contrast review with approved records, and rehearse the populated walkthrough. The frontend demo label does not provide persistent provenance; that requires an API field. [Manual screen-reader check](FRONTEND_AUDIT.md#manual-screen-reader-check) · [Acceptance checklist](UI_ACCEPTANCE_CHECKLIST.md)
