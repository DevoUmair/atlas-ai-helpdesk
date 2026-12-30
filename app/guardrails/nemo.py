"""NeMo Guardrails self-check rails (input, output and uploaded documents).

Its model calls go through the LLM gateway, so they follow the same provider order
as chat. Runs when NEMO_ENABLED is true. If it is on but cannot
run, Unavailable is raised so callers fail closed without blaming the user.
"""
import asyncio
import logging
import threading
from functools import lru_cache
from pathlib import Path

from app.core.config import settings
from app.rag import gateway

log = logging.getLogger(__name__)
CONFIG_DIR = Path(__file__).resolve().parent / 'config'
_loop_lock = threading.Lock()


class Unavailable(RuntimeError):
    pass


def enabled() -> bool:
    return settings().nemo_enabled


class GatewayModel:
    """The model NeMo calls: a thin adapter over the LLM gateway."""
    model_name = 'atlas-gateway'
    provider_name = 'litellm'
    provider_url = None

    async def generate_async(self, prompt, *, stop=None, **kwargs):
        from nemoguardrails.types import LLMResponse
        if not isinstance(prompt, str):
            prompt = '\n\n'.join(message.content or '' for message in prompt)
        return LLMResponse(content=await asyncio.to_thread(gateway.chat, '', prompt))

    async def stream_async(self, prompt, *, stop=None, **kwargs):
        raise NotImplementedError('Safety checks are not streamed')
        yield


@lru_cache(maxsize=1)
def _loop():
    # One background event loop, so the model client is never shared across loops.
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True, name='nemo-rails').start()
    return loop


@lru_cache(maxsize=2)
def _rails(name):
    from nemoguardrails import LLMRails, RailsConfig
    return LLMRails(RailsConfig.from_path(str(CONFIG_DIR / name)), llm=GatewayModel())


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
        return future.result(timeout=90).status != RailStatus.BLOCKED
    except Exception as exc:
        log.exception('NeMo Guardrails check failed')
        raise Unavailable('Safety check is unavailable') from exc
