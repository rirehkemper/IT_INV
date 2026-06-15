from datetime import datetime
import io
import zipfile
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.action_service import (
    export_all_disposal_csv,
    export_all_google_staged_csv,
    export_all_iiq_bulk_update_csv,
    export_all_pending_actions_csv,
    get_export_center_context,
    mark_csv_actions_status,
)

router = APIRouter(prefix="/exports", tags=["exports"])
templates = Jinja2Templates(directory="app/templates")


def _redirect(url: str, msg: str, msg_type: str = "success") -> RedirectResponse:
    params = urlencode({"msg": msg, "msg_type": msg_type})
    return RedirectResponse(url=f"{url}?{params}", status_code=303)


def _dated_filename(prefix: str, extension: str) -> str:
    stamp = datetime.utcnow().strftime("%Y%m%d_%H%M")
    return f"{prefix}_{stamp}.{extension}"


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
def export_center_page(request: Request, db: Session = Depends(get_db)):
    context = get_export_center_context(db)
    return templates.TemplateResponse(
        "export_center.html",
        {
            "request": request,
            **context,
        },
    )


@router.get("/pending-actions.csv")
def export_all_updates_csv(db: Session = Depends(get_db)):
    csv_content = export_all_pending_actions_csv(db)
    headers = {"Content-Disposition": f'attachment; filename="{_dated_filename("all_csv_updates", "csv")}"'}
    return Response(content=csv_content, media_type="text/csv", headers=headers)


@router.get("/google-admin.csv")
def export_all_google_csv(db: Session = Depends(get_db)):
    csv_content = export_all_google_staged_csv(db)
    headers = {"Content-Disposition": f'attachment; filename="{_dated_filename("google_admin_room_moves", "csv")}"'}
    return Response(content=csv_content, media_type="text/csv", headers=headers)


@router.get("/incident-iq.csv")
def export_all_iiq_csv(db: Session = Depends(get_db)):
    csv_content = export_all_iiq_bulk_update_csv(db)
    headers = {"Content-Disposition": f'attachment; filename="{_dated_filename("incident_iq_bulk_updates", "csv")}"'}
    return Response(content=csv_content, media_type="text/csv", headers=headers)


@router.get("/disposal.csv")
def export_all_disposal_list_csv(db: Session = Depends(get_db)):
    csv_content = export_all_disposal_csv(db)
    headers = {"Content-Disposition": f'attachment; filename="{_dated_filename("disposal_list", "csv")}"'}
    return Response(content=csv_content, media_type="text/csv", headers=headers)


@router.get("/audit-package.zip")
def export_audit_package_zip(db: Session = Depends(get_db)):
    stamp = datetime.utcnow().strftime("%Y%m%d_%H%M")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"all_csv_updates_{stamp}.csv", export_all_pending_actions_csv(db))
        zf.writestr(f"google_admin_room_moves_{stamp}.csv", export_all_google_staged_csv(db))
        zf.writestr(f"incident_iq_bulk_updates_{stamp}.csv", export_all_iiq_bulk_update_csv(db))
        zf.writestr(f"disposal_list_{stamp}.csv", export_all_disposal_csv(db))
        zf.writestr(
            "README.txt",
            "CSV-first inventory export package. Import/process the Google Admin, Incident IQ, and disposal CSVs manually, then return to the app and mark matching updates as Exported or Applied.\n",
        )
    buffer.seek(0)
    headers = {"Content-Disposition": f'attachment; filename="inventory_audit_exports_{stamp}.zip"'}
    return Response(content=buffer.getvalue(), media_type="application/zip", headers=headers)


@router.post("/mark-exported", response_class=HTMLResponse)
def mark_exported_action(
    target_system: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    target = None if not target_system or target_system == "All" else target_system
    count = mark_csv_actions_status(db, new_status="Exported", target_system=target)
    label = target_system or "All systems"
    return _redirect("/exports", f"Marked {count} CSV update(s) as Exported for {label}.")


@router.post("/mark-applied", response_class=HTMLResponse)
def mark_applied_action(
    target_system: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    target = None if not target_system or target_system == "All" else target_system
    count = mark_csv_actions_status(db, new_status="Applied", target_system=target)
    label = target_system or "All systems"
    return _redirect("/exports", f"Marked {count} CSV update(s) as Applied.", "info")
