import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)  # not used as a context manager, so no background worker or database
HEADERS = {'X-Requested-With': 'atlas'}


@pytest.mark.parametrize('path', ['/api/documents', '/api/admin/users', '/api/admin/approvals', '/api/admin/guardrails',
                                  '/api/admin/metrics', '/api/auth/me'])
def test_reading_requires_sign_in(path):
    assert client.get(path).status_code == 401


def test_writing_requires_sign_in():
    assert client.post('/api/chat', json={'question': 'hello there'}, headers=HEADERS).status_code == 401


def test_cross_site_posts_are_refused():
    assert client.post('/api/chat', json={'question': 'hello there'}).status_code == 403


def test_deleting_requires_sign_in():
    assert client.delete('/api/documents/00000000-0000-0000-0000-000000000000', headers=HEADERS).status_code == 401
