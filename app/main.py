from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.config import settings
from app.core.logging import setup_logging
from app.routers import auth_meta, health, webhooks_meta


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler for startup and shutdown."""
    # Startup
    setup_logging()
    yield
    # Shutdown (nothing needed yet)


app = FastAPI(
    title="dobe-backend",
    description="FastAPI backend for dobe-MVP social intelligence platform",
    version="0.1.0",
    lifespan=lifespan,
)

# Register routers
app.include_router(health.router, tags=["health"])
app.include_router(auth_meta.router, tags=["auth"])
app.include_router(webhooks_meta.router, tags=["webhooks"])
