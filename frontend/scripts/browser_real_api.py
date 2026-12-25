"""End-to-end smoke test using an isolated, temporary SQLite database.

Run from frontend: python scripts/browser_real_api.py
Use --historical-db with an approved SQLite snapshot to verify populated workflows.
Use --public-textile-archive with the Zenodo archive to test a public-data adaptation.
Add --public-rehearsal to open that public workspace for a manual walkthrough.
Use --synthetic to opt in to the legacy synthetic demo smoke test.
Add --only and a group name, such as --only pins, to repeat one part of it while you work.
Requires Python Playwright, Edge, npm dependencies, and the root .venv.
Starts private API/Vite processes on ephemeral ports. A historical source is opened read-only.
"""
import argparse
from contextlib import closing
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import tempfile
import time
import urllib.request
from playwright.sync_api import sync_playwright, expect
from measure_contrast import check as check_text_contrast
from measure_contrast import check_flagged_text
from public_textile_fixture import OUTAGE_RESOURCE as TEXTILE_OUTAGE_RESOURCE
from public_textile_fixture import create_fixture as create_textile_fixture

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / 'frontend'
SCREENSHOTS = FRONTEND / 'docs' / 'screenshots'
TIMELINE_LABEL = 'Schedule timeline. Use the scroll area to review all resources and hours.'
SYNTHETIC_PLANNING_ORIGIN = '2026-01-01T00:00:00+00:00'
SYNTHETIC_CALENDAR_END = '2026-02-01T00:00:00+00:00'
# The parts of the synthetic check, in the order a full run takes them.
SYNTHETIC_GROUPS = ('overview', 'scenarios', 'saved-plans', 'named-scenario', 'pins', 'factory-data')


def copy_snapshot(source_path, destination_path):
    # SQLite's backup includes committed WAL transactions and leaves the source read-only.
    with closing(sqlite3.connect(source_path.resolve().as_uri() + '?mode=ro', uri=True)) as source:
        with closing(sqlite3.connect(destination_path)) as destination:
            source.backup(destination)


def prepare_snapshot(database, backend_root, env):
    with closing(sqlite3.connect(database)) as connection, connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'alembic_version' not in tables and 'schedule_versions' in tables:
            columns = {row[1] for row in connection.execute('PRAGMA table_info(schedule_versions)')}
            if 'archived_at' not in columns:
                connection.execute('ALTER TABLE schedule_versions ADD COLUMN archived_at DATETIME')
        if 'alembic_version' not in tables and 'work_orders' in tables:
            columns = {row[1] for row in connection.execute('PRAGMA table_info(work_orders)')}
            if 'quality_hold_since' not in columns:
                connection.execute('ALTER TABLE work_orders ADD COLUMN quality_hold_since DATETIME')
    if 'alembic_version' in tables:
        subprocess.run([str(ROOT / '.venv' / 'Scripts' / 'python.exe'), '-m', 'alembic', 'upgrade', 'head'],
                       cwd=backend_root, env=env, check=True)


def capture_screen(page, screenshots, name):
    if screenshots is not None:
        screenshots.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(screenshots / f'{name}.png'), full_page=True)


def open_disruption(page):
    page.get_by_role('button', name='Scenario lab').click()
    page.get_by_role('tab', name='Plan for a disruption').click()
    more = page.locator('details', has=page.locator('summary', has_text='More options'))
    if more.get_attribute('open') is None:
        more.locator('summary').click()


def run_scenario(page, down_resource_ids, *, objective="balanced", resource_outages=None,
                 rush_order_ids=None, order_overrides=None):
    with page.expect_response(
        lambda response: response.url.endswith('/api/schedule/simulate') and response.request.method == 'POST',
        timeout=120000,
    ) as result:
        page.get_by_role('button', name='Run scenario').click()

    response = result.value
    assert response.ok, f'Scenario request failed with HTTP {response.status}.'
    scenario = response.json()
    expected = {
        'down_resource_ids': down_resource_ids,
        'rush_order_ids': rush_order_ids or [],
        'demand_spike_pct': 0,
    }
    if resource_outages:
        expected['resource_outages'] = resource_outages
    if order_overrides:
        expected['order_overrides'] = order_overrides
    assert {field: response.request.post_data_json[field] for field in expected} == expected
    assert scenario['scenario_inputs'] == expected, 'The API returned different inputs from those submitted.'
    assert scenario['gantt'], 'The API returned no scenario operations.'
    for run in ('reference', 'scenario'):
        assert scenario['provenance'][run]['objective_profile'] == objective
    assert all(operation['resource_id'] not in down_resource_ids for operation in scenario['gantt']), (
        'The scenario assigned an operation to an unavailable resource.'
    )
    for outage in resource_outages or ():
        assert all(
            operation['end_hour'] <= outage['start_hour'] or operation['start_hour'] >= outage['end_hour']
            for operation in scenario['gantt'] if operation['resource_id'] == outage['resource_id']
        ), 'An operation overlaps a timed outage on its resource.'
    expect(page.get_by_role('status', name='Scenario run status')).to_have_text(
        'Simulation complete. Results are available below.',
    )
    return scenario


def open_factory_data(page, web_url, tab):
    """Load Factory data afresh, so records imported through the API are read, and open a tab."""
    page.goto(f'{web_url}/#data')
    page.reload()
    page.get_by_role('tab', name=tab, exact=True).click()


def timeline_filters(page):
    """The filters sit behind one button; open them and return the group."""
    toggle = page.get_by_role('button', name=re.compile(r'^Filter( \(\d+\))?$'))
    if toggle.get_attribute('aria-expanded') == 'false':
        toggle.click()
    return page.get_by_role('group', name='Timeline filters')


def check_populated(page, screenshots, outage_resource_id, axe_script, *, public_orders=None, select_objective=False):
    check_public_timeline = public_orders is not None
    # Axe accepts a narrow timeline bar only after its list control was checked.
    verify_list = check_public_timeline or axe_script is not None
    expect(page.get_by_role('heading', name='Production flow overview')).to_be_visible()
    expect(page.get_by_role('heading', name='No open work orders')).to_have_count(0)
    check_accessibility(page, axe_script, 'populated flow board', private=public_orders is None)
    capture_screen(page, screenshots, 'real-api-board')

    with page.expect_response(
        lambda response: response.url.endswith('/api/schedule/optimize') and response.request.method == 'POST',
        timeout=120000,
    ) as result:
        page.get_by_role('button', name='Run comparison').click()
    assert result.value.ok, f'Comparison request failed with HTTP {result.value.status}.'
    comparison = result.value.json()
    if check_public_timeline:
        for timeline in comparison['gantt'].values():
            assert_public_order_coverage(timeline, public_orders)
        assert any(row['resource_id'] == outage_resource_id for row in comparison['gantt']['baseline']), (
            'The selected outage machine was unused in the FIFO baseline.'
        )
    expect(page.get_by_role('region', name='Decision summary')).to_be_visible(timeout=120000)
    step_label = f"{int(os.environ.get('INDOFLOW_PLANNING_STEP_MINUTES', '15'))} minutes"
    page.get_by_text('Method and solver figures', exact=True).click()
    planning_details = page.locator('details', has_text='Method and solver figures')
    expect(planning_details.get_by_text(step_label, exact=True)).to_be_visible()
    if select_objective:
        check_planning_clock(planning_details)
    if verify_list:
        check_operation_list(page, comparison['gantt']['optimized'][0]['wo_number'])
    timeline = page.get_by_role('region', name=TIMELINE_LABEL)
    bar = timeline.locator('button.gantt-bar').first
    expect(bar).to_be_visible()
    bar.focus()
    page.keyboard.press('Enter')
    details = page.get_by_role('region', name='Selected operation details')
    expect(details).to_be_focused()
    if select_objective:
        details.get_by_text('More detail', exact=True).click()
        check_resource_local_time(details)
    check_accessibility(
        page, axe_script, 'populated operation details', private=True, timeline_list_verified=verify_list,
    )
    page.keyboard.press('Escape')
    expect(bar).to_be_focused()
    check_selection_across_schedules(page, comparison['gantt'])
    page.get_by_role('button', name='FIFO reference', exact=True).click()
    expect(timeline.locator('button.gantt-bar').first).to_be_visible()
    page.get_by_role('button', name='Proposed plan', exact=True).click()
    filters = timeline_filters(page)
    filters.get_by_label('Zoom').select_option('2')
    expect(timeline.locator('.gantt-canvas')).to_have_attribute('style', 'width: 200%;')
    # A plan may have no late order, so "On time" is the status that always leaves bars to show.
    filters.get_by_label('Status').select_option('on-time')
    expect(page.get_by_role('button', name='Clear filters (1)')).to_be_enabled()
    page.get_by_role('button', name='Clear filters (1)').click()
    expect(timeline.locator('button.gantt-bar').first).to_be_visible()
    check_accessibility(
        page, axe_script, 'populated optimizer timeline', private=True, timeline_list_verified=verify_list,
    )
    capture_screen(page, screenshots, 'real-api-optimizer')

    open_disruption(page)
    machine = page.get_by_label('Machine unavailable')
    if outage_resource_id is None:
        machine.select_option(index=1)
        outage_resource_id = machine.input_value()
    else:
        machine.select_option(value=outage_resource_id)
    if select_objective:
        page.get_by_role('tabpanel').get_by_label('Planning goal').select_option('due_dates')
    outage = run_scenario(page, [outage_resource_id], objective='due_dates' if select_objective else 'balanced')
    page.get_by_text('How these plans were made and checked', exact=True).click()
    scenario_details = page.locator('details', has_text='How these plans were made and checked')
    expect(scenario_details.get_by_text(step_label, exact=True)).to_be_visible()
    if select_objective:
        expect(page.locator('p', has_text='Search with the change:')).to_contain_text('Prioritize due dates')
        check_planning_clock(scenario_details)
    outage_name = machine.locator('option:checked').inner_text().split(' · ')[0]
    expect(page.get_by_text(f'Inputs used: {outage_name} unavailable for the whole plan')).to_be_visible(timeout=120000)
    expect(page.get_by_role('heading', name='Scenario schedule')).to_be_visible()
    if select_objective:
        page.get_by_role('region', name=TIMELINE_LABEL).locator('button.gantt-bar').first.click()
        check_resource_local_time(page.get_by_role('region', name='Selected operation details'))
        page.keyboard.press('Escape')
    if verify_list:
        check_operation_list(page, outage['gantt'][0]['wo_number'])
    check_accessibility(
        page, axe_script, 'populated outage scenario', private=True, timeline_list_verified=verify_list,
    )
    capture_screen(page, screenshots, 'real-api-scenario')
    page.get_by_role('button', name='Reset inputs').click()
    expect(page.get_by_role('status').filter(has_text='Inputs changed since this run')).to_be_visible()
    check_accessibility(
        page, axe_script, 'populated scenario after input reset', private=True, timeline_list_verified=verify_list,
    )
    reset = run_scenario(page, [])
    expect(page.get_by_text('Inputs used: No changes entered. Inputs entered: No changes entered.')).to_be_visible()
    if check_public_timeline:
        assert_public_order_coverage(outage['gantt'], public_orders)
        assert_public_order_coverage(reset['gantt'], public_orders)
        assert reset['gantt'] == comparison['gantt']['optimized'], (
            'Clearing scenario inputs did not restore the optimized timeline.'
        )
        assert any(row['resource_id'] == outage_resource_id for row in reset['gantt']), (
            'The active machine did not return to the schedule after the reset.'
        )
        session = page.context.new_cdp_session(page)
        check_live_region(session, 'status', 'polite', 'Simulation complete. Results are available below.')
        session.detach()
        method = comparison['comparison']['optimized']['provenance']['method']
        print(f'PASS: all {len(public_orders)} public orders appear once in all four plans; optimizer: {method}')
    return comparison


