# IndoFlow product strategy and demo plan

Status: working strategy, 2026-12-03. Branch `feat/frontend-experience` @ `ea5d811`.
Audience: the IndoFlow team and the engineer implementing the approved milestones.
Sources: a repository audit run on that commit, the Antropi Robotics research report supplied on 2026-12-03, and a small number of web spot-checks. Every claim below carries an evidence grade or a code reference.

## 1. Decision

- **Primary positioning:** IndoFlow is a MIM-aware production planning and decision-support layer that sits above existing ERP and MES systems. It models manufacturing constraints, compares plans, explains why orders run late, and lets planners test alternatives before a governed release.
- **Secondary description:** constraint-aware planning intelligence, configurable beyond MIM to powder metallurgy, heat treatment, machining and casting.
- **Keep MIM as the commercial wedge.** The architecture is already configurable: site-defined stages, recipes, routes and lanes. MIM-specific depth (debinding, furnace batching, continuous sintering) is what separates IndoFlow from a generic Gantt tool.
- **Rejected labels:**
  - "Factory OS": implies machine control and an owned execution loop.
  - "MES": IndoFlow does not run the shop floor.
  - "Autonomous / AI platform": decisions are deterministic, and no AI is used.
  - "Digital twin": IndoFlow does not simulate physical equipment.
- **Next step: do not add a large feature before the founder meeting.** Fix correctness and honesty, give the demo credible synthetic data, and make one decision readable. Milestones M1–M3 follow.

### Positioning options considered

| Category | Meaning | IndoFlow today | Verdict |
|---|---|---|---|
| APS | Finite-capacity scheduling | Yes: CP-SAT plus bounded dispatch, pins, freezes, calendars | Accurate but crowded (Siemens Opcenter, Asprova, frePPLe, per the research report). Use as a capability, not the headline. |
| Planning intelligence / decision support | Models, compares, explains and simulates plans for human decision | Yes | **Primary** |
| Factory OS | Owns the planning-to-execution loop | No machine control | Reject |
| Control tower | Live cross-site visibility and exception handling | Partial: imports and collectors exist, but no live data | Later, only with real feeds |
| Orchestration | Executes workflows across systems | Governed release and receipts only | Overstates current scope |
| Digital twin | Physical or process simulation | Constraint model only | Reject |
| AI-assisted intelligence | Language or learned models in the loop | None | Reject now (see section 7) |
| MES | Executes and records production | No | Reject |

## 2. Verified current state (audit, 2026-12-03)

**Local tests and checks, all passing:**
- 190 backend tests (`pytest`), Ruff, 97 frontend tests (vitest), lint and the production build.
- The synthetic real-API Edge flow (`frontend/scripts/browser_real_api.py --synthetic`): 18/18 checks passed.

**What is still missing:**
- No factory acceptance has been done.
- CI runs only on `main`, which this branch (236 commits ahead) has never reached.

**Implemented and tested locally:**
- Flow Board, work-order and SKU lookup, and queue history.
- Measured utilization.
- FIFO vs proposed comparison with three objectives.
- CP-SAT with dispatch fallback (`solver.py`).
- Pins and freezes.
- Independent validation before saving (`validator.py`, `main.py:_validate_generated_schedule`).
- Scenarios, saved history and replay.
- Batch and continuous furnaces.
- Queued lot splitting.
- Cross-plant transfers and transport feasibility.
- Quality inspection and release.
- Governed dispatch manifests and execution receipts.
- ERP imports, calendars, roles, workspaces and IAP.

**Defects that block the demo (fixed in M1–M3):**

