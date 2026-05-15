def normalize(value: str | None) -> str:
    return (value or "").strip().lower()


def detect_asset_tag_mismatch(scanned: dict, expected: dict) -> bool:
    scanned_asset_tag = normalize(scanned.get("asset_tag"))
    expected_asset_tag = normalize(expected.get("asset_tag"))
    if not scanned_asset_tag or not expected_asset_tag:
        return False
    return scanned_asset_tag != expected_asset_tag


def detect_serial_mismatch(scanned: dict, expected: dict) -> bool:
    scanned_serial = normalize(scanned.get("serial_number"))
    expected_serial = normalize(expected.get("serial_number"))
    if not scanned_serial or not expected_serial:
        return False
    return scanned_serial != expected_serial


def detect_location_mismatch(current_location: str | None, expected_location: str | None) -> bool:
    left = normalize(current_location)
    right = normalize(expected_location)
    if not left or not right:
        return False
    return left != right


def compare_scanned_to_expected(scanned: dict, expected_items: list[dict]) -> dict:
    serial = normalize(scanned.get("serial_number"))
    asset_tag = normalize(scanned.get("asset_tag"))
    serial_matches: list[dict] = []
    asset_matches: list[dict] = []

    for expected in expected_items:
        if serial and normalize(expected.get("serial_number")) == serial:
            serial_matches.append(expected)
        if asset_tag and normalize(expected.get("asset_tag")) == asset_tag:
            asset_matches.append(expected)

    matched = serial_matches[0] if serial_matches else (asset_matches[0] if asset_matches else None)
    if not matched:
        return {"status": None, "matched_expected": None, "notes": "No expected inventory match."}

    serial_mismatch = detect_serial_mismatch(scanned, matched)
    asset_mismatch = detect_asset_tag_mismatch(scanned, matched)
    if serial_mismatch or asset_mismatch:
        return {
            "status": "Mismatch - Review",
            "matched_expected": matched,
            "notes": "Matched expected item but identifier mismatch detected.",
        }

    return {
        "status": "Present - Matched",
        "matched_expected": matched,
        "notes": "Matched expected inventory by serial or asset tag.",
    }


def build_recommendation(scanned: dict, expected_result: dict, google_result: dict | None, incident_result: dict | None) -> dict:
    messages: list[str] = []
    status = expected_result.get("status")

    if not scanned.get("asset_tag") and not scanned.get("serial_number"):
        messages.append("Missing identifier - cannot validate")

    if status:
        messages.append(status)

    if status in {"Present - Unexpected", "Mismatch - Review", "Unknown - Review"}:
        if google_result and google_result.get("found"):
            messages.append("Found in Google Admin under different OU/location")
        if incident_result and incident_result.get("found"):
            messages.append("Found in Incident IQ under different location")

    if status == "Unknown - Review":
        messages.append("Asset not found in expected inventory or fallback lookup")

    if not messages:
        messages.append("Validated - no update needed")

    if any("mismatch" in item.lower() for item in messages):
        severity = "Conflict"
    elif any("not found" in item.lower() for item in messages):
        severity = "Not Found"
    elif any("missing identifier" in item.lower() for item in messages):
        severity = "Review"
    elif messages == ["Validated - no update needed"]:
        severity = "Match"
    else:
        severity = "Review"

    return {
        "summary": "; ".join(messages),
        "messages": messages,
        "severity": severity,
    }
