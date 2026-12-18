"""
Core check-in/scan validation logic. Used by both the live scanner endpoint
and the offline-sync batch-replay endpoint, so duplicate-prevention behaves
identically whether a scan arrives in real time or hours later from a
device that just reconnected.
"""
import re

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from tickets.models import Ticket, TicketScanLog
from tickets.qr import verify_qr_payload


def _normalise_typed_code(code):
    """
    Codes typed at the gate: ignore spaces, dashes and case, and accept them
    with or without the NXV prefix ("nxv 7f22-89a5..." -> "NXV7F2289A5...").
    Only formatting is forgiven; a wrong character still doesn't match.
    """
    raw = (code or "").strip()
    cleaned = re.sub(r"[\s\-]", "", raw).upper()
    if re.fullmatch(r"[0-9A-F]{20}", cleaned):
        cleaned = "NXV" + cleaned
    return cleaned if re.fullmatch(r"NXV[0-9A-F]{20}", cleaned) else raw


@transaction.atomic
def process_scan(*, event, code, scanned_by, client_scanned_at=None, device_id=None, was_offline_sync=False):
    """
    Validates a scanned code against the database and records the attempt.
    Returns a dict: {result, message, ticket, checked_in_at, previously_scanned_by}

    Duplicate prevention: a ticket can only transition VALID -> USED once.
    select_for_update() locks the row so two near-simultaneous scans of the
    same QR (e.g. two scanners at different doors) cannot both succeed.
    """

    # The QR encodes "ticket_code.integrity_stamp"; raw barcode scans are
    # plain numeric codes with no stamp, so try QR verification first and
    # fall back to treating the raw value as a ticket_code or barcode_value.
    ticket_code = verify_qr_payload(code) or _normalise_typed_code(code)

    try:
        ticket = (
            Ticket.objects.select_for_update()
            .select_related("event", "ticket_type")
            .get(Q(ticket_code=ticket_code) | Q(barcode_value=ticket_code))
        )
    except Ticket.DoesNotExist:
        _log_scan(event, code, TicketScanLog.Result.INVALID, scanned_by, client_scanned_at, device_id, was_offline_sync, ticket=None)
        return {
            "result": TicketScanLog.Result.INVALID,
            "message": "Ticket code not recognized.",
            "ticket": None,
            "checked_in_at": None,
            "previously_scanned_by": None,
        }

    if ticket.event_id != event.id:
        _log_scan(event, code, TicketScanLog.Result.WRONG_EVENT, scanned_by, client_scanned_at, device_id, was_offline_sync, ticket=ticket)
        return {
            "result": TicketScanLog.Result.WRONG_EVENT,
            "message": f"This ticket belongs to a different event ('{ticket.event.title}').",
            "ticket": ticket,
            "checked_in_at": None,
            "previously_scanned_by": None,
        }

    if ticket.status in (Ticket.Status.CANCELLED, Ticket.Status.REFUNDED):
        _log_scan(event, code, TicketScanLog.Result.CANCELLED_TICKET, scanned_by, client_scanned_at, device_id, was_offline_sync, ticket=ticket)
        return {
            "result": TicketScanLog.Result.CANCELLED_TICKET,
            "message": f"This ticket has been {ticket.status} and is no longer valid.",
            "ticket": ticket,
            "checked_in_at": None,
            "previously_scanned_by": None,
        }

    if ticket.status == Ticket.Status.USED:
        _log_scan(event, code, TicketScanLog.Result.DUPLICATE, scanned_by, client_scanned_at, device_id, was_offline_sync, ticket=ticket)
        return {
            "result": TicketScanLog.Result.DUPLICATE,
            "message": f"Already checked in at {timezone.localtime(ticket.checked_in_at):%I:%M %p} by "
                       f"{ticket.checked_in_by.username if ticket.checked_in_by else 'unknown'}.",
            "ticket": ticket,
            "checked_in_at": ticket.checked_in_at,
            "previously_scanned_by": ticket.checked_in_by.username if ticket.checked_in_by else None,
        }

    # Valid, not yet used -> check in now.
    check_in_time = client_scanned_at if (was_offline_sync and client_scanned_at) else timezone.now()
    ticket.status = Ticket.Status.USED
    ticket.checked_in_at = check_in_time
    ticket.checked_in_by = scanned_by
    ticket.save(update_fields=["status", "checked_in_at", "checked_in_by"])

    _log_scan(event, code, TicketScanLog.Result.SUCCESS, scanned_by, client_scanned_at, device_id, was_offline_sync, ticket=ticket)

    name = ticket.holder_name or "Guest"
    return {
        "result": TicketScanLog.Result.SUCCESS,
        "message": f"Checked in: {name} ({ticket.ticket_type.name}).",
        "ticket": ticket,
        "checked_in_at": check_in_time,
        "previously_scanned_by": None,
    }


def peek_ticket(*, event, code):
    """
    Read-only look at a ticket: what a scan WOULD say, without checking it in
    or logging anything. Used when an attendee (not gate staff) scans their
    own QR with a phone camera, so testing a ticket never uses it up.
    """
    ticket_code = verify_qr_payload(code) or _normalise_typed_code(code)
    ticket = (Ticket.objects.select_related("event", "ticket_type")
              .filter(Q(ticket_code=ticket_code) | Q(barcode_value=ticket_code)).first())
    if not ticket:
        return {"result": TicketScanLog.Result.INVALID, "message": "Ticket code not recognized.", "ticket": None}
    if ticket.event_id != event.id:
        return {"result": TicketScanLog.Result.WRONG_EVENT,
                "message": f"This ticket belongs to a different event ('{ticket.event.title}').", "ticket": ticket}
    if ticket.status in (Ticket.Status.CANCELLED, Ticket.Status.REFUNDED):
        return {"result": TicketScanLog.Result.CANCELLED_TICKET,
                "message": f"This ticket has been {ticket.status} and is no longer valid.", "ticket": ticket}
    if ticket.status == Ticket.Status.USED:
        return {"result": TicketScanLog.Result.DUPLICATE,
                "message": f"Already checked in at {timezone.localtime(ticket.checked_in_at):%I:%M %p}.",
                "ticket": ticket}
    return {"result": "valid", "message": "Valid ticket — not checked in yet.", "ticket": ticket}


def _log_scan(event, scanned_code, result, scanned_by, client_scanned_at, device_id, was_offline_sync, ticket):
    try:
        TicketScanLog.objects.create(
            ticket=ticket,
            event=event,
            scanned_code=scanned_code[:40],
            result=result,
            scanned_by=scanned_by,
            client_scanned_at=client_scanned_at,
            was_offline_sync=was_offline_sync,
            device_id=device_id,
        )
    except Exception:
        pass  # Don't fail the scan if logging fails