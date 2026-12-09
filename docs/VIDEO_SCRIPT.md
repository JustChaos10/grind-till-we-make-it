# Five-minute recorded demo

A narrated screen recording for the CEO, at most 5:00. There is no live Q&A, so the narration states the caveats a viewer would otherwise ask about.

Record with deterministic search on (setup step 2). Without it, time-limited solver searches return slightly different plans on every take, and a busy machine (browser, dev server, screen recorder) can push a run onto the fallback method. With it, every take shows the numbers below. They were confirmed in three identical browser runs on the compact synthetic profile. Still read each number from the screen as you say it.

## Setup

1. Close other programs, so the screen recorder, browser and solver have the machine to themselves.
2. Start the API with deterministic search, from the repository root in PowerShell:
   ```powershell
   $env:INDOFLOW_DETERMINISTIC_SEARCH = "true"
   $env:INDOFLOW_SOLVE_DEADLINE_SECONDS = "40"
   $env:DATABASE_URL = "sqlite+aiosqlite:///./video-demo.db"
   python -m uvicorn main:app
   ```
3. In a second terminal, start the frontend:
   ```powershell
   cd frontend
   $env:VITE_ENABLE_DEMO_SEED = "true"
   npm run dev
   ```
4. Open the app at 1440×900, 100% zoom, with no other tabs, bookmarks bar or notifications. Press **Load synthetic demo data**.
5. Do one full silent run first, then reload the demo data and record. Cut solver waits in editing if you like, but never change a number.

## Script (about 380 spoken words)

About three minutes of speech at a calm pace, which leaves time for clicks, typing and solver waits.

| Time | Screen and action | Say |
| --- | --- | --- |
| 0:00–0:25 | **Flow board.** Point at the label "Synthetic MIM scenario · assumed values", then the route map. | "This is IndoFlow, a planning and decision-support layer that sits above ERP and MES for metal injection molding plants. Everything here runs on a synthetic plant with assumed values. It is not Indo-MIM data. Forty open orders across two plants; twenty-one are waiting at molding." |
| 0:25–0:45 | **Needs decision.** | "This is one list of everything that needs a human decision. Here it's three quality holds. IndoFlow lists them; it never changes anything on its own." |
| 0:45–1:55 | **Schedule optimizer.** Leave the objective on *Balanced* and press **Run optimization**. Point at the verdict, furnace batch fill and the method note. Expand **Independent checks passed**. | "Against a first-in-first-out reference, the proposed plan cuts priority-weighted late hours by seventeen percent. It protects high-priority orders, at the cost of two more late orders, and it says so. The MIM-specific gain is furnace batch fill, from about fourteen to sixty-seven percent, because compatible lots share furnace loads. That's a modeled ratio, not measured utilization. The method note is honest: feasible and checked, not proven optimal. Every plan is independently checked against routes, furnace batches, work in progress and quality holds before it can be saved." |
| 1:55–2:40 | **Compare objectives**, then under **Planner decision** choose *Accept for release review*, type a short reason and **Record decision**. | "Different priorities give different plans. Maximizing on-time orders gets nine late orders, and the solver proves that's the fewest possible, but high-priority orders wait longer. The planner chooses the trade-off, and the decision is recorded with their name and reason. Releasing a plan to the floor still needs a named administrator." |
| 2:40–3:45 | **Scenario lab → Quote a new order.** SKU *IF-AER-011*, quantity 20, priority 5, requested due 72, **Quote order**. Then change the due hour to 120 and quote again. | "Sales asks: can we take twenty parts, top priority, by hour seventy-two? IndoFlow plans it with today's work. It would finish at hour ninety-four and a half, almost a day late, and six other orders would become late. At hour one-twenty it fits, but five other orders still slip. That's the sales-and-planning conversation, with numbers. Nothing is saved; a planner confirms any promise." |
| 3:45–4:15 | Still in Scenario lab: **Machine unavailable** → *F-1*, **Run scenario**. | "When a furnace goes down, the plan is rebuilt around it, and you see the cost: two more late orders. The source orders are untouched." |
| 4:15–4:40 | Stay on the result, or show **Data details**. | "IndoFlow reads ERP exports or a feed, and once a plan is released, it compares the plan with what the MES actually recorded. It never writes back to your systems." |
| 4:40–5:00 | Back to the **Flow board**. | "The next step I'd propose is an offline review of one past planning week: your actual plan beside IndoFlow's, on your own data. Could I spend thirty minutes with the planner who makes these decisions?" |

## Numbers on screen (deterministic search, compact profile)

| Screen | What it shows |
| --- | --- |
| Optimizer verdict, Balanced | Mixed: 2 more late orders, 17% fewer priority-weighted late hours. FIFO has 12 late orders and 1,400 weighted hours; Balanced has 14 and 1,159. Feasible, not proven optimal. |
| Objective comparison | Balanced, due dates and earlier completion: 14 late orders, 1,159 h. Maximize on-time orders: 9 late orders, 1,749 h, proven optimal. |
| Quote, due hour 72 | Finishes at hour 94.5, 22.5 h late; existing late orders 14 → 20, so 6 newly late. |
| Quote, due hour 120 | Finishes at hour 119, on time; existing late orders 14 → 17, with 5 newly late. |
| Outage F-1 | Worse on lateness: 2 more late orders, 9% more priority-weighted late hours. |

If a number on screen differs from this table, deterministic search is not on: restart the API with step 2.

## Things not to say

- Any saving, percentage or payback for Indo-MIM. The data is synthetic.
- "Optimal", except where the method note says "proven optimal".
- "Factory OS", "autonomous" or "AI decides". IndoFlow proposes; people decide.
- Benchmark results as MIM evidence. The public benchmarks use plastic injection-molding and textile data.

## If you need to cut time

Drop the outage (3:45–4:15) first, then the second quote at hour 120.
