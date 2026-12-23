"""Pre-meeting check of the founder demo (docs/CEO_DEMO.md, Script A).

Starts a private API and Vite on ephemeral ports with a temporary SQLite
database, loads the compact synthetic profile through the UI, runs the
optimizer and a furnace outage, checks the Decision Summary on both screens,
saves screenshots and prints presenter notes taken from the API responses.

Run from the repository root:
    python frontend/scripts/founder_demo_check.py --screenshots "$env:TEMP\\indoflow-demo-check"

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


def step(label, started):
    print(f'PASS {time.perf_counter() - started:5.1f}s  {label}')


def summary_notes(name, comparison_before, comparison_after, provenance):
    gap = provenance.get('optimality_gap_pct')
    print(f'  {name}: late orders {comparison_before["late_orders"]} -> {comparison_after["late_orders"]}, '
          f'priority-weighted late hours {comparison_before["weighted_tardiness_hours"]:.0f} -> '
          f'{comparison_after["weighted_tardiness_hours"]:.0f}, furnace batch fill '
          f'{comparison_before["furnace_batch_efficiency_pct"]}% -> {comparison_after["furnace_batch_efficiency_pct"]}%')
    print(f'  {name}: method {provenance["method"]} ({provenance["solver_status"]})'
          + (f', gap up to {gap:.0f}%' if gap is not None else ''))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--screenshots', type=Path, required=True, help='Directory outside the repository.')
    parser.add_argument('--outage-resource', default='F-1', help='Resource to take out in Scenario Lab.')
    parser.add_argument('--headed', action='store_true', help='Show the browser while the check runs.')
    args = parser.parse_args()
    shots = args.screenshots.resolve()
    if shots.is_relative_to(ROOT.resolve()):
        parser.error('--screenshots must be outside the repository')
    shots.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix='indoflow-demo-check-') as tmp:
        api_port, web_port = free_port(), free_port()
        while web_port == api_port:
            web_port = free_port()
        api_url, web_url = f'http://127.0.0.1:{api_port}', f'http://127.0.0.1:{web_port}'
        env = os.environ.copy()
        env.update(DATABASE_URL='sqlite+aiosqlite:///' + (Path(tmp) / 'demo.db').as_posix(),
                   APP_ENV='development', INDOFLOW_API_TOKEN='', INDOFLOW_ADMIN_TOKEN='',
                   VITE_ENABLE_DEMO_SEED='true')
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
                page.on('dialog', lambda dialog: dialog.accept())

                def route_api(route):
                    path = '/' + route.request.url.split('/', 3)[3]
                    route.fulfill(response=route.fetch(url=api_url + path, timeout=120000))
                page.route('**/api/**', route_api)
                started = time.perf_counter()

                page.goto(web_url + '/#board')
                page.get_by_role('button', name=re.compile('Load synthetic')).first.click()
                expect(page.get_by_text('Synthetic MIM scenario · assumed values')).to_be_visible(timeout=60000)
                expect(page.get_by_role('heading', name='Production flow overview')).to_be_visible()
                expect(page.get_by_role('table', name='Open work orders by plant and current stage')).to_be_visible()
                page.screenshot(path=str(shots / '1-flow-board.png'), full_page=True)
                step('Flow Board shows the compact synthetic profile', started)

                page.get_by_role('button', name='Schedule optimizer').click()
                with page.expect_response(lambda response: response.url.endswith('/api/schedule/optimize')) as result:
                    page.get_by_role('button', name='Run optimization').click()
                optimization = result.value.json()
                summary = page.get_by_role('region', name='Decision summary')
                expect(summary).to_contain_text('late order', timeout=60000)
                expect(summary).to_contain_text('Priority-weighted late hours')
                expect(summary.get_by_text('independent rule checks passed')).to_be_visible()
                assert optimization['comparison']['optimized']['provenance']['validation']['passed'] is True
                page.screenshot(path=str(shots / '2-optimizer.png'))
                step('Optimizer shows the Decision Summary and passed checks', started)

                with page.expect_response(lambda response: response.url.endswith('/api/schedule/objectives')) as result:
                    page.get_by_role('button', name='Compare goals').click()
                objectives = result.value.json()
                expect(page.get_by_role('table', name='Measures of the FIFO reference and the plan for each planning goal')
                       ).to_be_visible(timeout=60000)
                page.get_by_role('radio', name='Accept for release review').check()
                page.get_by_label('Reason').fill('Preflight check: trade-off reviewed with the planner')
                page.get_by_role('button', name='Record decision').click()
                expect(page.get_by_role('list', name='Recorded decisions')).to_contain_text('Preflight check')
                page.screenshot(path=str(shots / '2b-objectives-and-decision.png'), full_page=True)
                step('Objectives compared and a planner decision recorded', started)

                page.get_by_role('button', name='Scenario lab').click()
                sku = page.locator('#order-promise-skus option').first.get_attribute('value')
                page.get_by_label('Part number', exact=True).fill(sku)
                page.get_by_label('Quantity', exact=True).fill('20')
                page.get_by_label('Priority', exact=True).select_option('5')
                page.get_by_label('Needed by hour').fill('72')
                with page.expect_response(lambda response: response.url.endswith('/api/schedule/promise')) as result:
                    page.get_by_role('button', name='Check date').click()
                if result.value.status != 200:
                    raise SystemExit(f'Date check failed for {sku}: {result.value.text()}')
                quote = result.value.json()
                expect(page.get_by_role('heading', name=re.compile(r'would finish at hour'))).to_be_visible(timeout=60000)
                page.screenshot(path=str(shots / '3a-date-check.png'), full_page=True)
                step(f'Date check for 20 x {sku} at priority 5', started)

                page.get_by_role('tab', name='Plan for a disruption').click()
                machine = page.get_by_label('Machine unavailable', exact=True)
                options = machine.locator('option').all_text_contents()
                label = next((text for text in options if text.startswith(args.outage_resource)), None)
                if label is None:
                    raise SystemExit(f'{args.outage_resource} is not an active resource in the demo profile')
                machine.select_option(label=label)
                with page.expect_response(lambda response: response.url.endswith('/api/schedule/simulate')) as result:
                    page.get_by_role('button', name='Run scenario').click()
                scenario = result.value.json()
                result_region = page.get_by_role('region', name=re.compile('^With .* down,'))
                expect(result_region).to_contain_text('Affected orders', timeout=60000)
                noise = result_region.get_by_text('Losing a machine cannot improve').count() > 0
                page.screenshot(path=str(shots / '3-scenario.png'))
                step(f'Scenario Lab replans around {args.outage_resource}', started)

                with page.expect_response(lambda response: response.url.endswith('/api/exceptions')) as result:
                    page.get_by_role('button', name='Needs decision').click()
                inbox = result.value.json()
                expect(page.get_by_role('heading', name='Needs decision', level=1)).to_be_visible()
                if inbox['total']:
                    expect(page.get_by_role('list', name='Exceptions needing a decision')).to_be_visible()
                else:
                    expect(page.get_by_text('Nothing needs a decision right now')).to_be_visible()
                page.screenshot(path=str(shots / '4-needs-decision.png'), full_page=True)
                step(f'Needs decision lists {inbox["total"]} exceptions', started)
                browser.close()

            print('\nPresenter notes (read these numbers aloud; they come from this run):')
            summary_notes('Optimizer', optimization['comparison']['baseline'],
                          optimization['comparison']['optimized'], optimization['comparison']['optimized']['provenance'])
            summary_notes(f'Outage {args.outage_resource}', scenario['reference_metrics'], scenario['scenario_metrics'],
                          scenario['provenance']['scenario'])
            if noise:
                print('  Note: the outage improved the model score; read the noise warning instead of a finding.')
            quoted = quote['existing_orders']
            print(f"  Date check: 20 x {quote['sku_code']} due hour 72 -> planned hour "
                  f"{quote['planned_completion_hours']:.1f} ({'on time' if quote['on_time'] else 'late'}); "
                  f"existing late orders {quoted['late_before']} -> {quoted['late_after']}, "
                  f"{quoted['delayed_count']} orders finish later")
            print(f"  Objectives: {objectives['distinct_plans']} distinct plans; late orders " + ', '.join(
                f"{option['profile']} {option['metrics']['late_orders']}" for option in objectives['options']))
            kinds = ', '.join(f'{count} {kind}' for kind, count in sorted(inbox['counts_by_kind'].items()))
            print(f'  Needs decision: {inbox["total"]} exceptions ({kinds or "none"})')
            print(f'\nScreenshots: {shots}')
        finally:
            for process in processes:
                process.terminate()
            for process in processes:
                process.wait(timeout=20)
            log.close()


if __name__ == '__main__':
    main()
