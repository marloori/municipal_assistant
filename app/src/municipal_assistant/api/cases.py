"""`GET /api/cases/{case_reference}`: the case panel of the web UI (docs/ui-api.md, D-025).

Read-only, for help-desk staff and administrators. The browser never sees the
case-service token: the backend makes the call and returns the case in the case
service's shape. Every lookup is audited (`case_view`), because a case record is
personal data.

| Case service | This endpoint |
| --- | --- |
| 200 | 200, the case |
| 404 | 404 |
| unavailable (503, timeout, connection error) | 503, saying that this does not mean the case is missing |
| token refused (401, 403) | 502, a configuration problem of the backend |
| any other unexpected answer | 502 |
| not configured (no token) | 503 |
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request

from municipal_assistant.api.auth import record_event, require_roles
from municipal_assistant.cases.client import (
    REFERENCE_MAX,
    CaseNotFound,
    CaseServiceError,
    CaseTokenRefused,
    CaseUnavailable,
)
from municipal_assistant.cases.models import Case
from municipal_assistant.db.users import User

logger = logging.getLogger(__name__)

router = APIRouter()

Staff = Annotated[User, Depends(require_roles("helpdesk", "admin"))]
Reference = Annotated[str, Path(min_length=1, max_length=REFERENCE_MAX)]

UNAVAILABLE = "The case service is unavailable. This does not mean the case is missing."


@router.get("/api/cases/{case_reference}", response_model=Case)
def read_case(request: Request, case_reference: Reference, user: Staff) -> Case:
    """The full case: status, report, observations, appointment date and notes."""

    def audit(outcome: str) -> None:
        record_event(request, "case_view", outcome, user=user, target=case_reference)

    client = request.app.state.services.cases
    if client is None:
        audit("error:not_configured")
        raise HTTPException(503, UNAVAILABLE)
    try:
        case = client.get_case(case_reference)
    except CaseNotFound as error:
        audit("not_found")
        raise HTTPException(404, "No case with this reference.") from error
    except CaseUnavailable as error:
        audit("error:unavailable")
        raise HTTPException(503, UNAVAILABLE) from error
    except CaseTokenRefused as error:
        logger.error("The case service refused the backend's token: check CASE_SERVICE_TOKEN.")
        audit("error:token_refused")
        raise HTTPException(502, "The case service refused the assistant's credentials.") from error
    except CaseServiceError as error:
        logger.error("Unexpected answer from the case service: %s", error)
        audit("error:unexpected")
        raise HTTPException(502, "Unexpected answer from the case service.") from error
    audit("ok")
    return case
