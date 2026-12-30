from app.core.observability import trace
import logging
import time
from functools import lru_cache
from pinecone import Pinecone, ServerlessSpec
from app.core.config import settings
from app.rag.llm import BEDROCK, FALLBACK


log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def index():
    """Return an initialized Pinecone index. Safe for repeated requests in one process."""
    s = settings()
    if not s.pinecone_api_key:
        raise RuntimeError("PINECONE_API_KEY is missing from .env")
    if not s.pinecone_index_name:
        raise RuntimeError("PINECONE_INDEX_NAME is missing from .env")
    pc = Pinecone(api_key=s.pinecone_api_key)
    name = s.pinecone_index_name
    # Describe rather than list: avoids listing every index and works for existing indexes.
    try:
        info = pc.describe_index(name)
    except Exception as exc:
        # Only create on an actual 404; never hide auth/network failures.
        if getattr(exc, 'status', None) != 404:
            raise
        log.info('Creating Pinecone index %s (dimension=%d, metric=cosine)', name, s.embed_dim)
        try:
            pc.create_index(name=name, dimension=s.embed_dim, metric='cosine',
                spec=ServerlessSpec(cloud=s.pinecone_cloud, region=s.pinecone_region))
        except Exception as create_exc:
            # Another process may have created the index concurrently.
            if getattr(create_exc, 'status', None) != 409:
                raise
        info = pc.describe_index(name)
    if int(info.dimension) != s.embed_dim:
        raise ValueError(f'Pinecone index {name} dimension={info.dimension}, expected {s.embed_dim}. '
                         'Use a different index name or matching EMBED_DIM.')
    if str(info.metric).lower() != 'cosine':
        raise ValueError(f'Pinecone index {name} must use cosine metric, got {info.metric}')
    deadline = time.monotonic() + s.pinecone_ready_timeout
    while not pc.describe_index(name).status['ready']:
        if time.monotonic() >= deadline:
            raise TimeoutError(f'Pinecone index {name} was not ready within {s.pinecone_ready_timeout}s')
        time.sleep(3)
    log.info('Pinecone index %s ready', name)
    return pc.Index(name)

def namespace(tenant, provider=BEDROCK):
    base = 'tenant-' + tenant
    # A separate namespace per embedding model: their vectors are not comparable.
    return base if provider == BEDROCK else f'{base}--{settings().fallback_embed_model}'

@trace("upsert")
def upsert(tenant, records, provider=BEDROCK):
    return index().upsert(vectors=records, namespace=namespace(tenant, provider))

@trace("search")
def search(tenant, vector, groups, limit=25, provider=BEDROCK):
    """Permission pre-filter. Results are checked again in PostgreSQL before use."""
    result = index().query(vector=vector, top_k=limit, include_metadata=False,
                           namespace=namespace(tenant, provider),
                           filter={'allowed_groups': {'$in': list(groups)}})
    return [{'id': m.id, 'score': m.score} for m in result.matches]

def _ignoring_missing(call, **kwargs):
    try:
        call(**kwargs)
    except Exception as exc:
        if getattr(exc, 'status', None) != 404:  # namespace or vector not there
            raise

def set_audience(tenant, ids, groups):
    for provider in (BEDROCK, FALLBACK):
        for vector_id in ids:
            _ignoring_missing(index().update, id=vector_id, set_metadata={'allowed_groups': list(groups)},
                              namespace=namespace(tenant, provider))

def delete_document(tenant, ids):
    if ids:
        for provider in (BEDROCK, FALLBACK):
            _ignoring_missing(index().delete, ids=ids, namespace=namespace(tenant, provider))
