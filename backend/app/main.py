"""FastAPI app: REST API for the React dashboard + WebSocket live events + the scheduler.

Run (from backend/, ONE process only — the scheduler lives inside it):
    .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
API docs: http://127.0.0.1:8000/docs
"""
from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from typing import Literal
from datetime import date, datetime

from fastapi import Depends, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import booker, config, scraper
from app.db import BookingAttempt, BookingProfile, CheckRun, Notification, Search, SessionLocal, dec, enc, init_db
from app.events import _default, bus
from app.scheduler import Scheduler, stop_all_searches
from app.serializers import attempt_out, notification_out, profile_out, run_out, search_out

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("ielts.api")

scheduler = Scheduler(bus)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    stopped = stop_all_searches()  # never resume an old run by itself: the city may not exist any more
    if stopped:
        log.info("Startup: %d search(es) from the previous run left stopped — press Start to resume", stopped)
    bus.attach(asyncio.get_running_loop())
    scheduler.start()
    yield
    scheduler.shutdown()


app = FastAPI(title="IELTS Academic notifier", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"])


def get_db():
    with SessionLocal() as db:
        yield db


# ------------------------------------------------------------------ schemas

class SearchIn(BaseModel):
    country: str = Field(min_length=2, max_length=100)
    city: str = Field(min_length=2, max_length=100)
    interval_s: int = Field(default=config.DEFAULT_INTERVAL_S, ge=config.MIN_INTERVAL_S, le=3600)
    alert_every_check: bool = False
    require_speaking: bool = True
    start: bool = True

    @field_validator("country", "city")
    @classmethod
    def _strip(cls, v: str) -> str:
        return " ".join(v.split())


class SearchPatch(BaseModel):
    interval_s: int | None = Field(default=None, ge=config.MIN_INTERVAL_S, le=3600)
    alert_every_check: bool | None = None
    require_speaking: bool | None = None


def _search(db: Session, search_id: int) -> Search:
    s = db.get(Search, search_id)
    if s is None:
        raise HTTPException(404, "Search not found")
    return s


def _publish_search(s: Search) -> None:
    bus.publish("search_updated", search=search_out(s))


# ------------------------------------------------------------------ searches

def _with_booking(db: Session, searches: list[Search]) -> list[dict]:
    profiles = {p.search_id: p for p in db.scalars(select(BookingProfile))}
    out = []
    for s in searches:
        d = search_out(s)
        p = profiles.get(s.id)
        d["booking"] = {"enabled": p.enabled, "status": p.status, "date_from": p.date_from, "date_to": p.date_to,
                        "last_message": p.last_message} if p else None
        out.append(d)
    return out


@app.get("/api/searches")
def list_searches(db: Session = Depends(get_db)):
    return _with_booking(db, list(db.scalars(select(Search).order_by(Search.created_at))))


@app.post("/api/searches", status_code=201)
def create_search(body: SearchIn, db: Session = Depends(get_db)):
    s = Search(country=body.country, city=body.city, interval_s=body.interval_s,
               alert_every_check=body.alert_every_check, require_speaking=body.require_speaking,
               status="running" if body.start else "stopped",
               next_check_at=datetime.now() if body.start else None)
    db.add(s)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, f"{body.city}, {body.country} is already watched") from None
    _publish_search(s)
    return search_out(s)


@app.patch("/api/searches/{search_id}")
def update_search(search_id: int, body: SearchPatch, db: Session = Depends(get_db)):
    s = _search(db, search_id)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(s, k, v)
    db.commit()
    _publish_search(s)
    return search_out(s)


@app.delete("/api/searches/{search_id}", status_code=204)
def delete_search(search_id: int, db: Session = Depends(get_db)):
    s = _search(db, search_id)
    db.delete(s)
    db.commit()
    bus.publish("search_deleted", search_id=search_id)


