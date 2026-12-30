"""One trace per test case: ordered steps, model calls and totals."""
import time


class Trace:
    def __init__(self, case):
        self.case = case
        self.steps = []
        self.model_calls = []
        self.outcome = {}
        self.phase = 'app'  # 'app' or 'judge', so their costs are reported apart
        self._started = time.monotonic()

    def add(self, kind, **data):
        self.steps.append({'step': kind, 'at_ms': round((time.monotonic() - self._started) * 1000), **data})

    def model_call(self, **data):
        self.model_calls.append({'phase': self.phase, **data})

    def of(self, kind):
        return [s for s in self.steps if s['step'] == kind]

    def totals(self, phase):
        calls = [c for c in self.model_calls if c['phase'] == phase]
        return {'calls': len(calls), 'failed_calls': sum(1 for c in calls if c.get('error')),
                'tokens_in': sum(c.get('tokens_in') or 0 for c in calls),
                'tokens_out': sum(c.get('tokens_out') or 0 for c in calls),
                'cost_usd': round(sum(c.get('cost_usd') or 0 for c in calls), 6)}

    def as_dict(self):
        return {'case': self.case, 'steps': self.steps, 'model_calls': self.model_calls, 'outcome': self.outcome,
                'totals': {'app': self.totals('app'), 'judge': self.totals('judge')}}
