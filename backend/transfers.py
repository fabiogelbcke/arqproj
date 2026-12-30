"""Aggregate transfer telemetry, without file names, URLs or visitor identities: a
visitor's download carries only the day's anonymous visitor id (backend.analytics)."""

import logging
from contextlib import aclosing

from backend.analytics import AnalyticsEvent, visitor_id, visitor_properties

log = logging.getLogger(__name__)


def link_given(request, project, size: int, source: str, *, staff: bool = False) -> None:
    """A download the browser fetches from the bucket itself (A50): the app sees
    only the link it gave, so `bytes` is the file's whole size and `complete` is
    left out."""
    _capture(request, project, source, staff, {"bytes": size, "delivery": "link"})


async def measured(request, project, chunks, source: str, *, staff: bool = False):
    sent = 0
    complete = False
    try:
        async with aclosing(chunks):
            async for chunk in chunks:
                sent += len(chunk)
                yield chunk
        complete = True
    finally:
        _capture(request, project, source, staff, {"bytes": sent, "complete": complete})


def _capture(request, project, source: str, staff: bool, measures: dict) -> None:
    client = getattr(request.app.state, "posthog", None)
    if client is None:
        return
    try:
        client.capture(
            AnalyticsEvent.FILE_TRANSFER,
            distinct_id=(
                f"tenant:{project.tenant_id}" if staff else f"visitor:{visitor_id(request)}"
            ),
            properties=visitor_properties(request, project.tenant_id)
            | {"viewer": "staff" if staff else "visitor", "source": source}
            | measures,
        )
    except Exception:
        # Analytics must never turn a successful download into a failure.
        log.exception("transfer telemetry failed: tenant=%s", project.tenant_id)