@app.post("/api/searches/{search_id}/start")
def start_search(search_id: int, db: Session = Depends(get_db)):
    s = _search(db, search_id)
    s.status, s.next_check_at, s.seen_keys_json = "running", datetime.now(), "[]"
    s.same_streak, s.dates_sig = 0, None   # start at the normal pace
    db.commit()
    _publish_search(s)
    return search_out(s)


@app.post("/api/searches/{search_id}/stop")
def stop_search(search_id: int, db: Session = Depends(get_db)):
    s = _search(db, search_id)
    s.status, s.next_check_at = "stopped", None
    db.commit()
    _publish_search(s)
    return search_out(s)


@app.post("/api/searches/{search_id}/check-now")
def check_now(search_id: int, db: Session = Depends(get_db)):
    s = _search(db, search_id)
    if s.status != "running":
        raise HTTPException(409, "Start the search first")
    s.next_check_at = datetime.now()
    db.commit()
    scheduler.check_now()
    _publish_search(s)
    return search_out(s)


@app.get("/api/runs")
def list_runs(search_id: int | None = None, limit: int = Query(100, le=1000), db: Session = Depends(get_db)):
    q = select(CheckRun).order_by(CheckRun.id.desc()).limit(limit)
    if search_id is not None:
        q = q.where(CheckRun.search_id == search_id)
    return [run_out(r) for r in db.scalars(q)]


# ------------------------------------------------------------------ auto-book

DETAIL_KEYS = ("first_name", "last_name", "date_of_birth", "gender", "nationality", "first_language", "phone",
               "id_type", "id_number", "id_expiry", "issuing_authority", "address", "city", "postcode",
               "country_residence", "years_english", "education_level", "occupation_level", "occupation_sector",
               "reason_for_test", "destination_country")


class BookingIn(BaseModel):
    enabled: bool = False
    email: str = Field(default="", max_length=200)
    password: str | None = None            # None / "" = keep the saved one
    details: dict = {}
    extra: dict[str, str] = {}             # label keyword -> answer, for questions the rules don't know
    date_from: date | None = None
    date_to: date | None = None
    accept_terms: bool = False
    accept_facial: bool = False
    pay_method: Literal["offline", "online", "none"] = "offline"

    @field_validator("details")
    @classmethod
    def _details(cls, v: dict) -> dict:
        return {k: str(v.get(k) or "").strip() for k in DETAIL_KEYS}


def _profile(db: Session, search_id: int) -> BookingProfile | None:
    return db.scalar(select(BookingProfile).where(BookingProfile.search_id == search_id))


@app.get("/api/searches/{search_id}/booking")
def get_booking(search_id: int, db: Session = Depends(get_db)):
    _search(db, search_id)
    return profile_out(_profile(db, search_id))


@app.put("/api/searches/{search_id}/booking")
def save_booking(search_id: int, body: BookingIn, db: Session = Depends(get_db)):
    s = _search(db, search_id)
    p = _profile(db, search_id) or BookingProfile(search_id=search_id)
    if body.date_from and body.date_to and body.date_from > body.date_to:
        raise HTTPException(422, "'From' date is after 'To' date")
    if body.enabled:
        missing = [k for k, ok in (("e-mail", body.email), ("password", body.password or p.password_enc),
                                   ("period from", body.date_from), ("period to", body.date_to)) if not ok]
        if missing:
            raise HTTPException(422, f"To turn auto-book on, fill: {', '.join(missing)}")
    p.enabled, p.email, p.accept_terms = body.enabled, body.email.strip(), body.accept_terms
    p.date_from, p.date_to = body.date_from, body.date_to
    p.pay_method, p.accept_facial = body.pay_method, body.accept_facial
    if body.enabled and body.pay_method != "none" and not body.accept_terms:
        raise HTTPException(422, "To click 'Pay' automatically the bot must tick the IELTS terms: tick 'I accept the "
                                 "British Council booking terms' (or choose 'Stop before paying')")
    if body.password:
        p.password_enc = enc(body.password)
    details = {**body.details, "extra": {k.strip(): v.strip() for k, v in body.extra.items() if k.strip() and v.strip()}}
    p.details_enc = enc(json.dumps(details, ensure_ascii=False))
    if body.enabled and p.status in ("booked", "payment_pending", "needs_action", "uncertain", "failed"):
        p.status, p.last_message = "idle", None   # re-armed by you
    db.add(p)
    db.commit()
    bus.publish("booking_updated", search_id=s.id)
    return profile_out(p)


