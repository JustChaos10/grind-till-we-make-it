# CEO demo runbook

Use this for a live meeting. For the recorded video, use [VIDEO_SCRIPT.md](VIDEO_SCRIPT.md). It has the exact words, every number and answers to ten hard questions. For the reasons behind the demo, see [PRODUCT_STRATEGY.md](PRODUCT_STRATEGY.md).

## Ground rules

- All data is **synthetic**, and the label at the top of every page says so. It is not the company's data. Never quote a saving or an improvement for the company.
- The FIFO reference is a **deliberately simple** first come, first served plan. Say this before you read a comparison. It is not how any plant works today.
- Read results as they appear, including the costs. Do not run again until a result looks good.
- IndoFlow proposes. A planner decides. A named administrator releases.
- Say "valid plan, not proven best" unless the screen says "Proven best for this goal".

If someone asks how the data was made, read the assumptions in the [README](../README.md#optional-synthetic-mim-style-demo) aloud.

## Before the meeting

1. Start the demo from the repository root:

   ```powershell
   .\.venv\Scripts\python.exe scripts\start_demo.py
   ```

   It makes a new temporary database, loads the synthetic data and prints the address, `http://127.0.0.1:4173`. Press Ctrl+C in that window to stop it. Closing the window also stops it, but leaves the temporary folder. It never opens an existing database. Do not put real data into it: the database is deleted when you stop with Ctrl+C.
2. Walk through the script below once, with a timer. Compare the numbers with [Numbers to expect](VIDEO_SCRIPT.md#numbers-to-expect).
3. Stop and start the demo again, so your rehearsal decision is gone.

Optional: `python frontend/scripts/founder_demo_check.py --video --screenshots "$env:TEMP\indoflow-demo-check"` opens the main screens in a separate private copy and saves screenshots. With `--video` it uses the same settings as the demo and fails if a number would not repeat, so run it once on the computer you will record on.

## Script A

About five minutes, without questions.

| Page | Do | Say |
| --- | --- | --- |
| Flow board | Point at the synthetic label, then at the stages. | "Which orders should share the next furnace load? This synthetic plant has 40 open orders, 21 at molding and 3 on quality hold." A long queue shows where work waits. It does not prove a bottleneck. |
| Needs decision | Show the 3 holds. | "IndoFlow lists what needs a person. It does not decide." |
| Schedule optimizer | **Run optimization**, goal **Balanced**. | "The reference is deliberately simple. Against it: late orders 6 to 0, furnace loads 29 to 15. The cost: the last order finishes 3 hours later, and orders are 6.2 hours older on average when they finish. Valid plan, not proven best." |
| Production timeline | **FIFO reference**, bar **034** on **D-3**. Then **Proposed plan**, **Sintering F-3**, **1 of 2 lots in this load**. | "This order was 21.7 hours late. Now it is on time, and it shares a furnace load with order 31." |
| Compare planning goals | **Compare goals**. | "The goal with the fewest loads needs 12, but 2 orders are late. The planner chooses." |
| Planner decision | **Accept for release review**, a reason, **Record decision**. | "The reason is kept with the plan. This releases nothing." |
| Scenario lab, **Check a delivery date** | `IF-AER-011`, `20`, priority `5`, hour `48`, **Check date**. | "Yes, at hour 22.75. But 1 open order would become late. Nothing is saved, and a planner confirms any promise." |
| Scenario lab, **Plan for a disruption** | Machine **F-3**, **Run scenario**. | "1 more order is late, and the last order finishes 2.25 hours later." |
| Order trace | Choose **WO-DEMO-034**. | "Real start and finish times appear here, under the plan, once your systems send them. IndoFlow never changes ERP records." |
| Flow board | Stop. | "Can we compare one past week of your orders with the plan your team really used?" |

Then hand over the [data request](DATA_REQUEST.md).

## If something goes wrong

- **Another program uses the port.** The command says which port. Close that program, or add `--api-port 8010` or `--web-port 4180`.
- **A search takes long.** Close other programs. On a very busy computer a search can reach its safety stop and show other numbers. Read what the screen shows.
- **A number differs from the table.** Read the number on the screen. Find the reason after the meeting.
- **The page shows an error.** Stop the command, start it again and reload the page.

## Hard questions

Full answers are in [VIDEO_SCRIPT.md](VIDEO_SCRIPT.md#ten-hard-questions). See also the red-team list in [PRODUCT_STRATEGY.md](PRODUCT_STRATEGY.md#11-red-team-and-kill-criteria). Three more that come up in a live meeting:

| Question | Answer |
| --- | --- |
| "Do you support continuous furnaces?" | They are in the model: feed spacing, time in the furnace and recipe changes. This demo does not show them, and they are not validated on your equipment. |
| "Can it plan trucks between plants?" | Yes, once truck and dock capacity are entered. In this demo they are not, so the plan shows a warning and cannot be released. |
| "Can sales use it to promise dates?" | It gives a planned finish and the orders that would become late. It does not check material, price or shipping. A planner confirms every promise. |

## Five-minute practice with public orders

This practice uses real public orders from a textile plant, not MIM orders. Use it for timing only. Download the archive and prepare the local environment with the [public data instructions](../frontend/docs/PUBLIC_DATA_VALIDATION.md#populated-browser-check-with-public-orders). Then run, from the repository root:

```powershell
$textileArchive = Join-Path $env:TEMP 'IndoFlow-public-data\textile-dataset.rar'
python frontend/scripts/browser_real_api.py --public-textile-archive $textileArchive --public-rehearsal
```

It opens Edge on an isolated workspace and removes the temporary database when you close the page. Each of the 100 orders becomes one Finishing step, with one modeled minute per source unit and ten interchangeable machines.

## Later: with approved historical records

If the company approves a cleaned historical extract:

1. The backend owner prepares an isolated database. See [BACKEND_REQUESTS.md](../frontend/docs/BACKEND_REQUESTS.md#permission-cleared-historical-mim-snapshot).
2. Run `browser_real_api.py --historical-db FILE --outage-resource-id ID` for the checks with data.
3. Compare the proposed plan with the plant's own plan for the same period.
4. Have a plant planner check routes, calendars and furnace rules before anyone discusses a result.
