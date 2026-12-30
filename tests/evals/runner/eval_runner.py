"""The Eval Engine: load cases, run each through the app, save a trace, grade it, report.

    python -m tests.evals.runner.eval_runner                  code checks and DeepEval
    python -m tests.evals.runner.eval_runner --mode code      code checks only, no judge
    python -m tests.evals.runner.eval_runner --mode full      also RAGAS retrieval scores
    python -m tests.evals.runner.eval_runner --case TOOL_001

Needs the seeded demo users and the published documents in tests/data. Nothing is written
to the application's data. Exit code: 0 pass, 1 fail, 2 could not be evaluated.
"""
import argparse
import hashlib
import json
import logging
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

os.environ['RIUS_DISABLED'] = 'true'

from app.core.config import settings
from app.rag import gateway
from tests.evals.graders import deterministic
from tests.evals.reporting import report_generator
from tests.evals.runner.graph_executor import execute
from tests.evals.runner.test_context import instrumented, test_user
from tests.evals.tracing.trace_collector import Trace
from tests.evals.tracing.trace_storage import save

DATASETS = Path(__file__).resolve().parents[1] / 'datasets'


def load_cases():
    return [json.loads(line) for path in sorted(DATASETS.glob('*.jsonl'))
            for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def versions(judge):
    s = settings()
    data = b''.join(p.read_bytes() for p in sorted(DATASETS.glob('*.jsonl')))
    commit = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True).stdout.strip()
    changed = subprocess.run(['git', 'status', '--porcelain'], capture_output=True, text=True).stdout.strip()
    return {'dataset': hashlib.sha256(data).hexdigest()[:12], 'commit': commit, 'uncommitted_changes': bool(changed),
            'models': [m['litellm_params']['model'] for m in gateway.router().get_model_list()],
            'judge': judge.describe() if judge else None,
            'retrieval': {'top_k': s.retrieval_top_k, 'candidates': s.retrieval_candidates, 'rerank': s.rerank_enabled,
                          'rerank_min_score': s.rerank_min_score, 'grading': s.grading_enabled,
                          'grounding': s.grounding_enabled}}


def run_case(case, mode, judge, run_id):
    trace, grades, extra, error = Trace(case), [], {}, None
    try:
        user = test_user(case['user'])
        with instrumented(trace):
            execute(case, user, trace)
        grades = deterministic.grade(case, trace)
        # The judge only sees document answers, and only when the code checks passed.
        if mode != 'code' and case['expected'].get('judge') and all(g['passed'] for g in grades):
            from tests.evals.graders import deepeval_grader
            trace.phase, judge.trace = 'judge', trace
            grades += deepeval_grader.grade(trace, judge)
            if mode == 'full':
                from tests.evals.graders import ragas_grader
                extra['ragas'] = ragas_grader.score(case, trace)
    except Exception as exc:  # infrastructure, not a wrong answer
        error = f'{type(exc).__name__}: {str(exc)[:300]}'
        trace.add('error', text=error)
    failed = any(not g['passed'] for g in grades)
    result = 'FAIL' if failed else 'ERROR' if error else 'PASS'
    record = trace.as_dict()
    save(run_id, case['id'], {**record, 'grades': grades, 'result': result, **extra})
    return {'id': case['id'], 'type': case['type'], 'result': result, 'grades': grades, 'error': error,
            'seconds': trace.outcome.get('seconds'), 'totals': record['totals'], **extra}


def main():
    parser = argparse.ArgumentParser(description='Atlas evaluations')
    parser.add_argument('--mode', choices=('code', 'release', 'full'), default='release')
    parser.add_argument('--case', action='append', help='run only this case id (repeatable)')
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)  # the traces hold the detail
    cases = [c for c in load_cases() if not args.case or c['id'] in args.case]
    if not cases:
        raise SystemExit('No matching cases')
    judge = None
    if args.mode != 'code':
        from tests.evals.graders.judge_manager import Judge
        judge = Judge()
    run_id = f'{datetime.now():%Y%m%d-%H%M%S}'
    results = []
    for case in cases:
        results.append(run_case(case, args.mode, judge, run_id))
        print(case['id'], results[-1]['result'], flush=True)
    report = report_generator.build(run_id, args.mode, versions(judge), results)
    path = save(run_id, run_id, report, folder='reports')
    report_generator.show(report)
    print(f'\nReport: {path}')
    return {'PASS': 0, 'FAIL': 1, 'ERROR': 2}[report['decision']]


if __name__ == '__main__':
    sys.exit(main())
