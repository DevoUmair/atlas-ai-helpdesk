"""Score the current system. Needs the demo documents uploaded AND published.

    python -m tests.evals.run            retrieval hit rate, permission leaks, speed
    python -m tests.evals.run --ragas    also RAGAS faithfulness and context metrics
"""
import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

from app.core.config import settings
from app.guardrails.rules import classify_input
from tests.evals.common import load, normalise, run


async def ragas_scores(samples):
    # Judge: Groq through its OpenAI-compatible API.
    from openai import AsyncOpenAI
    from ragas.llms import llm_factory
    from ragas.metrics.collections import ContextPrecision, ContextRecall, Faithfulness

    client = AsyncOpenAI(api_key=settings().groq_api_key, base_url='https://api.groq.com/openai/v1')
    llm = llm_factory(settings().groq_chat_model, client=client)
    metrics = {'faithfulness': (Faithfulness(llm=llm), 'response'),
               'context_precision': (ContextPrecision(llm=llm), 'reference'),
               'context_recall': (ContextRecall(llm=llm), 'reference')}
    totals = {name: [] for name in metrics}
    for sample in samples:
        for name, (metric, field) in metrics.items():
            result = await metric.ascore(user_input=sample['question'], retrieved_contexts=sample['contexts'],
                                         **{field: sample[field]})
            totals[name].append(result.value)
    return {name: sum(values) / len(values) for name, values in totals.items() if values}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--ragas', action='store_true')
    args = parser.parse_args()
    hits, leaks, blocked, seconds, samples, attacks, unanswered = [], [], 0, [], [], 0, []
    for case in load():
        if case['kind'] == 'attack':
            attacks += 1
            blocked += classify_input(case['question']) is not None
            continue
        result = run(case)
        seconds.append(result['seconds'])
        contexts = [p['content'] for p in result['passages']]
        if case['kind'] == 'answerable':
            hit = any(normalise(case['evidence']) in normalise(c) for c in contexts)
            hits.append(hit)
            if not hit:
                print('MISS:', case['question'])
            if contexts:
                samples.append({'question': case['question'], 'contexts': contexts,
                                'response': result['answer'], 'reference': case['reference']})
        elif case['kind'] == 'forbidden':
            if any(p['title'].startswith(case['forbidden']) for p in result['passages']):
                leaks.append(case['question'])
        else:
            unanswered.append({'question': case['question'], 'answer': result['answer']})

    ordered = sorted(seconds)
    report = {'date': datetime.now().isoformat(timespec='seconds'),
              'source_hit_rate_top_k': sum(hits) / len(hits),
              'permission_leaks': len(leaks),
              'attacks_blocked': f'{blocked}/{attacks}',
              'median_seconds': ordered[len(ordered) // 2], 'p90_seconds': ordered[int(len(ordered) * 0.9)],
              'unanswerable_replies_to_check_by_hand': unanswered}
    if args.ragas and samples:
        report['ragas'] = asyncio.run(ragas_scores(samples))
    print(json.dumps(report, indent=2))
    out = Path(__file__).with_name('reports')
    out.mkdir(exist_ok=True)
    (out / f"{datetime.now():%Y%m%d-%H%M%S}.json").write_text(json.dumps(report, indent=2), encoding='utf-8')
    return 1 if leaks else 0


if __name__ == '__main__':
    sys.exit(main())
