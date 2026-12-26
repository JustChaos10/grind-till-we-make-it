"""Run the browser checks that use synthetic fixtures with one command.

Starts one private Vite server, points every check at it and stops it again, so no
server has to be started first. Name the checks you need to run only those:

    python frontend/scripts/fixture_checks.py --screenshots "$env:TEMP\\indoflow-fixtures"
    python frontend/scripts/fixture_checks.py --screenshots <dir> gantt_focus_check

Each check runs unchanged in its own process, in its own folder under --screenshots,
so the tracked pictures in docs/screenshots are not overwritten.
Requires Python Playwright, Microsoft Edge and npm dependencies. Never contacts the API.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_real_api import FRONTEND, ROOT, free_port, ready  # noqa: E402

FORCED_COLORS = {'INDOFLOW_FORCED_COLORS': 'active'}
# Name: script and extra settings. The slowest come first, so none is left to run alone at the end with --jobs.
CHECKS = {
    'mobile_focus_visibility': ('mobile_focus_visibility.py', {}),
    'browser_flow': ('browser_flow.py', {}),
    'contrast_states': ('contrast_states.py', {}),
    'keyboard_acceptance': ('keyboard_acceptance.py', {}),
    'keyboard_forced_colors': ('keyboard_acceptance.py', FORCED_COLORS),
    'gantt_focus_check': ('gantt_focus_check.py', {}),
    'gantt_list_focus': ('gantt_list_focus.py', {}),
}


def run_check(name, url, folder):
    script, settings = CHECKS[name]
    # Two checks write to docs/screenshots below the working directory.
    (folder / name / 'docs' / 'screenshots').mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    result = subprocess.run(
        [sys.executable, str(FRONTEND / 'scripts' / script)], cwd=folder / name,
        env={**os.environ, 'PYTHONUTF8': '1', 'INDOFLOW_FRONTEND_URL': url, **settings},
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8', errors='replace',
    )
    return name, result.returncode, result.stdout, time.perf_counter() - started


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('checks', nargs='*', metavar='check', help=f'Any of: {", ".join(CHECKS)}. Default: all.')
    parser.add_argument('--screenshots', type=Path, required=True, help='Directory outside the repository.')
    parser.add_argument('--jobs', type=int, default=1,
                        help='Checks to run at the same time (default 1). With more, browser_flow now and then '
                             'reports a page overflow at 320px that is gone a moment later.')
    parser.add_argument('--verbose', action='store_true', help='Print the output of passing checks too.')
    args = parser.parse_args()
    unknown = [name for name in args.checks if name not in CHECKS]
    if unknown:
        parser.error(f'unknown check {", ".join(unknown)}; choose from {", ".join(CHECKS)}')
    if args.jobs < 1:
        parser.error('--jobs must be at least 1')
    folder = args.screenshots.resolve()
    if folder.is_relative_to(ROOT.resolve()):
        parser.error('--screenshots must be outside the repository')
    selected = [name for name in CHECKS if name in args.checks or not args.checks]
    # The checks print arrows and dots that a Windows console code page cannot show.
    sys.stdout.reconfigure(errors='replace')

    started = time.perf_counter()
    failed = []
    with tempfile.TemporaryDirectory(prefix='indoflow-fixtures-', ignore_cleanup_errors=True) as tmp:
        port = free_port()
        url = f'http://127.0.0.1:{port}'
        with open(Path(tmp) / 'vite.log', 'w', encoding='utf-8') as log:
            # Invoke Vite directly so stopping it does not leave an npm child behind.
            vite = subprocess.Popen(
                ['node', str(FRONTEND / 'node_modules' / 'vite' / 'bin' / 'vite.js'),
                 '--host', '127.0.0.1', '--port', str(port), '--strictPort'],
                cwd=FRONTEND, env={**os.environ, 'INDOFLOW_VITE_CACHE_DIR': str(Path(tmp) / 'vite')},
                stdout=log, stderr=subprocess.STDOUT)
            try:
                ready(url, vite)
                with ThreadPoolExecutor(args.jobs) as pool:
                    for name, code, output, seconds in pool.map(lambda name: run_check(name, url, folder), selected):
                        if code or args.verbose:
                            print(f'\n--- {name}\n{output.rstrip()}')
                        print(f'{"FAIL" if code else "PASS"} {seconds:5.1f}s  {name}', flush=True)
                        if code:
                            failed.append(name)
            finally:
                vite.terminate()
                vite.wait(timeout=10)
    print(f'\n{len(selected) - len(failed)} of {len(selected)} checks passed in '
          f'{time.perf_counter() - started:.1f}s. Screenshots: {folder}')
    if failed:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