@app.post("/api/searches/{search_id}/booking/test-login")
async def booking_test_login(search_id: int):
    with SessionLocal() as db:
        p = _profile(db, search_id)
        if p is None or not p.email or not p.password_enc:
            raise HTTPException(422, "Save the e-mail and password first")
        email, password = p.email, dec(p.password_enc) or ""
    try:
        msg = await _in_worker(lambda d: booker.test_login(d, email, password))
    except HTTPException:
        raise
    with SessionLocal() as db:
        p = _profile(db, search_id)
        p.login_ok_at = datetime.now()
        db.commit()
    return {"ok": True, "message": msg}


@app.get("/api/bookings")
def list_bookings(search_id: int | None = None, limit: int = Query(100, le=500), db: Session = Depends(get_db)):
    q = select(BookingAttempt).order_by(BookingAttempt.id.desc()).limit(limit)
    if search_id is not None:
        q = q.where(BookingAttempt.search_id == search_id)
    return [attempt_out(a) for a in db.scalars(q)]


# ------------------------------------------------------------------ locations (need the browser)

def _load_locations() -> dict:
    try:
        return json.loads(config.LOCATIONS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"countries": [], "cities": {}}


def _save_locations(data: dict) -> None:
    config.LOCATIONS_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


async def _in_worker(fn):
    if scheduler.state["state"] == "paused" and "block" in (scheduler.state["pause_reason"] or "").lower():
        raise HTTPException(423, "The site blocked the scraper: wait for the pause to end")
    try:
        return await asyncio.wait_for(asyncio.wrap_future(scheduler.submit(fn)), timeout=240)
    except scraper.NotFoundError as exc:
        raise HTTPException(404, str(exc)) from None
    except booker.BookingStop as exc:
        raise HTTPException(400, exc.message) from None
    except scraper.ScraperError as exc:
        raise HTTPException(502, f"{exc.kind}: {exc}") from None
    except asyncio.TimeoutError:
        raise HTTPException(504, "Chrome took too long") from None
    except Exception as exc:  # noqa: BLE001 (Chrome crashed, etc.)
        log.exception("Location job failed")
        raise HTTPException(502, f"{type(exc).__name__}: {str(exc).splitlines()[0][:200] if str(exc) else ''}") from None


@app.get("/api/locations/countries")
async def countries(refresh: bool = False):
    data = _load_locations()
    if data["countries"] and not refresh:
        return {"countries": data["countries"], "cached": True}
    names = await _in_worker(scraper.list_countries)
    data = _load_locations()
    data["countries"] = names
    _save_locations(data)
    return {"countries": names, "cached": False}


@app.get("/api/locations/cities")
async def cities(country: str, refresh: bool = False):
    data = _load_locations()
    if data["cities"].get(country) and not refresh:
        return {"country": country, "cities": data["cities"][country], "cached": True}
    names = await _in_worker(lambda d: scraper.cities_for(d, country))
    data = _load_locations()
    data["cities"][country] = names
    _save_locations(data)
    return {"country": country, "cities": names, "cached": False}


# ------------------------------------------------------------------ notifications

@app.get("/api/notifications")
def list_notifications(unread: bool = False, limit: int = Query(200, le=1000), db: Session = Depends(get_db)):
    q = select(Notification).order_by(Notification.id.desc()).limit(limit)
    if unread:
        q = q.where(Notification.read.is_(False))
    searches = {s.id: s for s in db.scalars(select(Search))}
    return [notification_out(n, searches.get(n.search_id)) for n in db.scalars(q)]


def _note(db: Session, note_id: int) -> Notification:
    n = db.get(Notification, note_id)
    if n is None:
        raise HTTPException(404, "Notification not found")
    return n


