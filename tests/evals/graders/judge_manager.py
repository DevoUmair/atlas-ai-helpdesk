"""The judge model: a different model from the one that answers, so no model marks its own work.

First choice is another Gemini model (EVAL_JUDGE_MODEL), then the app's other providers.
"""
import os
import time

import litellm

from app.core.config import settings
from app.rag import gateway

GEMINI_MODEL = os.getenv('EVAL_JUDGE_MODEL', 'gemini-3.1-flash-lite')
BACKUPS = ('groq', 'openrouter')
MAX_TOKENS = 8000  # models that reason spend much of this before the verdict


class Judge:
    def __init__(self):
        s = settings()
        available = [m['model_name'] for m in gateway.router().get_model_list()]
        self.providers = [name for name in BACKUPS if name in available]
        if s.google_api_key and GEMINI_MODEL != s.gemini_chat_model:
            self.providers.insert(0, GEMINI_MODEL)
        if not self.providers:
            raise RuntimeError('No judge model is configured')
        self.trace = None  # set for each case, to count judge calls

    def describe(self):
        return ' then '.join(self.providers)

    def _complete(self, name, messages):
        if name == GEMINI_MODEL:
            return litellm.completion(model=f'gemini/{name}', api_key=settings().google_api_key,
                                      messages=messages, max_tokens=MAX_TOKENS, timeout=90, num_retries=2)
        return gateway.router().completion(model=name, messages=messages, max_tokens=MAX_TOKENS)

    def ask(self, prompt):
        error = None
        for name in self.providers:
            started = time.monotonic()
            try:
                response = self._complete(name, [{'role': 'user', 'content': prompt}])
                content = response.choices[0].message.content
                if not content:
                    raise RuntimeError('empty reply')
            except Exception as exc:
                self.trace.model_call(provider=name, error=str(exc)[:200])
                error = exc
                continue
            self.trace.model_call(**gateway.usage_of(name, response, time.monotonic() - started))
            return content
        raise RuntimeError(f'No judge model is available: {str(error)[:200]}')
