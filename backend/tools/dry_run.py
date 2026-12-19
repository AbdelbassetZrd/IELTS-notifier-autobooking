"""Dry run of auto-book on the REAL site, safe: it can't book anything.

    cd backend && .venv/bin/python -m tools.dry_run <search id>

Uses a separate, EMPTY Chrome profile (never logged in), does a real check of the search's city,
picks the session the bot would book in the saved period, then runs the bot's own steps:
Select a test -> Search for Speaking test -> Book your test -> STOPS on the login page.
Without a login nothing can be reserved. Screenshots go to data/debug/dryrun_*.
"""
from __future__ import annotations

import json
import sys
import time

from app import booker, config, scraper
from app.db import BookingProfile, Search, SessionLocal

DRY_PROFILE = config.PROFILES_ROOT / "dry-run"


def main(search_id: int) -> None:
    with SessionLocal() as db:
        s = db.get(Search, search_id)
        p = db.query(BookingProfile).filter_by(search_id=search_id).one_or_none()
        if s is None:
            sys.exit(f"No search {search_id}")
        country, city = s.country, s.city
        period = (p.date_from, p.date_to) if p else (None, None)
    print(f"Dry run: {city}, {country} — period {period[0]} -> {period[1]} (profile {DRY_PROFILE.name}, not logged in)")
    d = scraper.make_driver(profile_dir=DRY_PROFILE)
    try:
        t0 = time.monotonic()
        res = scraper.check(d, country, city, details=True)
        print(f"check: {res.status}, {len(res.sessions)} sessions in {time.monotonic() - t0:.1f}s")
        sessions = [x.to_dict() for x in res.sessions]
        target = booker.pick_session(sessions, *period)
        if target is None:
            print("No session with Speaking inside the period: the bot would NOT book now.")
            target = booker.pick_session(sessions, None, None)
            if target is None:
                return
            print(f"(testing the steps on the closest session instead: {target['date']} {target['time']})")
        else:
            print(f"The bot would book: {target['date']} {target['time']} · Speaking "
                  f"{(target.get('speaking') or [{}])[0].get('time', '?')}")
        t1 = time.monotonic()
        booker.select_session(d, target)
        print(f"  select a test -> {d.current_url} ({time.monotonic() - t1:.1f}s)")
        scraper.save_debug(d, "dryrun_1_test_details")
        speaking = booker.choose_speaking_and_book(d)   # clicks 'Book your test'
        print(f"  speaking slot kept: {speaking or '?'}; clicked 'Book your test'")
        scraper.wait_for(d, lambda x: booker.is_login_url(x.current_url) or booker.on_payment_page(x), 25,
                         "login page")
        took = time.monotonic() - t1
        where = "LOGIN page" if booker.is_login_url(d.current_url) else d.current_url
        print(f"  reached the {where} in {took:.1f}s after the check — STOPPING here (no login, nothing booked)")
        scraper.save_debug(d, "dryrun_2_login")
    finally:
        d.quit()


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 1)
