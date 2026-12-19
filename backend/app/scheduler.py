"""Background worker: one Chrome, one check at a time, each running search on its own interval.

Rules (same approach as the cita previa scraper)
- Each search is checked every `interval_s` x random jitter (0.85-1.3): never a fixed rhythm.
- At least MIN_GAP_BETWEEN_CHECKS seconds between two checks, all searches together.
- Site block ("Access Denied") -> Chrome restarted + worker paused BLOCK_PAUSE_MIN, doubled for each
  block in a row (cap MAX_BLOCK_PAUSE_MIN). Only a successful check resets it.
- ERRORS_BEFORE_RESTART errors in a row -> Chrome restarted. Errors retry at the normal interval.
- Country/city not offered by the site -> that search is stopped + attention notification.
- Chrome is closed after IDLE_CLOSE_BROWSER_MIN without running searches.
- One-off jobs (load countries / cities for the form) run between checks on the same Chrome.
"""
from __future__ import annotations

import json
import logging
import queue
import random
import threading
import time
from concurrent.futures import Future
from datetime import datetime, timedelta
from typing import Callable

from sqlalchemy import select

from app import booker, config, notifier, scraper
from app.db import BookingAttempt, BookingProfile, CheckRun, Notification, Search, SessionLocal, dec, jload
from app.events import EventBus
from app.serializers import attempt_out, notification_out, profile_out, run_out, search_out

log = logging.getLogger("ielts.scheduler")


