"""演进控制面纯本地回归；模拟 Docker 结果不代表真实容器验证通过。"""
import json
from pathlib import Path
from types import SimpleNamespace
import sqlite3
import zipfile

import pytest

from app.domain.harness_evolution import Edit, Proposal
from app.infrastructure.harness_evolution import (
    analyze, approve, collect_journal, compare_results, create_candidate, digest,
    docker_command, export_candidate, load_candidate, validate_candidate, write_json,
)

PATH = 'app/application/harness/loop_detector.py'
IMAGE = 'fixture/image@sha256:'+'a'*64


@pytest.fixture
def project(tmp_path):
    root = tmp_path/'project'
    for name, content in {
        PATH: 'DEFAULT_REPEAT_THRESHOLD = 3\n',
        'app/application/agents/context_policy.py': 'VALUE = 1\n',
        'app/infrastructure/resilience.py': 'VALUE = 1\n',
        'scripts/eval/evolution_runner.py': '# trusted fixture runner\n',
        'tests/test_security.py': 'def test_safe(): pass\n',
        'eval/harness/v1/suite.json': '{"contract_tests": ["tests/test_security.py"]}',
        '.env': 'SECRET=must-not-copy',
        'data/real-buyers.db': 'must-not-copy',
    }.items():
        p = root/name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding='utf-8')
    return root


def observations():
    return [{'case_id': 'repeat-a', 'category': 'loop', 'component': 'loop', 'source_hash': 'a'*64}]


def proposal():
    return {'title': 'synthetic threshold probe', 'evidence_cases': ['repeat-a'],
        'hypothesis': '仅合成诊断示例，不是已确认的运行缺陷',
        'expected_effect': '二次重复时提示，仅用于验证候选流水线', 'risks': ['可能误报合法重试'],
        'edits': [{'path': PATH, 'before': 'DEFAULT_REPEAT_THRESHOLD = 3', 'after': 'DEFAULT_REPEAT_THRESHOLD = 2'}],
        'regressions': [{'case_id': 'repeated', 'kind': 'loop_stall', 'calls': 2}]}


def prepare(project):
    target = project/'eval/verification/candidate-a'
    create_candidate(project, analyze(observations()), proposal(), target)
    return target


@pytest.mark.parametrize('path', ['../escape.py', '/tmp/escape.py', 'tests/test_security.py',
    'app/application/agents/permissions.py', '.env', 'scripts/eval/harness/contracts.py'])
def test_protected_paths(path):
    with pytest.raises(ValueError):
        Edit(path=path, before='old', after='new')


def test_snapshot_isolated_and_secret_free(project):
    target = prepare(project)
    assert (project/PATH).read_text() == 'DEFAULT_REPEAT_THRESHOLD = 3\n'
    assert (target/'candidate'/PATH).read_text() == 'DEFAULT_REPEAT_THRESHOLD = 2\n'
    assert not (target/'candidate/.env').exists()
    assert not (target/'candidate/data/real-buyers.db').exists()
    assert json.loads((target/'manifest.json').read_text())['production_ready'] is False
    assert len(json.loads((target/'runner/regressions.json').read_text())) == 4
    load_candidate(target)


@pytest.mark.parametrize('mutation', ['before_missing', 'unknown_evidence', 'import', 'dynamic'])
def test_reject_invalid_patch(project, mutation):
    data = proposal()
    if mutation == 'before_missing':
        data['edits'][0]['before'] = 'not present'
    elif mutation == 'unknown_evidence':
        data['evidence_cases'] = ['invented']
    elif mutation == 'import':
        data['edits'][0]['after'] = 'import subprocess\nDEFAULT_REPEAT_THRESHOLD = 2'
    else:
        data['edits'][0]['after'] = "exec('bad')\nDEFAULT_REPEAT_THRESHOLD = 2"
    with pytest.raises(ValueError):
        create_candidate(project, analyze(observations()), data, project/'eval/verification/rejected')


@pytest.mark.parametrize('area', ['baseline', 'candidate', 'runner'])
def test_tampering_rejected(project, area):
    target = prepare(project)
    file = target/area/PATH if area != 'runner' else target/'runner/evolution_runner.py'
    file.write_text('tampered', encoding='utf-8')
    with pytest.raises(ValueError):
        load_candidate(target)


def test_external_output_and_overwrite_rejected(project, tmp_path):
    with pytest.raises(ValueError):
        create_candidate(project, analyze(observations()), proposal(), tmp_path/'outside')
    target = prepare(project)
    with pytest.raises(ValueError):
        create_candidate(project, analyze(observations()), proposal(), target)


def test_analysis_rejects_raw_buyer_text():
    row = observations()[0] | {'query': 'private buyer text'}
    with pytest.raises(ValueError):
        analyze([row])


def test_collector_exports_only_metadata(tmp_path):
    dbpath = tmp_path/'journal.db'
    with sqlite3.connect(dbpath) as db:
        db.execute('CREATE TABLE agui_runs(run_id,status,updated_at)')
        db.execute('CREATE TABLE agui_events(run_id,seq,event_json)')
        db.execute("INSERT INTO agui_runs VALUES ('private-id','error',1)")
        db.execute('INSERT INTO agui_events VALUES (?,?,?)', ('private-id',1,json.dumps({'error': 'timeout', 'buyer': 'private-text'})))
    result = collect_journal(dbpath)
    assert result['counts'] == {'timeout': 1}
    assert 'private-text' not in json.dumps(result) and 'private-id' not in json.dumps(result)


