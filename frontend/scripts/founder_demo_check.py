"""Pre-recording and pre-meeting check of the founder demo (docs/CEO_DEMO.md, Script A).

Starts a private API and Vite on ephemeral ports with a temporary SQLite
database, loads the compact synthetic profile through the UI, walks the demo,
saves screenshots and prints the numbers to read aloud, as the screen shows them.

Run from the repository root:
    python frontend/scripts/founder_demo_check.py --screenshots "$env:TEMP\\indoflow-demo-check"
    python frontend/scripts/founder_demo_check.py --video --screenshots "$env:TEMP\\indoflow-video-check"

--video uses the exact settings of the recorded demo: deterministic search, a
120 second solve deadline, a date check for 20 x IF-AER-011 at priority 5 due
hour 48 and an outage of F-3. It also runs the optimizer a second time, and it
exits non-zero on a console error, on a plan from the dispatch fallback, on a
failed or missing rule check, on a search that is not repeatable, or when the
second run gives a different plan or different metrics.

Requires Python Playwright, Microsoft Edge, npm dependencies and the root .venv.
Nothing is written to the repository or to any existing database.
"""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_real_api import free_port, ready  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / 'frontend'
SYNTHETIC_LABEL = 'Synthetic demo data · assumed values'
QUANTITY = 20
PRIORITY = 5
VIDEO_SKU = 'IF-AER-011'
VIDEO_DUE_HOUR = 48
VIDEO_OUTAGE = 'F-3'
VIDEO_DEADLINE_SECONDS = 120
# A shell setting left over from other work would change the recorded numbers.
SOLVER_SETTINGS = ('INDOFLOW_MAX_SOLVER_SECONDS', 'INDOFLOW_CP_SAT_MODEL_BUDGET',
                   'INDOFLOW_PLANNING_STEP_MINUTES')
# A deterministic objective comparison runs five searches in one request.
WAIT_MS = (VIDEO_DEADLINE_SECONDS + 30) * 1000


def step(label, started):
    print(f'PASS {time.perf_counter() - started:5.1f}s  {label}', flush=True)


def said(title, *locators):
    """Print the text a presenter would read, taken from the screen itself."""
    print(f'\n  [{title}]')
    for locator in locators:
        for element in locator.all():
            for line in element.inner_text().splitlines():
                words = ' '.join(line.split())
                if words:
                    print(f'    {words}')


def said_tiles(title, tiles):
    print(f'\n  [{title}]')
    for tile in tiles.all():
        print(f'    {" ".join(tile.inner_text().split())}')


def used_fallback(status):
    return status is None or status.startswith('HEURISTIC') or 'FALLBACK' in status


def check_solve(problems, name, provenance):
    """Record a failed rule check, a dispatch fallback or a search the clock ended."""
    if not (provenance.get('validation') or {}).get('passed'):
        problems.append(f'{name}: the independent rule checks did not pass or were not recorded')
    if provenance['method'] != 'FIFO_BASELINE' and used_fallback(provenance['solver_status']):
        problems.append(f'{name}: dispatch fallback ({provenance["solver_status"]})')
    if provenance.get('reproducible') is not True:
        problems.append(f'{name}: the search was not repeatable ({provenance["solver_status"]})')


# How long a search took differs on every run and is not a figure of the plan.
TIMINGS = ('solver_wall_time_seconds',)


def plan_figures(optimization):
    """Everything about a result that must be the same when the same run is repeated."""
    figures = {}
    for plan in ('baseline', 'optimized'):
        run = optimization['comparison'][plan]
        figures[plan] = {key: value for key, value in run.items()
                         if key not in ('schedule_version_id', 'provenance', *TIMINGS)}
        for key in ('solver_status', 'objective_value'):
            figures[plan][key] = run['provenance'].get(key)
        figures[f'{plan} operations'] = sorted(
            (op['work_order_id'], op['stage'], op['resource_id'], op['start_hour'], op['end_hour'])
            for op in optimization['gantt'][plan])
    return figures


def request_json(page, path, click):
    """Click, then return the answer of the API request it started."""
    with page.expect_response(lambda response: response.url.endswith(path), timeout=WAIT_MS) as result:
        click()
    response = result.value
    if not response.ok:
        raise SystemExit(f'{path} failed with HTTP {response.status}: {response.text()}')
    return response.json()


