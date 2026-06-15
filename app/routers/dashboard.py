from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import PendingAction
from app.services.action_service import get_export_center_context
from app.services.inventory_service import list_audit_logs, list_sessions, reconcile_session

router = APIRouter()

templates = Jinja2Templates(directory="app/templates")


@router.get("/", response_class=HTMLResponse)
@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db)):
    recent_sessions = list_sessions(db, limit=15)
    recent_logs = list_audit_logs(db, limit=10)
    export_context = get_export_center_context(db)

    session_summaries = {}
    for session in recent_sessions:
        summary = reconcile_session(db, session.id)
        update_count = (
            db.query(PendingAction)
            .filter(
                PendingAction.session_id == session.id,
                PendingAction.status.notin_(["Cancelled", "Applied"]),
            )
            .count()
        )
        session_summaries[session.id] = {
            "summary": summary,
            "update_count": update_count,
        }

    return templates.TemplateResponse(
        "dashboard.html",
        {
            "request": request,
            "recent_sessions": recent_sessions,
            "recent_logs": recent_logs,
            "session_summaries": session_summaries,
            "export_context": export_context,
        },
    )
