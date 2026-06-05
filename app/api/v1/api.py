from fastapi import APIRouter

from app.api.v1.endpoints.auth import router as auth_router
from app.api.v1.endpoints.users import router as users_router
from app.api.v1.endpoints.roles import router as roles_router, role_router, dept_router
from app.api.v1.endpoints.judges import router as judges_router
from app.api.v1.endpoints.cases import router as cases_router
from app.api.v1.endpoints.evidences import router as evidences_router
from app.api.v1.endpoints.hearings import router as hearings_router
from app.api.v1.endpoints.courtrooms import router as courtrooms_router
from app.api.v1.endpoints.court_records import router as court_records_router
from app.api.v1.endpoints.judgments import router as judgments_router
from app.api.v1.endpoints.legal_references import router as legal_references_router
from app.api.v1.endpoints.case_precedents import router as case_precedents_router
from app.api.v1.endpoints.executions import router as executions_router
from app.api.v1.endpoints.risks import router as risks_router
from app.api.v1.endpoints.reports import router as reports_router
from app.api.v1.endpoints.notifications import router as notifications_router
from app.api.v1.endpoints.websocket import router as ws_router

api_router = APIRouter()

api_router.include_router(auth_router)
api_router.include_router(users_router)
api_router.include_router(roles_router)
api_router.include_router(role_router)
api_router.include_router(dept_router)
api_router.include_router(judges_router)
api_router.include_router(cases_router)
api_router.include_router(evidences_router)
api_router.include_router(hearings_router)
api_router.include_router(courtrooms_router)
api_router.include_router(court_records_router)
api_router.include_router(judgments_router)
api_router.include_router(legal_references_router)
api_router.include_router(case_precedents_router)
api_router.include_router(executions_router)
api_router.include_router(risks_router)
api_router.include_router(reports_router)
api_router.include_router(notifications_router)
api_router.include_router(ws_router)
