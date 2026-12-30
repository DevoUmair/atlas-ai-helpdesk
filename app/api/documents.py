"""Admin-only document endpoints: pending -> queued -> processing -> review -> published."""
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from app.services import library
from app.security.auth import AUDIENCES, Principal, require
from app.rag.aws import client
from app.core.config import settings
from app.core.db import audit, connection
from app.core.limits import idempotent

admin = require('admin')
router = APIRouter(prefix='/api/documents')


class Upload(BaseModel):
    filename: str = Field(min_length=1, max_length=180)
    audience: str  # who may read it: all-staff, hr, it or finance. No default on purpose.
    replaces: uuid.UUID | None = None  # new version of an existing document


class Audience(BaseModel):
    audience: str


@router.post('/uploads')
def create_upload(body: Upload, user: Principal = Depends(admin), idempotency_key: str | None = Header(default=None)):
    suffix = Path(body.filename).suffix.lower()
    if suffix not in {'.pdf', '.docx', '.txt', '.md'}:
        raise HTTPException(400, 'Allowed types: PDF, DOCX, TXT, MD')
    if body.audience not in AUDIENCES:
        raise HTTPException(400, 'Unknown audience')

    def create():
        doc_id = str(uuid.uuid4())
        key = f'tenants/{user.tenant}/incoming/{doc_id}/v1{suffix}'
        with connection() as conn:
            version, audience = 1, body.audience
            if body.replaces:
                old = conn.execute('SELECT current_version,allowed_groups FROM documents WHERE id=%s AND tenant_id=%s',
                                   (body.replaces, user.tenant)).fetchone()
                if not old:
                    raise HTTPException(404, 'The document to replace was not found')
                version, audience = old['current_version'] + 1, old['allowed_groups'][0]
            conn.execute('''INSERT INTO documents(id,tenant_id,title,owner_sub,allowed_groups,s3_key,status,
                            current_version,replaces) VALUES (%s,%s,%s,%s,%s,%s,'pending',%s,%s)''',
                         (doc_id, user.tenant, body.filename, user.subject, [audience], key, version, body.replaces))
            audit(conn, user.subject, user.tenant, 'upload_requested', {'document_id': doc_id, 'audience': audience})
        return {'document_id': doc_id}

    result = idempotent(user.subject, 'upload', idempotency_key, body.model_dump(mode='json'), create)
    # A presigned POST lets S3 itself enforce the size limit.
    post = client('s3').generate_presigned_post(
        Bucket=settings().s3_bucket, Key=f"tenants/{user.tenant}/incoming/{result['document_id']}/v1{suffix}",
        Conditions=[['content-length-range', 1, settings().max_upload_bytes]], ExpiresIn=300)
    return {**result, 'upload_url': post['url'], 'fields': post['fields']}


@router.post('/{document_id}/complete')
def complete_upload(document_id: uuid.UUID, user: Principal = Depends(admin)):
    """Queue the uploaded file. Safe to call twice; also retries a failed document."""
    with connection() as conn:
        doc = conn.execute('SELECT status FROM documents WHERE id=%s AND tenant_id=%s FOR UPDATE',
                           (document_id, user.tenant)).fetchone()
        if not doc:
            raise HTTPException(404, 'Document not found')
        if doc['status'] in ('pending', 'failed'):
            conn.execute("UPDATE documents SET status='queued', attempts=0 WHERE id=%s", (document_id,))
            return {'status': 'queued'}
    return {'status': doc['status']}


@router.get('')
def list_documents(user: Principal = Depends(admin)):
    with connection() as conn:
        rows = conn.execute('''SELECT id,title,status,current_version,created_at,allowed_groups,warnings,replaces
                               FROM documents WHERE tenant_id=%s ORDER BY created_at DESC LIMIT 200''',
                            (user.tenant,)).fetchall()
    return {'documents': rows}


@router.get('/{document_id}/preview')
def preview(document_id: uuid.UUID, user: Principal = Depends(admin)):
    with connection() as conn:
        rows = conn.execute('''SELECT page,section,content FROM doc_chunks WHERE document_id=%s AND tenant_id=%s
                               ORDER BY split_part(id,':',3)::int LIMIT 200''', (document_id, user.tenant)).fetchall()
    return {'chunks': rows}


@router.post('/{document_id}/publish')
def publish(document_id: uuid.UUID, user: Principal = Depends(admin)):
    return library.publish(user, document_id)


@router.post('/{document_id}/audience')
def change_audience(document_id: uuid.UUID, body: Audience, user: Principal = Depends(admin)):
    return library.change_audience(user, document_id, body.audience)


@router.delete('/{document_id}')
def delete_document(document_id: uuid.UUID, user: Principal = Depends(admin)):
    return library.delete(user, document_id)
