"""Leak test against a real, disposable PostgreSQL. Set TEST_DATABASE_URL to run it."""
import os
import uuid
from pathlib import Path

import pytest

from app.rag import retrieval
from app.core.db import connection

pytestmark = pytest.mark.skipif(not os.getenv('TEST_DATABASE_URL'), reason='TEST_DATABASE_URL is not set')
SCHEMA = Path(__file__).resolve().parents[2] / 'infra' / 'schema.sql'


def test_retrieval_respects_audience_and_status(make_user):
    tenant = f'test-{uuid.uuid4()}'
    ids = {}
    with connection() as conn:
        conn.execute(SCHEMA.read_text(encoding='utf-8'))
        for name, group, status in (('open', 'all-staff', 'published'), ('secret', 'hr', 'published'),
                                    ('draft', 'all-staff', 'review')):
            doc_id = str(uuid.uuid4())
            conn.execute('''INSERT INTO documents(id,tenant_id,title,owner_sub,allowed_groups,s3_key,status)
                            VALUES (%s,%s,%s,'owner',%s,%s,%s)''', (doc_id, tenant, name, [group], doc_id, status))
            ids[name] = f'{doc_id}:1:0'
            conn.execute('''INSERT INTO doc_chunks(id,document_id,tenant_id,page,content)
                            VALUES (%s,%s,%s,1,'salary bands')''', (ids[name], doc_id, tenant))
    employee = make_user('IT')
    assert retrieval._keyword_ids(tenant, employee.groups, 'salary bands', 10) == [ids['open']]
    # Even if the vector index returned every id, the re-check removes the others.
    allowed = retrieval._load_allowed(tenant, employee.groups, list(ids.values()))
    assert [p['title'] for p in allowed] == ['open']
    hr_titles = {p['title'] for p in retrieval._load_allowed(tenant, make_user('HR').groups, list(ids.values()))}
    assert hr_titles == {'open', 'secret'}
