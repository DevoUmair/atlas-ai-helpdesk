from app.core.config import Settings
from app.rag import gateway

ALL_KEYS = {'google_api_key': 'k', 'openrouter_api_key': 'k', 'groq_api_key': 'k'}


def make_router(monkeypatch, **values):
    keys = {'google_api_key': '', 'openrouter_api_key': '', 'groq_api_key': '', **values}
    s = Settings(_env_file=None, aws_access_key_id='', aws_secret_access_key='', **keys)
    monkeypatch.setattr(gateway, 'settings', lambda: s)
    gateway.router.cache_clear()
    return gateway.router()


def names(router):
    return [m['model_name'] for m in router.model_list]


def fake_completion(monkeypatch, router, replies):
    """Each provider answers with its entry in replies: text, or an exception to raise."""
    real, called = router.completion, []

    def completion(model, messages):
        called.append(model)
        if isinstance(replies[model], Exception):
            raise replies[model]
        return real(model=model, messages=messages, mock_response=replies[model] or ' ')

    monkeypatch.setattr(router, 'completion', completion)
    return called


def test_provider_order(monkeypatch):
    assert names(make_router(monkeypatch, **ALL_KEYS)) == ['gemini', 'openrouter', 'groq', 'bedrock']
    gateway.router.cache_clear()


def test_providers_without_a_key_are_skipped(monkeypatch):
    assert names(make_router(monkeypatch, groq_api_key='k')) == ['groq', 'bedrock']
    assert names(make_router(monkeypatch, **ALL_KEYS, fallback_enabled=False)) == ['gemini']
    gateway.router.cache_clear()


def test_next_provider_takes_over(monkeypatch):
    router = make_router(monkeypatch, **ALL_KEYS)
    called = fake_completion(monkeypatch, router, {'gemini': TimeoutError('slow'), 'openrouter': 'from openrouter'})
    assert gateway.chat('system', 'hi') == 'from openrouter' and called == ['gemini', 'openrouter']
    gateway.router.cache_clear()