def update_cached_cities(country: str, cities: list[str]) -> None:
    """The site changed its city list: refresh the cache used by the 'New search' form."""
    try:
        data = json.loads(config.LOCATIONS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {"countries": [], "cities": {}}
    data.setdefault("cities", {})[country] = cities
    config.LOCATIONS_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def effective_interval_s(s: Search) -> int:
    base = max(config.MIN_INTERVAL_S, s.interval_s)
    if not s.same_streak:
        return base
    minutes = min(config.SAME_DATES_FIRST_MIN + (s.same_streak - 1) * config.SAME_DATES_STEP_MIN,
                  config.SAME_DATES_MAX_MIN)
    return max(base, minutes * 60)


def stop_all_searches() -> int:
    """Called at startup: searches from an old run stay stopped until you start them again."""
    with SessionLocal() as db:
        rows = list(db.scalars(select(Search).where(Search.status == "running")))
        for s in rows:
            s.status, s.next_check_at = "stopped", None
        db.commit()
        return len(rows)


class Scheduler:
    def __init__(self, bus: EventBus) -> None:
        self.bus = bus
        self._jobs: queue.Queue[tuple[Callable, Future]] = queue.Queue()
        self._driver = None
        self._driver_last_used = 0.0
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._next_allowed = datetime.min
        self._blocks_in_row = 0
        self._errors_in_row = 0
        self._hold: tuple[float | None, str] | None = None   # pause to apply after the check (booking)
        self._profile_index = self._load_profile_index()
        self._good_checks_on_profile = 0
        self._just_switched = False   # True until the new profile has one good check
        self.state = {
            "state": "idle",          # idle | checking | loading | paused | stopped
            "current_search_id": None,
            "current_label": None,
            "paused_until": None,     # None + paused = until manual resume
            "pause_reason": None,
            "last_check_at": None,
            "last_status": None,
            "checks_total": 0,
            "browser_open": False,
            "profile": None,          # e.g. "profile-2"
            "profile_switches": 0,
            "started_at": None,
        }

    # ------------------------------------------------------------ control
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self.state.update(state="idle", started_at=datetime.now(), profile=self._profile_dir().name)
        self._thread = threading.Thread(target=self._loop, name="ielts-scheduler", daemon=True)
        self._thread.start()
        log.info("Scheduler started")

    def shutdown(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)
        self._close_driver()
        self.state["state"] = "stopped"

    def pause(self, minutes: float | None, reason: str) -> None:
        with self._lock:
            self.state.update(state="paused", pause_reason=reason,
                              paused_until=datetime.now() + timedelta(minutes=minutes) if minutes else None)
        log.warning("Worker paused (%s) until %s", reason, self.state["paused_until"] or "manual resume")
        self._emit_worker()

    def resume(self) -> None:
        with self._lock:
            self.state.update(state="idle", paused_until=None, pause_reason=None)
            self._next_allowed = datetime.now()
        self._emit_worker()

    def check_now(self) -> None:
        """Let the next due check run without waiting for the gap."""
        with self._lock:
            self._next_allowed = datetime.now()

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self.state, next_allowed_at=self._next_allowed if self._next_allowed > datetime.min else None)

    def submit(self, fn: Callable) -> Future:
        """Run fn(driver) in the worker thread (between checks). Returns a Future."""
        fut: Future = Future()
        self._jobs.put((fn, fut))
        return fut

    def _emit_worker(self) -> None:
        self.bus.publish("worker", worker=self.snapshot())

    def _set(self, **kw) -> None:
        with self._lock:
            self.state.update(kw)
        self._emit_worker()

    # ------------------------------------------------------------ browser
    # ------------------------------------------------------------ profiles
    def _state_file(self):
        return config.DATA_DIR / config.STATE_FILE_NAME

    def _load_profile_index(self) -> int:
        try:
            idx = int(json.loads(self._state_file().read_text(encoding="utf-8")).get("profile_index", 1))
        except (OSError, ValueError, TypeError):
            idx = 1
        return idx if 1 <= idx <= config.PROFILE_COUNT else 1

    def _profile_dir(self):
        if not config.ROTATE_ON_BLOCK:
            return config.CHROME_PROFILE_DIR
        return config.PROFILES_ROOT / f"profile-{self._profile_index}"

    def switch_profile(self, reason: str) -> str:
        """Close Chrome and move to the next profile folder (cycles 1..PROFILE_COUNT)."""
        self._close_driver()
        self._profile_index = self._profile_index % config.PROFILE_COUNT + 1
        self._good_checks_on_profile = 0
        self._just_switched = True
        try:
            self._state_file().write_text(json.dumps({"profile_index": self._profile_index}), encoding="utf-8")
        except OSError:
            log.exception("Could not save the profile index")
        name = self._profile_dir().name
        with self._lock:
            self.state["profile"] = name
            self.state["profile_switches"] += 1
        log.warning("Switched to Chrome %s (%s)", name, reason)
        self._emit_worker()
        return name

    def _driver_get(self):
        if self._driver is None:
            log.info("Starting Chrome (profile %s)", self._profile_dir())
            self._driver = scraper.make_driver(profile_dir=self._profile_dir())
            self._set(browser_open=True, profile=self._profile_dir().name)
        self._driver_last_used = time.monotonic()
        return self._driver

    def _close_driver(self) -> None:
        if self._driver is not None:
            try:
                self._driver.quit()
            except Exception:  # noqa: BLE001
                pass
            self._driver = None
            with self._lock:
                self.state["browser_open"] = False
            self._emit_worker()

    # ------------------------------------------------------------ loop
    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception:  # noqa: BLE001 - never let the thread die
                log.exception("Scheduler tick failed")
                self._close_driver()
                time.sleep(5)
            self._stop.wait(1.0)

    def _tick(self) -> None:
        # 1. one-off jobs first (the user is waiting on the form)
        try:
            fn, fut = self._jobs.get_nowait()
        except queue.Empty:
            fn = None
        if fn is not None:
            self._run_job(fn, fut)
            return

        now = datetime.now()
        if self.state["state"] == "paused":
            until = self.state["paused_until"]
            if until is None or now < until:
                return
            self.resume()

        if self._driver is not None and \
                time.monotonic() - self._driver_last_used > config.IDLE_CLOSE_BROWSER_MIN * 60:
            with SessionLocal() as db:
                running = db.scalar(select(Search.id).where(Search.status == "running").limit(1))
            if running is None:
                log.info("No running searches: closing Chrome")
                self._close_driver()

        if now < self._next_allowed:
            return
        with SessionLocal() as db:
            due = db.scalars(
                select(Search).where(Search.status == "running",
                                     (Search.next_check_at.is_(None)) | (Search.next_check_at <= now))
                .order_by(Search.next_check_at.is_not(None), Search.next_check_at).limit(1)
            ).first()
        if due is not None:
            self._check(due.id)

    def _run_job(self, fn: Callable, fut: Future) -> None:
        self._set(state="loading")
        try:
            fut.set_result(fn(self._driver_get()))
            self._errors_in_row = 0
        except scraper.BlockedError as exc:
            fut.set_exception(exc)
            self._close_driver()
        except Exception as exc:  # noqa: BLE001
            fut.set_exception(exc)
        finally:
            if self.state["state"] == "loading":
                self._set(state="idle")
            # Close the Chrome window opened just to read the lists, unless a search
            # is running (then it is reused for the next check) or more lists are queued.
            if self._jobs.empty() and not self._has_running_search():
                log.info("Lists loaded: closing Chrome")
                self._close_driver()

    @staticmethod
    def _has_running_search() -> bool:
        with SessionLocal() as db:
            return db.scalar(select(Search.id).where(Search.status == "running").limit(1)) is not None

    # ------------------------------------------------------------ one check
    def _check(self, search_id: int) -> None:
        with SessionLocal() as db:
            s = db.get(Search, search_id)
            if s is None or s.status != "running":
                return
            country, city = s.country, s.city
            run = CheckRun(search_id=s.id, country=country, city=city, started_at=datetime.now())
            db.add(run)
            db.commit()
            run_id = run.id
        self._set(state="checking", current_search_id=search_id, current_label=f"{city}, {country}")
        self.bus.publish("check_started", search_id=search_id)
        t0 = time.monotonic()
        result, error, kind = None, None, None
        try:
            result = scraper.check(self._driver_get(), country, city, details=True)
            kind = result.status
            if result.status == "available":
                self._maybe_book(search_id, result)   # immediately, on the page the check left open
        except scraper.NotFoundError as exc:
            kind, error = exc.kind, str(exc)
            if exc.what == "City" and exc.choices:
                update_cached_cities(country, exc.choices)
        except scraper.ScraperError as exc:
            kind, error = exc.kind, str(exc)
        except Exception as exc:  # noqa: BLE001 (browser crashed, etc.)
            kind, error = "error", f"{type(exc).__name__}: {str(exc).splitlines()[0][:300] if str(exc) else ''}"
            self._close_driver()
        duration = round(time.monotonic() - t0, 1)
        log.info("Check %s, %s -> %s (%.1fs)%s", city, country, kind, duration, f": {error}" if error else "")

        with self._lock:
            self.state["checks_total"] += 1
            self.state.update(last_check_at=datetime.now(), last_status=kind, current_search_id=None,
                              current_label=None, state="idle")
            self._next_allowed = datetime.now() + timedelta(seconds=config.MIN_GAP_BETWEEN_CHECKS)

        notes: list[Notification] = []
        with SessionLocal() as db:
            s = db.get(Search, search_id)
            run = db.get(CheckRun, run_id)
            run.finished_at, run.duration_s, run.status, run.error = datetime.now(), duration, kind, error
            if s is not None:
                s.checks_count += 1
                s.last_check_at = datetime.now()
                s.last_result = kind
                s.last_error = error
                jitter = random.uniform(*config.JITTER)
                s.next_check_at = datetime.now() + timedelta(seconds=max(config.MIN_INTERVAL_S, s.interval_s) * jitter)
                if result is not None:
                    s.ok_count += 1
                    notes += self._record_result(db, s, run, result)
                    s.next_check_at = datetime.now() + timedelta(seconds=self._next_interval(s, result) * jitter)
                elif kind == "not_found":
                    s.status = "stopped"
                    s.next_check_at = None
                    notes.append(self._attention(db, s, f"{city}, {country}: not offered by the site — search stopped",
                                                 error))
            db.commit()
            run_payload = run_out(run)
            search_payload = search_out(s) if s is not None else None
            note_payloads = [notification_out(n) for n in notes]

        self.bus.publish("check_finished", run=run_payload)
        if search_payload:
            self.bus.publish("search_updated", search=search_payload)
        for n in note_payloads:
            self.bus.publish("notification", notification=n)
            notifier.desktop(n["title"], n.get("body") or "", urgent=n["kind"] == "dates")

        # Block / error handling
        if kind == "blocked":
            old = self._profile_dir().name
            fresh_blocked = self._just_switched and self._good_checks_on_profile == 0
            if config.ROTATE_ON_BLOCK and not fresh_blocked:
                # The site flagged this profile after it worked fine: continue with a fresh one.
                new = self.switch_profile(f"site blocked {old}")
                self._blocks_in_row = 0
                self.pause(config.ROTATE_PAUSE_MIN, f"Site blocked {old}: switched to {new}")
                with SessionLocal() as db:
                    n = self._attention(db, None, f"Site blocked Chrome {old} — switched to {new}",
                                        f"Checks resume in {config.ROTATE_PAUSE_MIN} min with the new profile.")
                    db.commit()
                    payload = notification_out(n)
                self.bus.publish("notification", notification=payload)
                self._emit_worker()
                return
            # Blocked right away (even a fresh profile): not a profile problem -> long pause, no switch.
            self._blocks_in_row += 1
            minutes = min(config.BLOCK_PAUSE_MIN * 2 ** (self._blocks_in_row - 1), config.MAX_BLOCK_PAUSE_MIN)
            self._close_driver()
            self.pause(minutes, f"Site blocked the scraper ({self._blocks_in_row} in a row, {old})")
            if self._blocks_in_row >= 2:
                with SessionLocal() as db:
                    n = self._attention(db, None, f"Site blocked the scraper {self._blocks_in_row} times in a row",
                                        f"All searches paused {minutes} min.")
                    db.commit()
                    payload = notification_out(n)
                self.bus.publish("notification", notification=payload)
        elif result is not None:
            self._blocks_in_row = 0
            self._errors_in_row = 0
            self._good_checks_on_profile += 1
            self._just_switched = False
        elif kind != "not_found":
            self._errors_in_row += 1
            if self._errors_in_row >= config.ERRORS_BEFORE_RESTART:
                log.warning("%d errors in a row: restarting Chrome", self._errors_in_row)
                self._close_driver()
                self._errors_in_row = 0
        if self._hold is not None:
            minutes, reason = self._hold
            self._hold = None
            self.pause(minutes, reason)
        self._emit_worker()

    @staticmethod
    def _next_interval(s: Search, result: scraper.CheckResult) -> float:
        """Normal interval, or slower while the site shows exactly the same dates as last time."""
        sig = ""
        if result.status == "available":
            sig = "|".join(sorted(x.key() for x in result.sessions) or sorted(result.dates))
        s.same_streak = s.same_streak + 1 if sig and sig == s.dates_sig else 0
        s.dates_sig = sig or None
        return effective_interval_s(s)

    # ------------------------------------------------------------ auto-book
    def _maybe_book(self, search_id: int, result: scraper.CheckResult) -> None:
        with SessionLocal() as db:
            prof = db.scalar(select(BookingProfile).where(BookingProfile.search_id == search_id))
            if prof is None or not prof.enabled or prof.status in ("booked", "payment_pending", "booking"):
                return
            sessions = [x.to_dict() for x in result.sessions]
            target = booker.pick_session(sessions, prof.date_from, prof.date_to)
            if target is None:
                return
            details = json.loads(dec(prof.details_enc) or "{}")
            attempt = BookingAttempt(search_id=search_id, session_json=json.dumps(target, ensure_ascii=False))
            db.add(attempt)
            prof.status = "booking"
            db.commit()
            req = booker.BookingRequest(attempt_id=attempt.id, session=target, email=prof.email,
                                        password=dec(prof.password_enc) or "", details=details,
                                        accept_terms=prof.accept_terms, pay_method=prof.pay_method or "offline",
                                        accept_facial=bool(prof.accept_facial), country=result.country, city=result.city)
        self._set(state="booking")
        self.bus.publish("booking_started", search_id=search_id, session=target)
        log.warning("AUTO-BOOK %s %s for search %s", target["date"], target.get("time"), search_id)
        t0 = time.monotonic()
        out = booker.book(self._driver_get(), req)
        took = round(time.monotonic() - t0, 1)
        log.warning("Booking %s -> %s in %.1fs: %s", req.attempt_id, out.status, took, out.message)

        titles = {
            "booked": "✅ IELTS test BOOKED", "payment_pending": "💳 Seat held — PAY NOW in Chrome",
            "needs_action": "⚠ Booking needs you — finish in Chrome", "uncertain": "❓ Booking result uncertain — check in Chrome",
            "slot_gone": "Slot taken before booking finished", "login_failed": "Login refused — auto-book stopped",
            "failed": "Booking failed",
        }
        with SessionLocal() as db:
            a = db.get(BookingAttempt, req.attempt_id)
            a.status, a.message, a.finished_at, a.duration_s = out.status, out.message, datetime.now(), took
            a.steps_json, a.debug_path = json.dumps(out.steps, ensure_ascii=False), out.debug_path
            prof = db.scalar(select(BookingProfile).where(BookingProfile.search_id == search_id))
            s = db.get(Search, search_id)
            prof.last_message = out.message
            if out.status in ("slot_gone", "failed"):
                prof.status = "idle"                       # keep trying on the next checks
            else:
                prof.status = out.status
                prof.enabled = False                       # never book twice / never retry a login that failed
            if out.status in ("booked", "payment_pending", "uncertain") and s is not None:
                s.status, s.next_check_at = "stopped", None
            n = Notification(search_id=search_id, kind="booking" if out.status != "slot_gone" else "attention",
                             title=f"{titles.get(out.status, out.status)} — {s.city if s else ''}",
                             body=out.message, sessions_json=json.dumps([req.session], ensure_ascii=False),
                             sound_on=out.status in ("booked", "payment_pending", "needs_action", "uncertain"))
            db.add(n)
            db.commit()
            payloads = (attempt_out(a), profile_out(prof), notification_out(n, s), search_out(s) if s else None)
        self.bus.publish("booking_finished", attempt=payloads[0], profile=payloads[1])
        self.bus.publish("notification", notification=payloads[2])
        if payloads[3]:
            self.bus.publish("search_updated", search=payloads[3])
        notifier.desktop(payloads[2]["title"], out.message)
        if out.status in ("booked", "payment_pending", "needs_action", "uncertain"):
            # Leave Chrome exactly on that page for you: no more checks until you press Resume.
            self._hold = (None, f"Booking: {titles[out.status]} — press Resume when done")

    def _record_result(self, db, s: Search, run: CheckRun, result: scraper.CheckResult) -> list[Notification]:
        if result.status != "available":
            s.seen_keys_json = "[]"   # dates gone: the next ones are "new" again
            s.sessions_json = "[]"
            return []
        sessions = [x.to_dict() for x in result.sessions] or \
                   [{"date": d, "iso": d, "time": "", "venue": "", "price": "", "fmt": "", "speaking": None,
                     "has_speaking": None, "key": d} for d in result.dates]
        with_speaking = [x for x in sessions if x.get("has_speaking")]
        # Unknown Speaking info (None) still counts, so an alert is never missed because of the site's data.
        relevant = [x for x in sessions if x.get("has_speaking") is not False] if s.require_speaking else sessions
        keys = [x["key"] for x in relevant]
        seen = set(jload(s.seen_keys_json, []))
        new = [k for k in keys if k not in seen]
        s.seen_keys_json = json.dumps(keys)
        s.sessions_json = json.dumps(sessions, ensure_ascii=False)
        run.sessions_count, run.new_count, run.speaking_count = len(sessions), len(new), len(with_speaking)
        if not relevant:  # written-test dates exist, but none comes with a Speaking slot
            run.status = s.last_result = "no_speaking"
            with self._lock:
                self.state["last_status"] = "no_speaking"
            return []
        s.found_count += 1
        s.last_found_at = datetime.now()
        if not new and not s.alert_every_check:
            return []
        first = relevant[0]
        what = "date(s) with Speaking" if s.require_speaking else "date(s)"
        title = (f"{len(new)} new IELTS Academic {what} in {s.city}" if new else
                 f"{len(relevant)} IELTS Academic {what} still open in {s.city}")
        body = f"Closest: {first['date']} {first['time']} · {first['venue']}".strip(" ·")
        if first.get("speaking"):
            sp = first["speaking"][0]
            body += f" · Speaking {sp['date']} {sp['time']}"
        n = Notification(search_id=s.id, kind="dates", title=title, body=body,
                         sessions_json=json.dumps(relevant, ensure_ascii=False), new_keys_json=json.dumps(new))
        db.add(n)
        db.flush()
        return [n]

    @staticmethod
    def _attention(db, s: Search | None, title: str, body: str | None) -> Notification:
        n = Notification(search_id=s.id if s else None, kind="attention", title=title, body=body, sound_on=False)
        db.add(n)
        db.flush()
        return n
