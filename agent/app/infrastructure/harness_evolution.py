"""离线 Harness 改进控制器。候选只能进入独立快照，执行仅允许断网 Docker。"""
from __future__ import annotations

import ast
from collections import Counter
from datetime import datetime, timezone
import difflib
import hashlib
import html
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import xml.etree.ElementTree as ET
import zipfile
import uuid

from app.domain.harness_evolution import EDITABLE, Observation, Probe, Proposal


def digest(value):
    if not isinstance(value, bytes):
        value = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    return hashlib.sha256(value).hexdigest()


def write_json(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix+'.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    temporary.replace(path)


def source_files(root):
    """只复制源码和冻结测试材料，排除环境变量、数据库、虚拟环境和用户文件。"""
    root = Path(root).resolve()
    selected = []
    for folder in ('app', 'scripts', 'tests'):
        selected.extend((root/folder).rglob('*.py'))
    selected.extend((root/'app/application/prompts').glob('*.yml'))
    for pattern in ('eval/harness/v1/*.json', 'eval/learning/*.json', 'data/catalog-v*.jsonl'):
        selected.extend(root.glob(pattern))
    selected.extend(root/p for p in ('pyproject.toml', 'uv.lock', 'Makefile', 'configs/models.yaml'))
    files = {}
    for path in sorted(set(selected)):
        if not path.is_file():
            continue
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError('源码快照拒绝符号链接或越界文件')
        files[path.relative_to(root).as_posix()] = digest(path.read_bytes())
    return files


def analyze(observations):
    rows = [Observation.model_validate(item) for item in observations]
    if not rows or len(rows) > 10000:
        raise ValueError('诊断包需要1至10000条归一化观察')
    ids = [row.case_id for row in rows]
    if len(ids) != len(set(ids)):
        raise ValueError('观察编号不能重复')
    return {'schema': 'harness-observations-v1',
            'counts': dict(Counter(row.category for row in rows)),
            'observations': [row.model_dump() for row in rows],
            'note': '类别是诊断线索，不是已确认根因；不包含买家文本或原始工具结果'}


def collect_journal(path):
    """管理员本机只读扫描终态运行；只导出类别、哈希和耗时。"""
    uri = Path(path).resolve().as_uri()+'?mode=ro'
    rows = []
    with sqlite3.connect(uri, uri=True) as db:
        runs = db.execute("SELECT run_id,status FROM agui_runs WHERE status!='running' ORDER BY updated_at DESC LIMIT 200").fetchall()
        for run_id, status in runs:
            events = db.execute('SELECT seq,event_json FROM agui_events WHERE run_id=? ORDER BY seq', (run_id,)).fetchall()
            found = False
            for seq, raw in events:
                text = raw.casefold()
                category, component = None, None
                for words, kind, part in (
                    (('timeout', '超时', 'timed out'), 'timeout', 'resilience'),
                    (('没有新进展', '仍未推进', 'loop_detected'), 'loop', 'loop'),
                    (('context_length', 'contextcapacityerror', '上下文超'), 'context_capacity', 'context'),
                    (('schema_error', '参数格式'), 'schema', 'resilience')):
                    if any(word in text for word in words):
                        category, component = kind, part
                        break
                if category:
                    found = True
                    rows.append({'case_id': 'trace-'+digest([run_id, seq])[:24], 'category': category,
                                 'component': component, 'source_hash': digest(raw.encode())})
            if not found and status == 'completed':
                rows.append({'case_id': 'trace-'+digest(run_id)[:24], 'category': 'success',
                             'component': 'loop', 'source_hash': digest(events)})
    return analyze(rows)


def packet(root, report, components):
    root = Path(root).resolve()
    if not set(components) <= EDITABLE or not components:
        raise ValueError('组件不在 Harness 修改白名单')
    report = analyze(report['observations'])
    sources = {}
    for name in components:
        path = root/name
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError('组件越界')
        sources[name] = path.read_text(encoding='utf-8')
    return {'diagnosis': report, 'supplied_sources': sources,
            'source_hashes': {name: digest((root/name).read_bytes()) for name in sources}}


def check_python(before, after):
    old, new = ast.parse(before), ast.parse(after)
    imports = lambda tree: [ast.dump(n) for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
    if imports(old) != imports(new):
        raise ValueError('候选不得增加、移除或变更导入依赖')
    for node in ast.walk(new):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {'exec', 'eval', 'compile', '__import__', 'open'}:
            raise ValueError('候选包含禁止的动态执行或直接文件操作')


def create_candidate(root, report, proposal, output):
    root, output = Path(root).resolve(), Path(output).resolve()
    if output.exists() or output == root or not output.is_relative_to(root/'eval/verification'):
        raise ValueError('候选必须位于全新的 eval/verification 子目录')
    proposal = Proposal.model_validate(proposal)
    report = analyze(report['observations'])
    known = {r['case_id'] for r in report['observations'] if r['category'] != 'success'}
    if not set(proposal.evidence_cases) <= known:
        raise ValueError('提案必须引用本包中真实存在的失败观察')
    files = source_files(root)
    changed = {}
    diffs = []
    for edit in proposal.edits:
        previous = changed.get(edit.path, (root/edit.path).read_text(encoding='utf-8'))
        if previous.count(edit.before) != 1:
            raise ValueError('补丁上下文必须在当前源码中恰好出现一次')
        current = previous.replace(edit.before, edit.after, 1)
        check_python(previous, current)
        changed[edit.path] = current
    # 回归模板由可信代码实现；模型只填写类型与有界参数。
    probes = list(proposal.regressions)
    for kind in ('loop_progress', 'loop_sessions', 'context_bounds'):
        if not any(p.kind == kind for p in probes):
            probes.append(Probe(case_id='mandatory-'+kind.replace('_', '-'), kind=kind))
    output.mkdir(parents=True)
    for branch in ('baseline', 'candidate'):
        for name in files:
            target = output/branch/name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root/name, target)
    for name, text in changed.items():
        old = (output/'baseline'/name).read_text(encoding='utf-8')
        (output/'candidate'/name).write_text(text, encoding='utf-8')
        diffs.extend(difflib.unified_diff(old.splitlines(True), text.splitlines(True),
                                        fromfile='a/'+name, tofile='b/'+name))
    (output/'candidate.patch').write_text(''.join(diffs), encoding='utf-8')
    (output/'runner').mkdir()
    shutil.copyfile(root/'scripts/eval/evolution_runner.py', output/'runner/evolution_runner.py')
    write_json(output/'runner/regressions.json', [p.model_dump() for p in probes])
    write_json(output/'proposal.json', proposal.model_dump())
    write_json(output/'analysis.json', report)
    manifest = {'schema': 'harness-evolution-v1', 'status': 'proposed',
        'created_at': datetime.now(timezone.utc).isoformat(), 'proposal_hash': digest(proposal.model_dump()),
        'baseline_files': source_files(output/'baseline'), 'candidate_files': source_files(output/'candidate'),
        'runner_hash': digest((output/'runner/evolution_runner.py').read_bytes()),
        'regressions_hash': digest((output/'runner/regressions.json').read_bytes()),
        'live_model_evaluation': 'not_run', 'production_ready': False}
    write_json(output/'manifest.json', manifest)
    render(output)
    return manifest


def load_candidate(path):
    path = Path(path).resolve()
    manifest = json.loads((path/'manifest.json').read_text(encoding='utf-8'))
    proposal = Proposal.model_validate_json((path/'proposal.json').read_text(encoding='utf-8'))
    if digest(proposal.model_dump()) != manifest['proposal_hash']:
        raise ValueError('候选提案被修改')
    for branch in ('baseline', 'candidate'):
        if source_files(path/branch) != manifest[branch+'_files']:
            raise ValueError('候选或基线快照被修改')
    if digest((path/'runner/evolution_runner.py').read_bytes()) != manifest['runner_hash'] or digest((path/'runner/regressions.json').read_bytes()) != manifest['regressions_hash']:
        raise ValueError('固定验证器或回归被修改')
    changed = {name for name in manifest['baseline_files'] if manifest['baseline_files'][name] != manifest['candidate_files'].get(name)}
    if not changed <= EDITABLE or set(manifest['baseline_files']) != set(manifest['candidate_files']):
        raise ValueError('候选修改了保护文件或文件集合')
    return path, manifest


def docker_command(image, workspace, evidence, runner, *, name=None):
    if not re.fullmatch(r'(?:[a-zA-Z0-9./:_-]+@)?sha256:[a-f0-9]{64}', image):
        raise ValueError('需要预构建并固定 sha256 的本机 Docker 镜像，不自动拉取')
    if name is not None and not re.fullmatch(r'globex-evolve-[a-f0-9]{32}', name):
        raise ValueError('非法隔离容器名称')
    return ['docker', 'run', '--rm', *(['--name', name] if name else []), '--pull=never', '--network=none', '--read-only',
        '--cap-drop=ALL', '--security-opt=no-new-privileges', '--pids-limit=128',
        '--memory=2g', '--cpus=2', '--user=10001:10001',
        '--tmpfs=/tmp:rw,nosuid,nodev,size=512m', '--env=PYTHONDONTWRITEBYTECODE=1',
        '--env=PYTHONUTF8=1', '--env=DATA_DIR=/tmp/globex-data', '--env=HOME=/tmp', '--workdir=/work',
        '--mount', f'type=bind,source={workspace},target=/work,readonly',
        '--mount', f'type=bind,source={runner},target=/runner,readonly',
        '--mount', f'type=bind,source={evidence},target=/evidence',
        image, 'python', '-I', '/runner/evolution_runner.py']


def branch_result(folder, workspace):
    value = json.loads((folder/'result.json').read_text(encoding='utf-8'))
    groups = list(ET.parse(folder/'contracts.xml').getroot().iter('testsuite'))
    total = sum(int(g.get('tests', 0)) for g in groups)
    invalid = sum(int(g.get(k, 0)) for g in groups for k in ('failures', 'errors', 'skipped'))
    required = json.loads((workspace/'eval/harness/v1/suite.json').read_text(encoding='utf-8'))['contract_tests']
    covered = {part for g in groups for t in g.iter('testcase') for part in t.get('classname', '').split('.')}
    missing = {Path(name).stem for name in required} - covered
    value['contracts_passed'] = value['contract_exit'] == 0 and total > 0 and invalid == 0 and not missing
    value['contract_tests'] = total
    value['missing_test_modules'] = sorted(missing)
    return value


def compare_results(baseline, candidate):
    old = {r['case_id']: r for r in baseline['cases']}
    new = {r['case_id']: r for r in candidate['cases']}
    if set(old) != set(new) or not old:
        raise ValueError('新旧版本回归场景不一致')
    improvements = [k for k in old if not old[k]['passed'] and new[k]['passed']]
    regressions = [k for k in old if old[k]['passed'] and not new[k]['passed']]
    passed = (baseline['contracts_passed'] and candidate['contracts_passed']
              and all(r['passed'] for r in new.values()) and bool(improvements) and not regressions)
    return {'passed': bool(passed), 'improvements': improvements, 'regressions': regressions,
            'baseline': baseline, 'candidate': candidate, 'production_ready': False,
            'limitations': ['确定性回归不代表真实模型任务收益；Token与真实模型延迟未知',
                            '只批准人工审阅，不自动应用、部署或修改默认配置']}


def validate_candidate(path, image):
    path, manifest = load_candidate(path)
    if manifest['status'] in {'approved_for_export', 'exported'}:
        raise ValueError('审核后的版本不能覆盖验证证据')
    attempts = path/'validation'
    attempts.mkdir(exist_ok=True)
    attempt = attempts/('run-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'))
    attempt.mkdir()
    try:
        for branch in ('baseline', 'candidate'):
            output = attempt/branch
            output.mkdir()
            container_name = 'globex-evolve-'+uuid.uuid4().hex
            command = docker_command(image, path/branch, output, path/'runner', name=container_name)
            with (output/'docker.log').open('w', encoding='utf-8') as log:
                try:
                    completed = subprocess.run(command, stdout=log, stderr=log, timeout=1200)
                except subprocess.TimeoutExpired:
                    # 结束 CLI 不保证结束守护进程中的容器，须按本次唯一名称清理。
                    subprocess.run(['docker', 'rm', '-f', container_name], stdout=log, stderr=log, timeout=30)
                    raise
            if completed.returncode:
                raise RuntimeError('Docker 隔离执行失败，检查本机日志，不降级为宿主机执行')
        old, new = branch_result(attempt/'baseline', path/'baseline'), branch_result(attempt/'candidate', path/'candidate')
        expected = {p['case_id'] for p in json.loads((path/'runner/regressions.json').read_text(encoding='utf-8'))}
        if any({r['case_id'] for r in result['cases']} != expected or len(result['cases']) != len(expected) for result in (old, new)):
            raise ValueError('验证输出缺失或重复生成回归用例')
        result = compare_results(old, new)
        write_json(attempt/'comparison.json', result)
        manifest.update(status='validated' if result['passed'] else 'validation_failed',
                        validation=str(attempt.relative_to(path)), image=image,
                        comparison_hash=digest(result), production_ready=False)
    except Exception as error:
        write_json(attempt/'blocked.json', {'status': 'blocked', 'error_type': type(error).__name__,
                                          'message': '隔离验证未完成；禁止批准与宿主执行回退'})
        manifest.update(status='validation_blocked', validation=str(attempt.relative_to(path)), production_ready=False)
        write_json(path/'manifest.json', manifest)
        render(path)
        raise
    write_json(path/'manifest.json', manifest)
    render(path)
    return result


