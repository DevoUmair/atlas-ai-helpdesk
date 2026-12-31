"""Application setup: middleware, routes, background worker and health checks."""
import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.core.observability import initialize

initialize()

from app.agent import graph, smalltalk, tool_gateway
from app.api import admin, auth, chat, documents, users
from app.core.config import settings
from app.core.db import connection
from app.core.middleware import harness
from app.guardrails import nemo
from worker.ingest import run_forever

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')
log = logging.getLogger('atlas.api')


@asynccontextmanager
async def lifespan(_app):
    stop = threading.Event()
    tool_gateway.policy()  # refuse to start with a missing or invalid tool policy
    if not nemo.enabled():
        log.warning('NeMo Guardrails is OFF (NEMO_ENABLED=false); only built-in rules apply')
    try:
        graph.app_graph()  # creates the checkpoint tables
    except Exception:
        log.exception('Checkpointer setup failed; it will be retried on the first question')
    if settings().worker_enabled:
        threading.Thread(target=run_forever, args=(stop,), daemon=True, name='ingest-worker').start()
    yield
    stop.set()


BASE = Path(__file__).resolve().parent
app = FastAPI(title='Atlas Enterprise RAG', docs_url='/api/docs', lifespan=lifespan)
app.middleware('http')(harness)
app.mount('/static', StaticFiles(directory=BASE / 'static'), name='static')
for module in (auth, chat, documents, users, admin):
    app.include_router(module.router)
templates = Jinja2Templates(directory=BASE / 'templates')


@app.get('/', response_class=HTMLResponse)
def home(request: Request):
    return templates.TemplateResponse('index.html', {'request': request, 'assistant': smalltalk.NAME})


@app.get('/health/live')
def live():
    return {'status': 'alive'}


@app.get('/health/ready')
def ready():
    try:
        with connection() as conn:
            conn.execute('SELECT 1').fetchone()
        return {'status': 'ready'}
    except Exception as exc:
        raise HTTPException(503, 'Database unavailable') from exc
