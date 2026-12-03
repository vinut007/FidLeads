"""API v1 router aggregation."""
from fastapi import APIRouter

from app.api.v1 import admin, auth, billing, dashboard, events, notifications, projects, tools

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(admin.router)
api_router.include_router(billing.router)
api_router.include_router(dashboard.router)
api_router.include_router(events.events_public)
api_router.include_router(events.events_admin)
api_router.include_router(notifications.router)
api_router.include_router(projects.router)
api_router.include_router(tools.router)
