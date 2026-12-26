from fastapi import APIRouter

from app.api.routes.auth import router as auth_router
from app.api.routes.analytics import router as analytics_router
from app.api.routes.events import router as events_router
from app.api.routes.health import router as health_router
from app.api.routes.products import router as products_router
from app.api.routes.releases import router as releases_router
from app.api.routes.feedback import router as feedback_router
from app.api.routes.experiments import router as experiments_router
from app.api.routes.insights import router as insights_router
from app.api.routes.integrations import router as integrations_router
from app.api.routes.investigations import router as investigations_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(products_router)
api_router.include_router(events_router)
api_router.include_router(analytics_router)
api_router.include_router(releases_router)
api_router.include_router(feedback_router)
api_router.include_router(experiments_router)
api_router.include_router(investigations_router)
api_router.include_router(insights_router)
api_router.include_router(integrations_router)
