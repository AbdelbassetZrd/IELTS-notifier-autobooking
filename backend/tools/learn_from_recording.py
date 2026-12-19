"""Learn your booking answers from a recorded booking (tools.record_flow) and save them in a search's
booking profile, so the bot gives exactly the answers you gave on the real site.

    cd backend && .venv/bin/python -m tools.learn_from_recording <search id> [--overwrite]

Reads data/recordings/*.html (pages of ieltsregistration.britishcouncil.org only — never the payment
page), finds each filled field's question, maps it to a profile field and saves the value.
By default only EMPTY profile fields are filled; --overwrite replaces differing ones too.
Prints field names only, never the values.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

from selenium import webdriver

from app import booker, config
from app.db import BookingProfile, SessionLocal, dec, enc

LEARNABLE = {"phone", "address", "city", "postcode", "country_residence", "id_number", "issuing_authority",
             "nationality", "first_language", "years_english", "occupation_level", "occupation_sector",
             "reason_for_test", "destination_country", "id_type", "education_level"}


def learn(files: list[Path]) -> dict:
    o = webdriver.ChromeOptions()
    o.add_argument("--headless=new")
    o.add_argument("--blink-settings=scriptEnabled=false")   # the saved DOM only: no site code runs
    d = webdriver.Chrome(options=o)
    found: dict[str, str] = {}
    expiry: dict[str, str] = {}
    try:
        for f in files:
            d.get(f.resolve().as_uri())
            date_q = ""
            for c in booker.page_controls(d):
                q = c["q"] or c["group"] or date_q
                key = booker.rule_key(" | ".join((q, c["own"])))
                if key in ("id_expiry", "date_of_birth"):
                    date_q = q
                    own = booker.norm(c["own"])
                    val = c["text"] if c["kind"] == "menu" else c["value"]
                    part = "month" if c["kind"] == "menu" else "day" if "day" in own else "year" if "year" in own else None
                    if key == "id_expiry" and part and val.strip() and booker.norm(val) != "month":
                        expiry[part] = val.strip()
                    continue
                if c["q"]:
                    date_q = ""
                if c["kind"] in ("radio", "checkbox") or key not in LEARNABLE:
                    continue
                v = (c["value"] or c["text"] or "").strip()
                if v and c["q"]:                      # ignore unlabeled extra lines (postal address 2-3)
                    found[key] = v
    finally:
        d.quit()
    if {"day", "month", "year"} <= expiry.keys():
        try:
            dt = datetime.strptime(f"{expiry['day']} {expiry['month']} {expiry['year']}", "%d %B %Y")
            found["id_expiry"] = dt.date().isoformat()
        except ValueError:
            pass
    if "phone" in found:
        found["phone"] = re.sub(r"\s+", "", found["phone"])
    return found


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    overwrite = "--overwrite" in sys.argv
    search_id = int(args[0]) if args else 1
    rec = config.DATA_DIR / "recordings"
    files = sorted(p for p in rec.glob("*.html")
                   if "ieltsregistration.britishcouncil.org" in json.loads(p.with_suffix(".json").read_text()).get("url", ""))
    if not files:
        sys.exit(f"No recorded IELTS pages in {rec}")
    found = learn(files)
    with SessionLocal() as db:
        p = db.query(BookingProfile).filter_by(search_id=search_id).one_or_none()
        if p is None:
            sys.exit(f"Search {search_id} has no booking profile yet: open ⚡ Auto-book and save it once")
        details = json.loads(dec(p.details_enc) or "{}")
        added, kept, replaced = [], [], []
        for k, v in found.items():
            cur = (details.get(k) or "").strip()
            if not cur:
                details[k] = v
                added.append(k)
            elif cur.lower() != v.lower():
                if overwrite:
                    details[k] = v
                    replaced.append(k)
                else:
                    kept.append(k)
        p.details_enc = enc(json.dumps(details, ensure_ascii=False))
        db.commit()
    print(f"Learned from {len(files)} recorded pages.")
    print("  added (were empty):       ", added or "—")
    print("  replaced (--overwrite):   ", replaced or "—")
    print("  kept yours (differs from the recording):", kept or "—")
    print("  not in the recording:     ", sorted(LEARNABLE - found.keys()) or "—")


if __name__ == "__main__":
    main()
