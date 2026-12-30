"""Shared helpers: run a question through real retrieval and answering."""
import json
import time
from pathlib import Path

from app.security.auth import Principal
from app.core.config import settings
from app.guardrails.pii import mask
from app.rag import checks
from app.guardrails.rules import safe_passages
from app.rag.llm import answer
from app.rag.retrieval import retrieve

DATASET = Path(__file__).with_name('dataset.jsonl')


def load():
    return [json.loads(line) for line in DATASET.read_text(encoding='utf-8').splitlines() if line.strip()]


def normalise(text):
    return ' '.join(text.split()).lower()


def run(case):
    user = Principal(subject='eval', email='eval@novacore.example', name='Evaluation', tenant=settings().tenant_id,
                     department=case['department'], roles=('employee',))
    started = time.monotonic()
    found = [{**p, 'content': mask(p['content'])} for p in safe_passages(retrieve(user, case['question']))]
    passages = checks.relevant(case['question'], found)
    evidence = '\n\n'.join(f'[{i + 1}] {p["title"]}: {p["content"]}' for i, p in enumerate(passages))
    text = answer(case['question'], evidence) if passages else 'I could not find supporting evidence.'
    return {'passages': passages, 'answer': text, 'seconds': time.monotonic() - started}
