"""NeMo Guardrails self-check rails (input, output and uploaded documents).

Runs when NEMO_ENABLED is true and GROQ_API_KEY is set. If it is on but cannot
run, Unavailable is raised so callers fail closed without blaming the user.
"""
import asyncio
import logging
import os
import threading
from functools import lru_cache
from pathlib import Path

from app.core.config import settings

log = logging.getLogger(__name__)
CONFIG_DIR = Path(__file__).resolve().parent / 'config'
_loop_lock = threading.Lock()


class Unavailable(RuntimeError):
    pass


def enabled() -> bool:
    return bool(settings().nemo_enabled and settings().groq_api_key)


@lru_cache(maxsize=1)
def _loop():
    # One background event loop, so the model client is never shared across loops.
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True, name='nemo-rails').start()
    return loop


@lru_cache(maxsize=2)
def _rails(name):
    from nemoguardrails import LLMRails, RailsConfig
    os.environ.setdefault('GROQ_API_KEY', settings().groq_api_key)
    return LLMRails(RailsConfig.from_path(str(CONFIG_DIR / name)))


def allowed(text: str, kind: str, question: str = '') -> bool:
    """kind is 'input', 'output' or 'document'."""
    if not enabled():
        return True
    try:
        from nemoguardrails.rails.llm.options import RailStatus, RailType
        name, rail = ('document_rails', RailType.INPUT) if kind == 'document' else (
            'app_rails', RailType.OUTPUT if kind == 'output' else RailType.INPUT)
        messages = [{'role': 'user', 'content': text}]
        if kind == 'output':
            messages = [{'role': 'user', 'content': question}, {'role': 'assistant', 'content': text}]
        with _loop_lock:
            rails, loop = _rails(name), _loop()
        future = asyncio.run_coroutine_threadsafe(rails.check_async(messages, rail_types=[rail]), loop)
        return future.result(timeout=30).status != RailStatus.BLOCKED
    except Exception as exc:
        log.exception('NeMo Guardrails check failed')
        raise Unavailable('Safety check is unavailable') from exc