1. **The optimizer headline misleads.** On the bundled seed, FIFO has 98 late orders and the proposed plan has 121, which the UI shows as "Worsened +23". The proposed plan actually cuts *priority-weighted* late hours from 33,429 to 15,673, a 53% reduction. That metric is what the solver minimizes, and the UI never shows it. All three objectives return the same plan on this seed.
2. **Two new admin features are unreachable.** `master-data-change` and `quality/transfer-receipts` return 404 behind the planner gateway because `planner_web.py` does not list them.
3. **The validator has two gaps.** It does not check debinding-vessel overlap, or work running on a resource while that resource is locked for WIP. The solvers honor both constraints today.
4. **The seed is not demo-ready:**
   - It used Indo-MIM's real plant site names (now renamed).
   - 65% of orders are late even under FIFO.
   - It always falls back to the dispatch heuristic, which never batches furnace loads (14.4% batch fill).

**Status after M1–M3 (implemented 2026-12-03 in the working tree, not yet committed):**
1. **Fixed.** The optimizer shows a Decision Summary that states both lateness measures, the solver method and gap, what changed, and the validation receipt. A priority-weighted late-hours card sits beside the late-order card.
2. **Fixed.** Both routes are allowlisted, and a parity test fails if a new admin route is not.
3. **Fixed.** Both checks were added, with tamper tests that fail on the old validator.
4. **Fixed.** Plants are now `Plant-A` and `Plant-B`. A 40-order `compact` profile runs on CP-SAT and packs furnace batches. Its result is mixed, and the demo script narrates it as mixed.

**Research claims corrected by the repo:**
- **Gap #10 (Gantt selection):** already fixed in `0f48983`.
- **Gaps #3 and #4:** implemented in `fa6f904` and `ea5d811`, but unreachable through the gateway.
- **The validator:** not visible anywhere in the UI.
- **Pinning:** reachable only from Data details.
- **Continuous lanes:** they force the dispatch heuristic.
- **Furnace batching:** shown only when CP-SAT runs.

## 3. Antropi Robotics: findings and evidence quality

Grades:
- **D**: documented by the company or YC.
- **O**: observed in a demo, through third-party annotation.
- **C**: corroborated by independent secondary sources.
- **M**: marketing claim.
- **I**: analyst interpretation.
- **U**: unknown or unverified.

| Claim | Grade | Notes |
|---|---|---|
| YC Fall 2026 company, Bengaluru, founders Naman Gupta (CEO) and Shubh Agarwal (CTO) | C | YC listings and several secondary write-ups |
| Factory OS: CAD → toolpath → simulation check → **engineer approval** → robot load/unload → inspection feedback → bounded correction or stop | D, C | Supervised autonomy, not "no humans". Fixtures and exceptions still need people. |
| Business model: sells manufactured parts (manufacturing-as-a-service), not SaaS | D, C | Direct competitors are Xometry and Protolabs, not APS vendors |
| "2,000+ parts shipped, zero defects, every part inspected, 24/7" | M | Unaudited |
| "95% machine utilization, 90% less labor" (third-party profile) | U | Unverified. **Do not use.** |
| Founder's father's CNC shop roughly doubled output through software | M | Founder anecdote |
| Dashboard with work queue, copilot panel, 3D part view and "Split Job" timeline change | O, I | Machine-annotated video analysis. Low confidence on details. |
| Agent ordering through MCP; "Rush" option | U | Described as work in progress |
| Funding amounts or valuation | U | Not disclosed; do not repeat database figures |
| Legal entity Wingway Robotics Pvt Ltd | U | Cited in the report, not re-verified here |

**Positioning conclusion:** Antropi is a vertically integrated CNC microfactory operator. It is a benchmark for storytelling and UX, not a direct competitor. Lessons worth taking:
1. Show a decision being made: problem, then alternative, then decision, then consequence.
2. Present human approval as a feature, not a limitation.
3. Tie every screen to a physical event, such as an order waiting for sintering or a furnace load.

## 4. Competitive matrix

Action classes:
- **A**: already done.
- **B**: implemented, but improve it.
- **C**: missing, and valuable before the demo.
- **D**: after discovery or historical evaluation.
- **E**: long-term opportunity.
- **F**: do not build.
- **G**: not enough evidence to decide.

