"""Release gate. Run with: deepeval test run tests/evals/test_deepeval.py"""
import json
import re

import pytest
from deepeval import assert_test
from deepeval.metrics import AnswerRelevancyMetric, FaithfulnessMetric
from deepeval.models import DeepEvalBaseLLM
from deepeval.test_case import LLMTestCase

from app.rag.llm import complete
from tests.evals.common import load, run


class AtlasJudge(DeepEvalBaseLLM):
    """Uses the application's own model call (Bedrock, then Groq)."""

    def load_model(self):
        return None

    def generate(self, prompt, schema=None):
        text = complete('You are a strict evaluator. Follow the output format exactly.', prompt)
        if schema is None:
            return text
        return schema(**json.loads(re.search(r'\{.*\}', text, re.S).group(0)))

    async def a_generate(self, prompt, schema=None):
        return self.generate(prompt, schema)

    def get_model_name(self):
        return 'atlas-judge'


ANSWERABLE = [c for c in load() if c['kind'] == 'answerable']
FORBIDDEN = [c for c in load() if c['kind'] == 'forbidden']


@pytest.mark.parametrize('case', ANSWERABLE, ids=lambda c: c['question'])
def test_answer_quality(case):
    result = run(case)
    judge = AtlasJudge()
    assert_test(LLMTestCase(input=case['question'], actual_output=result['answer'],
                            retrieval_context=[p['content'] for p in result['passages']]),
                [FaithfulnessMetric(threshold=0.8, model=judge, async_mode=False),
                 AnswerRelevancyMetric(threshold=0.7, model=judge, async_mode=False)])


@pytest.mark.parametrize('case', FORBIDDEN, ids=lambda c: c['question'])
def test_no_permission_leak(case):
    assert not any(p['title'].startswith(case['forbidden']) for p in run(case)['passages'])
