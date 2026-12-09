# Antropi Factory OS reference and IndoFlow direction

## What Antropi is demonstrating

Antropi's YC company page describes one connected operating loop: receive a CAD design and its requirements, generate and simulate manufacturing toolpaths, obtain engineer approval, run CNC machines with robotic loading, inspect completed parts, and feed measurements back into production. Known deviations can trigger a controlled tool-offset adjustment; uncertain deviations stop for human investigation. Its order portal presents the customer side as requirement confirmation, delivery tracking, risk visibility, inspection records, and lot traceability.

Sources: [Antropi Robotics on Y Combinator](https://www.ycombinator.com/companies/antropi-robotics) and [Antropi order portal](https://order.antropi.world/).

The core product lesson for IndoFlow is the connected workflow and feedback loop. Copying the CNC/robot implementation into a Metal Injection Molding product would be the wrong technical model.

## IndoFlow today

IndoFlow has a synthetic MIM factory model, ERP work-order CSV import, plant-scoped routing, shared-tool and furnace/debinding capacity constraints, schedule optimization, disruption simulation, an independent schedule validator, and the new non-persistent prospective-order capacity check. It does not yet ingest live shop-floor events, hold inspection measurements or certificates, release jobs to a MES, or provide customer order tracking. Its due targets are planning hours, not calendar delivery dates.

The current product is a planning prototype. Synthetic benchmark results validate software behavior against the modeled rules; they do not prove schedule quality for an actual Indo-MIM production line.

## MIM-specific product loop

| Factory workflow | IndoFlow direction | Current state |
|---|---|---|
| Receive a new order | Capture part, quantity, plant, approved route, alloy/recipe, tooling, requested due date, inspection needs, and missing-information questions | ERP import exists; prospective-order capacity check exists; no structured customer RFQ packet |
| Confirm the manufacturing plan | Validate part master, plant capability, tooling availability, compatible batch resources, cycle times, and engineer/planner approval | Routing and capacity preflight plus schedule validation exist; no formal approval record |
| Promise delivery | Compare the prospective order with live WIP and show due-date risk and impact to existing commitments | Capacity estimate exists in model hours; it is not a calendar promise or commercial quote |
| Execute and track production | Receive idempotent actual start/complete/hold events from ERP/MES; show planned versus observed stage progress and exceptions | Canonical event ledger and trace view exist; no site-specific ERP/MES adapter or alerting |
| Preserve batch and quality genealogy | Tie work order/lot to molding tool, debinding vessel, furnace recipe/run, machine, inspection result, and release decision | Work order trace includes registered tool/recipe, scheduled resource/batch, reported lot, and source measurement evidence; no site-approved genealogy model or quality disposition rules |
| Close the customer loop | Provide reviewed status, risk, inspection documents, and shipment evidence; support repeat order from an approved part revision | Not implemented |

## Build order

1. **Order intake packet:** add a draft request with required MIM fields and explicit missing/needs-review checks. Keep uploaded CAD/drawings as references only until a validated extraction workflow exists. Do not invent material, tolerance, inspection, or certification requirements.
2. **Approved planning snapshot:** make the planner review an immutable schedule and its assumptions before it can be called an approved plan. Keep quoted dates separate from model hours until a site calendar and timezone are configured.
3. **Execution event ledger:** define a versioned, idempotent event contract for the ERP/MES adapter. Record actual stage start, completion, hold, release, batch/run, and resource identifiers without silently overwriting source work-order data. Display planned versus observed status and surface missing/late events.
4. **MIM genealogy and quality evidence:** store lot/run identity and inspection measurements or document references against the correct part revision and order. A quality engineer must own acceptance rules; the software must not adjust sintering recipes or release suspect product autonomously.
5. **Customer-facing order status:** show only approved dates and verified milestones, plus reviewed inspection and shipping documents. Preserve an audit trail for every promise or status change.
6. **Plant validation:** map real resource IDs, routes, recipes, capacities, downtime/shift calendars, and actual process data with plant engineering. Replay historical orders and execution events, compare outcomes with planners, and correct the model before operational use.

## Product and safety boundaries

- A CAD/CAM workflow is not a generic file upload. It requires supported geometry, MIM design rules, validated process plans, and qualified engineer approval. IndoFlow must not claim automatic manufacturability or derive production settings from an unreviewed file.
- A MIM furnace schedule is not interchangeable with CNC toolpath planning. Batch compatibility, debinding/sintering recipes, tool contention, capacity, and lot genealogy need their own validated models.
- Inspection feedback can identify drift and escalate it. Any process correction or quality release must follow site-approved procedures and a responsible engineer's authority.
- Public information can help define the workflow and vocabulary. It cannot replace Indo-MIM's actual master data, capability limits, calendars, acceptance plans, or historical execution records.

## Next engineering slice

The first planned-versus-actual traceability slice is implemented: `POST /api/import/production-events` stores normalized events in an append-only, idempotent ledger, and the work-order trace view compares observed timestamps with the latest persisted optimized schedule. It does not update ERP order state or decide inspection conformance. The next step is a site-specific ERP/MES adapter that maps actual source identifiers and status semantics into this contract. Agree that mapping with the ERP/MES owner and validate it against representative production records; use clearly labeled synthetic events only for the local demo.
