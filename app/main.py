from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.config import settings
from app.core.logging import setup_logging
from app.core.scheduler import register_jobs, scheduler
from app.routers import auth_meta, health, webhooks_meta
from app.services.supabase_client import supabase_client


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler for startup and shutdown."""
    # Startup
    setup_logging()
    if settings.JOBS_ENABLED:
        register_jobs(scheduler)
        scheduler.start()
    yield
    # Shutdown
    if scheduler.running:
        scheduler.shutdown(wait=False)
    await supabase_client.aclose()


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
