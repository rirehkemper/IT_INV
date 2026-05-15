from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.inventory_service import list_audit_logs

router = APIRouter(prefix="/audit", tags=["audit"])

templates = Jinja2Templates(directory="app/templates")


@router.get("", response_class=HTMLResponse)
def audit_log_page(request: Request, db: Session = Depends(get_db)):
    logs = list_audit_logs(db, limit=200)
    return templates.TemplateResponse(
        "audit_log.html",
        {
            "request": request,
            "logs": logs,
        },
    )