def run_comparison(page):
    """Run the comparison from the Flow board, for a group that only needs its saved plans."""
    with page.expect_response(lambda result: result.url.endswith('/api/schedule/optimize'),
                              timeout=120000) as submitted:
        page.get_by_role('button', name='Run comparison').click()
    assert submitted.value.ok, submitted.value.text()
    return submitted.value.json()


def install_synthetic_calendar(api_url):
    with urllib.request.urlopen(f'{api_url}/api/catalog', timeout=30) as response:
        resources = json.load(response)['resources']
    request = urllib.request.Request(
        f'{api_url}/api/import/calendar/recurring',
        data=json.dumps({
            'model_hour_zero': SYNTHETIC_PLANNING_ORIGIN,
            'coverage_end': SYNTHETIC_CALENDAR_END,
            'rows': [{
                'resource_id': resource['id'], 'timezone': 'Asia/Kolkata',
                'shifts': [{'weekday': day, 'start': '00:00', 'end': '24:00'} for day in range(7)],
            } for resource in resources],
        }).encode(),
        headers={'Content-Type': 'application/json'},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        assert json.load(response)['updated'] == len(resources)


def check_resource_local_time(container):
    expect(container.locator('time').first).to_contain_text('GMT+5:30')
    expect(container.locator('time').first).to_have_attribute('datetime', re.compile(r'^2026-01-.*Z$'))


def check_planning_clock(container):
    expect(container.get_by_text('Planning hour zero', exact=True)).to_be_visible()
    expect(container.get_by_text('Calendar coverage ends', exact=True)).to_be_visible()
    expect(container.locator(f'time[datetime="{SYNTHETIC_PLANNING_ORIGIN}"]')).to_have_text('1 Jan 2026, 00:00 UTC')
    expect(container.locator(f'time[datetime="{SYNTHETIC_CALENDAR_END}"]')).to_have_text('1 Feb 2026, 00:00 UTC')


def check_observed_queue_entry(page, api_url, web_url, allowed):
    csv = (
        'wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage,queue_entered_at\n'
        '000-QUEUE-ENTRY,IF-AER-001,Plant-A,Aerospace,MIM-17-4PH,10,80,Molding,2026-01-01T06:00:45+05:30\n'
        '001-QUEUE-ENTRY,IF-AER-001,Plant-A,Aerospace,MIM-17-4PH,10,80,Molding,\n'
        'PRIVATE-INVALID-ORDER,IF-AER-001,Plant-A,Aerospace,MIM-17-4PH,10,80,Molding,invalid\n'
    )
    request = urllib.request.Request(
        f'{api_url}/api/import/erp-csv', data=csv.encode(),
        headers={'Content-Type': 'text/csv', 'X-Source-Timestamp': '2026-01-02T00:00:00Z'},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        batch = json.load(response)
        assert batch['created'] == 2 and batch['rejected'] == 1

    request = urllib.request.Request(
        f'{api_url}/api/import/stage-queue-visits', headers={'Content-Type': 'application/json'},
        data=json.dumps({'source': 'Synthetic MES fixture', 'rows': [{
            'visit_id': 'queue-1', 'wo_number': '000-QUEUE-ENTRY', 'stage': 'Molding',
            'entered_at': '2025-12-30T11:00:00Z', 'exited_at': '2025-12-30T12:30:00Z',
        }]}).encode(),
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        assert json.load(response)['created'] == 1

    allowed.add(('GET', '/api/work-orders?offset=0&limit=50'))
    with page.expect_response(lambda response: '/api/work-orders?' in response.url) as orders:
        open_factory_data(page, web_url, 'Work orders')
    for order in orders.value.json()['items']:
        if order['wo_number'] in ('000-QUEUE-ENTRY', '001-QUEUE-ENTRY'):
            allowed.add(('GET', f"/api/stage-queue-history?work_order_id={order['id']}&offset=0&limit=10"))
    # One order is open at a time, so the open details row is always the one just toggled.
    facts = page.locator('tr.row-details')
    recorded = page.get_by_role('button', name='000-QUEUE-ENTRY', exact=True)
    recorded.press('Enter')
    expect(recorded).to_have_attribute('aria-expanded', 'true')
    entered = facts.locator('time[datetime="2026-01-01T00:30:45+00:00"]')
    expect(entered).to_contain_text('12:30:45 AM UTC')
    visit = facts.get_by_role('row').filter(has_text='Synthetic MES fixture, visit queue-1')
    expect(visit.get_by_role('cell', name='1.5 h', exact=True)).to_be_visible()
    expect(visit.locator('time[datetime="2025-12-30T12:30:00Z"]')).to_be_visible()
    missing = page.get_by_role('button', name='001-QUEUE-ENTRY', exact=True)
    missing.press('Enter')
    expect(missing).to_have_attribute('aria-expanded', 'true')
    expect(facts.get_by_text('Not recorded', exact=True)).to_be_visible()
    expect(facts.get_by_text('No completed queue visits were imported for this order.')).to_be_visible()
    print('PASS: imported queue entry is shown in UTC and missing observations are labeled')
    print('PASS: completed queue history shows recorded duration and source, with an explicit empty state')

    search = page.get_by_role('searchbox', name='Order number or SKU')
    allowed.add(('GET', '/api/work-orders?offset=0&limit=50&query=000-queue-entry'))
    search.fill(' 000-queue-entry ')
    search.press('Enter')
    expect(page.get_by_role('status').filter(has_text='1 to 1 of 1 work orders')).to_be_visible()
    expect(recorded).to_be_visible()
    expect(missing).to_have_count(0)

    allowed.add(('GET', '/api/work-orders?offset=0&limit=50&query=queue-nonexistent'))
    search.fill('queue-nonexistent')
    page.get_by_role('button', name='Search', exact=True).press('Enter')
    expect(page.get_by_role('status').filter(has_text='No work order matches')).to_be_visible()
    # Emptying the field brings the whole list back.
    search.fill('')
    expect(missing).to_be_visible()
    print('PASS: keyboard work order lookup filters all records and clearing restores the unfiltered list')

    allowed.add(('GET', '/api/import/freshness'))
    with page.expect_response(lambda response: response.url.endswith('/api/import/freshness')) as summary:
        page.get_by_role('tab', name='Imports', exact=True).click()
    report = summary.value.json()
    actual_batch = next(item for item in report['batches'] if item['id'] == batch['batch_id'])
    assert actual_batch['rejected'] == 1 and 'rejected_rows' not in actual_batch
    support_id = page.get_by_text(batch['batch_id'], exact=True)
    page.locator('tr', has=support_id).get_by_text('Batch ID', exact=True).click()
    expect(support_id).to_be_visible()
    expect(page.get_by_text('PRIVATE-INVALID-ORDER')).to_have_count(0)
    print('PASS: imports show the support batch ID and keep row details out of the planner response')


def check_quality_release(page, api_url, allowed):
    columns = ('wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage,'
               'status,quality_release_code,quality_released_at')
    order = '000-QUALITY-ERP,IF-AER-001,Plant-A,Aerospace,MIM-17-4PH,10,80,Molding'
    for day, status_values, expected in (
        ('03', 'QUALITY_HOLD,,', 'created'),
        ('05', 'QUEUED,,', 'rejected'),
        ('06', 'QUEUED,QA-APPROVED,2026-01-04T00:00:00Z', 'updated'),
    ):
        request = urllib.request.Request(
            f'{api_url}/api/import/erp-csv', data=f'{columns}\n{order},{status_values}\n'.encode(),
            headers={'Content-Type': 'text/csv', 'X-Source-Timestamp': f'2026-01-{day}T00:00:00Z'},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            assert json.load(response)[expected] == 1

    allowed.add(('GET', '/api/work-orders?offset=0&limit=50&query=000-QUALITY-ERP'))
    page.get_by_role('tab', name='Work orders', exact=True).click()
    search = page.get_by_role('searchbox', name='Order number or SKU')
    with page.expect_response(lambda response: 'query=000-QUALITY-ERP' in response.url) as found:
        search.fill('000-QUALITY-ERP')
        search.press('Enter')
    order_id = found.value.json()['items'][0]['id']
    allowed.add(('GET', f'/api/stage-queue-history?work_order_id={order_id}&offset=0&limit=10'))
    record = page.get_by_role('button', name='000-QUALITY-ERP', exact=True)
    record.press('Enter')
    facts = page.locator('tr.row-details')
    release = facts.locator('dd', has_text='QA-APPROVED')
    expect(release).to_contain_text('Order then queued.')
    expect(release.locator('time[datetime="2026-01-04T00:00:00+00:00"]')).to_be_visible()
    search.fill('')
    expect(search).to_have_value('')
    print('PASS: ERP rejects a missing quality release and work order details show accepted evidence')


def check_site_stage(page, api_url):
    station = {
        'resource_id': 'site-laser-1', 'name': 'Laser marking station', 'plant': 'Plant-A',
        'stage': 'Site: LASER-MARK', 'capacity_units': 100, 'setup_changeover_mins': 0,
        'alloy_compatibility': ['MIM-17-4PH'], 'recipe_compatibility': [],
    }
    request = urllib.request.Request(
        f'{api_url}/api/import/resources', data=json.dumps({'rows': [station]}).encode(),
        headers={'Content-Type': 'application/json'},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        assert json.load(response)['created'] == 1
    columns = ('wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage,'
               'process_route,site_cycle_times_mins')
    row = ('000-SITE-STEP,SITE-DEMO-SKU,Plant-A,Aerospace,MIM-17-4PH,10,80,Site: LASER-MARK,'
           'Site: LASER-MARK,"{""Site: LASER-MARK"":2}"')
    request = urllib.request.Request(
        f'{api_url}/api/import/erp-csv', data=f'{columns}\n{row}\n'.encode(),
        headers={'Content-Type': 'text/csv', 'X-Source-Timestamp': '2026-01-07T00:00:00Z'},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        assert json.load(response)['created'] == 1
    page.reload()
    page.get_by_role('button', name='Flow board', exact=True).click()
    page.get_by_role('button', name='Help for Site: LASER-MARK').focus()
    expect(page.get_by_text('This work center is assigned by the part route.')).to_be_visible()
    column = next(i for i, text in enumerate(page.locator('.stage-column').all_inner_texts()) if 'LASER-MARK' in text)
    expect(page.locator('.stage-count').nth(column)).to_have_text('1')
    expect(page.locator('.fixed-order')).to_have_count(0)
    print('PASS: a site-defined work center appears with its live queue and keyboard help')


def check_resource_utilization(page, api_url, allowed):
    with urllib.request.urlopen(f'{api_url}/api/catalog', timeout=30) as response:
        resource, other, *_ = json.load(response)['resources']
    request = urllib.request.Request(
        f'{api_url}/api/import/resource-utilization', headers={'Content-Type': 'application/json'},
        data=json.dumps({
            'source': 'Synthetic machine fixture', 'window_id': 'resource-shift-1',
            'resource_id': resource['id'], 'calendar_reference': 'test shift log',
            'coverage_start': '2025-10-15T08:00:00Z', 'coverage_end': '2025-10-15T20:00:00Z',
            'telemetry_complete': True,
            'scheduled_windows': [{'starts_at': '2025-10-15T09:00:00Z', 'ends_at': '2025-10-15T17:00:00Z'}],
            'running_windows': [{'starts_at': '2025-10-15T08:00:00Z', 'ends_at': '2025-10-15T14:00:00Z'}],
        }).encode(),
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        assert json.load(response)['created'] is True
    for entry in (resource, other):
        allowed.add(('GET', f"/api/resource-utilization?resource_id={entry['id']}&offset=0&limit=10"))

    page.get_by_role('tab', name='Imports', exact=True).click()
    panel = page.get_by_role('region', name='Measured machine use')
    selector = panel.get_by_label('Machine', exact=True)
    selector.select_option(resource['id'])
    rate = panel.get_by_role('cell', name='62.5%', exact=True)
    expect(rate).to_be_visible()
    expect(panel.get_by_text('calendar test shift log', exact=False)).to_be_visible()
    expect(panel.locator('time[datetime="2025-10-15T08:00:00Z"]')).to_contain_text('UTC')
    selector.select_option(other['id'])
    expect(rate).to_have_count(0)
    expect(panel.get_by_text('No measured machine time was imported for this machine.')).to_be_visible()
    print('PASS: measured utilization shows source, UTC bounds, and a separate state for each resource')


def open_saved_plan(page, plan, schedule_id):
    """Open a plan from the list. Its row has no ID, so the address shows which one opened."""
    page.get_by_role('button', name=re.compile(f'^Open {plan}, saved ')).click()
    expect(page).to_have_url(re.compile(rf'\?schedule={schedule_id}#data$'))
    expect(page.get_by_role('heading', name=plan, exact=True)).to_be_focused()


def check_published_comparison(page, api_url, web_url, allowed, comparison):
    schedule_id = comparison['comparison']['optimized']['schedule_version_id']
    optimized = comparison['gantt']['optimized']
    order_number = min(operation['wo_number'] for operation in optimized)
    origin = datetime.fromisoformat(SYNTHETIC_PLANNING_ORIGIN)
    operations = [
        {
            'wo_number': operation['wo_number'],
            'stage': operation['stage'],
            'starts_at': (origin + timedelta(hours=operation['start_hour'] + 2)).isoformat(),
            'ends_at': (origin + timedelta(hours=operation['end_hour'] + 2)).isoformat(),
        }
        for operation in optimized if operation['wo_number'] == order_number
    ]
    operations.append({**operations[0], 'wo_number': 'EXTERNAL-ONLY'})
    request = urllib.request.Request(
        f'{api_url}/api/import/published-schedules',
        data=json.dumps({
            'schedule_id': schedule_id, 'source_system': 'Synthetic published plan',
            'source_revision': 'Shift A', 'planning_origin': origin.isoformat(), 'operations': operations,
        }).encode(),
        headers={'Content-Type': 'application/json'},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        assert response.status == 201
        plan_id = json.load(response)['id']
    allowed.update({
        ('GET', '/api/work-orders?offset=0&limit=50'),
        ('GET', '/api/schedules?offset=0&limit=50&status=active'),
        ('GET', f'/api/schedules/{schedule_id}'),
        ('GET', f'/api/published-schedules?schedule_id={schedule_id}&offset=0'),
        ('GET', f'/api/published-schedules/{plan_id}/compare?schedule_id={schedule_id}&offset=0'),
    })
    open_factory_data(page, web_url, 'Saved schedules')
    open_saved_plan(page, 'Proposed plan', schedule_id)
    # Scope to the saved run: the optimizer and scenario panels can also hold a planning clock.
    saved = page.get_by_role('region', name='Saved schedule', exact=True)
    saved.get_by_text('Technical details', exact=True).click()
    expect(saved.get_by_text(schedule_id, exact=True)).to_be_visible()
    check_planning_clock(saved)
    operations = page.get_by_role('region', name='Saved schedule operations')
    expect(operations.get_by_role('columnheader', name='Local time')).to_be_visible()
    check_resource_local_time(operations)
    print('PASS: live optimizer, scenario and saved run show the UTC planning clock and resource-local operation times')
    page.get_by_role('button', name='Find published plans').click()
    expect(page.get_by_role('combobox', name='Published plan', exact=True)).to_have_value(plan_id)
    page.get_by_role('button', name='Compare published plan').click()
    region = page.get_by_role('region', name='Published plan comparison')
    counts = region.get_by_role('status').filter(has_text='Earlier')
    expect(counts).to_contain_text('Earlier 1')
    expect(counts).to_contain_text('Published plan only 1')
    row = region.get_by_role('row').filter(has=page.get_by_text(order_number, exact=True))
    expect(row.get_by_role('cell').last).to_have_text('-2')
    print('PASS: imported published plan source, order coverage and completion delta in saved schedule UI')


def check_archived_schedule(page, api_url, web_url, allowed, comparison):
    schedule_id = comparison['comparison']['optimized']['schedule_version_id']
    allowed.add(('GET', '/api/schedules?offset=0&limit=50&status=archived'))

    def set_archive_state(archived):
        request = urllib.request.Request(
            f'{api_url}/api/schedules/{schedule_id}/archive',
            data=json.dumps({'archived': archived}).encode(),
            headers={'Content-Type': 'application/json'}, method='PUT',
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)['archived_at']

    schedule = page.get_by_role('button', name=re.compile('^Open Proposed plan, saved '))
    open_factory_data(page, web_url, 'Saved schedules')
    expect(schedule).to_have_count(1)
    archived_at = set_archive_state(True)
    open_factory_data(page, web_url, 'Saved schedules')
    expect(page.get_by_role('heading', name='Saved schedules', exact=True)).to_be_visible()
    expect(page.get_by_role('button', name=re.compile('^Open FIFO reference, saved '))).to_have_count(1)
    expect(schedule).to_have_count(0)
    lists = page.get_by_role('group', name='Schedules to list')
    lists.get_by_role('button', name='Archived', exact=True).click()
    expect(page.get_by_role('heading', name='Archived schedules', exact=True)).to_be_visible()
    open_saved_plan(page, 'Proposed plan', schedule_id)
    expect(page.locator(f'time[datetime="{archived_at}"]')).to_be_visible()
    assert set_archive_state(False) is None
    page.get_by_role('button', name='All saved schedules').click()
    expect(page.get_by_text('No schedules are archived.')).to_be_visible()
    expect(schedule).to_have_count(0)
    lists.get_by_role('button', name='Active', exact=True).click()
    expect(schedule).to_have_count(1)
    print('PASS: API archive and restore change planner history while saved details stay available')


def check_saved_comparison(page, allowed, comparison):
    versions = comparison['comparison']
    selected = versions['optimized']['schedule_version_id']
    reference = versions['baseline']['schedule_version_id']
    allowed.update({
        ('GET', f'/api/schedules/{reference}'),
        ('GET', f'/api/schedules/{selected}/compare?reference_id={reference}&offset=0'),
        ('GET', f'/api/schedules/{selected}/operations.csv'),
    })
    back = page.get_by_role('button', name='All saved schedules')
    back.click()
    open_saved_plan(page, 'FIFO reference', reference)
    page.get_by_role('button', name='Compare with another plan').click()
    back.click()
    open_saved_plan(page, 'Proposed plan', selected)
    region = page.get_by_role('region', name='Saved schedule comparison')
    expect(region.get_by_text('The other plan is FIFO reference, saved ', exact=False)).to_be_visible()
    region.get_by_role('button', name='Compare finish times').click()
    expect(region.get_by_role('table')).to_be_visible()
    expect(region.get_by_role('status').filter(has_text='Same stages')).to_be_visible()
    with page.expect_download() as saved:
        page.get_by_role('link', name='Download operations (CSV)').click()
    assert saved.value.suggested_filename == f'indoflow-schedule-{selected}.csv'
    with saved.value.path().open(encoding='utf-8') as operations:
        assert 'modeled_wait_hours' in operations.readline()
        assert selected in operations.readline()
    print('PASS: saved schedule selection, comparison and operations CSV download')


def filter_timeline_work_order(page, order_number):
    filters = timeline_filters(page)
    search = filters.get_by_role('searchbox', name='Find work order')
    if search.is_visible():
        search.fill(order_number)
    filters.get_by_role('combobox', name='Work order', exact=True).select_option(order_number)
    return filters.get_by_role('button', name=re.compile(r'^Clear filters'))


def check_selection_across_schedules(page, schedules):
    baseline = {(row['work_order_id'], row['stage']): row for row in schedules['baseline']}
    optimized = {(row['work_order_id'], row['stage']): row for row in schedules['optimized']}
    shared = optimized.keys() & baseline.keys()
    assert shared, 'The comparison must have a work order stage in both schedules.'
    changed = [
        key for key in optimized if key in shared and (
            optimized[key]['resource_name'] != baseline[key]['resource_name']
            or any(abs(optimized[key][field] - baseline[key][field]) >= 0.1
                   for field in ('start_hour', 'end_hour'))
        )
    ]
    key = changed[0] if changed else next(key for key in optimized if key in shared)
    order = optimized[key]['wo_number']
    clear_filters = filter_timeline_work_order(page, order)
    timeline = page.get_by_role('region', name=TIMELINE_LABEL)
    operation_name = re.compile(rf'^{re.escape(key[1])} · {re.escape(order)}, ')
    bar = timeline.get_by_role('button', name=operation_name)
    bar.press('Enter')
    details = page.get_by_role('region', name='Selected operation details')
    expect(details).to_be_focused()
    before = details.inner_text()

    switch = page.get_by_role('button', name='FIFO reference', exact=True)
    switch.click()
    expect(switch).to_be_focused()
    expect(bar).to_have_attribute('aria-expanded', 'true')
    expect(details).to_contain_text(baseline[key]['resource_name'])
    if changed:
        assert details.inner_text() != before, 'The selected operation must show the FIFO placement.'
    details.get_by_role('button', name='Clear selection').click()
    expect(bar).to_be_focused()
    clear_filters.click()
    page.get_by_role('button', name='Proposed plan', exact=True).click()
    print(f'PASS: selection persists across the live comparison (changed placement: {bool(changed)})')


def check_operation_list(page, order_number):
    clear_filters = filter_timeline_work_order(page, order_number)
    bar = page.get_by_role('region', name=TIMELINE_LABEL).locator('button.gantt-bar').first
    details = page.get_by_role('region', name='Selected operation details')
    bar.press('Enter')
    expect(details).to_be_focused()
    chart_details = details.inner_text()
    page.keyboard.press('Escape')
    expect(bar).to_be_focused()

    summary = page.locator('.gantt-list:visible summary')
    summary.press('Enter')
    item = page.locator('.gantt-list-item:visible').first
    expect(item).to_be_visible()
    for target in (summary, item):
        box = target.bounding_box()
        assert box and box['width'] >= 24 and box['height'] >= 24, 'Timeline list target is smaller than 24 CSS pixels.'
    item.press('Enter')
    expect(details).to_be_focused()
    assert details.inner_text() == chart_details, 'The timeline chart and list displayed different operation details.'
    page.keyboard.press('Escape')
    expect(item).to_be_focused()
    summary.press('Enter')
    clear_filters.click()
    print('PASS: a timeline bar and its larger list control expose the same operation details and restore focus.')


def assert_public_order_coverage(timeline, public_orders):
    assert len(timeline) == len(public_orders) and {row['work_order_id'] for row in timeline} == public_orders, (
        'The adapted single-stage schedule must contain one operation per public order.'
    )


def check_public_scenario_retry(page, public_orders):
    scenario_path = '**/api/schedule/simulate'
    message = 'Scenario service is temporarily unavailable.'

    def fail_scenario(route):
        route.fulfill(status=503, json={'detail': message})

    session = page.context.new_cdp_session(page)
    try:
        page.route(scenario_path, fail_scenario, times=1)
        run = page.get_by_role('button', name='Run scenario')
        run.focus()
        page.keyboard.press('Enter')
        expect(page.get_by_role('alert')).to_contain_text(message)
        check_live_region(session, 'alert', 'assertive', message)
        expect(run).to_be_enabled()
        assert_public_order_coverage(run_scenario(page, [])['gantt'], public_orders)
        expect(page.get_by_role('alert')).to_have_count(0)
        check_live_region(session, 'status', 'polite', 'Simulation complete. Results are available below.')
    finally:
        session.detach()
    print('PASS: scenario API error uses an assertive alert and a successful retry announces completion.')


def check_public_work_order_lookup(page, web_url, public_orders, allowed):
    list_path = '/api/work-orders?offset=0&limit=50'
    allowed.add(('GET', list_path))
    with page.expect_response(lambda response: response.url.endswith(list_path)) as first_page:
        open_factory_data(page, web_url, 'Work orders')
    assert first_page.value.ok
    first_orders = first_page.value.json()
    assert first_orders['total'] == len(public_orders) and len(first_orders['items']) == 50
    target = max(public_orders - {order['wo_number'] for order in first_orders['items']})
    order = page.get_by_role('button', name=target, exact=True)
    expect(order).to_have_count(0)

    allowed.add(('GET', f'{list_path}&query={target.lower()}'))
    search = page.get_by_role('searchbox', name='Order number or SKU')
    search.fill(target.lower())
    search.press('Enter')
    expect(page.get_by_role('status').filter(has_text='1 to 1 of 1 work orders')).to_be_visible()
    expect(order).to_be_visible()
    print(f'PASS: work order lookup found {target} beyond the first page of {len(public_orders)} public orders')


def check_timed_outage(page):
    fine_grid = os.environ.get('INDOFLOW_PLANNING_STEP_MINUTES') == '5'
    unit = 'minute' if fine_grid else 'hour'
    machine = page.get_by_label('Machine unavailable')
    machine.select_option(index=1)
    resource_id = machine.input_value()
    page.get_by_role('radio', name='Set hours').check()
    page.get_by_label(f'From {unit}').fill('5' if fine_grid else '0.25')
    expect(page.get_by_role('button', name='Run scenario')).to_be_disabled()
    page.get_by_label(f'To {unit}').fill('0')
    expect(page.get_by_text(f'Enter a valid start and end {unit} within the limits.')).to_be_visible()
    page.get_by_label(f'To {unit}').fill('275' if fine_grid else '4.5')
    run_scenario(page, [], resource_outages=[{
        'resource_id': resource_id,
        'start_hour': 0.083333333 if fine_grid else 0.25,
        'end_hour': 4.583333333 if fine_grid else 4.5,
    }])
    expect(page.get_by_text('from minute 5 to 275' if fine_grid else 'from hour 0.25 to 4.5').first).to_be_visible()


def check_order_override(page):
    fine_grid = os.environ.get('INDOFLOW_PLANNING_STEP_MINUTES') == '5'
    due_label = 'New due minute' if fine_grid else 'New due hour'
    due_display = '-5' if fine_grid else '-0.25'
    due_hours = -0.083333333 if fine_grid else -0.25
    page.get_by_role('button', name='Reset inputs').click()
    order = page.get_by_label('Rush order')
    order.select_option(index=1)
    order_id = order.input_value()
    page.get_by_role('checkbox', name='Set my own values').check()
    expect(page.get_by_role('button', name='Run scenario')).to_be_disabled()
    page.get_by_label('New quantity').fill('1')
    page.get_by_label(due_label).fill(due_display)
    page.get_by_label('New priority').fill('4')
    result = run_scenario(page, [], order_overrides=[
        {'work_order_id': order_id, 'quantity': 1, 'due_date_hours': due_hours, 'priority': 4},
    ])
    assert any(entry['work_order_id'] == order_id and entry['due_date_scenario_hours'] == due_hours
               for entry in result['due_date_impact'])
    expect(page.get_by_text(f'new quantity 1, {due_label.lower()} {due_display}, new priority 4').first).to_be_visible()


def check_combined_scenario(page, axe_script, *, measure_flagged_contrast=False):
    fine_grid = os.environ.get('INDOFLOW_PLANNING_STEP_MINUTES') == '5'
    unit = 'minute' if fine_grid else 'hour'
    due_hours = -0.083333333 if fine_grid else -0.25
    initial_viewport = page.viewport_size
    page.set_viewport_size({'width': 390, 'height': 844})
    try:
        reset = page.get_by_role('button', name='Reset inputs')
        if reset.is_enabled():
            reset.click()
        machine = page.get_by_label('Machine unavailable', exact=True)
        machine.select_option(index=1)
        full_outage = machine.input_value()
        add_outage = page.get_by_role('button', name='Add another machine')
        add_outage.click()
        timed_machine = page.get_by_label('Machine unavailable 2', exact=True)
        expect(timed_machine).to_be_focused()
        timed_machine.select_option(full_outage)
        expect(page.get_by_role('button', name='Run scenario')).to_be_disabled()
        expect(timed_machine).to_have_attribute('aria-invalid', 'true')
        timed_machine.select_option(index=2)
        page.get_by_role('group', name='How long 2').get_by_role('radio', name='Set hours').check()
        page.get_by_label(f'From {unit} 2').fill('0')
        page.get_by_label(f'To {unit} 2').fill('275' if fine_grid else '4.5')
        first_order = page.get_by_label('Rush order', exact=True)
        first_order.select_option(index=1)
        add_order = page.get_by_role('button', name='Add another order')
        add_order.click()
        second_order = page.get_by_label('Rush order 2', exact=True)
        expect(second_order).to_be_focused()
        second_order.select_option(index=2)
        page.get_by_role('checkbox', name='Set my own values').nth(1).check()
        page.get_by_label(f'New due {unit} 2').fill('-5' if fine_grid else '-0.25')
        scenario = run_scenario(
            page, [full_outage],
            resource_outages=[{
                'resource_id': timed_machine.input_value(),
                'start_hour': 0,
                'end_hour': 4.583333333 if fine_grid else 4.5,
            }],
            rush_order_ids=[first_order.input_value()],
            order_overrides=[{'work_order_id': second_order.input_value(), 'due_date_hours': due_hours}],
        )
        assert any(entry['work_order_id'] == second_order.input_value() and entry['due_date_scenario_hours'] == due_hours
                   for entry in scenario['due_date_impact'])
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        if axe_script:
            check_operation_list(page, scenario['gantt'][0]['wo_number'])
            check_accessibility(
                page, axe_script, 'combined scenario changes', private=True, timeline_list_verified=True,
                measure_flagged_contrast=measure_flagged_contrast,
            )
        page.get_by_role('button', name='Remove order 2').click()
        expect(add_order).to_be_focused()
        expect(page.get_by_role('status').filter(has_text='Inputs changed since this run')).to_be_visible()
        reset.click()
        expect(timed_machine).to_have_count(0)
        expect(second_order).to_have_count(0)
        run_scenario(page, [])
        print('PASS: combined full and timed outages, rush and manual changes, and reset at phone width')
    finally:
        page.set_viewport_size(initial_viewport)


def check_named_scenario(page, allowed):
    open_disruption(page)
    reset = page.get_by_role('button', name='Reset inputs')
    if reset.is_enabled():
        reset.click()
    name = 'Shift outage review'
    save = page.get_by_role('button', name='Run and save scenario')
    expect(save).to_be_disabled()
    page.get_by_label('Scenario name').fill(name)
    with page.expect_response(lambda result: result.url.endswith('/api/schedule/simulate'),
                              timeout=120000) as submitted:
        save.click()
    response = submitted.value
    assert response.ok, response.text()
    assert response.request.headers['idempotency-key']
    saved = response.json()['saved_scenario']
    selected, reference = saved['id'], saved['reference_id']
    allowed.update({
        ('GET', f'/api/schedules/{selected}'),
        ('GET', f'/api/schedules/{selected}/compare?reference_id={reference}&offset=0'),
        ('POST', '/api/schedule/replay'),
    })
    page.get_by_role('link', name=name, exact=True).click()
    heading = page.get_by_role('heading', name=name)
    expect(heading).to_be_focused()
    expect(page.get_by_role('heading', name='What this scenario changed')).to_be_visible()
    expect(page.get_by_role('link', name='Shareable scenario link')).to_have_attribute(
        'href', f'?schedule={selected}#data',
    )
    page.reload()
    expect(heading).to_be_focused()
    page.get_by_role('button', name='Compare finish times').click()
    region = page.get_by_role('region', name='Saved schedule comparison')
    expect(region.get_by_role('status').filter(has_text='Same stages')).to_be_visible()
    with page.expect_response(lambda result: result.url.endswith('/api/schedule/replay'),
                              timeout=120000) as submitted:
        page.get_by_role('button', name='Replay original inputs').click()
    response = submitted.value
    assert response.ok, response.text()
    assert response.json()['replayed_scenario'] == {
        'id': selected, 'name': name, 'source': 'saved', 'same_snapshot': True,
    }
    expect(page.locator('#scenario-verdict')).to_be_visible()
    expect(page.get_by_text('on its original factory data', exact=False)).to_be_visible()
    print('PASS: named scenario save, direct reopening after reload, paired comparison and replay')


def check_operation_pins(page, database, web_url, allowed):
    with closing(sqlite3.connect(database)) as connection, connection:
        batch_orders = tuple(row[0] for row in connection.execute(
            "SELECT w.id FROM work_orders w JOIN parts p ON p.id = w.part_id "
            "WHERE w.status != 'COMPLETED' AND w.current_stage IN ('Molding', 'Debinding', 'Sintering') "
            "AND (w.plant, p.sintering_recipe_id) = ("
            "SELECT w2.plant, p2.sintering_recipe_id FROM work_orders w2 JOIN parts p2 ON p2.id = w2.part_id "
            "WHERE w2.status != 'COMPLETED' AND w2.current_stage IN ('Molding', 'Debinding', 'Sintering') "
            "GROUP BY w2.plant, p2.sintering_recipe_id HAVING COUNT(*) >= 2 "
            "ORDER BY w2.plant, p2.sintering_recipe_id LIMIT 1) ORDER BY w.id LIMIT 2"
        ))
        assert len(batch_orders) == 2
        connection.execute(
            "UPDATE work_orders SET status = 'COMPLETED' WHERE id NOT IN (?, ?) AND id NOT IN ("
            "SELECT id FROM work_orders WHERE current_stage = 'Finishing' AND status != 'COMPLETED' "
            "ORDER BY id LIMIT 1)", batch_orders,
        )
        connection.execute(
            "UPDATE work_orders SET current_stage = 'Sintering', locked_resource_id = NULL, locked_until_hour = 0 "
            "WHERE id IN (?, ?)", batch_orders,
        )
        # With two idle furnaces the solver may run the orders side by side. Leave one active
        # in their plant, so they have a furnace load to share.
        idle = [row[0] for row in connection.execute(
            "SELECT id FROM resources WHERE stage = 'Sintering' AND status = 'ACTIVE' AND plant = "
            "(SELECT plant FROM work_orders WHERE id = ?) ORDER BY capacity_units DESC, id", batch_orders[:1],
        )][1:]
        connection.executemany("UPDATE resources SET status = 'INACTIVE' WHERE id = ?", [(row,) for row in idle])
    page.goto(web_url)
    with page.expect_response(lambda result: result.url.endswith('/api/schedule/optimize'),
                              timeout=120000) as submitted:
        page.get_by_role('button', name='Run comparison').click()
    response = submitted.value
    assert response.ok, response.text()
    selected = response.json()['comparison']['optimized']['schedule_version_id']
    allowed.add(('GET', f'/api/schedules/{selected}'))
    with page.expect_response(lambda result: result.url.endswith(f'/api/schedules/{selected}')) as loaded:
        page.goto(f'{web_url}?schedule={selected}#board')
    saved_schedule = loaded.value.json()
    saved_operations = saved_schedule['operations']
    loads = {
        (row['batch_id'], row['resource_id'], row['start_hour'], row['end_hour'])
        for row in saved_operations if row['stage'] == 'Sintering'
    }
    assert len(loads) == 1, f'The two orders must share one furnace load for this check: {loads}'
    operations = page.get_by_role('region', name='Saved schedule operations')
    pin = operations.get_by_role('button', name=re.compile('^Pin Finishing')).first
    cycle_pins = operations.get_by_role('button', name=re.compile('^Pin furnace load '))
    expect(cycle_pins).to_have_count(2)
    expect(pin).to_have_attribute('aria-pressed', 'false')
    pin.click()
    expect(pin).to_have_attribute('aria-pressed', 'true')
    page.get_by_role('button', name='Go to optimizer').click()
    with page.expect_response(lambda result: result.url.endswith('/api/schedule/optimize'),
                              timeout=120000) as submitted:
        page.get_by_role('button', name='Run optimization').click()
    response = submitted.value
    assert response.ok, response.text()
    requested_ids = response.request.post_data_json['pin_operation_ids']
    assert len(requested_ids) == 1
    assert response.json()['comparison']['optimized']['provenance']['operation_pins'] == {
        'source_schedule_id': selected, 'source_operation_ids': requested_ids,
    }
    expect(page.get_by_text('1 step was kept from a saved plan')).to_be_visible()
    print('PASS: pin a saved operation in Edge and confirm its provenance in the new optimization')

    page.get_by_role('button', name='Clear pins').click()
    page.goto(f'{web_url}?schedule={selected}#board')
    cycle_pins.first.click()
    for button in cycle_pins.all():
        expect(button).to_have_attribute('aria-pressed', 'true')
    cycle_pins.last.click()
    for button in cycle_pins.all():
        expect(button).to_have_attribute('aria-pressed', 'false')
    cycle_pins.last.click()
    page.get_by_role('button', name='Go to optimizer').click()
    page.get_by_role('button', name=re.compile('^Remove furnace load pin ')).first.click()
    expect(page.get_by_role('button', name=re.compile('^Remove furnace load pin '))).to_have_count(0)
    page.goto(f'{web_url}?schedule={selected}#board')
    cycle_pins.first.click()
    page.get_by_role('button', name='Go to optimizer').click()
    with page.expect_response(lambda result: result.url.endswith('/api/schedule/optimize'),
                              timeout=120000) as submitted:
        page.get_by_role('button', name='Run optimization').click()
    response = submitted.value
    assert response.ok, response.text()
    cycle_ids = {row['id'] for row in saved_operations if row['stage'] == 'Sintering'}
    assert set(response.request.post_data_json['pin_operation_ids']) == cycle_ids
    provenance = response.json()['comparison']['optimized']['provenance']['operation_pins']
    assert provenance['source_schedule_id'] == selected
    assert set(provenance['source_operation_ids']) == cycle_ids
    expect(page.get_by_text('2 steps were kept from a saved plan')).to_be_visible()
    print('PASS: select, clear and preserve a complete saved furnace cycle in Edge')

    page.get_by_role('button', name='Clear pins').click()
    page.goto(f'{web_url}?schedule={selected}#board')
    step = saved_schedule['provenance']['planning_step_minutes']
    cutoff_minutes = round(max(operation['start_hour'] for operation in saved_operations) * 60) + step
    cutoff = round(cutoff_minutes / 60, 9)
    control = page.get_by_role('button', name='Set freeze window')
    expect(control).to_be_disabled()
    if step == 5:
        page.get_by_role('spinbutton', name='Freeze before plan minute').fill(str(cutoff_minutes))
    else:
        page.get_by_role('spinbutton', name='Freeze before plan hour').fill(str(cutoff))
    expect(page.get_by_text(f'{len(saved_operations)} operations start before the cutoff.')).to_be_visible()
    control.click()
    expect(pin).to_be_disabled()
    page.get_by_role('button', name='Go to optimizer').click()
    expect(page.get_by_role('heading', name='Freeze window for the next run')).to_be_visible()
    with page.expect_response(lambda result: result.url.endswith('/api/schedule/optimize'),
                              timeout=120000) as submitted:
        page.get_by_role('button', name='Run optimization').click()
    response = submitted.value
    assert response.ok, response.text()
    assert response.request.post_data_json['freeze_window'] == {'source_schedule_id': selected, 'before_hour': cutoff}
    assert response.json()['comparison']['optimized']['provenance']['operation_pins'] == {
        'source_schedule_id': selected,
        'source_operation_ids': [row['id'] for row in sorted(saved_operations, key=lambda op: (op['start_hour'], op['id']))],
        'freeze_before_hour': cutoff,
    }
    page.get_by_role('button', name='Clear freeze window').click()
    expect(page.get_by_role('heading', name='Freeze window for the next run')).to_have_count(0)
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.executemany("UPDATE resources SET status = 'ACTIVE' WHERE id = ?", [(row,) for row in idle])
    print('PASS: preserve all operations before a planner-selected cutoff in Edge')


def check_schedule_requests(seen, outage_resource_id):
    optimize = [data for method, path, data in seen if method == 'POST' and path == '/api/schedule/optimize']
    simulate = [data for method, path, data in seen if method == 'POST' and path == '/api/schedule/simulate']
    assert len(optimize) == 1 and len(simulate) == 2, 'Expected one comparison and two scenarios.'
    assert len(simulate[0]['down_resource_ids']) == 1, 'Expected one resource in the outage scenario.'
    if outage_resource_id is not None:
        assert simulate[0]['down_resource_ids'] == [outage_resource_id], 'Unexpected outage resource.'
    assert simulate[1]['down_resource_ids'] == [], 'Expected no resource outage after reset.'
    assert all(request['rush_order_ids'] == [] and request['demand_spike_pct'] == 0 for request in simulate), (
        'Expected no priority orders or demand changes in either scenario.'
    )


def check_populated_catalog(api_url, outage_resource_id):
    with urllib.request.urlopen(api_url + '/api/catalog', timeout=10) as response:
        catalog = json.load(response)
    if not catalog['work_orders']:
        raise SystemExit('Populated check requires a database with schedulable work orders.')
    if not any(resource['id'] == outage_resource_id and resource['status'] == 'ACTIVE'
               for resource in catalog['resources']):
        raise SystemExit('The requested outage resource must be active in the isolated database.')

def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]

def ready(url, process):
    for _ in range(120):
        if process.poll() is not None:
            raise RuntimeError(f'Process exited before ready: {url}')
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if response.status == 200:
                    return
        except Exception:
            time.sleep(.25)
    raise RuntimeError(f'Timed out waiting for {url}')

def check_accessibility(page, axe_script, scope, *, private=False, timeline_list_verified=False,
                        measure_flagged_contrast=False):
    if axe_script is None:
        return
    if not page.evaluate("typeof window.axe !== 'undefined'"):
        page.add_script_tag(path=str(axe_script))
    result = page.evaluate("""async ({ privateReport, timelineListVerified, measureFlaggedContrast }) => {
        const { testEngine, violations, incomplete } = await axe.run({
            runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] },
        });
        const summarize = ({ id, nodes }) => privateReport
            ? { id, count: nodes.length }
            : { id, targets: nodes.map(node => node.target) };
        let equivalentTimelineTargets = 0;
        const unresolved = violations.map(({ id, nodes }) => ({
            id,
            nodes: nodes.filter(({ target }) => {
                // A proportional timeline bar has the same action in the adjacent operation list.
                if (id === 'target-size' && timelineListVerified && target.length === 1 &&
                    typeof target[0] === 'string' && document.querySelector(target[0])?.matches('button.gantt-bar')) {
                    equivalentTimelineTargets++;
                    return false;
                }
                return true;
            }),
        })).filter(({ nodes }) => nodes.length);
        return {
            version: testEngine.version,
            violations: unresolved.map(summarize),
            manual: incomplete.map(summarize),
            contrastTargets: measureFlaggedContrast
                ? incomplete.filter(rule => rule.id === 'color-contrast').flatMap(rule => rule.nodes.map(node => node.target))
                : [],
            equivalentTimelineTargets,
        };
    }""", {
        'privateReport': private,
        'timelineListVerified': timeline_list_verified,
        'measureFlaggedContrast': measure_flagged_contrast,
    })
    assert not result['violations'], f"{scope}: {result['violations']}"
    manual = result['manual'] or 'none flagged'
    print(f"PASS: axe-core {result['version']}, {scope}, no unresolved violations; "
          f"equivalent timeline targets: {result['equivalentTimelineTargets']}; manual review: {manual}")
    if result['contrastTargets']:
        check_flagged_text(scope, page, result['contrastTargets'])


def check_live_region(session, role, priority, message):
    nodes = session.send('Accessibility.getFullAXTree')['nodes']
    by_id = {node['nodeId']: node for node in nodes}
    for node in nodes:
        if node['ignored'] or node.get('role', {}).get('value') != role:
            continue
        pending = list(node.get('childIds', []))
        while pending:
            child = by_id[pending.pop()]
            if child.get('role', {}).get('value') == 'StaticText' and message in child['name']['value']:
                properties = {item['name']: item['value']['value'] for item in node['properties']}
                assert properties.get('live') == priority, properties
                assert properties.get('atomic') is True, properties
                return
            pending.extend(child.get('childIds', []))
    raise AssertionError(f'Edge accessibility tree has no {role} containing {message!r}')


def check_unseeded(browser, web_url, api_url, screenshots, axe_script, system_reduced_motion):
    screens = (
        ('Flow board', 'Production flow overview', 'No open work orders', None, 'board'),
        ('Schedule optimizer', 'Schedule optimizer', 'No work orders to schedule', 'Run optimization', 'optimizer'),
        ('Scenario lab', 'Scenario lab', 'No schedulable work orders are available.', 'Run scenario', 'scenario'),
    )
    viewports = ((1440, 900, 'desktop'), (768, 1024, 'tablet'), (390, 844, 'phone'))
    screenshots.mkdir(parents=True, exist_ok=True)
    for capture, (width, height, device) in enumerate(viewports):
        page = browser.new_page(
            viewport={'width': width, 'height': height},
            reduced_motion='null' if system_reduced_motion else 'reduce',
        )
        accessibility = page.context.new_cdp_session(page)
        requests = []
        connection_interrupted = False
        reads_held = True
        pending_reads = []

        def forward_read(route, path):
            route.fulfill(response=route.fetch(url=api_url + path))

        def release_reads():
            nonlocal reads_held
            reads_held = False
            for route, path in pending_reads:
                forward_read(route, path)
            pending_reads.clear()

        def route_api(route):
            path = route.request.url.removeprefix(web_url)
            requests.append((route.request.method, path))
            if route.request.method != 'GET':
                route.abort()
                return
            if connection_interrupted and path == '/api/flow-board':
                route.abort('connectionfailed')
                return
            if reads_held:
                pending_reads.append((route, path))
                return
            forward_read(route, path)

        page.route('**/api/**', route_api)
        page.goto(web_url, wait_until='domcontentloaded')
        expect(page.get_by_role('heading', name='Loading factory data')).to_be_visible()
        expect(page.get_by_role('status').filter(has_text='Loading data')).to_be_visible()
        check_live_region(accessibility, 'status', 'polite', 'Loading data')
        assert page.evaluate("matchMedia('(prefers-reduced-motion: reduce)').matches"), (
            'Enable reduced motion in your OS before using --system-reduced-motion.'
        )
        motion = page.locator('html').evaluate("""element => {
            const style = getComputedStyle(element);
            return {
                scrollBehavior: style.scrollBehavior,
                animationSeconds: parseFloat(style.animationDuration),
                animationIterations: style.animationIterationCount,
                transitionSeconds: parseFloat(style.transitionDuration),
            };
        }""")
        assert motion['scrollBehavior'] == 'auto' and motion['animationIterations'] == '1', motion
        assert motion['animationSeconds'] <= 0.00001 and motion['transitionSeconds'] <= 0.00001, motion
        motion_source = 'system setting' if system_reduced_motion else 'browser emulation'
        print(f'PASS: {device}: reduced motion via {motion_source}')
        assert check_text_contrast(f'{device}: initial load', page.locator('body')) == 0
        check_accessibility(page, axe_script, f'{device}: initial load')
        release_reads()
        board_heading = page.get_by_role('heading', name='No open work orders')
        expect(board_heading).to_be_visible()
        expect(page.get_by_role('main')).to_be_visible()
        refresh = page.get_by_role('button', name='Refresh data')
        target = refresh.bounding_box()
        assert target and target['width'] >= 44 and target['height'] >= 44, target
        page.keyboard.press('Tab')
        for _ in range(10):
            if refresh.evaluate("element => element.matches(':focus-visible')"):
                break
            page.keyboard.press('Tab')
        expect(refresh).to_be_focused()
        expect(refresh).to_have_css('outline-style', 'solid')
        expect(refresh).to_have_css('outline-width', '3px')
        reads_held = True
        with page.expect_response('**/api/flow-board') as board_response, page.expect_response('**/api/catalog') as catalog_response:
            page.keyboard.press('Enter')
            expect(board_heading).to_be_visible()
            expect(page.get_by_role('status').filter(has_text='Refreshing data')).to_be_visible()
            check_live_region(accessibility, 'status', 'polite', 'Refreshing data')
            expect(refresh).to_be_focused()
            assert check_text_contrast(f'{device}: refresh in progress', page.locator('body')) == 0
            check_accessibility(page, axe_script, f'{device}: refresh in progress')
            release_reads()
        assert board_response.value.json()['total_wip_orders'] == 0
        assert catalog_response.value.json()['work_orders'] == []
        expect(board_heading).to_be_visible()
        expect(page.get_by_role('button', name='Run comparison')).to_be_disabled()

        for index, (nav, title, empty_message, action, filename) in enumerate(screens):
            nav_button = page.get_by_role('navigation').get_by_role('button', name=nav, exact=True)
            if index:
                nav_button.click()
                expect(page.get_by_role('heading', name=title, exact=True)).to_be_focused()
            if filename == 'scenario':
                # The lab opens on the date check, which is scanned before moving to the other tab.
                assert check_text_contrast(f'{device}: delivery date check', page.locator('body')) == 0
                check_accessibility(page, axe_script, f'{device}: delivery date check')
                page.get_by_role('tab', name='Plan for a disruption').click()
            expect(nav_button).to_have_attribute('aria-current', 'page')
            expect(page.get_by_text(empty_message, exact=True)).to_be_visible()
            if index != 1:
                # Pages already visited stay in the document, so only the visible one is checked.
                expect(page.get_by_text('factory data administrator').filter(visible=True)).to_be_visible()
            expect(page.get_by_text('synthetic', exact=False)).to_have_count(0)
            expect(page.get_by_text('demo data only', exact=False)).to_have_count(0)
            if action:
                expect(page.get_by_role('button', name=action, exact=True)).to_be_disabled()
            assert page.evaluate('document.documentElement.scrollWidth <= document.documentElement.clientWidth'), (device, nav)
            assert check_text_contrast(f'{device}: {nav}', page.locator('body')) == 0
            check_accessibility(page, axe_script, f'{device}: {nav}')
            if index == capture:
                page.screenshot(path=str(screenshots / f'unseeded-{filename}-{device}.png'))
            if action:
                back = page.get_by_role('button', name='Go to Flow board')
                back.hover()
                assert check_text_contrast(f'{device}: {nav} return link hover', back) == 0
                back.focus()
                page.keyboard.press('Enter')
                expect(page.get_by_role('heading', name='Production flow overview')).to_be_focused()

        connection_interrupted = True
        refresh.press('Enter')
        expect(page.get_by_role('alert')).to_be_visible()
        expect(board_heading).to_be_visible()
        failed_refresh = page.get_by_role('status').filter(has_text='Showing the last successfully loaded data')
        expect(failed_refresh).to_be_visible()
        check_live_region(accessibility, 'status', 'polite', 'Showing the last successfully loaded data')
        assert check_text_contrast(f'{device}: refresh failed', page.locator('body')) == 0
        check_accessibility(page, axe_script, f'{device}: refresh failed')
        dismiss = page.get_by_role('button', name='Dismiss', exact=True)
        target = dismiss.bounding_box()
        assert target and target['width'] >= 44 and target['height'] >= 44, target
        expect(dismiss.locator('svg')).to_have_attribute('aria-hidden', 'true')
        dismiss.press('Enter')
        expect(refresh).to_be_focused()
        expect(page.get_by_role('alert')).to_have_count(0)
        expect(failed_refresh).to_be_visible()
        connection_interrupted = False
        refresh.press('Enter')
        expect(failed_refresh).to_have_count(0)
        expect(board_heading).to_be_visible()

        connection_interrupted = True
        page.reload()
        expect(page.get_by_role('alert')).to_be_visible()
        check_live_region(accessibility, 'alert', 'assertive', 'Something needs attention')
        retry = page.get_by_role('button', name='Retry API connection')
        expect(retry).to_be_enabled()
        assert check_text_contrast(f'{device}: connection interrupted', page.locator('body')) == 0
        check_accessibility(page, axe_script, f'{device}: connection interrupted')
        if device == 'phone':
            page.screenshot(path=str(screenshots / 'unseeded-api-error-phone.png'))
        retry.hover()
        assert check_text_contrast(f'{device}: retry hover', retry) == 0
        connection_interrupted = False
        retry.press('Enter')
        expect(board_heading).to_be_visible()
        expect(refresh).to_be_focused()
        expect(page.get_by_role('alert')).to_have_count(0)

        page.emulate_media(forced_colors='active')
        assert page.evaluate("matchMedia('(forced-colors: active)').matches")
        expect(refresh).to_be_focused()
        expect(refresh).to_have_css('outline-style', 'solid')
        expect(refresh).to_have_css('outline-width', '3px')
        for nav, _, empty_message, action, _ in screens:
            nav_button = page.get_by_role('navigation').get_by_role('button', name=nav, exact=True)
            nav_button.press('Enter')
            expect(nav_button).to_have_attribute('aria-current', 'page')
            if nav == 'Scenario lab':
                page.get_by_role('tab', name='Plan for a disruption').press('Enter')
            expect(page.get_by_text(empty_message, exact=True)).to_be_visible()
            if action:
                expect(page.get_by_role('button', name=action, exact=True)).to_be_disabled()

        assert set(requests) == {('GET', '/api/flow-board'), ('GET', '/api/catalog'),
                                 ('GET', '/api/factory/metadata')}, requests
        accessibility.detach()
        page.close()
        print(f'PASS: {device} ({width}×{height}), loading, empty screens, keyboard actions, refresh and outage recovery, live regions, forced colors, read-only API')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--empty-only', action='store_true', help='Verify an isolated API with no factory records (default).')
    mode.add_argument('--historical-db', type=Path, help='Approved historical SQLite snapshot to copy read-only.')
    mode.add_argument('--public-textile-archive', type=Path,
                      help='Published Dataset.rar for the public textile browser benchmark.')
    mode.add_argument('--synthetic', action='store_true', help='Opt in to seeding a temporary synthetic demo database.')
    parser.add_argument('--only', action='append', choices=SYNTHETIC_GROUPS,
                        help='Run only this part of --synthetic; repeat it for more. A handover needs the full run.')
    parser.add_argument('--outage-resource-id', help='Active resource with a feasible outage, required for --historical-db.')
    parser.add_argument('--screenshots', type=Path, help='Directory for screenshots. Historical mode captures only when supplied.')
    parser.add_argument('--axe-script', type=Path, help='Local axe.min.js for WCAG scans in any mode.')
    parser.add_argument('--public-rehearsal', action='store_true',
                        help='Open the public textile workspace in Edge until the page closes.')
    parser.add_argument('--system-reduced-motion', action='store_true',
                        help='Use the OS reduced-motion setting in headed Edge. Requires --empty-only and reduced motion enabled.')
    parser.add_argument('--backend-root', type=Path, default=ROOT,
                        help='Backend checkout to launch with the local virtual environment.')
    args = parser.parse_args()
    empty_only = not (args.synthetic or args.historical_db or args.public_textile_archive)
    if args.only and not args.synthetic:
        parser.error('--only requires --synthetic')
    if args.historical_db:
        if not args.historical_db.is_file():
            parser.error('--historical-db must point to a readable SQLite snapshot')
        if not args.outage_resource_id:
            parser.error('--historical-db requires --outage-resource-id')
        if args.screenshots is not None:
            capture_folder = args.screenshots.resolve()
            if any(capture_folder.is_relative_to(repo.resolve()) for repo in (ROOT, args.backend_root)):
                parser.error('--historical-db requires a screenshot directory outside both checkouts')
    elif args.outage_resource_id:
        parser.error('--outage-resource-id requires --historical-db')
    if args.public_textile_archive:
        if not args.public_textile_archive.is_file():
            parser.error('--public-textile-archive must point to the published Dataset.rar file')
        args.outage_resource_id = TEXTILE_OUTAGE_RESOURCE
    if args.public_rehearsal:
        if not args.public_textile_archive:
            parser.error('--public-rehearsal requires --public-textile-archive')
        if args.axe_script is not None or args.screenshots is not None:
            parser.error('Run automated axe checks and screenshots without --public-rehearsal')
    if args.axe_script is not None:
        if not args.axe_script.is_file():
            parser.error('--axe-script must point to a readable axe.min.js file')
    if args.system_reduced_motion and not empty_only:
        parser.error('--system-reduced-motion requires --empty-only')
    if not (args.backend_root / 'main.py').is_file():
        parser.error('--backend-root must point to a checkout containing main.py')

    with tempfile.TemporaryDirectory(prefix='indoflow-browser-smoke-') as tmp:
        api_port, web_port = free_port(), free_port()
        while web_port == api_port:
            web_port = free_port()
        api_url = f'http://127.0.0.1:{api_port}'
        web_url = f'http://127.0.0.1:{web_port}'
        database = Path(tmp) / 'isolated.db'
        public_orders = None
        if args.historical_db:
            try:
                copy_snapshot(args.historical_db, database)
            except sqlite3.Error as error:
                raise SystemExit(f'Cannot copy historical SQLite snapshot: {error}') from None
        elif args.public_textile_archive:
            try:
                public_orders = create_textile_fixture(args.public_textile_archive, database)
            except (OSError, ValueError, subprocess.CalledProcessError) as error:
                raise SystemExit(f'Cannot load public textile archive: {error}') from None
        env = os.environ.copy()
        env.update(DATABASE_URL='sqlite+aiosqlite:///' + database.as_posix(),
                   APP_ENV='development', INDOFLOW_API_TOKEN='', INDOFLOW_ADMIN_TOKEN='',
                   INDOFLOW_QUALITY_RELEASE_CODES='QA-APPROVED' if args.synthetic else '',
                   VITE_ENABLE_DEMO_SEED='true' if args.synthetic else 'false',
                   INDOFLOW_VITE_CACHE_DIR=str(Path(tmp) / 'vite'))
        if args.historical_db:
            try:
                prepare_snapshot(database, args.backend_root.resolve(), env)
            except (sqlite3.Error, subprocess.CalledProcessError) as error:
                raise SystemExit(f'Cannot update the isolated SQLite copy: {error}') from None
        log = open(Path(tmp) / 'servers.log', 'w', encoding='utf-8')
        processes = []
        try:
            processes.append(subprocess.Popen([str(ROOT / '.venv' / 'Scripts' / 'python.exe'), '-m',
                'uvicorn', 'main:app', '--host', '127.0.0.1', '--port', str(api_port)],
                cwd=args.backend_root.resolve(), env=env, stdout=log, stderr=subprocess.STDOUT))
            ready(api_url + '/health', processes[-1])
            if args.outage_resource_id is not None:
                check_populated_catalog(api_url, args.outage_resource_id)
            # Invoke Vite directly so terminating the process does not leave an npm child behind.
            processes.append(subprocess.Popen(['node', str(FRONTEND / 'node_modules' / 'vite' / 'bin' / 'vite.js'),
                '--host', '127.0.0.1', '--port', str(web_port), '--strictPort'], cwd=FRONTEND,
                env=env, stdout=log, stderr=subprocess.STDOUT))
            ready(web_url, processes[-1])
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(
                    channel=os.environ.get('BROWSER_CHANNEL', 'msedge'),
                    headless=not (args.system_reduced_motion or args.public_rehearsal),
                )
                if empty_only:
                    check_unseeded(browser, web_url, api_url, args.screenshots or SCREENSHOTS,
                                   args.axe_script, args.system_reduced_motion)
                    browser.close()
                    return
                page = browser.new_page(viewport={'width': 1280, 'height': 800}, reduced_motion='reduce')
                page.set_default_timeout(30000)
                seen = []
                fail_first = args.synthetic
                allowed = {('GET', '/api/flow-board'), ('GET', '/api/catalog'),
                           ('GET', '/api/factory/metadata'),
                           ('POST', '/api/schedule/optimize'), ('POST', '/api/schedule/simulate')}
                if args.synthetic:
                    allowed.add(('POST', '/api/seed?only_safe=true&profile=compact'))
                # The optimizer reads the decision log of the plan it shows.
                decision_list = re.compile(r'/api/schedules/[A-Za-z0-9_-]+/decisions')

                def permitted(method, path):
                    return (method, path) in allowed or (method == 'GET' and decision_list.fullmatch(path))

                def route_api(route):
                    req = route.request
                    path = '/' + req.url.split('/', 3)[3]
                    if not permitted(req.method, path):
                        seen.append((req.method, path, None))
                        route.abort()
                        return
                    seen.append((req.method, path, req.post_data_json if req.post_data else None))
                    if path == '/api/flow-board' and fail_first:
                        route.fulfill(status=503, content_type='application/json', body='{"detail":"Smoke test outage"}')
                        return
                    response = route.fetch(url=api_url + path, timeout=120000)
                    route.fulfill(response=response)
                page.route('**/api/**', route_api)
                page.goto(web_url)
                if args.public_rehearsal:
                    expect(page.get_by_role('heading', name='Production flow overview')).to_be_visible()
                    expect(page.get_by_role('heading', name='No open work orders')).to_have_count(0)
                    print(f'Public textile rehearsal is ready. Outage resource: {TEXTILE_OUTAGE_RESOURCE}. '
                          'Close the Edge page to end the session.', flush=True)
                    page.wait_for_event('close', timeout=0)
                    browser.close()
                    return
                if args.synthetic:
                    expect(page.get_by_role('alert')).to_contain_text('Smoke test outage')
                    expect(page.get_by_role('button', name='Load synthetic demo data')).to_have_count(0)
                    fail_first = False
                    retry = page.get_by_role('button', name='Retry API connection')
                    retry.focus()
                    page.keyboard.press('Enter')
                    expect(page.get_by_role('heading', name='No open work orders')).to_be_visible()
                    expect(page.get_by_role('button', name='Refresh data')).to_be_focused()
                    page.once('dialog', lambda dialog: dialog.accept())
                    with page.expect_response(
                        lambda response: response.url.endswith('/api/seed?only_safe=true&profile=compact')
                        and response.request.method == 'POST',
                    ) as seed:
                        page.get_by_role('button', name='Load synthetic demo data').click()
                    assert seed.value.ok
                    install_synthetic_calendar(api_url)
                screenshots = args.screenshots
                if args.synthetic and screenshots is None:
                    screenshots = SCREENSHOTS
                groups = set(args.only or SYNTHETIC_GROUPS)
                comparison = None
                if 'overview' in groups:
                    comparison = check_populated(
                        page, screenshots, args.outage_resource_id, args.axe_script, public_orders=public_orders,
                        select_objective=args.synthetic,
                    )
                    check_schedule_requests(seen, args.outage_resource_id)
                elif 'saved-plans' in groups:
                    comparison = run_comparison(page)
                if args.synthetic and 'scenarios' in groups:
                    if 'overview' not in groups:
                        open_disruption(page)
                    check_timed_outage(page)
                    check_order_override(page)
                    check_combined_scenario(page, args.axe_script)
                if args.synthetic and 'saved-plans' in groups:
                    check_published_comparison(page, api_url, web_url, allowed, comparison)
                    check_saved_comparison(page, allowed, comparison)
                if args.synthetic and 'named-scenario' in groups:
                    check_named_scenario(page, allowed)
                if args.synthetic and 'saved-plans' in groups:
                    check_archived_schedule(page, api_url, web_url, allowed, comparison)
                if args.synthetic and 'pins' in groups:
                    check_operation_pins(page, database, web_url, allowed)
                if args.synthetic and 'factory-data' in groups:
                    check_observed_queue_entry(page, api_url, web_url, allowed)
                    check_quality_release(page, api_url, allowed)
                    check_resource_utilization(page, api_url, allowed)
                    check_site_stage(page, api_url)
                if public_orders is not None:
                    check_public_scenario_retry(page, public_orders)
                    check_combined_scenario(page, args.axe_script, measure_flagged_contrast=True)
                    check_public_work_order_lookup(page, web_url, public_orders, allowed)
                assert all(permitted(method, path) for method, path, _ in seen), 'Unexpected API request.'
                if args.synthetic:
                    assert sum(path == '/api/seed?only_safe=true&profile=compact' for _, path, _ in seen) == 1
                browser.close()
            if args.public_textile_archive:
                mode_name = 'public textile benchmark'
            elif args.historical_db:
                mode_name = 'historical snapshot copy'
            else:
                mode_name = 'temporary synthetic demo'
            if args.only:
                print(f'PASS: {mode_name}, only {", ".join(name for name in SYNTHETIC_GROUPS if name in groups)}')
            else:
                print(f'PASS: {mode_name}, comparison, timeline keyboard controls, outage and reset scenarios')
        finally:
            for process in reversed(processes):
                if process.poll() is None:
                    subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'], capture_output=True, check=False)
                process.wait(timeout=10)
            log.close()


if __name__ == '__main__':
    main()
