from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config=SettingsConfigDict(env_file='.env',extra='ignore')
    aws_region:str='us-east-1'
    aws_access_key_id:str=''
    aws_secret_access_key:str=''
    s3_bucket:str=''
    database_url:str=''  # Render PostgreSQL External Database URL
    bedrock_embed_model:str='amazon.titan-embed-text-v2:0'
    bedrock_chat_model:str='amazon.nova-lite-v1:0'
    embed_dim:int=1024
    # Chat models, tried in this order: Gemini, OpenRouter, Groq, then Bedrock above
    google_api_key:str=''
    gemini_chat_model:str='gemini-3.5-flash-lite'
    openrouter_api_key:str=''
    openrouter_chat_model:str='nvidia/nemotron-3.5-lightning:free'
    fallback_enabled:bool=True  # false: only the first chat model, and no backup embeddings
    groq_api_key:str=''
    groq_chat_model:str='openai/gpt-oss-120b'
    fallback_embed_model:str='llama-text-embed-v2'  # hosted by Pinecone
    fallback_min_relevance:float=0.25
    max_upload_bytes:int=10485760
    pinecone_api_key:str=''
    pinecone_index_name:str='atlas-enterprise-ai-index'
    pinecone_cloud:str='aws'
    pinecone_region:str='us-east-1'
    pinecone_ready_timeout:int=180
    min_relevance:float=0.25
    memory_turns:int=6
    # Retrieval
    retrieval_candidates:int=25
    retrieval_top_k:int=5
    rerank_enabled:bool=True
    rerank_model:str='bge-reranker-v2-m3'  # hosted by Pinecone
    rerank_min_score:float=0.02
    keyword_min_terms:int=2  # a keyword hit must share this many meaningful words with the question
    # Extra checks on document answers. Grading and grounding each cost one model call.
    grading_enabled:bool=True
    grounding_enabled:bool=True
    grading_fallback_top_k:int=3  # passages kept, in reranked order, if grading fails
    pii_masking_enabled:bool=True
    # Login and limits
    tenant_id:str='demo-workspace'
    session_hours:int=8
    cookie_secure:bool=False  # set true whenever the app is served over HTTPS
    chat_per_minute:int=20
    daily_chat_limit:int=200
    login_per_minute:int=5
    # Background processing and optional guardrails
    worker_enabled:bool=True
    nemo_enabled:bool=True  # uses the chat models above; regex rules apply either way
    signup_enabled:bool=True  # new accounts wait for the admin's approval


@lru_cache
def settings() -> Settings:
    return Settings()