def walk(page, shots, args, problems):
    started = time.perf_counter()
    nav = page.get_by_role('navigation', name='Pages')

    def open_page(name, heading=None):
        nav.get_by_role('button', name=name).click()
        expect(page.get_by_role('heading', name=heading or name, level=1)).to_be_visible()

    page.get_by_role('button', name='Load synthetic demo data').first.click()
    expect(page.get_by_text(SYNTHETIC_LABEL)).to_be_visible(timeout=60000)
    expect(page.get_by_role('heading', name='Production flow overview')).to_be_visible()
    expect(page.get_by_role('table', name='Open work orders by plant and current stage')).to_be_visible()
    page.screenshot(path=str(shots / '1-flow-board.png'), full_page=True)
    step('Flow board shows the compact synthetic profile', started)
    said('Label in the top bar', page.locator('.topbar .data-chip'))
    said('Flow board', page.locator('.board-headline'))
    said_tiles('Flow board figures', page.locator('.board-tiles .tile'))
    said('Open orders by plant and stage', page.locator('.flow-table tr'), page.locator('.flow-foot'))
    said('Needs a decision and due next', page.locator('.board-decisions li'), page.locator('.board-due tbody tr'))

    inbox = request_json(page, '/api/exceptions', lambda: open_page('Needs decision'))
    if inbox['total']:
        expect(page.get_by_role('list', name='Exceptions needing a decision')).to_be_visible()
    else:
        expect(page.get_by_text('Nothing needs a decision right now')).to_be_visible()
    page.screenshot(path=str(shots / '2-needs-decision.png'), full_page=True)
    step(f'Needs decision lists {inbox["total"]} exceptions', started)
    said('Needs decision', page.locator('#inbox-list-heading'), page.locator('.inbox-filters'),
         page.locator('.inbox-item h3'))

    open_page('Schedule optimizer')
    run_button = page.get_by_role('button', name='Run optimization')
    optimization = request_json(page, '/api/schedule/optimize', run_button.click)
    summary = page.get_by_role('region', name='Decision summary')
    expect(summary).to_contain_text('independent rule check', timeout=60000)
    expect(summary).to_contain_text('Priority-weighted late hours')
    for plan, name in (('baseline', 'FIFO reference'), ('optimized', 'Proposed plan')):
        check_solve(problems, name, optimization['comparison'][plan]['provenance'])
    page.screenshot(path=str(shots / '3-optimizer.png'), full_page=True)
    provenance = optimization['comparison']['optimized']['provenance']
    step(f'Optimizer: {provenance["method"]} {provenance["solver_status"]}, '
         f'search {provenance["solve_elapsed_ms"] / 1000:.1f} s', started)
    said('Verdict', page.locator('.plan-verdict'), page.locator('.plan-cost'))
    said_tiles('FIFO reference to proposed plan', page.locator('.plan-tiles .tile'))
    said('Method, checks and cautions', page.get_by_role('list', name='Plan status').get_by_role('listitem'),
         summary.get_by_role('note'))
    said('What changed', page.locator('.plan-changes'))
    checks = page.locator('details', has=page.locator('summary', has_text='Independent rule checks'))
    checks.locator('summary').click()
    said('Rule checks', checks.locator('.disclosure-body'))
    checks.locator('summary').click()

    goals = page.get_by_role('button', name='Compare goals')
    objectives = request_json(page, '/api/schedule/objectives', goals.click)
    table = page.get_by_role('table', name='Measures of the FIFO reference and the plan for each planning goal')
    expect(table).to_be_visible(timeout=60000)
    for option in objectives['options']:
        if used_fallback(option['solver_status']):
            problems.append(f'Goal {option["profile"]}: dispatch fallback ({option["solver_status"]})')
        if option['reproducible'] is not True:
            problems.append(f'Goal {option["profile"]}: the search was not repeatable')
    said('Planning goals', page.locator('.goal-summary'), table.locator('tr'), page.locator('.goal-footnote'))
    page.get_by_role('radio', name='Accept for release review').check()
    page.get_by_label('Reason').fill('Preflight check: trade-off reviewed with the planner')
    page.get_by_role('button', name='Record decision').click()
    expect(page.get_by_role('list', name='Recorded decisions')).to_contain_text('Preflight check')
    page.screenshot(path=str(shots / '4-goals-and-decision.png'), full_page=True)
    step('Planning goals compared and a planner decision recorded', started)

    open_page('Scenario lab')
    page.get_by_role('tab', name='Check a delivery date').click()
    sku = VIDEO_SKU if args.video else page.locator('#order-promise-skus option').first.get_attribute('value')
    due = VIDEO_DUE_HOUR if args.video else 72
    page.get_by_label('Part number', exact=True).fill(sku)
    page.get_by_label('Quantity', exact=True).fill(str(QUANTITY))
    page.get_by_label('Priority', exact=True).select_option(str(PRIORITY))
    page.get_by_label('Needed by hour').fill(str(due))
    quote = request_json(page, '/api/schedule/promise',
                         page.get_by_role('button', name='Check date').click)
    verdict = page.locator('#date-check-verdict')
    expect(verdict).to_be_visible(timeout=60000)
    if quote['validation_passed'] is not True:
        problems.append('Date check: the independent rule checks did not pass')
    if used_fallback(quote['method']):
        problems.append(f'Date check: dispatch fallback ({quote["method"]})')
    if quote.get('reproducible') is not True:
        problems.append('Date check: the search was not repeatable')
    page.screenshot(path=str(shots / '5-date-check.png'), full_page=True)
    step(f'Date check for {QUANTITY} x {sku} at priority {PRIORITY}, due hour {due}: {quote["method"]}', started)
    date = page.locator('#lab-panel-date')
    said('Date check', date.locator('.lab-asked'), verdict, date.locator('.lab-cost'))
    said_tiles('Date check figures', date.locator('.tile'))
    said('Orders that would finish later', date.locator('#date-check-orders + p'),
         date.locator('.lab-note'),
         date.locator('section[aria-labelledby="date-check-orders"] tr'))

    page.get_by_role('tab', name='Plan for a disruption').click()
    machine = page.get_by_label('Machine unavailable', exact=True)
    options = machine.locator('option').all_text_contents()
    label = next((text for text in options if text.startswith(f'{args.outage_resource} ')), None)
    if label is None:
        raise SystemExit(f'{args.outage_resource} is not an active resource in the demo profile')
    machine.select_option(label=label)
    scenario = request_json(page, '/api/schedule/simulate',
                            page.get_by_role('button', name='Run scenario').click)
    result = page.get_by_role('region', name=re.compile('^With .* down,'))
    expect(result).to_contain_text('Affected orders', timeout=60000)
    for run, name in (('reference', 'Outage, without the change'), ('scenario', 'Outage, with the change')):
        check_solve(problems, name, scenario['provenance'][run])
    page.screenshot(path=str(shots / '6-outage.png'), full_page=True)
    step(f'Scenario lab replans around {args.outage_resource}: '
         f'{scenario["provenance"]["scenario"]["solver_status"]}', started)
    said('Outage', result.locator('.lab-asked'), page.locator('#scenario-verdict'),
         result.locator(':scope > .lab-cost, :scope > .lab-note'))
    said_tiles('Outage figures', result.locator('.tile'))
    affected = result.locator('section[aria-labelledby="scenario-orders"]')
    said('Affected orders', affected.locator('.panel-heading p'), affected.locator('.lab-note'),
         affected.locator('tr'))

    open_page('Order trace')
    expect(page.get_by_role('region', name='Order', exact=True).locator('.trace-facts')).to_be_visible()
    page.screenshot(path=str(shots / '7-order-trace.png'), full_page=True)
    step('Order trace loads by itself', started)

    open_page('Factory data')
    expect(page.get_by_role('heading', name=re.compile('^Work orders'))).to_be_visible()
    page.get_by_role('tab', name='Saved schedules').click()
    expect(page.get_by_role('button', name=re.compile('^Open ')).first).to_be_visible()
    page.get_by_role('tab', name='Readiness').click()
    expect(page.locator('.readiness-verdict')).to_be_visible()
    page.screenshot(path=str(shots / '8-factory-data.png'), full_page=True)
    step('Factory data tabs load by themselves', started)
    said('Data readiness', page.locator('.readiness-verdict'))
    said_tiles('Data readiness figures', page.locator('#data-panel-readiness .tile'))

    if args.video:
        open_page('Schedule optimizer')
        repeat = request_json(page, '/api/schedule/optimize', run_button.click)
        expect(run_button).to_be_enabled()
        first_id = optimization['comparison']['optimized']['schedule_version_id']
        if repeat['comparison']['optimized']['schedule_version_id'] == first_id:
            problems.append('Second optimize run: the API answered with the first run again')
        before, after = plan_figures(optimization), plan_figures(repeat)
        for name, first in before.items():
            second = after[name]
            if first == second:
                continue
            if 'operations' in name:
                detail = 'machines or times differ'
            else:
                detail = ', '.join(f'{key} {first.get(key)} -> {second.get(key)}'
                                   for key in sorted(first.keys() | second.keys())
                                   if first.get(key) != second.get(key))
            problems.append(f'Second identical optimize run gave a different {name}: {detail}')
        for plan, name in (('baseline', 'FIFO reference'), ('optimized', 'Proposed plan')):
            check_solve(problems, f'Second run, {name}', repeat['comparison'][plan]['provenance'])
        step('Second identical optimize run compared with the first', started)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--screenshots', type=Path, required=True, help='Directory outside the repository.')
    parser.add_argument('--video', action='store_true',
                        help='Use the recorded demo settings and fail on anything that would spoil a take.')
    parser.add_argument('--outage-resource', help='Machine to take out in the scenario lab (default F-1).')
    parser.add_argument('--headed', action='store_true', help='Show the browser while the check runs.')
    args = parser.parse_args()
    if args.video and args.outage_resource:
        parser.error(f'--video always takes out {VIDEO_OUTAGE}')
    args.outage_resource = VIDEO_OUTAGE if args.video else args.outage_resource or 'F-1'
    shots = args.screenshots.resolve()
    if shots.is_relative_to(ROOT.resolve()):
        parser.error('--screenshots must be outside the repository')
    shots.mkdir(parents=True, exist_ok=True)
    # The screen text holds arrows and dots that a Windows console code page cannot print.
    sys.stdout.reconfigure(errors='replace')

    problems, console_errors = [], []
    with tempfile.TemporaryDirectory(prefix='indoflow-demo-check-', ignore_cleanup_errors=True) as tmp:
        api_port, web_port = free_port(), free_port()
        while web_port == api_port:
            web_port = free_port()
        api_url, web_url = f'http://127.0.0.1:{api_port}', f'http://127.0.0.1:{web_port}'
        env = os.environ.copy()
        env.update(DATABASE_URL='sqlite+aiosqlite:///' + (Path(tmp) / 'demo.db').as_posix(),
                   APP_ENV='development', INDOFLOW_API_TOKEN='', INDOFLOW_ADMIN_TOKEN='',
                   VITE_ENABLE_DEMO_SEED='true', INDOFLOW_VITE_CACHE_DIR=str(Path(tmp) / 'vite'))
        if args.video:
            for name in SOLVER_SETTINGS:
                env.pop(name, None)
            env.update(INDOFLOW_DETERMINISTIC_SEARCH='true',
                       INDOFLOW_SOLVE_DEADLINE_SECONDS=str(VIDEO_DEADLINE_SECONDS))
        log = open(Path(tmp) / 'servers.log', 'w', encoding='utf-8')
        processes = []
        try:
            processes.append(subprocess.Popen(
                [str(ROOT / '.venv' / 'Scripts' / 'python.exe'), '-m', 'uvicorn', 'main:app',
                 '--host', '127.0.0.1', '--port', str(api_port)],
                cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT))
            ready(api_url + '/health', processes[-1])
            processes.append(subprocess.Popen(
                ['node', str(FRONTEND / 'node_modules' / 'vite' / 'bin' / 'vite.js'),
                 '--host', '127.0.0.1', '--port', str(web_port), '--strictPort'],
                cwd=FRONTEND, env=env, stdout=log, stderr=subprocess.STDOUT))
            ready(web_url, processes[-1])
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel=os.environ.get('BROWSER_CHANNEL', 'msedge'),
                                                     headless=not args.headed)
                page = browser.new_page(viewport={'width': 1440, 'height': 900})
                page.set_default_timeout(60000)
                page.on('dialog', lambda dialog: dialog.accept())
                page.on('console', lambda message: message.type == 'error'
                        and console_errors.append(f'{message.text} {message.location.get("url", "")}'))
                page.on('pageerror', lambda error: console_errors.append(str(error)))

                def route_api(route):
                    path = '/' + route.request.url.split('/', 3)[3]
                    route.fulfill(response=route.fetch(url=api_url + path, timeout=WAIT_MS))
                page.route('**/api/**', route_api)
                page.goto(web_url + '/#board')
                walk(page, shots, args, problems)
                browser.close()
        finally:
            # The venv's python.exe starts a child process, so stop each whole tree.
            for process in reversed(processes):
                if process.poll() is None:
                    subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                                   capture_output=True, check=False)
                process.wait(timeout=20)
            log.close()

    problems += [f'Console error: {text}' for text in console_errors]
    print(f'\nScreenshots: {shots}')
    if problems:
        print(f'\n{"FAIL" if args.video else "WARNING"}: {len(problems)} problem(s)')
        for problem in problems:
            print(f'  - {problem}')
        # A rehearsal without --video may differ run to run; only a failed rule check stops it.
        if args.video or any('rule checks' in problem for problem in problems):
            raise SystemExit(1)
    elif args.video:
        print('\nPASS: no console errors, no dispatch fallback, every rule check passed, '
              'and the second optimize run matched the first.')


if __name__ == '__main__':
    main()
