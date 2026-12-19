"""DB rows -> JSON dicts for the API and WebSocket events."""
from __future__ import annotations

from app.db import CheckRun, Notification, Search, jload


def _effective(s: Search) -> int:
    from app.scheduler import effective_interval_s
    return effective_interval_s(s)


def search_out(s: Search) -> dict:
    sessions = jload(s.sessions_json, [])
    return {
        "id": s.id, "country": s.country, "city": s.city, "interval_s": s.interval_s, "status": s.status,
        "alert_every_check": s.alert_every_check, "require_speaking": s.require_speaking,
        "created_at": s.created_at,
        "next_check_at": s.next_check_at, "last_check_at": s.last_check_at, "last_result": s.last_result,
        "last_error": s.last_error, "last_found_at": s.last_found_at,
        "checks_count": s.checks_count, "ok_count": s.ok_count, "found_count": s.found_count,
        "success_rate": round(100 * s.ok_count / s.checks_count) if s.checks_count else None,
        "sessions": sessions, "closest": sessions[0] if sessions else None,
        "speaking_sessions": sum(1 for x in sessions if x.get("has_speaking")),
        "same_streak": s.same_streak or 0,
        "effective_interval_s": _effective(s),
        "closest_with_speaking": next((x for x in sessions if x.get("has_speaking")), None),
    }


def run_out(r: CheckRun) -> dict:
    return {
        "id": r.id, "search_id": r.search_id, "country": r.country, "city": r.city,
        "started_at": r.started_at, "finished_at": r.finished_at, "duration_s": r.duration_s,
        "status": r.status, "sessions_count": r.sessions_count, "new_count": r.new_count,
        "speaking_count": r.speaking_count, "error": r.error,
    }


def notification_out(n: Notification, search: Search | None = None) -> dict:
    sessions = jload(n.sessions_json, [])
    return {
        "id": n.id, "search_id": n.search_id, "created_at": n.created_at, "kind": n.kind, "title": n.title,
        "body": n.body, "sessions": sessions, "new_keys": jload(n.new_keys_json, []),
        "read": n.read, "sound_on": n.sound_on and not n.read,
        "search_label": f"{search.city}, {search.country}" if search else None,
    }


def profile_out(p) -> dict:
    """Booking profile for the UI. The password is never sent back, only whether one is saved."""
    import json as _json

    from app.db import dec
    details = _json.loads(dec(p.details_enc) or "{}") if p is not None else {}
    if p is None:
        return {"exists": False, "enabled": False, "email": "", "password_set": False, "details": {},
                "date_from": None, "date_to": None, "accept_terms": False, "pay_method": "offline", "accept_facial": False, "status": "idle", "last_message": None,
                "login_ok_at": None}
    return {
        "exists": True, "search_id": p.search_id, "enabled": p.enabled, "email": p.email,
        "password_set": bool(p.password_enc), "details": details,
        "date_from": p.date_from, "date_to": p.date_to, "accept_terms": p.accept_terms,
        "pay_method": p.pay_method or "offline", "accept_facial": bool(p.accept_facial),
        "status": p.status, "last_message": p.last_message, "login_ok_at": p.login_ok_at,
    }


def attempt_out(a) -> dict:
    return {
        "id": a.id, "search_id": a.search_id, "started_at": a.started_at, "finished_at": a.finished_at,
        "duration_s": a.duration_s, "status": a.status, "session": jload(a.session_json, {}),
        "message": a.message, "steps": jload(a.steps_json, []), "debug_path": a.debug_path,
    }
