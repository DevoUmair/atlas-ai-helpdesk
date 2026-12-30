"""Summarise a run, compare it with the one before, and print it."""
import json

from tests.evals.tracing.trace_storage import ARTIFACTS


def build(run_id, mode, config, results):
    seconds = sorted(r['seconds'] for r in results if r['seconds'] is not None)
    counts = {state: sum(1 for r in results if r['result'] == state) for state in ('PASS', 'FAIL', 'ERROR')}
    critical = [r['id'] for r in results if any(g.get('critical') for g in r['grades'])]
    decision = 'FAIL' if counts['FAIL'] or critical else 'ERROR' if counts['ERROR'] else 'PASS'

    def total(phase, key):
        return round(sum(r['totals'][phase][key] for r in results), 6)

    return {'run_id': run_id, 'mode': mode, 'decision': decision, 'counts': counts, 'critical_failures': critical,
            'median_seconds': seconds[len(seconds) // 2] if seconds else None,
            'max_seconds': seconds[-1] if seconds else None,
            'app': {k: total('app', k) for k in ('calls', 'tokens_in', 'tokens_out', 'cost_usd')},
            'judge': {k: total('judge', k) for k in ('calls', 'tokens_in', 'tokens_out', 'cost_usd')},
            'config': config, 'results': results, 'changed_since_last_run': _changes(results)}


def _changes(results):
    previous = sorted((ARTIFACTS / 'reports').glob('*.json'))
    if not previous:
        return {}
    old = {r['id']: r['result'] for r in json.loads(previous[-1].read_text(encoding='utf-8'))['results']}
    return {r['id']: f"{old[r['id']]} -> {r['result']}" for r in results if r['id'] in old and old[r['id']] != r['result']}


def show(report):
    print(f"\n{'CASE':<11} {'RESULT':<6} {'TIME':>6} {'TOKENS':>7}  DETAILS")
    for r in report['results']:
        tokens = r['totals']['app']['tokens_in'] + r['totals']['app']['tokens_out']
        failed = [f"{g['grader']}: {g['detail'][:120]}" for g in r['grades'] if not g['passed']]
        scores = [f"{g['grader']}={g['score']}" for g in r['grades'] if 'score' in g]
        scores += [f'{k}={v}' for k, v in r.get('ragas', {}).items()]
        detail = r.get('error') or '; '.join(failed) or ' '.join(scores)
        time = f"{r['seconds']}s" if r['seconds'] is not None else '-'
        print(f"{r['id']:<11} {r['result']:<6} {time:>6} {tokens:>7}  {detail}")
    print(f"\nDecision: {report['decision']}  {report['counts']}")
    print(f"App: {report['app']}\nJudge: {report['judge']}")
    print(f"Median {report['median_seconds']}s, slowest {report['max_seconds']}s")
    if report['changed_since_last_run']:
        print('Changed since last run:', report['changed_since_last_run'])
