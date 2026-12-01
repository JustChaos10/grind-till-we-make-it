# Backend requests for frontend integration

These requests support clearer and safer frontend behavior. Open items require the backend owner. Verified upstream changes list the backend revision that contains them.

## Priority 1: Explicit dataset safety metadata

Expose `dataset_type`, `dataset_id`, `is_synthetic`, `has_orders`, and `seed_safe` in a health or factory metadata response. The UI currently needs to distinguish an empty factory from a disconnected API and cannot infer that seeding is safe from order counts alone. The frontend requires the user to confirm a seed action and uses a dedicated local database for this demo.

## Priority 1: Solver provenance

Return supported provenance fields such as `solver_mode` (`CP_SAT`, `HEURISTIC`, or `FEASIBLE_FALLBACK`), `solver_status`, `solve_elapsed_ms`, and `feasible`. Return objective and optimality gap only where the solver can support them accurately. The frontend must not describe a feasible result as optimal without this evidence.

## Verified upstream: Scenario lock preservation

Backend commit `3e24543` preserves `locked_resource_id` and `locked_until_hour` in `simulate_schedule()`. At `d9ae616`, the test `test_simulation_keeps_locked_wip_and_excludes_quality_hold` passed. The frontend branch's backend snapshot predates this change. Document the remaining intentional transformations from baseline inputs in the scenario contract.

## Priority 2: Validate scenario rush orders against schedulable orders

Source review on 2026-11-20 found that `/api/schedule/simulate` checks rush-order IDs against all stored orders (`main.py`), while `/api/catalog` and the solver exclude `COMPLETED` and `QUALITY_HOLD` orders (`main.py`, `solver.py`). A direct API caller can therefore submit an existing but unschedulable order without the unknown-ID validation rejecting it. Please define and test the expected response for these IDs, and align validation with the documented scenario behavior. The normal frontend selector uses the filtered catalog. This is a source finding; the direct request has not been reproduced.

## Priority 2: Metric definitions and comparison provenance

Document or expose the formula/version for late-order count, average WIP age, throughput, and furnace batch fill. Include baseline provenance and the time origin used by the comparison. This will let the frontend explain each comparison without implying unsupported business outcomes.

Please also characterize expected latency and timeout behavior for schedule optimization and scenario simulation. One local CNC-1 downtime + rush-order simulation took about 20 seconds to return; this is a single observation, not a performance benchmark. Return solve duration/progress or a documented timeout budget where the backend can support it so the UI can communicate long-running work accurately.

## Priority 2: Stable schedule provenance and history

Return a stable run or input snapshot identifier, solver/configuration version, creation timestamp with timezone, and deterministic seed where relevant. Add saved schedule history only with clear rules for retention and selection.

## Priority 3: Richer operational evidence

If the API supports it, add paginated work-order detail, process routes, stage queue age bands, utilization denominators, and operation wait times. This evidence is needed before the UI can make stronger bottleneck or constraint claims.

## Production access boundary

The frontend uses same-origin `/api` requests. Backend `d9ae616` requires a PostgreSQL database and distinct regular and admin tokens in production. The production integration owner must set a user access policy, enforce it on a trusted server for API requests, and keep both backend tokens server-side. Verify allowed and denied access with the production database and intended users before opening the app to factory users. The local smoke test verified production startup, token checks and disabled demo seeding on empty, isolated PostgreSQL. See the [production review](FRONTEND_AUDIT.md#production-review).

## Permission-cleared historical MIM snapshot

Ask the plant data owner for a historical snapshot approved for the founder walkthrough. Include order and part IDs, quantities, alloy and recipe, route and current stage, due and queue timestamps with their time zone, resource capabilities, calendars and outage history. Obtain a published schedule for the same period if the walkthrough needs to compare model outputs with recorded performance. Record the covered dates and which fields were redacted.

Have the backend owner prepare a separate local review database and verify its fields and order counts. The existing admin-only `POST /api/import/erp-csv` accepts work-order records and reports rejected rows. Coordinate loading and checking resource calendars and other inputs with the backend owner. Keep admin credentials server-side and review any partial import before using the snapshot.

## Contract details for backend review

These are proposed additions. The current frontend does not consume them. Preserve existing response fields for older clients.

| Request | Proposed contract example | Frontend behavior until available |
| --- | --- | --- |
| Identify a safe demo dataset | Add metadata to `GET /api/catalog`, for example `{"dataset_type":"synthetic","is_synthetic":true,"seed_safe":true}`. Derive safety on the server. | Restrict seed controls to an explicitly enabled local demo and ask before resetting records. |
| Identify a solve method | Add optional per-run metadata to the optimization and simulation responses, for example `{"solver_mode":"HEURISTIC","solve_elapsed_ms":320}`. Report the actual method and elapsed time. | Label schedules as model outputs. Leave optimality and solve duration unspecified. |
| Explain metric definitions | Add an optional `metric_definition_version` alongside returned metrics. Document units, horizon and included order population for each version. | Display the returned values and explain the known reference and horizon. |
| Identify the input snapshot | Return an optional opaque `input_snapshot_id` with schedule versions. Specify whether IDs change after a factory edit or a reseed. | Keep comparisons tied to their returned result in this browser session. |
| Support order drill-down | Propose a paginated route with stable order IDs, route stages, and queue timestamps with units and origin. Agree on the included statuses before implementation. | Use the available catalog and operation fields only. |
