"""Permission-aware hybrid retrieval.

1. Vector search (Pinecone, filtered by audience) and keyword search (PostgreSQL).
2. Reciprocal Rank Fusion merges the two rankings.
3. PostgreSQL re-checks that every chunk is published and allowed for this user.
4. A reranker picks the best passages.
"""
import logging
import re

from app.core.config import settings
from app.core.db import connection
from app.rag.llm import BEDROCK, _pinecone, document_name, embed_query
from app.core.observability import trace
from app.rag.vector import search as vector_search

log = logging.getLogger(__name__)

# Only published documents whose audience overlaps the user's groups.
ALLOWED = "d.tenant_id=%s AND d.status='published' AND d.allowed_groups && %s::text[]"


def reciprocal_rank_fusion(rankings, k=60):
    scores = {}
    for ranking in rankings:
        for position, item in enumerate(ranking):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + position + 1)
    return sorted(scores, key=scores.get, reverse=True)


def keyword_query(text):
    """OR the words together; PostgreSQL drops the stop words."""
    return ' | '.join(dict.fromkeys(re.findall(r'[A-Za-z0-9]+', text.lower())))


def _keyword_ids(tenant, groups, question, limit):
    query = keyword_query(question)
    words = query.split(' | ')
    if not query:
        return []
    with connection() as conn:
        rows = conn.execute(f'''SELECT c.id FROM doc_chunks c JOIN documents d ON d.id=c.document_id
            WHERE {ALLOWED} AND c.tsv @@ to_tsquery('english',%s)
            AND (SELECT count(*) FROM unnest(%s::text[]) w WHERE c.tsv @@ plainto_tsquery('english',w))
                >= LEAST(%s, (SELECT count(*) FROM unnest(%s::text[]) w
                              WHERE numnode(plainto_tsquery('english',w))>0))
            ORDER BY ts_rank_cd(c.tsv,to_tsquery('english',%s)) DESC LIMIT %s''',
                            (tenant, list(groups), query, words, settings().keyword_min_terms, words,
                             query, limit)).fetchall()
    return [r['id'] for r in rows]


def _load_allowed(tenant, groups, ids):
    if not ids:
        return []
    with connection() as conn:
        rows = conn.execute(f'''SELECT c.id,c.document_id,c.page,c.section,c.content,d.title
            FROM doc_chunks c JOIN documents d ON d.id=c.document_id WHERE {ALLOWED} AND c.id=ANY(%s)''',
                            (tenant, list(groups), ids)).fetchall()
    by_id = {r['id']: {**r, 'document_id': str(r['document_id'])} for r in rows}
    return [by_id[i] for i in ids if i in by_id]


@trace("rerank")
def rerank(question, passages, top_k):
    s = settings()
    if not s.rerank_enabled or not passages:
        return passages[:top_k]
    try:
        result = _pinecone().inference.rerank(
            model=s.rerank_model, query=question, top_n=min(top_k, len(passages)), return_documents=False,
            documents=[{'id': p['id'], 'text': f"{document_name(p['title'])}\n{p['section']}\n{p['content']}"} for p in passages],
            parameters={'truncate': 'END'})
        return [{**passages[item.index], 'score': item.score}
                for item in result.data if item.score >= s.rerank_min_score]
    except Exception as exc:
        log.warning('Reranking failed, using fused order: %s', exc)
        return passages[:top_k]


@trace("search_passages")
def retrieve(principal, question):
    s = settings()
    rankings = []
    for provider, vector in embed_query(question).items():
        threshold = s.min_relevance if provider == BEDROCK else s.fallback_min_relevance
        hits = vector_search(principal.tenant, vector, principal.groups,
                             limit=s.retrieval_candidates, provider=provider)
        rankings.append([h['id'] for h in hits if h['score'] >= threshold])
    rankings.append(_keyword_ids(principal.tenant, principal.groups, question, s.retrieval_candidates))
    ids = reciprocal_rank_fusion(rankings)[:s.retrieval_candidates]
    return rerank(question, _load_allowed(principal.tenant, principal.groups, ids), s.retrieval_top_k)
