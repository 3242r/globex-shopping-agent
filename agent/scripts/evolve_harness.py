"""Harness 候选改进 CLI。生成、隔离验证、人工审核、导出；不修改运行工程。"""
import argparse
import asyncio
import json
from pathlib import Path

from app.domain.harness_evolution import EDITABLE
from app.infrastructure.harness_evolution import (
    analyze, approve, collect_journal, create_candidate, digest, export_candidate,
    packet, validate_candidate, write_json,
)

ROOT = Path(__file__).resolve().parents[1]


async def model_proposal(data, ledger):
    from dataclasses import replace
    from app.infrastructure.settings import load_settings
    from app.infrastructure.llm import create_chat_model
    from app.infrastructure.harness_evolver import HarnessEvolver
    settings = replace(load_settings(), llm_fallback_model='', llm_max_retries=0)
    model = create_chat_model(settings, stream=False)
    evolver = HarnessEvolver(model)
    status = 'failed'
    try:
        try:
            result = await asyncio.wait_for(evolver.propose(data), timeout=120)
            if not {edit.path for edit in result.edits} <= set(data['supplied_sources']):
                raise ValueError('模型修改了未提供的组件')
            status = 'completed'
            return result.model_dump(), evolver.last_usage
        except Exception:
            # 不丢弃失败模型调用的用量；不保存原始上游异常。
            raise
    finally:
        write_json(ledger, {'status': status, 'model': settings.llm_model,
                           'input_sha256': digest(data), 'usage': evolver.last_usage,
                           'note': '用量缺失保持未知，不当作零；不保存买家原文或上游异常正文'})
        await model.client.close()


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    collect = sub.add_parser('collect')
    collect.add_argument('--journal', type=Path, required=True)
    collect.add_argument('--output', type=Path, required=True)
    analysis = sub.add_parser('analyze')
    analysis.add_argument('--observations', type=Path, required=True)
    analysis.add_argument('--output', type=Path, required=True)
    for name in ('prepare', 'propose'):
        action = sub.add_parser(name)
        action.add_argument('--analysis', type=Path, required=True)
        action.add_argument('--output', type=Path, required=True)
        if name == 'prepare':
            action.add_argument('--proposal', type=Path, required=True)
        else:
            action.add_argument('--component', choices=sorted(EDITABLE), action='append', required=True)
            action.add_argument('--allow-external-model', action='store_true',
                help='明确允许将归一化观察与所选组件源码发往已配置模型服务；不发送买家原文')
    validation = sub.add_parser('validate')
    validation.add_argument('--candidate', type=Path, required=True)
    validation.add_argument('--image', required=True)
    review = sub.add_parser('approve')
    review.add_argument('--candidate', type=Path, required=True)
    review.add_argument('--expected-hash', required=True)
    review.add_argument('--reviewer', required=True)
    review.add_argument('--note', required=True)
    export = sub.add_parser('export')
    export.add_argument('--candidate', type=Path, required=True)
    export.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.action in {'collect', 'analyze'}:
            if args.output.exists():
                raise ValueError('诊断输出不能覆盖原证据')
            result = collect_journal(args.journal) if args.action == 'collect' else analyze(read_json(args.observations))
            args.output.parent.mkdir(parents=True, exist_ok=True)
            write_json(args.output, result)
        elif args.action in {'prepare', 'propose'}:
            analysis = read_json(args.analysis)
            if args.action == 'prepare':
                proposal, usage = read_json(args.proposal), []
            else:
                if not args.allow_external_model:
                    raise ValueError('提案将发送诊断和组件源码到配置的模型服务，必须显式允许')
                destination = args.output.resolve()
                if destination.exists() or not destination.is_relative_to(ROOT/'eval/verification'):
                    raise ValueError('提案输出必须是全新的 eval/verification 子目录')
                data = packet(ROOT, analysis, args.component)
                destination.parent.mkdir(parents=True, exist_ok=True)
                from datetime import datetime, timezone
                stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
                ledger = destination.parent/(destination.name+'-model-attempt-'+stamp+'.json')
                proposal, usage = asyncio.run(model_proposal(data, ledger))
                if any(digest((ROOT/name).read_bytes()) != value for name, value in data['source_hashes'].items()):
                    raise ValueError('模型生成期间源码发生变化，拒绝使用过期提案')
            result = create_candidate(ROOT, analysis, proposal, args.output)
            write_json(args.output/'model-usage.json', usage)
        elif args.action == 'validate':
            result = validate_candidate(args.candidate, args.image)
            if not result['passed']:
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 2
        elif args.action == 'approve':
            result = approve(args.candidate, expected_hash=args.expected_hash,
                             reviewer=args.reviewer, note=args.note)
        else:
            result = export_candidate(args.candidate, args.output)
        printable = ({k: v for k, v in result.items() if k not in {'baseline_files', 'candidate_files'}}
                     if isinstance(result, dict) else result)
        print(json.dumps(printable, ensure_ascii=False, indent=2))
        return 0
    except Exception as error:
        # 模型错误正文可能携带上游信息，只输出错误类别和本地引导。
        print(json.dumps({'status': 'failed', 'error_type': type(error).__name__,
                          'message': str(error) if isinstance(error, ValueError) else '操作未完成，请查看本地证据；禁止自动发布'}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
