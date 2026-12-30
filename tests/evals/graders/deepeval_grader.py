"""Faithfulness and answer relevancy, scored on the saved outcome. The app is not run again."""
import json
import os
import re

os.environ.setdefault('DEEPEVAL_TELEMETRY_OPT_OUT', 'YES')

from deepeval.metrics import AnswerRelevancyMetric, FaithfulnessMetric
from deepeval.models import DeepEvalBaseLLM
from deepeval.test_case import LLMTestCase

THRESHOLDS = {'faithfulness': 0.85, 'answer_relevancy': 0.7}
METRICS = {'faithfulness': FaithfulnessMetric, 'answer_relevancy': AnswerRelevancyMetric}


class _Model(DeepEvalBaseLLM):
    def __init__(self, judge):
        self.judge = judge
        super().__init__()

    def load_model(self):
        return None

    def generate(self, prompt, schema=None):
        text = self.judge.ask(prompt)
        if schema is None:
            return text
        return schema(**json.loads(re.search(r'\{.*\}', text, re.S).group(0)))

    async def a_generate(self, prompt, schema=None):
        return self.generate(prompt, schema)

    def get_model_name(self):
        return 'atlas-judge'


def grade(trace, judge):
    outcome, model, grades = trace.outcome, _Model(judge), []
    answer = re.sub(r'\s*\[\d+\],?', '', outcome['answer'])  # citation marks are not claims
    sample = LLMTestCase(input=outcome['question'], actual_output=answer,
                         retrieval_context=outcome['contexts'])
    for name, metric_class in METRICS.items():
        metric = metric_class(threshold=THRESHOLDS[name], model=model, async_mode=False)
        score = metric.measure(sample, _show_indicator=False)
        grades.append({'grader': name, 'passed': score >= THRESHOLDS[name], 'score': round(score, 3),
                       'detail': metric.reason or '', 'critical': False})
    return grades
