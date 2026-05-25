"""Pydantic schemas for OAuth endpoints."""

from pydantic import BaseModel, Field


class OAuthInitiateResponse(BaseModel):
    """Response model for OAuth initiate endpoint (not used for redirect)."""

    redirect_url: str = Field(
        ..., description="The Facebook OAuth dialog URL to redirect to"
    )
