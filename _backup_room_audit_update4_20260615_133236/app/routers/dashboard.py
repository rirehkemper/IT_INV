from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.inventory_service import list_audit_logs, list_sessions

router = APIRouter()

templates = Jinja2Templates(directory="app/templates")


@router.get("/", response_class=HTMLResponse)
@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db)):
    recent_sessions = list_sessions(db, limit=10)
    recent_logs = list_audit_logs(db, limit=10)
    return templates.TemplateResponse(
        "dashboard.html",
        {
            "request": request,
            "recent_sessions": recent_sessions,
            "recent_logs": recent_logs,
        },
    )