| Concept | Antropi (grade) | IndoFlow status and modules | Indo-MIM relevance | Action |
|---|---|---|---|---|
| CAD upload and instant quote | D | None | Low; INDO-INSTA already exists (per the report) | F |
| CAM toolpath generation and simulation | D | None | Low | F |
| Robot tending, closed-loop tool correction | D (bounded) | None | Not our layer; high risk | F |
| Human approval before execution | D | Admin-only governed release (`main.py` schedule-dispatch); planners decide | Very high | A; make it visible (M3) |
| Decision-centered review UI | O | Comparison cards plus a late-order list; the objective metric is hidden | Very high | **B → M3 Decision Summary** |
| Timeline / Gantt | O | `Gantt.tsx`: zoom, filters, pagination, stable selection | High | A |
| Job splitting | O | Queued lots only (`work_order_lot_splits.py`, admin) | Medium | A for the demo; in-progress splitting is D |
| Scenario simulation | U | Outages, rush orders, demand, per-order changes (`/api/schedule/simulate`) | Very high | A |
| Independent plan validation | U | `validator.py` gate; not visible; 2 gaps | Very high | **B → M1 + M3 receipt** |
| Versioning, replay, provenance | U | Saved runs, fingerprints, replay bundles (`replay_verification.py`) | High | A; replay is brittle across code changes (P1) |
| Batch furnace modeling | U | CP-SAT packs batches; dispatch shares runs among lots ready before a run starts | Core MIM value | B (deliberately holding a furnace to fill a batch remains open) |
| Continuous furnace lines | U | Debinding and sintering lanes; force dispatch | Core MIM value | A (discuss verbally) |
| Inspection and quality gates | D | Inspections, release codes, holds (`quality_release.py`) | Very high | A |
| Cross-plant transport feasibility | U | Checked at release and in admin preview (`transport_capacity.py`) | Medium | A; solve-time check is P1 |
| ERP/MES integration | U | CSV/HTTPS ERP feed, collectors, dispatch manifest | High eventually | D (needs real systems) |
| AI copilot panel | O | None | Low | F now (see section 7) |
| Executive overview | U | Flow Board KPIs; no ₹ or WIP exposure | Medium | E; needs real financial data |

## 5. Ranked opportunities

Scores run from 1 to 5; higher is better. They are analytical judgments, not market data.

| Candidate | Demo (20%) | Ops value (20%) | Differentiation (15%) | Transfer (15%) | Feasibility (15%) | Data-free (10%) | Maintainability (5%) | **Weighted** |
|---|---|---|---|---|---|---|---|---|
| Decision Summary, incl. weighted lateness | 5 | 4 | 4 | 5 | 4 | 5 | 4 | **4.45** |
| Visible validation receipt | 4 | 4 | 4 | 5 | 5 | 5 | 5 | **4.45** |
| Pin an operation from the Gantt | 3 | 4 | 3 | 4 | 5 | 5 | 4 | 3.90 |
| Offline diagnostic on historical data | 3 | 5 | 4 | 5 | 4 | 1 | 4 | 3.85 |
| Credible neutral demo dataset | 5 | 2 | 2 | 4 | 4 | 5 | 4 | 3.60 |
| Dispatch furnace batching + "not worse than FIFO" guard | 2 | 5 | 4 | 4 | 3 | 4 | 3 | 3.60 |
| Stage/route flow map | 3 | 2 | 2 | 4 | 4 | 5 | 4 | 3.20 |
| Exception inbox | 3 | 3 | 2 | 4 | 3 | 3 | 3 | 3.00 |
| LLM explanations or copilot | 4 | 2 | 1 | 3 | 3 | 4 | 2 | 2.75 |
| Executive ₹/WIP exposure view | 4 | 2 | 1 | 3 | 4 | 1 | 3 | 2.65 |

**Gates override scores.** Each gate below forces an action regardless of the item's score:
- The neutral dataset is **mandatory**. The current seed shows Indo-MIM's real plant names and cannot be presented.
- The M1 fixes (gateway, validator, fail-closed container) are mandatory **correctness and security** work and are not scored.
- The ₹ exposure view fails the honesty gate on synthetic data.
- The LLM copilot fails the grounding and safety gate.

