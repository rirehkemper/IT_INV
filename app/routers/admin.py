from fastapi import APIRouter, Request, Form
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.services.connector_factory import get_api_status, get_iiq_test_config, get_incident_iq_connector

router = APIRouter(prefix="/admin", tags=["admin"])

templates = Jinja2Templates(directory="app/templates")


@router.get("/api-status", response_class=HTMLResponse)
def api_status_page(request: Request):
    status = get_api_status()
    return templates.TemplateResponse(
        "api_status.html",
        {
            "request": request,
            "status": status,
        },
    )


@router.get("/iiq-test", response_class=HTMLResponse)
def iiq_test_page(request: Request):
    config = get_iiq_test_config()
    return templates.TemplateResponse(
        "iiq_test.html",
        {
            "request": request,
            "config": config,
        },
    )


@router.post("/iiq-test/test-connection", response_class=HTMLResponse)
async def iiq_test_connection(request: Request):
    connector = get_incident_iq_connector()
    
    result = {
        "test_type": "connection",
        "success": False,
        "status_code": None,
        "message": "Unknown",
    }
    
    if hasattr(connector, "_validate_read_config"):
        is_valid, error = connector._validate_read_config()
        if not is_valid:
            result["message"] = f"Configuration invalid: {error}"
            return templates.TemplateResponse(
                "iiq_test.html",
                {
                    "request": request,
                    "config": get_iiq_test_config(),
                    "test_result": result,
                },
            )
    
    if hasattr(connector, "test_connection"):
        response = connector.test_connection()
        result["status_code"] = response.get("status_code")
        result["success"] = response.get("success", False)
        result["message"] = response.get("message", "Unknown")
        result["item_count"] = response.get("item_count")
        result["total_rows"] = response.get("total_rows")
    elif hasattr(connector, "_request"):
        response = connector._request("POST", connector.asset_search_path, json_body={"Filters": [], "Paging": {"PageIndex": 0, "PageSize": 1}})
        result["status_code"] = response.get("status_code")
        result["success"] = response.get("success", False)
        result["message"] = response.get("message", "Unknown")
    
    return templates.TemplateResponse(
        "iiq_test.html",
        {
            "request": request,
            "config": get_iiq_test_config(),
            "test_result": result,
        },
    )


@router.post("/iiq-test/search-asset", response_class=HTMLResponse)
async def iiq_search_asset(request: Request, asset_tag: str = Form(None), serial_number: str = Form(None)):
    connector = get_incident_iq_connector()
    
    result = {
        "test_type": "search",
        "asset_tag": asset_tag,
        "serial_number": serial_number,
        "asset": None,
    }
    
    if hasattr(connector, "search_asset"):
        asset = connector.search_asset(asset_tag=asset_tag, serial_number=serial_number)
        result["asset"] = asset
    
    return templates.TemplateResponse(
        "iiq_test.html",
        {
            "request": request,
            "config": get_iiq_test_config(),
            "search_result": result,
        },
    )


@router.post("/iiq-test/list-by-location", response_class=HTMLResponse)
async def iiq_list_by_location(
    request: Request,
    location_id: str = Form(None),
    room_id: str = Form(None),
    location_name: str = Form(None),
    room_name: str = Form(None),
):
    connector = get_incident_iq_connector()

    result = {
        "test_type": "list_by_location",
        "location_id": location_id,
        "room_id": room_id,
        "location_name": location_name,
        "room_name": room_name,
        "assets": [],
    }

    if hasattr(connector, "list_assets_by_location"):
        assets = connector.list_assets_by_location(
            location_id=location_id,
            room_id=room_id,
            location_name=location_name,
            room_name=room_name,
        )
        result["assets"] = assets

    return templates.TemplateResponse(
        "iiq_test.html",
        {
            "request": request,
            "config": get_iiq_test_config(),
            "list_result": result,
        },
    )
