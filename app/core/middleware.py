"""Request ID, size limit, CSRF header check, security headers and safe errors."""
import logging
import time
import uuid

from fastapi import Request
from fastapi.responses import JSONResponse

log = logging.getLogger('atlas.web')
MAX_BODY = 64 * 1024  # files go straight to S3, so API bodies are small
UNSAFE = {'POST', 'PUT', 'PATCH', 'DELETE'}


async def harness(request: Request, call_next):
    request_id = uuid.uuid4().hex[:12]
    started = time.monotonic()
    response = None
    if request.method in UNSAFE:
        length = request.headers.get('content-length', '0')
        if not length.isdigit() or int(length) > MAX_BODY or 'chunked' in request.headers.get('transfer-encoding', ''):
            response = JSONResponse({'detail': 'Request is too large'}, 413)
        # Another website cannot add this header without a CORS preflight, which is not allowed.
        elif request.headers.get('x-requested-with') != 'atlas':
            response = JSONResponse({'detail': 'Missing X-Requested-With header'}, 403)
    if response is None:
        try:
            response = await call_next(request)
        except Exception:
            log.exception('request_id=%s unhandled error', request_id)
            response = JSONResponse({'detail': f'Something went wrong. Reference: {request_id}'}, 500)
    response.headers.update({'X-Request-ID': request_id, 'X-Content-Type-Options': 'nosniff',
                             'X-Frame-Options': 'DENY', 'Referrer-Policy': 'no-referrer'})
    if request.url.path.startswith('/api/'):
        response.headers['Cache-Control'] = 'no-store'
    log.info('request_id=%s %s %s %s %.0fms', request_id, request.method, request.url.path,
             response.status_code, (time.monotonic() - started) * 1000)
    return response
