"""Octavius names what Google actually refused, so nobody is told to reconnect a working account."""
import httpx

from app.services.octavius import _drive_failure


def response(status, body):
    return httpx.Response(status, json=body)


def test_a_disabled_drive_api_is_not_reported_as_disconnected():
    resp = response(403, {"error": {"code": 403, "status": "PERMISSION_DENIED",
        "message": "Google Drive API has not been used in project 743280072170 before or it is disabled.",
        "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "SERVICE_DISABLED"}]}})
    failure = _drive_failure(resp, "google", "Drive listing failed")
    assert failure.stage == "google_api"
    assert "743280072170" in failure.error and "reconnecting will not help" in failure.error


def test_the_legacy_disabled_reason_is_recognised_too():
    resp = response(403, {"error": {"message": "Access Not Configured.", "errors": [{"reason": "accessNotConfigured"}]}})
    assert _drive_failure(resp, "google", "Drive listing failed").stage == "google_api"


def test_a_rejected_token_asks_for_a_reconnect():
    failure = _drive_failure(response(401, {"error": {"message": "Invalid Credentials"}}), "google", "Drive listing failed")
    assert failure.stage == "google" and "Reconnect" in failure.error


def test_any_other_refusal_carries_googles_message():
    resp = response(403, {"error": {"message": "The user's Drive storage quota has been exceeded.",
                                    "errors": [{"reason": "storageQuotaExceeded"}]}})
    failure = _drive_failure(resp, "upload", "Drive refused the upload")
    assert failure.stage == "upload" and failure.error == (
        "Drive refused the upload (403): The user's Drive storage quota has been exceeded.")
    assert _drive_failure(httpx.Response(500, text="oops"), "confirm", "Drive would not confirm the upload").error == (
        "Drive would not confirm the upload (500).")
