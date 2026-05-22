from fastapi import APIRouter

from app.core.config import settings

router = APIRouter()


@router.get("/health")
async def health_check():
    """Health check endpoint for monitoring and deployment verification."""
    return {
        "status": "ok",
        "env": settings.APP_ENV,
    }
