# Data request: offline scheduling review

**For:** the plant's planning data owner or IT contact.
**Purpose:** a one-time, offline comparison of a past planning period. IndoFlow builds its own feasible plan for the same orders and constraints, and we compare it with the plan the plant actually used. It needs no live connection, no access to plant systems, and nothing is ever written back.

## How the data is handled

- **Isolation:** the files are loaded into an isolated IndoFlow workspace on a single machine with its own database. That workspace is not connected to any other customer or demo data.
- **Deletion:** the workspace and files are deleted when the review ends, or earlier on request. We confirm the deletion in writing.
- **Confidentiality:** results are shared only with the people you name. We do not quote them outside the plant without written permission.
- **Redaction:** anything listed under "Redaction" below can be removed or replaced before the files leave the plant.

## What we need

Choose one planning period that the planners know well, for example one week. Every file describes **the same moment**: the state of the plant when that period's plan was made. Use CSV files in UTF-8. Give every timestamp a time zone offset, for example `2026-03-02T06:00:00+05:30`.

### 1. Resources and qualifications (required)

One row per machine, vessel, furnace or line.

| Field | Meaning |
|---|---|
| `resource_id`, `name` | A stable ID and a display name. Pseudonyms are fine. |
| `plant`, `stage` | Site code (letters, digits, `-`, `_`, `.`) and process stage: Molding, Debinding, Sintering, CNC Machining, Finishing, Quality Inspection, or a site-defined step. |
| `capacity_units` | 1 for single-part machines; for furnaces and debinding vessels, the maximum parts per load. |
| `alloy_compatibility`, `recipe_compatibility` | Alloys and furnace recipes the resource is qualified for. |
| `setup_changeover_mins` | Minutes of setup between different parts (or between recipes on a continuous line). |
| `continuous_feed_mins` | Continuous lines only: minimum minutes between lot starts. |
| `status` | `ACTIVE` or `DOWN` at that moment. |

### 2. Calendars and closures (required)

The working pattern of each resource for the period: shifts, non-working days, planned maintenance. A weekly shift pattern plus dated closures is enough. We convert it into the plant's time zone.

### 3. Work orders at that moment (required)

One row per open work order.

| Field | Meaning |
|---|---|
| `wo_number`, `sku_code`, `part_name`, `segment` | Order and part identifiers. Pseudonyms are fine if they are used consistently. |
| `plant`, `current_stage`, `status` | Where the order is and its state (queued, in progress, quality hold). |
| `quantity`, `priority` | Parts in the lot and the plant's priority (1–5). |
| Due date-time | When the order is due, with its time zone. We convert it to hours from the planning moment, which is the form IndoFlow imports (`due_date_hours`). |
| `alloy_family`, `sintering_recipe_id`, `debinding_recipe_id` | Material and approved recipes. |
| `process_route` | Ordered stages, for example `Molding > Debinding > Sintering > Finishing`. |
| `*_cycle_mins` | Per-part minutes for Molding, CNC and Finishing. Per-load minutes for Debinding and Sintering. |
| `queue_entered_at`, `wip_age_hours` | Optional: when the order entered its current queue. |
| `tool_id` | Optional: shared mold, if molds limit which orders can run together. |
| `stage_transfers` | Optional: planned moves between plants, with transit time. |

### 4. The plan the plant actually used (strongly recommended)

For each order and stage: the scheduled start and end, and the resource. This makes the comparison meaningful. Without it, IndoFlow can only compare against its own illustrative first-in-first-out reference.

### 5. What actually happened (optional)

Completed queue visits (entered and exited times per stage) and machine activity windows. With these we can compare the plan with reality, not only plan with plan.

## Redaction

- Replace customer names, SKU codes and part names with consistent pseudonyms.
- Keep alloys, recipes, quantities, routes, cycle times and dates. The model needs them.
- Drop prices, costs and customer contracts. IndoFlow does not use them.

## What you receive

- A side-by-side comparison: late orders, priority-weighted lateness, completion times, furnace loading and changeovers, with the plant's plan and IndoFlow's plan for the same inputs.
- The list of constraints IndoFlow checked, and any rows it could not use, with the reason.
- The questions a planner needs to answer before any result is trusted. For example: is a furnace batching rule or a changeover time modeled correctly?

## What we will not claim

- That the comparison predicts future savings or measured utilization.
- That IndoFlow's plan was executable before your planner has reviewed it.
- Any result outside the reviewed period.
