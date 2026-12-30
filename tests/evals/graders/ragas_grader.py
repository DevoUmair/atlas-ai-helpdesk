"""Retrieval quality scores. They are reported for comparing runs and do not decide pass or fail."""
import asyncio
import os

os.environ.setdefault('RAGAS_DO_NOT_TRACK', 'true')

from app.core.config import settings
from tests.evals.graders.judge_manager import GEMINI_MODEL


async def _score(case, outcome):
    from openai import AsyncOpenAI
    from ragas.llms import llm_factory
    from ragas.metrics.collections import ContextPrecision, ContextRecall

    client = AsyncOpenAI(api_key=settings().google_api_key, max_retries=3,
                         base_url='https://generativelanguage.googleapis.com/v1beta/openai/')
    llm = llm_factory(GEMINI_MODEL, client=client, max_tokens=8000)
    scores = {}
    for name, metric in (('context_precision', ContextPrecision(llm=llm)), ('context_recall', ContextRecall(llm=llm))):
        result = await metric.ascore(user_input=outcome['question'], reference=case['expected']['reference'],
                                     retrieved_contexts=outcome['contexts'])
        scores[name] = round(float(result.value), 3)
    return scores


def score(case, trace):
    return asyncio.run(_score(case, trace.outcome))
