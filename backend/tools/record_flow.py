"""Record the booking pages by hand, once, so the booker's rules can be checked against the real site.

    cd backend && .venv/bin/python -m tools.record_flow

A Chrome window opens (the scraper's current profile) on the IELTS site. Click through a booking
YOURSELF: test -> Speaking -> Book your test -> login -> the forms ... and STOP on the payment page
(don't pay). Every new page is saved in data/recordings/<time>_<n>.(png|html|json): the .json lists each
field with its label, type and required flag, and each button. Ctrl+C to stop.
Close the IELTS notifier backend first (both use the same Chrome profile).
"""
from __future__ import annotations

import json
import time
from datetime import datetime

from selenium.common.exceptions import WebDriverException

from app import config, scraper
from app.booker import describe

OUT = config.DATA_DIR / "recordings"


def snapshot(driver, n: int) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    base = OUT / f"{datetime.now():%Y%m%d-%H%M%S}_{n:02d}"
    driver.save_screenshot(str(base.with_suffix(".png")))
    base.with_suffix(".html").write_text(driver.page_source or "", encoding="utf-8")
    fields = []
    for el in driver.find_elements("css selector", "input:not([type=hidden]), select, textarea, [role=combobox]"):
        try:
            if el.is_displayed():
                fields.append({"tag": el.tag_name, "type": el.get_attribute("type"), "id": el.get_attribute("id"),
                               "name": el.get_attribute("name"), "label": describe(driver, el),
                               "required": el.get_attribute("required") is not None
                               or el.get_attribute("aria-required") == "true"})
        except WebDriverException:
            pass
    buttons = [b.text.strip() for b in driver.find_elements("css selector", "button, [role=button], input[type=submit]")
               if b.is_displayed() and b.text.strip()]
    info = {"url": driver.current_url, "title": driver.title, "fields": fields, "buttons": buttons}
    base.with_suffix(".json").write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n[{n}] {driver.current_url}\n    fields: {[f['label'][:40] for f in fields]}\n    buttons: {buttons[:12]}")


def main() -> None:
    profile = config.PROFILES_ROOT / f"profile-{json.loads((config.DATA_DIR / config.STATE_FILE_NAME).read_text()).get('profile_index', 1)}" \
        if (config.DATA_DIR / config.STATE_FILE_NAME).exists() else config.CHROME_PROFILE_DIR
    driver = scraper.make_driver(profile_dir=profile)
    driver.get(scraper.BASE_URL)
    print(f"Recording into {OUT} (profile {profile.name}). Click through the booking; stop at payment. Ctrl+C to end.")
    last, n = None, 0
    try:
        while True:
            try:
                sig = (driver.current_url, len(driver.page_source or "") // 2000)
            except WebDriverException:
                break
            if sig != last:
                time.sleep(1.5)  # let the page settle
                n += 1
                snapshot(driver, n)
                last = (driver.current_url, len(driver.page_source or "") // 2000)
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        driver.quit()


if __name__ == "__main__":
    main()
