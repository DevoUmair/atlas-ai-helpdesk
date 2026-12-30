"""LLM gateway: every chat model call goes through one LiteLLM router.

Providers are tried in this order: Google Gemini, OpenRouter, Groq, Amazon Bedrock.
A provider without a key is skipped. The next one takes over when a call fails or
returns nothing, and each call logs its model, tokens and cost.
"""
import logging
import os
import time
from functools import lru_cache

# Set before importing LiteLLM: no .env loading of its own, and no price list download.
os.environ.setdefault('LITELLM_MODE', 'PRODUCTION')
os.environ.setdefault('LITELLM_LOCAL_MODEL_COST_MAP', 'True')

import litellm
from litellm import Router

from app.core.config import settings

log = logging.getLogger(__name__)
litellm.telemetry = False
litellm.suppress_debug_info = True

LIMITS = {'max_tokens': 2000, 'timeout': 30}  # models that reason need room before the answer


def _gemini(s):
    if not s.google_api_key:
        return None
    # No temperature: Gemini 3 models are meant to run at their default.
    return {'model': f'gemini/{s.gemini_chat_model}', 'api_key': s.google_api_key,
            'reasoning_effort': 'minimal', **LIMITS}


def _openrouter(s):
    if not s.openrouter_api_key:
        return None
    return {'model': f'openrouter/{s.openrouter_chat_model}', 'api_key': s.openrouter_api_key,
            'temperature': 0.1, **LIMITS}


def _groq(s):
    if not s.groq_api_key:
        return None
    params = {'model': f'groq/{s.groq_chat_model}', 'api_key': s.groq_api_key, 'temperature': 0.1, **LIMITS}
    if 'gpt-oss' in s.groq_chat_model:
        params['reasoning_effort'] = 'low'
        params['allowed_openai_params'] = ['reasoning_effort']
    return params


def _bedrock(s):
    if bool(s.aws_access_key_id) != bool(s.aws_secret_access_key):
        raise ValueError('Set both AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY, or neither.')
    params = {'model': f'bedrock/converse/{s.bedrock_chat_model}', 'aws_region_name': s.aws_region,
              'temperature': 0.1, **LIMITS, 'max_tokens': 750}
    if s.aws_access_key_id:  # otherwise the default AWS credential chain is used
        params.update(aws_access_key_id=s.aws_access_key_id, aws_secret_access_key=s.aws_secret_access_key)
    return params


LISTENERS = []  # called with a record of every chat call, for the evals

PROVIDERS = {'gemini': _gemini, 'openrouter': _openrouter, 'groq': _groq, 'bedrock': _bedrock}


@lru_cache(maxsize=1)
def router():
    s = settings()
    models = [{'model_name': name, 'litellm_params': params}
              for name, build in PROVIDERS.items() if (params := build(s))]
    if not s.fallback_enabled:
        models = models[:1]
    return Router(model_list=models, num_retries=1, disable_cooldowns=True)


def usage_of(name, response, seconds):
    """What one successful call used."""
    usage = getattr(response, 'usage', None)
    details = getattr(usage, 'prompt_tokens_details', None)
    return {'provider': name, 'model': response.model, 'seconds': round(seconds, 2),
            'tokens_in': getattr(usage, 'prompt_tokens', None), 'tokens_out': getattr(usage, 'completion_tokens', None),
            'cached_tokens': getattr(details, 'cached_tokens', None),
            'cost_usd': (getattr(response, '_hidden_params', None) or {}).get('response_cost')}


def _notify(record):
    for listener in list(LISTENERS):
        listener(record)


def chat(system, prompt):
    """One model call through the gateway. Returns the reply text."""
    messages = [{'role': 'system', 'content': system}] if system else []
    messages.append({'role': 'user', 'content': prompt})
    error = RuntimeError('No model provider is configured')
    for name in [m['model_name'] for m in router().model_list]:
        started = time.monotonic()
        try:
            response = router().completion(model=name, messages=messages)
        except Exception as exc:
            log.warning('llm provider=%s failed: %s', name, str(exc)[:200])
            _notify({'provider': name, 'error': str(exc)[:200]})
            error = exc
            continue
        content = response.choices[0].message.content
        if not content:
            log.warning('llm provider=%s returned an empty answer', name)
            _notify({'provider': name, 'error': 'empty answer'})
            error = RuntimeError('The model returned an empty answer')
            continue
        used = usage_of(name, response, time.monotonic() - started)
        _notify(used)
        log.info('llm provider=%s model=%s tokens_in=%s tokens_out=%s cost_usd=%s', name, used['model'],
                 used['tokens_in'], used['tokens_out'],
                 f"{used['cost_usd']:.6f}" if used['cost_usd'] is not None else 'unknown')
        return content
    raise error