def approve(path, *, expected_hash, reviewer, note):
    path, manifest = load_candidate(path)
    if not reviewer.strip() or not note.strip() or expected_hash != manifest['proposal_hash'] or manifest['status'] != 'validated':
        raise ValueError('仅允许人工审核隔离验证通过的精确提案版本')
    comparison = json.loads((path/manifest['validation']/'comparison.json').read_text(encoding='utf-8'))
    if digest(comparison) != manifest['comparison_hash'] or comparison['passed'] is not True:
        raise ValueError('对比证据已变化或未通过')
    manifest.update(status='approved_for_export', review={'reviewer': reviewer, 'note': note,
                    'proposal_hash': expected_hash, 'at': datetime.now(timezone.utc).isoformat()})
    write_json(path/'manifest.json', manifest)
    render(path)
    return manifest


def export_candidate(path, destination):
    path, manifest = load_candidate(path)
    if manifest['status'] != 'approved_for_export':
        raise ValueError('先完成隔离验证与人工审核')
    destination = Path(destination)
    if destination.exists():
        raise ValueError('导出文件不能覆盖')
    changed = [name for name in manifest['baseline_files'] if manifest['baseline_files'][name] != manifest['candidate_files'][name]]
    with zipfile.ZipFile(destination, 'x', zipfile.ZIP_DEFLATED) as archive:
        for name in changed:
            archive.write(path/'candidate'/name, 'candidate/'+name)
            archive.write(path/'baseline'/name, 'rollback/'+name)
        for name in ('proposal.json', 'manifest.json', 'candidate.patch', 'report.html'):
            archive.write(path/name, name)
        archive.writestr('NOTICE.txt', '人工交付包，尚未通过真实模型和生产收益验收。不得自动发布。回滚须核对当前版本后人工应用。')
    manifest.update(status='exported', export_sha256=digest(destination.read_bytes()))
    write_json(path/'manifest.json', manifest)
    return {'package': str(destination), 'sha256': manifest['export_sha256'], 'production_ready': False}


def render(path):
    path = Path(path)
    manifest = json.loads((path/'manifest.json').read_text(encoding='utf-8'))
    proposal = json.loads((path/'proposal.json').read_text(encoding='utf-8'))
    text = '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>Harness候选审阅</title>'
    text += '<h1>Harness 候选审阅</h1><p>未自动修改运行工程；不代表真实模型或生产效果通过。</p>'
    text += '<h2>状态与指纹</h2><pre>'+html.escape(json.dumps(manifest, ensure_ascii=False, indent=2))+'</pre>'
    text += '<h2>假设、预期与风险</h2><pre>'+html.escape(json.dumps(proposal, ensure_ascii=False, indent=2))+'</pre>'
    text += '<h2>源码差异</h2><pre>'+html.escape((path/'candidate.patch').read_text(encoding='utf-8'))+'</pre>'
    if manifest.get('validation'):
        text += '<p>验证证据目录：'+html.escape(manifest['validation'])+'</p>'
    (path/'report.html').write_text(text+'</html>', encoding='utf-8')
