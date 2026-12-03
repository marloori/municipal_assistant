"""FastAPI app of the dummy case service.

Endpoints follow the Delivery Pack contract exactly (docs/technical-documentation.md §2.2).
Checks run in this order: token (401), simulated outage (503), request body (422),
case reference (404). One exception: FastAPI parses the JSON before any check, so a body that is not valid JSON gets
422 even without a token. Nothing is read or written in that case. Error bodies are `{"detail": ...}`; clients must rely on the status code only, because the
hosted service's error bodies are not part of the contract.
"""

import secrets
import threading
import time
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, status

from dummy_cases.config import Settings
from dummy_cases.models import (
    Case,
    CaseSummary,
    FaultSettings,
    FollowUp,
    NewCase,
    NewFollowUp,
)
from dummy_cases.store import CaseStore, UnknownCase

NORMAL_SERVICE = FaultSettings(mode="none")


class FaultState:
    """The simulated fault, shared by all requests of the process."""

    def __init__(self, sleep: Callable[[float], None]) -> None:
        self._sleep = sleep
        self._lock = threading.Lock()
        self._current = NORMAL_SERVICE

    @property
    def current(self) -> FaultSettings:
        with self._lock:
            return self._current

    def set(self, fault: FaultSettings) -> None:
        with self._lock:
            self._current = fault

    def check_available(self) -> None:
        """Raise 503 while the service is set to `unavailable`."""
        if self.current.mode == "unavailable":
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Case data is unavailable.")

    def delay_reply(self) -> None:
        """In `slow` mode, wait after the work is done and before the reply is sent."""
        fault = self.current
        if fault.mode == "slow":
            self._sleep(fault.delay_s)


def create_app(
    settings: Settings | None = None,
    store: CaseStore | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> FastAPI:
    """Build the app. Tests pass their own settings, store and sleep function."""
    settings = settings or Settings()
    store = store or CaseStore(settings.dummy_cases_reference_start)
    faults = FaultState(sleep)
    expected_token = settings.case_service_token.get_secret_value().strip().encode()

    def require_token(authorization: Annotated[str | None, Header()] = None) -> None:
        scheme, _, token = (authorization or "").partition(" ")
        # compare_digest takes the same time wherever the first difference is.
        if scheme.lower() != "bearer" or not secrets.compare_digest(
            token.strip().encode(), expected_token
        ):
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Missing or invalid token.",
                headers={"WWW-Authenticate": "Bearer"},
            )

    def require_case_data() -> None:
        faults.check_available()

    app = FastAPI(
        title="Latentia dummy case service",
        description="Development stand-in for the hosted case service. Synthetic data only.",
        version="0.1.0",
    )

    @app.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        # Unauthenticated and unaffected by the simulated outage: it reports the process,
        # not the case data, so compose does not restart the service during an outage test.
        return {"status": "ok"}

    cases = APIRouter(
        prefix="/cases",
        tags=["cases"],
        dependencies=[Depends(require_token), Depends(require_case_data)],
    )

    @cases.get("", response_model=list[CaseSummary])
    def list_cases() -> list[CaseSummary]:
        summaries = store.list_summaries()
        faults.delay_reply()
        return summaries

    @cases.get("/{case_reference}", response_model=Case)
    def get_case(case_reference: str) -> Case:
        case = _find(store.get, case_reference)
        faults.delay_reply()
        return case

    @cases.post("", status_code=status.HTTP_201_CREATED, response_model=Case)
    def create_case(body: NewCase) -> Case:
        case = store.create(body)
        faults.delay_reply()
        return case

    @cases.post(
        "/{case_reference}/follow-ups",
        status_code=status.HTTP_201_CREATED,
        response_model=FollowUp,
    )
    def add_follow_up(case_reference: str, body: NewFollowUp) -> FollowUp:
        follow_up = _find(lambda ref: store.add_follow_up(ref, body), case_reference)
        faults.delay_reply()
        return follow_up

    app.include_router(cases)

    if settings.dummy_cases_test_controls:
        controls = APIRouter(
            prefix="/_test", tags=["test controls"], dependencies=[Depends(require_token)]
        )

        @controls.post("/reset", status_code=status.HTTP_204_NO_CONTENT)
        def reset() -> None:
            """Reload the seed (with new references unless the start is pinned), end any fault."""
            store.reset()
            faults.set(NORMAL_SERVICE)

        @controls.post("/outage", response_model=FaultSettings)
        def outage(body: FaultSettings | None = None) -> FaultSettings:
            """Set the simulated fault; an empty body means `unavailable`."""
            faults.set(body or FaultSettings())
            return faults.current

        app.include_router(controls)

    return app


def _find[T](lookup: Callable[[str], T], case_reference: str) -> T:
    try:
        return lookup(case_reference)
    except UnknownCase:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown case reference.") from None
