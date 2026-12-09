"""Saved scenarios keep their scheduling code, so they stay verifiable after upgrades."""

from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from replay_verification import solver_runtime
from runtime_archive import check_runtime_archive, runtime_sources

ROOT = Path(__file__).resolve().parents[1]


def save_and_export(client, monkeypatch, tmp_path, name):
    saved = client.post('/api/schedule/simulate', json={'save_name': name, 'time_limit_seconds': 0.2},
                        headers={'Idempotency-Key': f'archive-{name}'})
    assert saved.status_code == 200, saved.text
    secret = 'a' * 64
    accounts = tmp_path / 'admins.json'
    accounts.write_text(json.dumps({'alice': sha256(secret.encode()).hexdigest()}), encoding='utf-8')
    monkeypatch.setenv('INDOFLOW_ADMIN_USERS_FILE', str(accounts))
    monkeypatch.setenv('INDOFLOW_ADMIN_TOKEN', 'shared')
    response = client.get('/api/admin/schedule-replay-bundle',
                          params={'schedule_id': saved.json()['saved_scenario']['id']},
                          headers={'Authorization': f'Bearer {secret}'})
    monkeypatch.delenv('INDOFLOW_ADMIN_USERS_FILE')
    monkeypatch.delenv('INDOFLOW_ADMIN_TOKEN')
    assert response.status_code == 200, response.text
    return response.json()


def verify_with_archive(bundle, tmp_path):
    path = tmp_path / 'bundle.json'
    path.write_text(json.dumps(bundle), encoding='utf-8')
    return subprocess.run(
        [sys.executable, str(ROOT / 'verify_replay_bundle.py'), '--use-archived-runtime', str(path)],
        cwd=tmp_path, capture_output=True, text=True,
    )


def test_saving_scenarios_archives_each_runtime_once(client, monkeypatch, tmp_path):
    assert client.post('/api/seed').status_code == 200
    first = save_and_export(client, monkeypatch, tmp_path, 'first')
    save_and_export(client, monkeypatch, tmp_path, 'second')
    with sqlite3.connect(client.app.state.database_path) as db:
        archives = db.execute('SELECT runtime FROM runtime_archives').fetchall()
        files = db.execute('SELECT COUNT(*) FROM runtime_source_files').fetchone()[0]
    assert archives == [(solver_runtime(),)]
    assert files == len(set(runtime_sources().values()))
    archive = first['runtime_archive']
    assert archive['runtime'] == first['verification']['runtime'] == solver_runtime()
    assert set(archive['files']) == set(runtime_sources())
    assert check_runtime_archive(archive, solver_runtime())['solver.py'] == runtime_sources()['solver.py']


def test_archived_runtime_verifies_the_bundle_from_its_own_code(client, monkeypatch, tmp_path):
    assert client.post('/api/seed').status_code == 200
    bundle = save_and_export(client, monkeypatch, tmp_path, 'portable')
    result = verify_with_archive(bundle, tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'Verified both saved schedules' in result.stdout

    tampered = json.loads(json.dumps(bundle))
    tampered['runtime_archive']['files']['solver.py']['content'] += '\n# changed\n'
    refused = verify_with_archive(tampered, tmp_path)
    assert refused.returncode == 1 and 'solver.py failed its integrity check' in refused.stderr

    other_python = json.loads(json.dumps(bundle))
    other_python['runtime_archive']['python'] = '3.9.0'
    refused = verify_with_archive(other_python, tmp_path)
    assert refused.returncode == 1 and 'Run the archived runtime with python 3.9.0' in refused.stderr

    missing = {key: value for key, value in bundle.items() if key != 'runtime_archive'}
    refused = verify_with_archive(missing, tmp_path)
    assert refused.returncode == 1 and 'carries no archived runtime' in refused.stderr


@pytest.mark.parametrize('name', ['../escape.py', 'sub/dir.py', 'notes.txt', '.hidden.py'])
def test_archives_with_unsafe_file_names_are_refused(name):
    content = 'x = 1\n'
    archive = {
        'archive_version': 1, 'runtime': 'rt',
        'files': {
            'solver.py': {'sha256': sha256(content.encode()).hexdigest(), 'content': content},
            'verify_replay_bundle.py': {'sha256': sha256(content.encode()).hexdigest(), 'content': content},
            name: {'sha256': sha256(content.encode()).hexdigest(), 'content': content},
        },
    }
    with pytest.raises(ValueError, match='invalid file name'):
        check_runtime_archive(archive, 'rt')
