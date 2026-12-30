from types import SimpleNamespace

from app.rag import retrieval
from app.rag.llm import document_name


def test_file_name_becomes_words():
    assert document_name('performance_review-process.PDF') == 'performance review process'


def test_reranker_reads_the_document_name(monkeypatch):
    seen = {}

    def rerank(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(data=[SimpleNamespace(index=0, score=0.9)])

    monkeypatch.setattr(retrieval, '_pinecone', lambda: SimpleNamespace(inference=SimpleNamespace(rerank=rerank)))
    passage = {'id': '1', 'title': 'travel_guide.pdf', 'section': 'Claims', 'content': 'Within 30 days.'}
    assert retrieval.rerank('How do I claim travel?', [passage], 5)[0]['score'] == 0.9
    assert seen['documents'][0]['text'] == 'travel guide\nClaims\nWithin 30 days.'
