# Public manufacturing data validation

Use the checks below to verify Gantt layout and browser interactions with published manufacturing records. The layout check uses local files. The populated browser check starts the real application API with a new temporary database.

## Sources and coverage

- Gabriel Azevedo David, Kaiser Werlly Miranda Monson, and Celso de Araujo Soares Junior published a bottling-line downtime log. The check uses all 1,388 records across 55 days. It converts the recorded Excel wall-clock fractions to hours within each recorded day and checks the recorded duration. [Zenodo record](https://zenodo.org/records/18146866)
- Frank Engelmann and Robert H. Schmitt published CNC machine telemetry from series production. The November 26, 2021 file contains 12,388 readings. The check derives 124 observed spans by joining adjacent readings with the same phase and a positive gap of at most five seconds. It skips 225 adjacent pairs at phase changes, duplicate timestamps, or longer gaps. [Zenodo record](https://zenodo.org/records/10853254)
- Duygu Yilmaz Eroglu published a textile scheduling instance with 100 orders, 5 families, 10 machines, and 25 family changeover entries. The check verifies unique IDs and family references. The file has no realized machine assignments or operation timestamps. [Zenodo record](https://zenodo.org/records/15487235)
- Dafna Levy published recorded activity from a manufacturing ERP system. The check uses 4,534 positive-duration events across 31 recorded resources and 225 cases from January through March 2012. It excludes nine zero-duration events and checks the publisher's archive checksum. [4TU.ResearchData record](https://doi.org/10.4121/uuid:68726926-5ac5-4fab-b873-ee76ea412399)

The shared layout passed on 6,046 time intervals across 87 rows. Twenty rows contained overlapping events. The smaller bottling and CNC run also passed with 1,512 intervals across 56 rows and one row with overlaps. The check verified bar coordinates against record timestamps, separation of overlapping events, and lane count against independently measured peak concurrency.

## Run in PowerShell

From the repository's `frontend` directory, use Python 3.10 or later and Node 24. The files stay in `$env:TEMP`.

```powershell
$dataPath = Join-Path $env:TEMP 'IndoFlow-public-data'
New-Item -ItemType Directory -Force -Path $dataPath | Out-Null
curl.exe --fail --location --output (Join-Path $dataPath 'production_raw.xlsx') 'https://zenodo.org/records/18146866/files/production_raw.xlsx?download=1'
curl.exe --fail --location --output (Join-Path $dataPath 'Data_from_2021-11-26.csv') 'https://zenodo.org/records/10853254/files/Data_from_2021-11-26.csv?download=1'
curl.exe --fail --location --output (Join-Path $dataPath 'textile-dataset.rar') 'https://zenodo.org/records/15487235/files/Dataset.rar?download=1'
curl.exe --fail --location --output (Join-Path $dataPath 'manufacturing-erp.zip') 'https://data.4tu.nl/file/12697997/24045434'
tar.exe -xf (Join-Path $dataPath 'textile-dataset.rar') -C $dataPath Dataset/Data_i100_f5_k10
python scripts/public_data_records.py $dataPath --include-erp
node scripts/validate-public-timeline.mjs (Join-Path $dataPath 'observed-timeline.json') --include-erp
```

Omit `--include-erp` from both commands to repeat the smaller run.

## Browser measurement

With frontend dependencies, Python Playwright and Microsoft Edge installed, run from the `frontend` directory after the layout check:

```powershell
python scripts/measure-public-gantt.py (Join-Path $dataPath 'observed-timeline.json')
```

The runner builds the app's Gantt component and styles in a local test page. Source groups supply the row labels, and record IDs stand in for work-order IDs in this benchmark. The browser checks that the bars announce “Status unavailable” and that both status filters exclude them. It reaches the last page, confirms that each page renders at most 100 bars, and checks zoom and filter reset. At each viewport it also checks that the resource and work-order menus show a bounded set of choices, that typing finds a record beyond the first 50, and that Tab moves from search to the matching menu.

The table shows the median and maximum in milliseconds from five runs per viewport with 6,046 intervals in headless Edge 158 on this Windows PC. Initial render starts immediately before React mount and ends two animation frames after the bars enter the page. Interactions are measured from the browser event through two animation frames. Each resulting state is verified separately. These measurements cover the component with local records and exclude download, API and solver time.

| Viewport | Initial render | Next page | Zoom | Resource filter | Clear filters | Work-order search |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Desktop 1440 × 900 | 32.8 / 65.6 | 12.1 / 15.1 | 7.8 / 7.9 | 14.8 / 16.2 | 13.0 / 13.1 | 7.9 / 9.0 |
| Laptop 1280 × 800 | 28.2 / 53.4 | 9.1 / 11.7 | 6.9 / 7.1 | 8.9 / 9.9 | 10.2 / 11.2 | 6.7 / 8.1 |
| Tablet 768 × 1024 | 23.0 / 47.9 | 8.8 / 10.9 | 5.9 / 6.6 | 8.4 / 8.9 | 9.5 / 10.1 | 7.1 / 7.9 |
| Phone 390 × 844 | 22.8 / 48.0 | 9.0 / 10.8 | 5.5 / 7.1 | 8.5 / 8.9 | 9.7 / 9.9 | 6.1 / 6.4 |

## Populated browser check with public orders

The public textile instance contains 100 orders, five product families and ten machines from a textile dyeing case study. The browser fixture uses the published order IDs, family IDs, processing times, due dates and machine IDs. It uses one modeled minute per source time unit because the source unit was unconfirmed. It maps each order to one operation at Finishing, sets its quantity to one and treats all ten machines as interchangeable and continuously available. The fixture omits the source machine capacities, job weights, and 25 family changeover values. This is a browser and API check on adapted manufacturing data. The original textile scheduling problem and factory-specific MIM acceptance require separate evidence. [Published dataset](https://zenodo.org/records/15487235)

Download `textile-dataset.rar` with the command above. With the local backend Python environment, Playwright, Edge and frontend dependencies installed, run from the repository root. Set `$axeScript` to the absolute path of a local `axe.min.js`.

```powershell
$textileArchive = Join-Path $env:TEMP 'IndoFlow-public-data\textile-dataset.rar'
$screenshots = Join-Path $env:TEMP 'IndoFlow-public-browser-check'
python frontend/scripts/browser_real_api.py --public-textile-archive $textileArchive --axe-script $axeScript --screenshots $screenshots
```

The runner checks the archive checksum and creates a new SQLite database in a temporary directory. Edge verified the Flow Board, proposed schedule and FIFO comparison, keyboard access to operation details, an outage of `PUBLIC-TEXTILE-M1`, and reset. All 100 orders appeared exactly once in each of the four plans. The baseline used the selected machine, the outage plan avoided it, and the reset plan matched the optimized timeline. With the model-size budget, the optimizer reported `CP_SAT`. The Chromium accessibility tree exposed the assertive error after a simulated HTTP 503 and the polite completion message after a successful retry against the API. Edge also found `PUBLIC-TEXTILE-J99` beyond the first 50 work orders by entering its order number in lowercase.

Set `$env:INDOFLOW_PLANNING_STEP_MINUTES = '5'` before running the same command to check the five-minute grid. Edge checked exact five-minute timed-outage and due-date inputs, the times shown in the result, and the schedule effects. Each plan scheduled all 100 orders. Comparison, reset, and axe checks passed. The contrast follow-up measured 879 flagged text targets in the combined scenario, with a minimum ratio of 5.33:1.

The first axe-core 4.14.1 run found an accessible name issue on the stage Help buttons. The buttons now include their visible label in their accessible names. The timeline filters also expose a named group. The browser verified that the larger targets in the operation list meet the minimum size, open the same details as the proportional bars and restore focus. The scan reports the chart targets covered by this exception and continues to check all other targets. [WCAG 2.2 target-size guidance](https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html)

Axe marked short or partly obscured text for contrast review. A follow-up in Edge used `scripts/measure_contrast.py` to check the computed foreground and solid background colors for every flagged node in the optimizer timeline and outage scenario. All 375 optimizer nodes measured at least 5.63:1 and all 569 outage nodes measured at least 6.04:1. This check covered the public fixture in those two views. Narrator review with approved plant data remains open.

The 390 px browser run submitted a full outage, a timed outage, a rush order and a manual due date change together. It verified duplicate rejection, the exact API request, outage and due date effects, keyboard focus, and reset. Axe reported zero unresolved violations after the browser verified equivalent timeline controls. The runner measured solid-color text for all 803 targets axe flagged for contrast review. All measured pairs passed, with a minimum of 5.33:1. This measurement covers the combined scenario view on the public fixture.

Edge also verified that the selected operation stayed open after switching to the comparison plan, where the operation had a different placement. Closing the details restored keyboard focus to the operation in the new plan.

Use the [public-order rehearsal](../../docs/CEO_DEMO.md#five-minute-practice-with-public-orders) to open the same workspace in a visible Edge window.

## Observed machine runtime

The NIST Smart Manufacturing Systems testbed publishes MTConnect observations from a Hurco CNC machine. This sample contains 14 `Execution` observations for `Hurco04-path_5` and seven `ACTIVE` intervals with recorded end times. Adding the time from each `ACTIVE` observation to the next observation gives 37 minutes and 24.656250 seconds. IndoFlow's interval and runtime calculation returned the same total. [NIST MTConnect sample](https://github.com/usnistgov/smstestbed/blob/968279f14ebe96c03c8877eeb1901cf6b4c8fbab/tdp/mtc/MTConnect/Cover-Hurco04-01of20.xml)

The downloaded XML has SHA-256 `fb0543402a305067e9f387d21b3a0f8c3176bc844adc29c642c5466d1aa71d92`. The sample provides observed runtime for the closed intervals. A utilization percentage requires confirmed telemetry coverage and the matching historical operating calendar.

## Published MIM process evidence

- A published study of stainless steel 17-4PH reports 90 minutes of solvent debinding, a 60-minute thermal debinding hold and a 90-minute sintering hold. Use these as examples of individual lab steps. A plant calendar needs the full time a resource is reserved, including any loading, heating and cooling. [Supriadi et al.](https://scholar.ui.ac.id/en/publications/argon-atmospheric-sintering-process-of-stainless-steel-17-4-preci/)
- A separate MIM study conducted thermal debinding and sintering in the same furnace. Ask the plant planner whether these stages share a continuous furnace reservation for each route, and when the next batch can start. These decisions affect the model's capacity and outage behavior. [Mas’ooda et al.](https://www.ukm.my/jkukm/wp-content/uploads/2020/3204/07.pdf)
- Furnace manufacturers describe continuous production as sequential throughput and batch production as separate cycles. Continuous sintering can overlap compatible loads. The plant must supply the qualified recipes, feed spacing, in-furnace quantity limit, full residence time, and shutdown rules. A multiple-recipe lane also needs an approved setup time after it drains. Combined debinding and sintering in one continuous reservation needs a plant-specific model. [Elnik Systems](https://www.elnik.com/technical-articles/batch-furnace-vs.-continuous-furnace), [Indo-MIM](https://www.indo-mim.com/machining-and-finishing/)

The public sources reviewed did not include a MIM order book with matching routes, due dates, capacities, and operating calendars. These studies support planner review questions. Plant records supply scheduling inputs, and the planner confirms how they map to IndoFlow.

## Verify an approved historical snapshot

The populated API browser flow requires metal injection molding work orders, due dates, machine capabilities, routes and calendars under the backend contract. A published visit to INDO-MIM's San Antonio plant describes how it links batch IDs to machines and orders, but provides no downloadable work orders, timestamps or calendars. [PIM International plant report](https://www.pim-international.com/articles/indo-mim-in-north-america-scaling-mim-and-developing-binder-jetting-to-meet-evolving-market-needs/)

Ask the backend owner for a permission-cleared SQLite snapshot and the ID of an active resource with a feasible outage scenario. See [Backend requests](BACKEND_REQUESTS.md#permission-cleared-historical-mim-snapshot).

From the repository root, set `$approvedSnapshot` to the absolute path of the supplied SQLite file and `$outageResourceId` to the supplied resource ID. With the local Python environment, Playwright, Edge and frontend dependencies installed, run:

```powershell
python frontend/scripts/browser_real_api.py --historical-db $approvedSnapshot --outage-resource-id $outageResourceId
```

The script opens the snapshot read-only, copies it to a temporary directory and starts the API on that copy. The API saves the comparison there. The script checks the comparison and Gantt keyboard navigation. It verifies that both the outage and reset runs return schedules and echo the submitted inputs, that no outage operation is assigned to the unavailable resource, and that the reset result shows the cleared inputs. Screenshots are off by default. If the data owner approves captures, use `--screenshots` with a private folder outside both the frontend and backend checkouts. The runner rejects capture paths inside either checkout.

Add `--axe-script $axeScript` with the absolute path to a local `axe.min.js` to scan the populated flow board, selected operation details, optimizer timeline, outage scenario and scenario after resetting inputs. The scan reports rule IDs and counts for violations and manual review. Follow up with the [manual screen-reader check](FRONTEND_AUDIT.md#manual-screen-reader-check).