**Top items before the demo:** M1 fixes, neutral demo data, Decision Summary, and the validation receipt. Pin-from-Gantt is optional (M4).

## 6. The ten known gaps, reassessed

| # | Gap | Status on `ea5d811` | Timing | Risk of building early |
|---|---|---|---|---|
| 1 | In-progress lot split and genealogy | Done for locked, non-batch stages: the in-process lot keeps the lock, the rest becomes queued lots, quantities conserved, genealogy audited. Loaded batches are refused; no ERP write-back. | ERP genealogy sync needs a customer's system | Material balance; mitigated by conservation checks and refusals |
| 2 | Joint plant + transport optimization | Done: CP-SAT plans trips jointly with manufacturing, and dispatch books each trip on the fleet and docks as it schedules; the independent check verifies every plan. Pinned dispatch plans keep fixed transfer times. | Validate lanes and handling times with a customer | Unvalidated lanes look authoritative |
| 3 | Cross-plant quality release | Implemented (`fa6f904`); **gateway 404** | M1 fix only | None once routed |
| 4 | Controlled master-data changes | Implemented for closed SKUs and resource moves (`ea5d811`); **gateway 404** | M1 fix only | Governance; keep the current limits |
| 5 | More flexible continuous scheduling | CP-SAT now plans continuous lines, including lots that may use a batch furnace or a line, with a validator check and a never-worse-than-dispatch guard. Pins and locks on lines stay on dispatch. | After a planner confirms the equipment rules | Wrong assumptions look authoritative |
| 6 | Sub-minute planning, higher limits | Higher limits done: operators can raise the CP-SAT time cap and model budget, with a startup check on the request deadline. Sub-minute steps rejected: MIM times are recorded in minutes, and 1-minute steps exist. | Tune per customer | Solve-time blow-up, bounded by the deadline check |
| 7 | Replay across runtime upgrades | Done: saved scenarios use deterministic search, and each saving runtime's code is archived and carried in replay bundles; `verify_replay_bundle.py --use-archived-runtime` re-verifies with that code after upgrades. The Python and OR-Tools versions must still match. | Keep matching interpreters available | Bundles carry code: use only your own exports |
| 8 | Self-service workspaces and identity | Operator provisioning done (`provision_workspace.py`: generated credentials, validated by the gateway's own checks). Public sign-up is deliberately not offered. | Enterprise phase for SSO beyond IAP | Security surface; kept operator-only |
| 9 | Vendor ERP/MES adapters, WIP from receipts | WIP from receipts done: admin-confirmed updates from MES execution receipts, with refusals and audit. Vendor-specific adapters still need a customer's systems; IndoFlow never writes to them. | Adapters after discovery | Writing to production systems (not done) |
| 10 | Stable Gantt selection | **Done** (`0f48983`) | — | — |

## 7. Build, improve, defer, reject

**Build now (M1–M3):**
- Gateway allowlist with a parity test.
- Validator gaps.
- Fail-closed container.
- Truthful `feasible` flag and validation receipt.
- Neutral demo dataset sized for CP-SAT.
- Decision Summary panel.
- Priority-weighted late-hours card.
- Copy fixes: replace "read-only", and say "Proposed", not "Optimized".

**Improve, don't rebuild:**
- Comparison cards.
- Late-order explanations.
- Synthetic badge.
- Admin styling tokens.
- Unstyled Gantt and Data-details controls.
- Pinning (move it onto the Gantt in M4).

**Defer:**
- Dispatch batching (P1).
- Solve-time transport check (P1).
- Replay fingerprint scope (P1).
- `App.tsx` decomposition (P1).
- Exception inbox (Flow Board "Needs attention" covers the demo).
- Executive overview (needs real financial data).
- Route flow map.

**Reject under current strategy:**
- Factory OS branding.
- LLM copilot or chatbot. Deterministic explanations already exist (`why_late`, solver status), and an LLM adds hallucination risk next to quality gates.
- CAD/CAM, robotics, autonomous correction.
- 3D digital twin.
- ₹ dashboards built on synthetic data.

If AI is reconsidered later, it must summarize only API-returned, verified metrics, label inference, and never change constraints, gates or approvals.

**Added after the roadmap (decision support, no customer data needed):**
- Order quote: planned finish of a prospective order and the existing orders it delays (`POST /api/schedule/promise`).
- Objective comparison: one plan per solver objective, side by side.
- Planner decision log: accepted, rejected or needs changes, with reason and signed-in name.
- Change from the last released plan, in the Decision Summary.
- Plan versus actual from MES execution receipts.

Still waiting for customer data: feedstock and powder lot constraints, tooling and maintenance planning beyond calendars and shared molds, vendor ERP/MES connectors.

## 8. Roadmap

Implementation milestones follow the approved plan. Each one is tested, reviewed and approved before the next begins. Effort ranges are estimates, not commitments.

### Two weeks

| Days | Milestone | Owner (impl / review) | Exit criteria |
|---|---|---|---|
| 1 | M0 strategy and runbook (this document) | Claude / team | Approved |
| 1–3 | M1 gateway, validator, fail-closed container, receipt backend | Claude / backend teammate | All tests pass; tamper tests; gateway parity test |
| 3–6 | M2 neutral rename, CP-SAT-sized demo profile | Claude / both | No Indo-MIM names; CP-SAT method on the demo profile; e2e passes |
| 6–9 | M3 Decision Summary, receipt UI, copy and style fixes | Claude / frontend owner | CEO reads change, trade-off and checks on the first screen at 1440 px |
| 9–10 | M4 optional: pin from Gantt; recorded 5-minute rehearsal | Claude / presenter | Rehearsal under 5:30 |

### 30 / 60 / 90 days (conditional)

- **30 days, if the founder offers a planner conversation:** run discovery (section 12). Prepare the offline diagnostic using existing imports, published-plan comparison and `browser_real_api.py --historical-db`. Ship the P1 hardening items that the conversation makes relevant.
- **60 days, if a sanitized historical snapshot is approved:** do a retrospective comparison against the actual published plan, with planner review of routes, calendars and furnace rules. Report only what the comparison shows.
- **90 days, if the planner names specific decisions:** build only the gaps tied to those decisions (#1, #2, #5, #9). Set up enterprise readiness (#7 runtime store, #8) only if a paid evaluation is discussed.
- **Exit criteria:** if planners say existing tools already handle the decisions, or no data can be shared even in sanitized form, stop positioning IndoFlow as an Indo-MIM product and pursue other MIM or PM manufacturers with the same diagnostic offer.

## 9. Five-minute demonstration

The runnable steps live in [CEO_DEMO.md](CEO_DEMO.md).

**Rules for both scripts:**
- Use synthetic data only, labelled as synthetic.
- The FIFO reference is illustrative. It is not Indo-MIM's plan or any real plant's.
- Do not quote improvement percentages for Indo-MIM.
- Report results as they come, including results where the proposed plan is worse.

**Script A, after M1–M3** (one decision, end to end):
1. **Flow Board:** what is waiting where.
2. **Optimizer:** the Decision Summary shows what changed and the trade-off. Count lateness and priority-weighted lateness can move in opposite directions; say so plainly.
3. **Pressure-test:** run a machine outage in Scenario Lab, and watch the summary and explanations change.
4. **Trust:** read the validation receipt (which rule families were checked) and the solver method and gap. Point out that release requires a named administrator.
5. **Ask:** is this a real planning decision today, and can I speak with the person who makes it?

**Script B, no new features** (requires at least the M2 neutral rename; never present the current seed):
- Same flow, but the trade-off is narrated verbally.
- The proposed plan is labelled "Heuristic"; say it is not proven near-optimal.
- Pins are shown through Data details → saved schedules.
- Validation is explained as a server-side gate that refuses to save an infeasible plan, with tests as evidence.

## 10. Commercial differentiation and entry point

| Alternative | Why a manufacturer might still choose IndoFlow | Where IndoFlow is weaker |
|---|---|---|
| ERP/MES scheduling modules (e.g. Bevywise MES lists scheduling, per the report) | MIM-specific constraints, explanation, scenario comparison | Integration and installed base |
| Traditional APS (Siemens Opcenter, Asprova, frePPLe) | Narrower model that is faster to adapt and easier to explain; validation receipt and replay | Maturity, references, scale |
| Spreadsheets | Feasibility checks and versioned scenarios | Familiarity, zero cost |
| Internal software | Ready-made constraint model and validator | Fit to local process |
| Antropi | Not a competitor (sells parts, not planning software) | — |

**Entry point: an offline scheduling diagnostic.**
- The plant exports a sanitized historical period (orders, routes, resources, calendars, the published plan).
- IndoFlow imports it into an isolated workspace and produces a retrospective comparison, reviewed with the planner.
- It needs no live integration and no write access, and it reuses implemented features.
- The exact files, fields and redaction guidance are in [DATA_REQUEST.md](DATA_REQUEST.md).

**Evidence that would justify further investment:**
- A planner names a recurring decision that IndoFlow models better.
- The retrospective shows a repeatable difference that the planner judges feasible.
- Someone asks for a second period or a second plant.

Willingness to pay has not been established.

## 11. Red team and kill criteria

- **"Our planners already do this."** Plausible. That is why the ask is discovery, not deployment.
- **"Your data is fake."** Correct. The demo shows the engine, not business impact.
- **"The optimizer made lateness worse."** On count, it can. Show the weighted trade-off and the objective that produced it. Never hide the count.
- **"Is this optimal?"** Only when CP-SAT reports OPTIMAL. The heuristic path is labelled as such.
- **"Can it run all our plants?"** Not validated. Joint transport optimization is not built.
- **"An IT administrator asks about access."** Gateway roles, IAP, and isolated workspaces exist. MFA, recovery and ingress need the factory's identity admin.
- **Kill criteria:**
  - Planners confirm existing tools cover the decisions.
  - Key constraints need major bespoke work.
  - No data can be shared.
  - Retrospective comparison shows no repeatable improvement.

## 12. Discovery questions

1. Which system produces the detailed short-term schedule today?
2. Which decisions still happen in spreadsheets, calls or meetings?
3. What usually causes intraday plan changes?
4. Where does WIP wait longer than expected, and how much of that is deliberate?
5. Which resource most often constrains delivery: furnaces, machining, finishing, inspection, tooling or people?
6. How are furnace-compatible parts batched, and who decides?
7. How are continuous lines modeled in the current planning system?
8. How are rush orders inserted without destabilizing commitments?
9. Can planners explain why a given order is projected late?
10. How are committed operations protected when a plan is regenerated?
11. Is there an approved published plan we could compare against retrospectively?
12. What data is too sensitive even for an isolated evaluation?
13. Which single planning decision would matter most to improve without replacing any system?
14. What would make you reject a tool like this immediately?

## 13. Indo-MIM context: use with care

- **H1 FY27 disclosures:** inventory days 441 (from 340) and a cash-conversion cycle of 417 days. Management said WIP needs improvement by year-end. Grade C (secondary coverage of the presentation and call).
- **Not all inventory is avoidable WIP.** Never present 441 days as waste, or as something IndoFlow would reduce.
- **Reported MIM capacity utilization (~31%)** is installed theoretical capacity, not furnace occupancy or a scheduling failure. Its source is the research report's citation of IPO-document analyses, not verified here.
- **Indo-MIM already has digital systems.** INDO-INSTA does quoting, and an MES with scheduling features exists (per the report). Do not pitch quoting, and do not assume they lack scheduling.
