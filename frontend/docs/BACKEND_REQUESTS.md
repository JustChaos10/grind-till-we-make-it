# Backend requests for frontend integration

## Implemented contracts

| Request | Implemented behavior |
| --- | --- |
| Dataset and seed safety | `GET /api/factory/metadata` reports dataset identity, type and seed safety. The local browser action requires explicit enablement and calls `POST /api/seed?only_safe=true`. The backend rechecks safety before replacing rows. Production mode blocks both the seed endpoint and the seed command. |
| Solver provenance | Optimize and simulate report the actual method, status, elapsed time and configured limit. Saved runs include the solver and metric definitions used. |
| Rush order validation | The API rejects unknown, completed and quality-hold order IDs with HTTP 422. Scenario preparation preserves resource assignments and lock deadlines for locked work in progress. |
| Metric and comparison provenance | `GET /api/provenance/metrics` explains units, population and model time origin. Comparisons include per-run provenance and an input fingerprint. |
| Saved schedule history | `GET /api/schedules` and `GET /api/schedules/{id}` expose saved results, stable IDs and timestamps. Schedules from before provenance tracking display a history note. Administrators can preview or apply retention archival manually. The API also supports automatic age-based archival. `GET /api/admin/schedule-lifecycle` records archive and restore activity after migration `0014_schedule_lifecycle`. Enable automatic retention after the plant owner approves the age cutoff and cadence. |
| Operational drill-down | `GET /api/work-orders` exposes paginated orders, route stages, WIP age and the optional observed current-stage queue entry from ERP CSV. `GET /api/stage-queue-history` reads completed visits imported from a named source. Saved schedules show modeled operation intervals and waits. `GET /api/resource-utilization` reports measured use from imported machine activity and historical scheduled windows. Plant acceptance requires confirming the matching calendar and complete machine log. |

## Production access boundary

The [planner gateway](../../docs/PLANNER_WEB_ACCESS.md) authenticates named planners and read-only reviewers over HTTPS and keeps the backend bearer credentials server-side. Local Edge checks verified planner access, denied seed access, and confirmed that reviewers can inspect saved schedules and cannot submit writes. The production integration owner needs to confirm the approved identities, verify allowed and denied access through the real ingress, and exercise a representative plant workload.

## Permission-cleared historical MIM snapshot

The plant data owner needs to supply a historical extract approved for the founder walkthrough. Include order and part IDs, quantities, alloy and recipe, route and current stage, due and queue timestamps with their time zone, resource capabilities, calendars, and an active resource ID for the outage check. Obtain a published schedule for the same period when the review needs to compare with recorded performance. Record the covered dates and redactions.

Use an isolated review database. Import resources and calendars before ERP work orders with the admin-only endpoints described in the [API contract](API_CONTRACT_AND_METRICS.md). Record source timestamps, check order counts and rejected rows, and have a plant planner verify routings, calendars and model assumptions. Use the approved dataset to complete the [populated acceptance checks](UI_ACCEPTANCE_CHECKLIST.md).
