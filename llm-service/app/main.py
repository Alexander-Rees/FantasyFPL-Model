"""
LLM Service - Main Application
FastAPI service for FPL AI insights using RAG + Llama 3.1 8B
"""
from fastapi import Query, FastAPI, HTTPException, Depends, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import Optional
from app.core.config import settings
from app.api.agent import router as agent_router
from app.core.rag import get_rag_pipeline
import logging
import time
import asyncio
from app.core.advice import similarity
import hmac
import os

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Create FastAPI app
app = FastAPI(
    title=settings.SERVICE_NAME,
    version=settings.VERSION,
    description="FPL AI Assistant - RAG + LLM Service"
)

app.include_router(agent_router)


@app.middleware("http")
async def request_timing(request, call_next):
    started = time.monotonic()
    response = await call_next(request)
    route = request.scope.get("route")
    logger.info("route=%s status=%d ms=%.1f", getattr(route, "path", "unknown"),
                response.status_code, (time.monotonic() - started) * 1000)
    return response

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in os.getenv(
        "CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
    ).split(",") if origin.strip() and "*" not in origin],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Prefer"],
)


# Security: Internal API token validation
async def verify_internal_token(x_internal_token: str = Header(None)):
    """Verify internal API token for service-to-service auth"""
    expected = settings.INTERNAL_API_TOKEN.strip()
    if (not expected or expected == "dev-internal-token" or expected.startswith("replace-me")
            or not x_internal_token or not hmac.compare_digest(x_internal_token.encode(), expected.encode())):
        raise HTTPException(status_code=401, detail="Invalid internal token")
    return x_internal_token


@app.get("/")
async def root():
    """Root endpoint"""
    return {
        "service": settings.SERVICE_NAME,
        "version": settings.VERSION,
        "status": "running"
    }


@app.get("/health")
async def health_check():
    """Health check endpoint"""
    return {
        "status": "healthy",
        "service": settings.SERVICE_NAME,
        "version": settings.VERSION
    }


@app.get("/api/v1/info")
async def service_info():
    """Service information"""
    return {
        "service": settings.SERVICE_NAME,
        "version": settings.VERSION,
        "llm_model": settings.LLM_MODEL_NAME,
        "embedding_model": settings.EMBEDDING_MODEL_NAME,
        "vector_db": settings.VECTOR_DB_PATH,
        "status": "ready"
    }


class UserContext(BaseModel):
    team_players: Optional[list] = None
    budget: Optional[float] = None
    free_transfers: Optional[int] = None


class QueryRequest(BaseModel):
    query: str
    category: Optional[str] = None
    gameweek: Optional[int] = Field(None, ge=1, le=38)
    include_sources: bool = True
    user_context: Optional[UserContext] = None


class QueryResponse(BaseModel):
    answer: str
    sources: Optional[list] = None


@app.post("/api/v1/query", response_model=QueryResponse)
async def query_rag(request: QueryRequest):
    """Query the RAG system"""
    try:
        rag = get_rag_pipeline()
        
        # Convert user_context to dict if provided
        user_context = None
        if request.user_context:
            user_context = {
                'team_players': request.user_context.team_players,
                'budget': request.user_context.budget,
                'free_transfers': request.user_context.free_transfers,
            }
        
        result = await asyncio.wait_for(asyncio.to_thread(rag.answer_question,
            query=request.query,
            category=request.category,
            gameweek=request.gameweek,
            include_sources=request.include_sources,
            user_context=user_context
        ), timeout=18)
        return QueryResponse(**result)
    except asyncio.TimeoutError:
        raise HTTPException(504, "Article lookup timed out. Please try again.")
    except Exception as e:
        logger.error("Article query failed: %s", type(e).__name__)
        raise HTTPException(500, "Article lookup unavailable.")


@app.get("/api/v1/retrieve")
def retrieve_only(query: str, top_k: int = 5, gameweek: Optional[int] = Query(None, ge=1, le=38),
                        category: Optional[str] = None):
    """Retrieve context without LLM generation"""
    try:
        rag = get_rag_pipeline()
        chunks = rag.retrieve_context(query=query, top_k=top_k, gameweek=gameweek, category=category)
        return {
            "query": query,
            "count": len(chunks),
            "results": [
                {
                    "text": c['text'][:500] + "..." if len(c['text']) > 500 else c['text'],
                    "metadata": c['metadata'],
                    "relevance": similarity(c['distance'])
                }
                for c in chunks
            ]
        }
    except Exception as e:
        logger.error(f"Retrieval error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=True
    )
