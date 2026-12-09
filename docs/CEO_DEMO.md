# IndoFlow founder demo runbook

For the reasoning behind this runbook, see [PRODUCT_STRATEGY.md](PRODUCT_STRATEGY.md).

## Ground rules

- Every record in the demo is **synthetic** and labelled synthetic on screen. Never describe it as Indo-MIM data, and never quote an improvement percentage for Indo-MIM.
- The FIFO reference is an **illustrative** first-in, first-out plan. It is not Indo-MIM's schedule or any real plant's.
- Report results as the API returns them, including when the proposed plan is worse on a metric. Do not rerun until the result looks good.
- IndoFlow recommends and validates plans. A named administrator releases plans, and a planner decides.
- Use the **compact** synthetic profile, which the demo button loads. Its plants are the neutral `Plant-A` and `Plant-B`. Its assumptions are listed in the [README](../README.md#optional-synthetic-demo). If anyone asks how the data was made, read those assumptions aloud.

## Before the meeting

0. Run the preflight check. It plays Script A against an isolated workspace, checks every screen, saves screenshots and prints the numbers to read aloud:

   ```powershell
   python frontend/scripts/founder_demo_check.py --screenshots "$env:TEMP\indoflow-demo-check"
   ```

1. Start an isolated API and frontend. Use a new database file, and never a shared or real one.

   ```powershell
   # Terminal 1, repository root
   $env:DATABASE_URL = "sqlite+aiosqlite:///./indoflow-founder-demo.db"
   $env:APP_ENV = "development"
   .\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000

   # Terminal 2, frontend
   cd frontend
   $env:VITE_ENABLE_DEMO_SEED = "true"
   npm.cmd run dev -- --host 127.0.0.1
   ```

2. Load the synthetic dataset from the empty Flow Board and confirm the prompt. The header should read "Synthetic demo data · compact profile".
3. Run the comparison and the outage once. Write down:
   - the solver method and gap;
   - the late-order count;
   - priority-weighted late hours;
   - the outage resource.

   These are the numbers you will read aloud. If they differ on the day, read the new ones.
4. Rehearse with a timer. The target is under 5:30.

For a recorded video, use the five-minute narration in [VIDEO_SCRIPT.md](VIDEO_SCRIPT.md), recorded with deterministic search so every take shows the same numbers.

## Script A — with the Decision Summary (current build)

| Time | Screen | What to show and say |
| --- | --- | --- |
| 0:00–0:40 | Flow Board | "This is a synthetic MIM plant." Point at the synthetic badge. Read the open orders, which include quality holds, and where work is queued; the route map shows the same orders by plant. Queue depth shows where work waits. It is not proof of a bottleneck. |
| 0:40–1:50 | Optimizer, Decision Summary | Run the comparison. Read the verdict line, which states both lateness measures. On the compact profile it is mixed: more late orders, fewer priority-weighted late hours. Press **Compare objectives** and point at the table: "The planner chooses the trade-off; here is what each objective gives." Read the method note: feasible, not proven optimal. Point to furnace batch fill (about 14% to 67%) as the MIM-specific gain, a modeled load ratio, not utilization. |
| 1:50–3:00 | Scenario Lab, Quote a new order | "A customer asks for 20 parts at top priority by hour 72. Can we take it?" Quote it. Read the planned finish, whether it is on time, and the existing orders it pushes later, especially those that become late. "Nothing is saved. This is the conversation a planner and sales have today by gut feel." Read the search-noise note if it appears. |
| 3:00–3:40 | Scenario Lab, outage | Take one furnace out (F-1) and read the orders that become late. "The model replans around the outage, and the source orders are untouched." |
| 3:40–4:15 | Trust and approval | On the optimizer, expand "Independent checks passed" and read two rule families. Record a planner decision with a reason. "Every decision is kept with the plan and who made it. Release to the floor needs a named administrator." |
| 4:15–5:00 | Ask | "Is this a decision your planners still struggle with? Could I spend thirty minutes with the person who makes it?" If asked what a review would need, hand over the [data request](DATA_REQUEST.md). |

## Script B — fallback if the Decision Summary is unavailable

| Time | Screen | What to show and say |
| --- | --- | --- |
| 0:00–0:45 | Flow Board | Same as Script A. |
| 0:45–2:15 | Optimizer | Run the comparison. Read the method aloud from Saved model versions. If it is "Heuristic", say: "For this size we use a fast dispatch method; it is feasible and checked, not proven optimal." Read both the late-order card and the priority-weighted late-hours card. Do not let "Worsened" stand unexplained. |
| 2:15–3:30 | Scenario Lab | Same as Script A. If an outage *reduces* lateness, explain that two heuristic runs are being compared. Do not present it as a finding. |
| 3:30–4:15 | Trust | Explain that every plan passes an independent feasibility check before it is saved, and that tests cover tampered schedules. Show pins and freezes through Data details → saved schedules. |
| 4:15–5:00 | Ask | Same as Script A. |

## Hard questions

See the red-team list in [PRODUCT_STRATEGY.md](PRODUCT_STRATEGY.md#11-red-team-and-kill-criteria). Short answers:

| Question | Answer |
| --- | --- |
| "Is the data real?" | No. It demonstrates the engine, not business impact. |
| "Is it optimal?" | Only when the method says CP-SAT OPTIMAL. Otherwise it is feasible and checked, with the reported gap. |
| "Continuous furnaces?" | Modeled, including feed spacing, residence time and recipe changes. The exact solver plans them where a line is the only option, checks every such plan independently, and never returns one worse than the dispatch method. Not validated against your equipment. |
| "All plants together?" | With fleet and dock capacity configured, the exact solver plans cross-plant trips together with manufacturing, and an independent check verifies every plan. Lanes and handling times must be validated with your logistics team. |
| "Can it tell sales what to promise?" | It quotes a planned finish and shows which orders a new one would delay. A planner confirms any promise; nothing is committed automatically. |

## Five-minute practice with public orders

Download the textile archive and prepare the local environment using the [public data instructions](../frontend/docs/PUBLIC_DATA_VALIDATION.md#populated-browser-check-with-public-orders). From the repository root, run:

```powershell
$textileArchive = Join-Path $env:TEMP 'IndoFlow-public-data\textile-dataset.rar'
python frontend/scripts/browser_real_api.py --public-textile-archive $textileArchive --public-rehearsal
```

The runner opens Edge on an isolated workspace and removes the temporary database when you close the page. The fixture maps each of the 100 public textile orders to one Finishing operation, uses one modeled minute per source unit, and assumes ten interchangeable machines. Use it to practice timing, not to show MIM behaviour.

## With approved historical records (future)

If Indo-MIM approves a sanitized historical snapshot:
1. The backend owner prepares an isolated database. See [BACKEND_REQUESTS.md](../frontend/docs/BACKEND_REQUESTS.md#permission-cleared-historical-mim-snapshot).
2. Run `browser_real_api.py --historical-db` for the populated checks.
3. Compare the proposed plan with the plant's published plan for the same period.
4. Have a plant planner validate routes, calendars and furnace rules before discussing any result.