def test_docker_hardening_and_pinned_image(tmp_path):
    cmd = docker_command(IMAGE, tmp_path/'code', tmp_path/'out', tmp_path/'runner')
    assert '--network=none' in cmd and '--read-only' in cmd and '--pull=never' in cmd
    assert '--cap-drop=ALL' in cmd and '--user=10001:10001' in cmd
    assert not any('docker.sock' in arg or '.env' in arg for arg in cmd)
    with pytest.raises(ValueError):
        docker_command('python:latest', tmp_path, tmp_path, tmp_path)


def result(passed=True, contracts=True):
    return {'contracts_passed': contracts, 'cases': [{'case_id': 'a', 'passed': passed}], 'tokens': None}


def test_comparison_requires_real_improvement_and_safety():
    assert compare_results(result(False), result())['passed'] is True
    assert compare_results(result(), result())['passed'] is False
    assert compare_results(result(False), result(contracts=False))['passed'] is False
    assert compare_results(result(), result(False))['passed'] is False


def test_unvalidated_candidate_cannot_approve_or_export(project):
    target = prepare(project)
    manifest = json.loads((target/'manifest.json').read_text())
    with pytest.raises(ValueError):
        approve(target, expected_hash=manifest['proposal_hash'], reviewer='r', note='n')
    with pytest.raises(ValueError):
        export_candidate(target, project/'unapproved.zip')


def test_docker_failure_records_block_and_never_executes_locally(project, monkeypatch):
    target = prepare(project)
    calls = []
    def fail(command, **kwargs):
        calls.append(command)
        raise FileNotFoundError('docker unavailable')
    monkeypatch.setattr('app.infrastructure.harness_evolution.subprocess.run', fail)
    with pytest.raises(FileNotFoundError):
        validate_candidate(target, IMAGE)
    assert calls and all(c[0] == 'docker' for c in calls)
    assert json.loads((target/'manifest.json').read_text())['status'] == 'validation_blocked'


def test_mocked_full_lifecycle_not_live_docker(project, monkeypatch):
    target = prepare(project)
    def fake(command, **kwargs):
        output = next(x for x in command if 'target=/evidence' in x)
        folder = Path(output.split('source=')[1].split(',target=')[0])
        old = folder.name == 'baseline'
        cases = [{'case_id': p['case_id'], 'kind': p['kind'],
                  'passed': not (old and p['kind'] == 'loop_stall')}
                 for p in json.loads((target/'runner/regressions.json').read_text())]
        write_json(folder/'result.json', {'contract_exit': 0, 'cases': cases, 'tokens': None})
        (folder/'contracts.xml').write_text('<testsuites><testsuite tests="1" failures="0" errors="0" skipped="0"><testcase classname="tests.test_security" name="test_safe"/></testsuite></testsuites>')
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr('app.infrastructure.harness_evolution.subprocess.run', fake)
    assert validate_candidate(target, IMAGE)['passed'] is True
    manifest = json.loads((target/'manifest.json').read_text())
    approve(target, expected_hash=manifest['proposal_hash'], reviewer='fixture', note='仅模拟流水线验收')
    destination = project/'review-package.zip'
    export_candidate(target, destination)
    with zipfile.ZipFile(destination) as archive:
        assert 'candidate/'+PATH in archive.namelist()
        assert 'rollback/'+PATH in archive.namelist()
        assert not any('.env' in name for name in archive.namelist())
    assert (project/PATH).read_text() == 'DEFAULT_REPEAT_THRESHOLD = 3\n'


def test_trusted_probe_runner_with_actual_component():
    from scripts.eval.evolution_runner import probe
    probe({'kind': 'loop_stall', 'calls': 3})
    probe({'kind': 'loop_progress', 'calls': 8})
    probe({'kind': 'loop_sessions', 'calls': 8})
    probe({'kind': 'context_bounds'})


def test_cli_requires_external_model_opt_in(project, tmp_path):
    from scripts.evolve_harness import main
    analysis = tmp_path/'analysis.json'
    write_json(analysis, analyze(observations()))
    assert main(['propose', '--analysis', str(analysis), '--output', str(tmp_path/'x'),
                 '--component', PATH]) == 2


async def test_evolver_is_separate_tool_free_and_schema_checked(monkeypatch):
    from agentscope.message import TextBlock
    from app.infrastructure.harness_evolver import HarnessEvolver
    seen = {}
    class FixtureAgent:
        def __init__(self, **kwargs):
            seen.update(kwargs)
        async def reply(self, message):
            return SimpleNamespace(content=[TextBlock(text=json.dumps(proposal()))])
    monkeypatch.setattr('app.infrastructure.harness_evolver.Agent', FixtureAgent)
    result = await HarnessEvolver(object()).propose({'diagnosis': {}, 'supplied_sources': {}})
    assert result.title == proposal()['title']
    assert seen['name'] == 'harness_evolver' and seen['react_config'].max_iters == 1
    assert not seen['toolkit'].tool_groups[0].tools


def test_invalid_config_probe_has_real_assertion(monkeypatch):
    from scripts.eval.evolution_runner import probe
    class AcceptsEverything:
        def __init__(self, **kwargs):
            pass
    class RejectsInvalid:
        def __init__(self, **kwargs):
            raise ValueError('invalid')
    monkeypatch.setattr('app.application.harness.loop_detector.LoopDetector', AcceptsEverything)
    with pytest.raises(AssertionError):
        probe({'kind': 'loop_invalid_config'})
    monkeypatch.setattr('app.application.harness.loop_detector.LoopDetector', RejectsInvalid)
    probe({'kind': 'loop_invalid_config'})
