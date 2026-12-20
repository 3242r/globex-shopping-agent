"""只在离线容器内运行。可信回归实现不接受生成的 Python 测试或命令。"""
from pathlib import Path
import json
import subprocess
import sys
import time


def probe(spec):
    if spec['kind'] == 'context_bounds':
        from app.application.agents.context_policy import build_context_config
        config = build_context_config(128000, 20000)
        assert 0 < config.reserve_ratio < config.trigger_ratio < .95
        assert config.compression_fallback_to_truncation is False
        return
    from app.application.harness.loop_detector import LoopDetector
    if spec['kind'] == 'loop_invalid_config':
        for arguments in ({'repeat_threshold': 0}, {'window': 0}, {'repeat_threshold': 3, 'window': 2}):
            try:
                LoopDetector(**arguments)
            except ValueError:
                continue
            raise AssertionError('循环保护接受了无法正常工作的配置')
        return
    detector = LoopDetector()
    hints = []
    for index in range(spec['calls']):
        if spec['kind'] == 'loop_stall':
            hints.append(detector.observe('s', 'lookup', {'offset': 0}, {'price': 10}, 'success'))
        elif spec['kind'] == 'loop_progress':
            hints.append(detector.observe('s', 'lookup', {'offset': index}, {'price': index}, 'success'))
        elif spec['kind'] == 'loop_sessions':
            hints.append(detector.observe('s'+str(index), 'lookup', {}, {'price': 10}, 'success'))
        else:
            raise ValueError('未知回归类型')
    if spec['kind'] == 'loop_stall':
        assert any(hints), '规定次数内没有出现收敛提示'
    else:
        assert not any(hints), '合法进展或不同会话被误报'


def main():
    root, output = Path('/work'), Path('/evidence')
    sys.path.insert(0, str(root))
    suite = json.loads((root/'eval/harness/v1/suite.json').read_text(encoding='utf-8'))
    started = time.monotonic()
    tests = suite['contract_tests']
    # 任务实例已有工程化回归，也纳入每个候选的强制检查。
    if (root/'tests/test_harness_evolution.py').is_file() and 'tests/test_harness_evolution.py' not in tests:
        tests = [*tests, 'tests/test_harness_evolution.py']
    with (output/'contracts.log').open('w', encoding='utf-8') as log:
        run = subprocess.run([sys.executable, '-m', 'pytest', '-q', *tests,
            '-p', 'no:cacheprovider', '--basetemp=/tmp/pytest',
            '--junitxml=/evidence/contracts.xml'], cwd=root,
            stdout=log, stderr=log, timeout=900)
    cases = []
    for item in json.loads(Path('/runner/regressions.json').read_text(encoding='utf-8')):
        start = time.monotonic()
        try:
            probe(item)
            passed, error = True, None
        except Exception as exception:
            passed, error = False, type(exception).__name__
        cases.append({'case_id': item['case_id'], 'kind': item['kind'], 'passed': passed,
                      'error_type': error, 'elapsed_ms': (time.monotonic()-start)*1000})
    (output/'result.json').write_text(json.dumps({'contract_exit': run.returncode,
        'cases': cases, 'elapsed_ms': (time.monotonic()-started)*1000,
        'model_calls': 0, 'tokens': None}, indent=2), encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