@app.post("/api/notifications/{note_id}/read")
def read_notification(note_id: int, db: Session = Depends(get_db)):
    n = _note(db, note_id)
    n.read, n.sound_on = True, False
    db.commit()
    bus.publish("notification_updated", id=note_id)
    return notification_out(n)


@app.post("/api/notifications/{note_id}/stop-sound")
def stop_sound(note_id: int, db: Session = Depends(get_db)):
    n = _note(db, note_id)
    n.sound_on = False
    db.commit()
    bus.publish("notification_updated", id=note_id)
    return notification_out(n)


@app.post("/api/notifications/stop-sound-all")
def stop_sound_all(db: Session = Depends(get_db)):
    for n in db.scalars(select(Notification).where(Notification.sound_on.is_(True))):
        n.sound_on = False
    db.commit()
    bus.publish("sound_stopped_all")
    return {"ok": True}


@app.post("/api/notifications/read-all")
def read_all(db: Session = Depends(get_db)):
    for n in db.scalars(select(Notification).where(Notification.read.is_(False))):
        n.read, n.sound_on = True, False
    db.commit()
    bus.publish("sound_stopped_all")
    return {"ok": True}


# ------------------------------------------------------------------ worker + stats

@app.get("/api/worker")
def worker():
    return scheduler.snapshot()


@app.post("/api/worker/pause")
def pause_worker():
    scheduler.pause(None, "Paused by you")
    return scheduler.snapshot()


@app.post("/api/worker/resume")
def resume_worker():
    scheduler.resume()
    return scheduler.snapshot()


@app.post("/api/worker/new-profile")
def new_profile():
    """Switch Chrome to the next profile now (e.g. the current one is blocked)."""
    if scheduler.state["state"] in ("checking", "loading"):
        raise HTTPException(409, "A check is running: try again in a few seconds")
    scheduler.switch_profile("switched by you")
    return scheduler.snapshot()


@app.get("/api/stats")
def stats(db: Session = Depends(get_db)):
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    runs = list(db.scalars(select(CheckRun).where(CheckRun.started_at >= today)))
    done = [r for r in runs if r.finished_at]
    by_hour = [{"hour": h, "checks": 0, "found": 0, "errors": 0} for h in range(24)]
    for r in done:
        b = by_hour[r.started_at.hour]
        b["checks"] += 1
        if r.status == "available":
            b["found"] += 1
        elif r.status not in ("none", "no_speaking"):
            b["errors"] += 1
    searches = list(db.scalars(select(Search).order_by(Search.created_at)))
    unread = db.scalar(select(func.count()).select_from(Notification).where(Notification.read.is_(False)))
    last_found = db.scalar(select(func.max(Search.last_found_at)))
    durations = [r.duration_s for r in done if r.duration_s and r.status in ("available", "none", "no_speaking")]
    return {
        "totals": {
            "searches": len(searches),
            "running": sum(s.status == "running" for s in searches),
            "checks_today": len(done),
            "ok_today": sum(r.status in ("available", "none", "no_speaking") for r in done),
            "found_today": sum(r.status == "available" for r in done),
            "no_speaking_today": sum(r.status == "no_speaking" for r in done),
            "blocked_today": sum(r.status == "blocked" for r in done),
            "notifications_unread": unread,
            "last_found_at": last_found,
            "avg_check_s": round(sum(durations) / len(durations), 1) if durations else None,
        },
        "by_hour": by_hour,
        "searches": _with_booking(db, searches),
        "worker": scheduler.snapshot(),
    }


# ------------------------------------------------------------------ live events

@app.websocket("/ws")
async def ws(websocket: WebSocket):
    await websocket.accept()
    q = bus.subscribe()
    try:
        await websocket.send_text(json.dumps({"type": "worker", "worker": scheduler.snapshot()}, default=_default))
        while True:
            msg = await q.get()
            await websocket.send_text(msg)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        bus.unsubscribe(q)
