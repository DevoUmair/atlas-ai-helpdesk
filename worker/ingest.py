"""Background ingestion. PostgreSQL is the job queue, so no extra service is needed.

Jobs are claimed with FOR UPDATE SKIP LOCKED. A job left in 'processing' by a
crashed worker is picked up again after the lease expires.
Run standalone with: python -m worker.ingest
"""
import logging
import time
from pathlib import Path

from app.guardrails import nemo
from app.rag.aws import client
from app.core.config import settings
from app.core.db import audit, connection
from app.guardrails.rules import contains_sensitive_output, is_injection
from app.rag.llm import document_name, embed_documents
from app.core.observability import initialize, trace
from app.rag.vector import delete_document, upsert
from worker.chunking import chunk_pages, parse

log = logging.getLogger('atlas.worker')
LEASE_MINUTES = 15
MAX_ATTEMPTS = 3


def claim():
    with connection() as conn:
        conn.execute('''UPDATE documents SET status='failed'
                        WHERE status='processing' AND attempts>=%s
                        AND processing_started_at<now()-make_interval(mins=>%s)''', (MAX_ATTEMPTS, LEASE_MINUTES))
        return conn.execute('''UPDATE documents SET status='processing', attempts=attempts+1, processing_started_at=now()
            WHERE id=(SELECT id FROM documents WHERE status='queued'
                        OR (status='processing' AND processing_started_at<now()-make_interval(mins=>%s))
                      ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)
            RETURNING *''', (LEASE_MINUTES,)).fetchone()


@trace("ingest")
def process(doc):
    s = settings()
    key = doc['s3_key']
    obj = client('s3').get_object(Bucket=s.s3_bucket, Key=key)
    if obj['ContentLength'] > s.max_upload_bytes:
        raise ValueError('Upload too large')
    blob = obj['Body'].read(s.max_upload_bytes + 1)
    suffix = Path(key).suffix.lower()
    if suffix == '.pdf' and not blob.startswith(b'%PDF'):
        raise ValueError('Invalid PDF')
    parts = chunk_pages(parse(blob, suffix))
    if not parts:
        raise ValueError('No extractable text; scanned PDFs need OCR')

    # Tell the reviewer about content worth a second look.
    warnings = []
    if any(is_injection(content) for _, _, content in parts):
        warnings.append('contains text that looks like instructions to the assistant')
    if any(contains_sensitive_output(content) for _, _, content in parts):
        warnings.append('contains text that looks like a secret')

    try:  # NeMo document rail on the first passages; the regex check above covers all of them
        if not all(nemo.allowed(content, 'document') for _, _, content in parts[:30]):
            warnings.append('NeMo flagged instructions aimed at the assistant')
    except nemo.Unavailable:
        warnings.append('the NeMo safety scan could not run')

    provider, embeddings = embed_documents([f'{document_name(doc["title"])}\n{section}\n{content}'
                                             for _, section, content in parts])
    ids = [f'{doc["id"]}:{doc["current_version"]}:{i}' for i in range(len(parts))]
    vectors = [{'id': ids[i], 'values': embeddings[i],
                'metadata': {'document_id': str(doc['id']), 'page': page, 'allowed_groups': doc['allowed_groups']}}
               for i, (page, _, _) in enumerate(parts)]
    for start in range(0, len(vectors), 50):
        upsert(doc['tenant_id'], vectors[start:start + 50], provider)

    with connection() as conn:
        conn.execute('DELETE FROM doc_chunks WHERE document_id=%s', (doc['id'],))
        with conn.cursor() as cur:
            cur.executemany('''INSERT INTO doc_chunks(id,document_id,tenant_id,page,section,content)
                               VALUES (%s,%s,%s,%s,%s,%s)''',
                            [(ids[i], doc['id'], doc['tenant_id'], page, section, content)
                             for i, (page, section, content) in enumerate(parts)])
        done = conn.execute('''UPDATE documents SET status='review', warnings=%s
                               WHERE id=%s AND status='processing' RETURNING id''',
                            ('; '.join(warnings), doc['id'])).fetchone()
        audit(conn, doc['owner_sub'], doc['tenant_id'], 'ingest_ready',
              {'document_id': str(doc['id']), 'chunks': len(parts)})
    if not done:  # retired while processing
        delete_document(doc['tenant_id'], ids)
    log.info('Ingested document %s chunks=%d', doc['id'], len(parts))


def run_once() -> bool:
    doc = claim()
    if not doc:
        return False
    try:
        process(doc)
    except Exception:
        log.exception('Ingestion failed for document %s (attempt %s)', doc['id'], doc['attempts'])
        status = 'failed' if doc['attempts'] >= MAX_ATTEMPTS else 'queued'
        with connection() as conn:
            conn.execute("UPDATE documents SET status=%s WHERE id=%s AND status='processing'", (status, doc['id']))
    return True


def run_forever(stop=None, idle_seconds=5):
    while not (stop and stop.is_set()):
        try:
            busy = run_once()
        except Exception:
            log.exception('Worker could not reach the job queue')
            busy = False
        if not busy:
            stop.wait(idle_seconds) if stop else time.sleep(idle_seconds)


if __name__ == '__main__':
    initialize()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    run_forever()
