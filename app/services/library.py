"""Document changes. Every function checks for the admin itself, whoever calls it."""
import logging
import re

from fastapi import HTTPException

from app.security.auth import AUDIENCES, Principal
from app.rag.aws import client
from app.core.config import settings
from app.core.db import audit, connection
from app.rag.vector import delete_document, set_audience

log = logging.getLogger(__name__)
NOISE = {'the', 'a', 'an', 'document', 'documents', 'file', 'files', 'pdf', 'docx', 'txt', 'md', 'doc'}


def require_admin(user: Principal):
    if not user.admin:
        raise HTTPException(403, 'You do not have access to do that. Only the admin can change documents.')


def _words(text):
    return set(re.findall(r'[a-z0-9]+', text.lower())) - NOISE


def best_matches(name: str, documents: list[dict]) -> list[dict]:
    """Documents whose title shares the most words with the name."""
    wanted = _words(name)
    scored = [(len(wanted & _words(d['title'])), d) for d in documents]
    top = max((score for score, _ in scored), default=0)
    return [d for score, d in scored if score == top and top > 0]


def find(user: Principal, name: str) -> list[dict]:
    require_admin(user)
    with connection() as conn:
        rows = conn.execute("SELECT id,title,status FROM documents WHERE tenant_id=%s AND status<>'retired'",
                            (user.tenant,)).fetchall()
    return [{**r, 'id': str(r['id'])} for r in best_matches(name, rows)]


def _locked(conn, user, document_id):
    doc = conn.execute('SELECT * FROM documents WHERE id=%s AND tenant_id=%s FOR UPDATE',
                       (document_id, user.tenant)).fetchone()
    if not doc:
        raise HTTPException(404, 'Document not found')
    return doc


def _chunk_ids(conn, document_id):
    return [r['id'] for r in conn.execute('SELECT id FROM doc_chunks WHERE document_id=%s', (document_id,)).fetchall()]


def publish(user: Principal, document_id) -> dict:
    require_admin(user)
    with connection() as conn:
        doc = _locked(conn, user, document_id)
        if doc['status'] not in ('review', 'published'):
            raise HTTPException(409, 'Only a processed document waiting for review can be published')
        conn.execute("UPDATE documents SET status='published', reviewed_by=%s WHERE id=%s", (user.subject, document_id))
        audit(conn, user.subject, user.tenant, 'document_published', {'document_id': str(document_id)})
    if doc['replaces']:  # the new version is live, so the old one can go
        try:
            delete(user, doc['replaces'])
        except HTTPException:
            log.warning('The replaced document %s was already gone', doc['replaces'])
    return {'status': 'published', 'title': doc['title']}


def delete(user: Principal, document_id) -> dict:
    """Remove the file from S3, its vectors, its chunks and its record."""
    require_admin(user)
    with connection() as conn:
        doc = _locked(conn, user, document_id)
        ids = _chunk_ids(conn, document_id)
        # Unsearchable first. If S3 or Pinecone fails, delete can simply be repeated.
        conn.execute("UPDATE documents SET status='retired' WHERE id=%s", (document_id,))
    try:
        delete_document(user.tenant, ids)
        client('s3').delete_object(Bucket=settings().s3_bucket, Key=doc['s3_key'])
    except Exception as exc:
        log.exception('Delete failed for document %s', document_id)
        raise HTTPException(502, 'Could not delete the stored file. The document is hidden; try again.') from exc
    with connection() as conn:
        conn.execute('DELETE FROM documents WHERE id=%s', (document_id,))  # chunks cascade
        audit(conn, user.subject, user.tenant, 'document_deleted',
              {'document_id': str(document_id), 'title': doc['title']})
    return {'status': 'deleted', 'title': doc['title']}


def change_audience(user: Principal, document_id, audience: str) -> dict:
    require_admin(user)
    if audience not in AUDIENCES:
        raise HTTPException(400, f"Audience must be one of: {', '.join(AUDIENCES)}")
    with connection() as conn:
        doc = _locked(conn, user, document_id)
        ids = _chunk_ids(conn, document_id)
        conn.execute('UPDATE documents SET allowed_groups=%s WHERE id=%s', ([audience], document_id))
        audit(conn, user.subject, user.tenant, 'audience_changed',
              {'document_id': str(document_id), 'audience': audience})
    set_audience(user.tenant, ids, [audience])
    return {'audience': audience, 'title': doc['title']}
