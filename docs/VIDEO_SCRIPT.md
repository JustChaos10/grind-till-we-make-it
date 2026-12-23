# Recorded demo: script and guide

A narrated screen recording for the CEO of a metal injection molding company. The limit is 5:00. This script takes about 4:31 with 466 spoken words.

All data is synthetic, and the label **Synthetic demo data · assumed values** must be visible in every shot. The viewer cannot ask questions, so the narration says the important limits out loud.

## Start the demo

From the repository root:

```powershell
.\.venv\Scripts\python.exe scripts\start_demo.py
```

Wait for "The demo is ready", then open `http://127.0.0.1:4173`. The command starts a private copy with a new temporary database, loads the synthetic data and turns on repeatable search, so takes show the same numbers unless the computer is [very busy](#numbers-to-expect). Keep its window open. For a clean retake, press Ctrl+C there, run the command again and reload the page. Always stop with Ctrl+C: closing the window also stops the demo, but leaves its temporary folder on the computer.

## Before you record

- [ ] Close heavy programs: games, 3D and video editors, other browsers, cloud sync. On a very busy computer the numbers can change.
- [ ] Turn notifications off (Windows: Do not disturb). Put your phone away.
- [ ] Set the screen to 1920 × 1080 with Windows display scale at 100%.
- [ ] Set browser zoom to 100% (Ctrl+0) and press F11 for full screen. No other tabs, no bookmarks bar.
- [ ] Set the recorder to 1920 × 1080, 30 frames per second or more. Check the microphone level.
- [ ] Do one full rehearsal with a timer. Compare every number with [the table below](#numbers-to-expect). If one differs, stop and find out why. Do not rerun until it looks good.
- [ ] Restart the demo command, so no decision from the rehearsal is on screen.
- [ ] Copy the reason text for scene 7, so you can paste it.
- [ ] Move the mouse slowly. After each click, wait one second before you talk about the result.

**Editing rule.** You may cut the waiting time of a search. When you do, show the caption **Solve time shortened** on screen during the cut. Never change a number, and never join results from different settings.

## Script

| Scene | Page | Words | Time |
| --- | --- | --- | --- |
| 1. The question | Flow board | 42 | 0:00–0:20 |
| 2. Where the work is | Flow board | 15 | 0:20–0:29 |
| 3. What needs a person | Needs decision | 25 | 0:29–0:41 |
| 4. A plan, with its gains and costs | Schedule optimizer | 84 | 0:41–1:26 |
| 5. One order, one shared furnace load | Production timeline | 66 | 1:26–2:07 |
| 6. Another goal has another price | Compare planning goals | 37 | 2:07–2:28 |
| 7. A person decides | Planner decision | 21 | 2:28–2:41 |
| 8. Can we promise this date? | Scenario lab | 48 | 2:41–3:16 |
| 9. A furnace goes down | Scenario lab | 49 | 3:16–3:45 |
| 10. Above ERP and MES | Order trace | 37 | 3:45–4:08 |
| 11. The ask | Flow board | 42 | 4:08–4:31 |
| **Total** | | **466** | **4:31** |

The times come from an automated run of exactly these clicks: 140 words a minute, one second of silence after each action, and no search time cut. At 130 words a minute the same run takes about 4:47. Slower than about 125 goes over 5:00. Nobody has read it aloud with a timer yet: do that first. "Say" is the exact text. Everything in **bold** under "Do" is a label on the screen.

### Scene 1. The question (Flow board)

| Do | Say | Must be on screen |
| --- | --- | --- |
| Start on **Flow board**. Do not move the mouse. | Which orders should share the next furnace load? In metal injection molding, that choice affects what ships on time. This is IndoFlow. It helps a planner choose. | The page title and the yellow synthetic label. |
| Point at the synthetic label. | Everything here is synthetic data, made up for this demo. It is not your plant. | "Synthetic demo data · assumed values" and the note under it. |

### Scene 2. Where the work is (Flow board)

| Do | Say | Must be on screen |
| --- | --- | --- |
| Move along the four figures, then the row of stages. | Two plants. Forty open orders. Twenty-one are at molding, and three are on quality hold. | 40, 21 and 3. The table **Where open orders are now**. |

### Scene 3. What needs a person (Needs decision)

| Do | Say | Must be on screen |
| --- | --- | --- |
| Click **Needs decision**. | These three holds need a person. IndoFlow lists them. It does not decide. Until a hold is cleared, that order stays out of the plan. | "3 orders on quality hold need a decision." and the three orders. |

### Scene 4. A plan, with its gains and costs (Schedule optimizer)

| Do | Say | Must be on screen |
| --- | --- | --- |
| Click **Schedule optimizer**. Leave the goal on **Balanced**. Click **Run optimization**. | IndoFlow first builds a reference. It is deliberately simple: first come, first served. It is a yardstick, not how your plant works today. Then it searches for a better plan, and a separate check tests both against the same rules. | The search running, then the result. |
| Point at **Late orders**, then **Furnace loads**. | Against that reference, late orders go from six to zero. Furnace loads go from twenty-nine to fifteen. | 6 → 0 and 29 → 15. |
| Point at **Last order finishes**, then the line of checks below the figures. | There is a cost: the last order finishes three hours later, and orders take longer on average. And the screen is honest: valid plan, not proven best. | "Worse: 3 h later", "orders are 6.2 h older on average when they finish" and "Valid plan, not proven best". |

### Scene 5. One order, one shared furnace load (Production timeline)

| Do | Say | Must be on screen |
| --- | --- | --- |
| Scroll until **Production timeline** is at the top. Click **FIFO reference**. Click the purple bar **034** in the row **D-3**. | Here is one late order in the reference. Order thirty-four, top priority. It waits eighty-three hours for debinding, and finishes almost twenty-two hours late. | "21.7 h late", "Waited 82.8 h for debinding vessel D-3" and the red area after the due hour. |
| Click **Proposed plan**. The order stays selected. | In the proposed plan, it gets into debinding much earlier, and finishes on time. | "On time" and "Hour 50.5, day 3". |
| Click **Sintering F-3** in the order's route, then **1 of 2 lots in this load**. | And here is the shared furnace load. Orders thirty-one and thirty-four use the same recipe, so they go in together. In the reference, each had its own load. | "One furnace load on F-3", "Hour 38.25 to 49" and "All 2 on time". |

### Scene 6. Another goal has another price (Compare planning goals)

| Do | Say | Must be on screen |
| --- | --- | --- |
| Scroll to **Compare planning goals**. Click **Compare goals**. Talk during the search. | What if furnace loads matter most to you? IndoFlow plans the same orders for five goals, side by side. | The search running, then the table. |
| Point at the last row, **Use fewer furnace loads**. | This goal gets down to twelve loads. But now two orders are late. The planner has to choose. | 12 loads and 2 late orders in the same row. |

### Scene 7. A person decides (Planner decision)

| Do | Say | Must be on screen |
| --- | --- | --- |
| Under **Planner decision**, select **Accept for release review**. Paste the reason: `No late orders and fewer furnace loads. The last order may finish 3 hours later.` Click **Record decision**. | So the planner decides, and writes down why. Nothing goes to the floor yet. A named administrator has to release it. | "Accepted for release review" with the reason. |

### Scene 8. Can we promise this date? (Scenario lab)

| Do | Say | Must be on screen |
| --- | --- | --- |
| Click **Scenario lab**. The tab **Check a delivery date** is open. Enter part number `IF-AER-011`, quantity `20`, priority `5 (highest)`, needed by hour `48`. | Now sales asks: a customer needs twenty parts in two days. Can we promise that? | The five fields, filled in. |
| Click **Check date**. | IndoFlow plans the open orders twice: without this one, and with it. | The search running. |
| Point at the answer, then **The cost**. | Yes. It would finish before hour twenty-three. But one open order would become late. Better to know that before you promise. | "Yes. 20 of IF-AER-011 would finish at hour 22.75" and "The cost: 1 open order would become late." |

### Scene 9. A furnace goes down (Scenario lab)

| Do | Say | Must be on screen |
| --- | --- | --- |
| Click the tab **Plan for a disruption**. Under **Machine unavailable**, choose **F-3 · Sintering · Plant-B**. Click **Run scenario**. | And if a furnace goes down? I take out furnace three, and plan again. | F-3 selected, then the search running. |
| Point at the result, then the note under **Affected orders**. | One order becomes late, and the last order finishes two and a quarter hours later. Some orders at the other plant move too. That can come from the search itself, and the screen says so. | "With F-3 down, 1 more order is late. The last order finishes 2.25 h later." and the note about Plant-A. |

### Scene 10. Above ERP and MES (Order trace)

| Do | Say | Must be on screen |
| --- | --- | --- |
| Click **Order trace**. Under **Work order**, choose **WO-DEMO-034**. | Back to order thirty-four, with its planned route. | The five planned steps. Molding is marked "order is here". |
| Point at **Shop-floor events**. | When your shop floor sends real times, they appear here, under the plan. IndoFlow sits above your ERP and MES. It reads from them, and never changes their records. | The **Shop-floor events** panel. It is empty in the demo. |

### Scene 11. The ask (Flow board)

| Do | Say | Must be on screen |
| --- | --- | --- |
| Click **Flow board**. Stop moving the mouse. | This was made-up data, so it cannot show what you would gain. For that, I need one past week of your own orders, and the plan your team really used. We compare the two offline, with your planner. Can we do that? | The board and the synthetic label. Hold for two seconds at the end. |

If you run long, cut scene 2 first, then the last sentence pair of scene 9, about the other plant.

## Numbers to expect

Measured on 2026-12-22 in Microsoft Edge at 1920 × 1080, through `scripts/start_demo.py`. Every full run gave the same numbers, on several newly created databases.

| Screen | What it shows |
| --- | --- |
| Flow board | 40 open orders (Plant-A 19, Plant-B 21), 21 at Molding, 3 on quality hold, 12 due within 72 h |
| Schedule optimizer, Balanced | Late orders 6 → 0. Priority-weighted late hours 514.1 → 0. Furnace loads 29 → 15. Average fill 16.3% → 31.9%. Last order finishes 124.5 → 127.5 h. Orders are 6.2 h older on average when they finish. |
| Checks | 12 independent rule checks passed on 152 operations and 37 orders. Valid plan, not proven best. |
| What changed | 12 orders finish earlier, 20 later, 5 at the same hour |
| WO-DEMO-034 | FIFO: hour 109, 21.7 h late, due hour 87.3. Proposed: hour 50.5. |
| WO-DEMO-031 | FIFO: hour 122.5, 50.9 h late. Proposed: hour 54.75. It shares the F-3 load with WO-DEMO-034, hour 38.25 to 49. |
| Compare goals | See the table below |
| Date check: 20 × IF-AER-011, priority 5, hour 48 | Finishes at hour 22.75, 25.25 h early. 1 open order becomes late (WO-DEMO-006). 18 open orders finish later. |
| F-3 down for the whole plan | Late orders 0 → 1 (WO-DEMO-032). Last order finishes 127.5 → 129.75 h. 10 of the 19 affected orders are at Plant-A. |

| Goal | Late orders | Furnace loads | Average fill | Last order finishes | Status |
| --- | --- | --- | --- | --- | --- |
| FIFO reference | 6 | 29 | 16.3% | 124.5 h | Reference only |
| Balanced | 0 | 15 | 31.9% | 127.5 h | Not proven best |
| Prioritize due dates | 0 | 15 | 31.9% | 125.75 h | Not proven best |
| Prioritize earlier completion | 0 | 30 | 15.7% | 125.75 h | Not proven best |
| Maximize on-time orders | 0 | 29 | 16.2% | 127.5 h | Proven best for this goal |
| Use fewer furnace loads | 2 | 12 | 39.8% | 127.5 h | Not proven best |

Search times on the development computer: optimization 2 to 4 seconds, goal comparison 8 to 12, date check 4 to 12, furnace outage 5 to 6. A busy computer takes longer and still shows the same plans, but only up to a limit: each plan search has a safety stop of about 11 seconds. On a very busy computer one test reached it. The goal comparison took more than 40 seconds, and the date check then said hour 24.75 and 2 late orders.

So do not use a take when a number differs from the tables, when a search takes four times longer than above, or when the screen says that another run can give a different plan or answer. That line is under the goal table and at the end of the scenario pages. Close programs, start the demo again and record that scene and every later scene again.

## Ten hard questions

**1. Is this the optimal plan?**
No, and the screen says so: "Valid plan, not proven best". The search stopped before it could prove that nothing better exists. Under **Details behind this plan → Method and solver figures** you can see how far away a better plan could be: its planning score could be at most 37.8% lower, and lower is better. What is confirmed is that the plan follows every rule in the model.

**2. Why does "Prioritize due dates" finish earlier than "Balanced"?**
Because neither search finished. Here the due-dates plan is as good as the Balanced plan or better on every measure in the table. So the Balanced search missed a plan that is better on those measures. That is exactly what "not proven best" means, and why the planner compares goals before choosing.

**3. Is this our data? Is the reference how we work?**
No to both. The orders, times, machines and due dates are made up. The reference is a simple first come, first served plan. Your planners surely do more than that, so do not read the difference as your gain.

**4. What would it save us?**
I do not know, and this demo cannot show it. That is the reason for the offline review: one past week of your orders, your real plan beside IndoFlow's plan, checked by your planner.

**5. Can it release work or change our ERP?**
It cannot release work by itself. A planner records a decision, and a named administrator releases the plan. Your ERP or MES then collects the released plan. IndoFlow does not write to your ERP. In this demo, release is not set up at all.

**6. What do you need from our ERP?**
Open orders with quantity, due date, priority, current step, route, alloy and furnace recipe. Machines with their capacity and qualifications. Shifts and planned closures. A CSV export is enough to start. The full list is in [DATA_REQUEST.md](DATA_REQUEST.md).

**7. What happens with bad data?**
A row that breaks a rule is rejected, with its row number and the reason. The good rows still load. You can preview an import before you save it. But software cannot see that a cycle time is plausible and wrong. Your planner has to check those values with us.

**8. Why do plans at the other plant move when only one furnace is down?**
IndoFlow plans both plants together, and it searches again from the start for each case. The search stops before it proves the best plan, so it can land on a different, equally valid plan for the other plant. So those moves can come from the search and not from the furnace. The screen says this next to the list.

**9. Who pays for the better result?**
In this plan, 20 of 37 orders finish later than in the reference, one of them by about 104 hours. All of them are still on time. The last order finishes 3 hours later. In the date check, one existing order becomes late. The plan always shows these costs.

**10. Does it work with thousands of orders?**
This demo has 40 orders. For larger cases IndoFlow switches to faster planning rules. Those plans pass the same checks but are not proven best. We tested up to 1,000 synthetic orders on 45 machines. We have not tested your volume with your data.

Three details a careful viewer may notice:

- **Furnace fill is only 32%.** It is the parts loaded, as a share of the rated capacity of all planned loads. It is a planning figure, not measured furnace use. The made-up lots are small, and only lots with the same recipe can share a load.
- **"… the plan cannot be released until they are."** This yellow note is above the timeline. One order moves between the plants, and the demo has no truck and dock capacity. So a planner can accept this plan, but nobody can release it yet.
- **"Not signed in (local demo)" under the recorded decision.** The demo has no sign-in. With sign-in set up, the planner's name is there.

## Do not say

- Any saving, payback or percentage for the company. The data is synthetic.
- "Optimal" or "best possible". The one exception is a plan the screen calls "Proven best for this goal".
- That the FIFO reference is how the company plans today.
- "Autonomous", "AI decides" or "Factory OS". IndoFlow proposes. People decide.
