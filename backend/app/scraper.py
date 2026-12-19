"""Selenium scraper for the British Council IELTS "Find a test" flow (IELTS Academic).

Flow (confirmed live on 2026-12-18):
  /  -> "Book IELTS Academic"  -> /ors/find-test
  country combobox (type name, click option) -> optional "choose language" dialog (English)
  city combobox #select-location (click option)  -> the site calls
     POST /modernisation/api/districts[/flexible]/exams/PF~IELTS/exam-dates  -> ["2026-12-29T00:00:00", ...]
  no dates: page says "No test dates found"
  dates   : "Show me all available dates" + "Search for tests" -> /ors/book-test with one card per session

Anti-blocking (same ideas as the cita previa scraper):
  - one real, visible Chrome, reused between checks, with its own persistent profile
    (cookies + Akamai sensor state survive, so we look like a returning visitor)
  - automation flags hidden (navigator.webdriver, "Chrome is being controlled" bar)
  - random human pauses + character-by-character typing
  - block / "Access Denied" detection -> caller backs off exponentially
  - screenshot + HTML saved in data/debug/ on anything unexpected
We never call the API directly: the page's own code makes the request and we only read
its answer (an injected hook stores it in window.__ielts).
"""
from __future__ import annotations

import json
import logging
import random
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import (ElementClickInterceptedException, SessionNotCreatedException,
                                        StaleElementReferenceException, TimeoutException, WebDriverException)
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement

from app import config

log = logging.getLogger("ielts.scraper")

BASE_URL = "https://ieltsregistration.britishcouncil.org/"
DEBUG_DIR = config.DEBUG_DIR
PROFILE_DIR = config.CHROME_PROFILE_DIR
PAGE_TIMEOUT = config.PAGE_TIMEOUT

BLOCK_MARKERS = ("access denied", "you don't have permission to access", "request unsuccessful",
                 "pardon our interruption", "too many requests", "error 429", "reference #")
NO_DATES_MARKERS = ("no test dates found", "there are no available test dates")

# Records the JSON answers of the API calls the page makes (fetch + XHR).
HOOK_JS = r"""
(() => {
  if (window.__ieltsHooked) return; window.__ieltsHooked = true;
  window.__ielts = {dates: {}, districts: null, exams: {}};
  const keep = (url, text) => {
    try {
      const data = JSON.parse(text);
      if (url.includes('exam-dates')) window.__ielts.dates[url.includes('flexible') ? 'flexible' : 'main'] = data;
      else if (/district-exams|flexible-exams/.test(url)) window.__ielts.exams[url.includes('flexible') ? 'flexible' : 'main'] = data;
      else if (/\/districts\/exams\//.test(url) && !url.includes('flexible')) window.__ielts.districts = data;
    } catch (e) {}
  };
  const of = window.fetch;
  window.fetch = async (...a) => {
    const r = await of(...a);
    try { const u = String(a[0] && a[0].url || a[0]); if (/exam-dates|districts\/exams|district-exams|flexible-exams/.test(u)) r.clone().text().then(t => keep(u, t)); } catch (e) {}
    return r;
  };
  const oo = XMLHttpRequest.prototype.open, os = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (m, u) { this.__u = String(u); return oo.apply(this, arguments); };
  XMLHttpRequest.prototype.send = function () {
    this.addEventListener('load', () => { if (/exam-dates|districts\/exams|district-exams|flexible-exams/.test(this.__u || '')) keep(this.__u, this.responseText); });
    return os.apply(this, arguments);
  };
})();
"""


class ScraperError(Exception):
    kind = "error"


class BlockedError(ScraperError):
    kind = "blocked"


class LayoutError(ScraperError):
    kind = "layout"


class BrowserError(ScraperError):
    kind = "browser"


class NotFoundError(ScraperError):
    """Country or city name not offered by the site (any more)."""
    kind = "not_found"

    def __init__(self, msg: str, what: str = "", choices: list[str] | None = None) -> None:
        super().__init__(msg)
        self.what = what              # "Country" | "City"
        self.choices = choices or []  # what the site offers now


@dataclass
class Session:
    date: str
    time: str = ""
    venue: str = ""
    price: str = ""
    fmt: str = ""
    # Speaking slots offered with this session: [{"date", "time", "venue"}].
    # None = unknown (the site's data could not be read), [] = no Speaking test available.
    speaking: list[dict] | None = None

    @property
    def has_speaking(self) -> bool | None:
        return None if self.speaking is None else bool(self.speaking)

    @property
    def iso(self) -> str:
        """YYYY-MM-DD for sorting ('29 December 2026' -> '2026-12-29')."""
        try:
            return datetime.strptime(self.date, "%d %B %Y").strftime("%Y-%m-%d")
        except ValueError:
            return self.date

    def to_dict(self) -> dict:
        return {**asdict(self), "iso": self.iso, "key": self.key(), "has_speaking": self.has_speaking}

    def key(self) -> str:
        # A session whose Speaking slot appears later counts as new again.
        sp = {None: "?", True: "S", False: "-"}[self.has_speaking]
        return f"{self.date}|{self.time}|{self.venue}|{sp}"

    def line(self) -> str:
        parts = [self.date, self.time, self.venue, self.price]
        if self.speaking:
            parts.append(f"Speaking {self.speaking[0]['date']} {self.speaking[0]['time']}")
        elif self.speaking == []:
            parts.append("no Speaking")
        return " · ".join(p for p in parts if p)


@dataclass
class CheckResult:
    status: str                      # "available" | "none"
    country: str
    city: str
    dates: list[str] = field(default_factory=list)      # ISO dates from the site's API
    sessions: list[Session] = field(default_factory=list)
    checked_at: datetime = field(default_factory=datetime.now)


# ------------------------------------------------------------------ driver

def make_driver(headless: bool | None = None, profile_dir: Path | None = None) -> WebDriver:
    profile_dir = Path(profile_dir or PROFILE_DIR)
    profile_dir.mkdir(parents=True, exist_ok=True)
    opts = webdriver.ChromeOptions()
    opts.add_argument(f"--user-data-dir={profile_dir}")
    opts.add_argument("--profile-directory=Default")
    opts.add_argument("--window-size=1280,1000")
    opts.add_argument("--lang=en-GB")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
    opts.add_experimental_option("useAutomationExtension", False)
    # No "Save password?" bubble after the login: it steals the keyboard focus and the next
    # page's typing is lost.
    opts.add_experimental_option("prefs", {
        "credentials_enable_service": False,
        "profile.password_manager_enabled": False,
        "profile.password_manager_leak_detection": False,
        "autofill.profile_enabled": False,
    })
    opts.add_argument("--disable-features=PasswordLeakDetection,AutofillServerCommunication")
    if config.HEADLESS if headless is None else headless:  # more likely to be flagged by Akamai: keep it visible when possible
        opts.add_argument("--headless=new")
    try:
        driver = webdriver.Chrome(options=opts)  # Selenium Manager fetches the matching chromedriver
    except SessionNotCreatedException as exc:
        raise BrowserError(
            f"Chrome could not start. Is another Chrome window using the scraper profile {profile_dir}? "
            f"Close it and try again. ({exc.msg.splitlines()[0][:150] if exc.msg else ''})") from exc
    driver.set_page_load_timeout(PAGE_TIMEOUT)
    driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {"source":
        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});" + HOOK_JS})
    return driver


# ------------------------------------------------------------------ helpers

def pause(a: float = 0.8, b: float = 2.0) -> None:
    time.sleep(random.uniform(a, b))


def human_type(el: WebElement, text: str) -> None:
    for ch in text:
        el.send_keys(ch)
        time.sleep(random.uniform(0.06, 0.18))


def body_text(driver: WebDriver) -> str:
    try:
        return (driver.execute_script("return document.body ? document.body.innerText : ''") or "").lower()
    except WebDriverException:
        return ""


def check_blocked(driver: WebDriver) -> None:
    text = body_text(driver)
    title = (driver.title or "").lower()
    if "access denied" in title or (len(text) < 1500 and any(m in text for m in BLOCK_MARKERS)):
        raise BlockedError(f"Blocked by the site at {driver.current_url}")


def wait_for(driver: WebDriver, fn, timeout: float = PAGE_TIMEOUT, what: str = "element"):
    """Poll fn(driver) until it returns something truthy; checks for a block page while waiting."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            res = fn(driver)
            if res:
                return res
        except (StaleElementReferenceException, WebDriverException):
            pass
        time.sleep(0.4)
    check_blocked(driver)
    raise LayoutError(f"Timed out waiting for {what} on {driver.current_url}")


def visible(driver: WebDriver, by: str, sel: str) -> list[WebElement]:
    return [e for e in driver.find_elements(by, sel) if e.is_displayed()]


def button_with_text(driver: WebDriver, *texts: str) -> WebElement | None:
    for t in texts:
        xp = (f"//button[normalize-space(.)='{t}' or @aria-label='{t}'] | "
              f"//*[@role='button' or @role='radio' or self::label][normalize-space(.)='{t}']")
        els = visible(driver, By.XPATH, xp)
        if els:
            return els[0]
    return None


def safe_click(driver: WebDriver, el: WebElement) -> None:
    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", el)
    pause(0.3, 0.8)
    try:
        el.click()
    except ElementClickInterceptedException:
        driver.execute_script("arguments[0].click();", el)


def norm(s: str) -> str:
    return " ".join((s or "").lower().split())


def dismiss_cookies(driver: WebDriver) -> None:
    """Keep only essential cookies (OneTrust): Cookie Settings -> Confirm My Choices."""
    btn = visible(driver, By.ID, "onetrust-pc-btn-handler")
    if not btn:
        return
    safe_click(driver, btn[0])
    confirm = wait_for(driver, lambda d: visible(d, By.CSS_SELECTOR, "button.save-preference-btn-handler"),
                       10, "cookie confirm button")
    safe_click(driver, confirm[0])
    pause()


def options_list(driver: WebDriver) -> list[WebElement]:
    return visible(driver, By.CSS_SELECTOR, "[role='listbox'] [role='option'], li[role='option']")


def pick_option(driver: WebDriver, input_el: WebElement, wanted: str, kind: str) -> str:
    """Type into a MUI Autocomplete and click the option matching `wanted` (exact, else prefix)."""
    safe_click(driver, input_el)
    input_el.send_keys(Keys.CONTROL, "a")
    input_el.send_keys(Keys.BACKSPACE)
    human_type(input_el, wanted[:6])
    pause(0.8, 1.5)
    # Either options appear, or the site says "No options" (the name is not offered any more).
    wait_for(driver, lambda d: options_list(d) or visible(d, By.CSS_SELECTOR, ".MuiAutocomplete-noOptions"),
             15, f"{kind} options")
    opts = options_list(driver)
    labels = [o.text.strip() for o in opts]
    match = next((o for o in opts if norm(o.text) == norm(wanted)), None) or \
        next((o for o in opts if norm(o.text).startswith(norm(wanted))), None)
    if match is None:
        # the filter may hide it: clear the text and look at the full list
        input_el.send_keys(Keys.CONTROL, "a")
        input_el.send_keys(Keys.BACKSPACE)
        pause(0.6, 1.2)
        try:
            opts = wait_for(driver, options_list, 8, f"full {kind} list")
        except LayoutError:
            opts = []
        labels = [o.text.strip() for o in opts]
        match = next((o for o in opts if norm(o.text) == norm(wanted)), None)
    if match is None:
        choices = [l for l in labels if l and norm(l) != "closest to me"]
        if not choices:
            # The site answered with an EMPTY list: its API refused us (first step of a block).
            check_blocked(driver)
            raise BlockedError(f"The site returned an empty {kind.lower()} list: it is limiting the scraper")
        raise NotFoundError(f"{kind} '{wanted}' is not offered by the site any more. "
                            f"Choices now: {', '.join(choices) or 'none'}", kind, choices)
    label = match.text.strip()
    safe_click(driver, match)
    return label


def save_debug(driver: WebDriver, tag: str) -> Path:
    DEBUG_DIR.mkdir(parents=True, exist_ok=True)
    base = DEBUG_DIR / f"{datetime.now():%Y%m%d-%H%M%S}_{tag}"
    try:
        driver.save_screenshot(str(base.with_suffix(".png")))
        base.with_suffix(".html").write_text(driver.page_source or "", encoding="utf-8")
    except Exception:  # noqa: BLE001
        log.exception("Could not save debug files")
    return base


# ------------------------------------------------------------------ flow

def open_find_test(driver: WebDriver) -> None:
    driver.get(BASE_URL)
    pause(1.5, 3.0)
    check_blocked(driver)
    dismiss_cookies(driver)
    btn = wait_for(driver, lambda d: button_with_text(d, "Book IELTS Academic"), what="'IELTS Academic' button")
    safe_click(driver, btn)
    wait_for(driver, lambda d: "find-test" in d.current_url, what="find-test page")
    pause()


COUNTRY_INPUT = "input[placeholder*='country' i]"


def current_country(driver: WebDriver) -> str | None:
    """The site remembers the last country (cookie): read 'Search in: Morocco' if shown."""
    return driver.execute_script(r"""
      const m = (document.body.innerText || '').match(/Search in:\s*([^\n]+)/);
      return m ? m[1].trim() : null;""")


def country_input(driver: WebDriver) -> WebElement | None:
    """Return the country field, opening it with 'Change country / territory' if a country is remembered.
    None only if the page is not ready yet."""
    inp = visible(driver, By.CSS_SELECTOR, COUNTRY_INPUT)
    if inp:
        return inp[0]
    change = button_with_text(driver, "Change country / territory")
    if change:
        safe_click(driver, change)
        pause(0.6, 1.2)
        inp = visible(driver, By.CSS_SELECTOR, COUNTRY_INPUT)
        return inp[0] if inp else None
    return None


def select_country(driver: WebDriver, country: str) -> str:
    wait_for(driver, lambda d: visible(d, By.CSS_SELECTOR, COUNTRY_INPUT)
             or button_with_text(d, "Change country / territory"), what="country field")
    remembered = current_country(driver)
    if remembered and norm(remembered) == norm(country) and visible(driver, By.ID, "select-location"):
        return remembered
    inp = wait_for(driver, country_input, 15, "country field")
    label = pick_option(driver, inp, country, "Country")
    pause(1.5, 2.5)
    # Some countries ask for the booking language: take English.
    dlg = visible(driver, By.CSS_SELECTOR, "[role='dialog'] button")
    eng = [b for b in dlg if norm(b.text) == "english"]
    if eng:
        safe_click(driver, eng[0])
        pause()
    return label


def list_cities(driver: WebDriver) -> list[str]:
    inp = wait_for(driver, lambda d: visible(d, By.ID, "select-location"), what="city field")[0]
    safe_click(driver, inp)
    opts = wait_for(driver, options_list, 15, "city options")
    cities = [o.text.strip() for o in opts if o.text.strip() and norm(o.text) != "closest to me"]
    inp.send_keys(Keys.ESCAPE)
    return cities


def list_countries(driver: WebDriver) -> list[str]:
    open_find_test(driver)
    inp = wait_for(driver, country_input, what="country field")
    opts = options_list(driver)
    if not opts:
        inp.send_keys(Keys.ARROW_DOWN)
        opts = wait_for(driver, options_list, 15, "country options")
    names = [o.get_attribute("textContent").strip() for o in opts]
    inp.send_keys(Keys.ESCAPE)
    return sorted({n for n in names if n})


def cities_for(driver: WebDriver, country: str) -> list[str]:
    open_find_test(driver)
    select_country(driver, country)
    return list_cities(driver)


def read_dates(driver: WebDriver) -> list[str] | None:
    data = driver.execute_script("return window.__ielts ? window.__ielts.dates : null") or {}
    if "main" not in data:
        return None
    out = set()
    for v in data.values():
        if isinstance(v, list):
            out.update(str(x)[:10] for x in v)
    return sorted(out)


def parse_sessions(driver: WebDriver) -> list[Session]:
    raw = driver.execute_script(r"""
      const out = [];
      for (const b of document.querySelectorAll('button')) {
        if (b.textContent.trim() !== 'Select a test') continue;
        let card = b.closest('.MuiPaper-root') || b.parentElement;
        if (card && !/\d{4}/.test(card.innerText)) card = card.parentElement;
        let venue = '';
        let e = card;
        while (e && !venue) { const h = e.querySelector && e.querySelector('h2,h3'); if (h) venue = h.textContent.trim(); e = e.parentElement; }
        out.push({text: card ? card.innerText : '', venue});
      }
      return out;""") or []
    sessions = []
    for r in raw:
        text = r.get("text", "")
        d = re.search(r"\b(\d{1,2} [A-Za-z]+ \d{4})\b", text)
        if not d:
            continue
        t = re.search(r"\b(\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2})\b", text)
        p = re.search(r"Price from\s*\n+\s*([^\n]+)", text)
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        fmt = " / ".join(l for l in lines[:2] if "computer" in l.lower() or "paper" in l.lower())
        sessions.append(Session(date=d.group(1), time=t.group(1) if t else "", venue=r.get("venue", ""),
                                price=p.group(1).strip() if p else "", fmt=fmt))
    sessions.sort(key=lambda s: (s.iso, s.time))
    return sessions


def _hhmm(t: str | None) -> str:
    return (t or "")[:5]


def _long_date(iso: str | None) -> str:
    try:
        d = datetime.strptime((iso or "")[:10], "%Y-%m-%d")
        return f"{d.day} {d:%B %Y}"
    except ValueError:
        return iso or ""


def sessions_from_api(driver: WebDriver) -> list[Session] | None:
    """Sessions (with their Speaking slots) from the site's own district-exams answer. None if not seen."""
    data = driver.execute_script("return window.__ielts ? window.__ielts.exams : null") or {}
    if not data:
        return None
    sessions = []
    for answer in data.values():
        rows = answer.get("results", []) if isinstance(answer, dict) else answer if isinstance(answer, list) else []
        for r in rows:
            if not isinstance(r, dict) or not r.get("examDate"):
                continue
            slots = r.get("speakingSlots")
            speaking = None if slots is None else [
                {"date": _long_date(x.get("date")), "time": f"{_hhmm(x.get('startTime'))} - {_hhmm(x.get('endTime'))}",
                 "venue": x.get("venueName") or ""} for x in slots if isinstance(x, dict)]
            fee = r.get("fee")
            price = f"{fee:,.0f} {r.get('currencyCode') or ''}".strip() if isinstance(fee, (int, float)) else ""
            sessions.append(Session(
                date=_long_date(r["examDate"]),
                time=f"{_hhmm(r.get('startTime'))} - {_hhmm(r.get('endTime'))}",
                venue=r.get("venueName") or "", price=price,
                fmt="on computer" if r.get("examFormat") == 2 else "on paper" if r.get("examFormat") == 1 else "",
                speaking=speaking))
    uniq = {s.key(): s for s in sessions}
    return sorted(uniq.values(), key=lambda s: (s.iso, s.time))


def quick_reopen_city(driver: WebDriver, country: str) -> str | None:
    """Light check: if the find-test page of this country is still open, press 'Change city'
    instead of reloading the site (2 small requests instead of a full page load + ~10 requests).
    Returns the country label, or None when a full check is needed."""
    try:
        if "find-test" not in (driver.current_url or ""):
            return None
        cur = current_country(driver)
        if not cur or norm(cur) != norm(country):
            return None
        btn = button_with_text(driver, "Change city") or next(iter(
            visible(driver, By.XPATH, "//*[self::button or self::a][normalize-space(.)='Change city']")), None)
        if btn is None:
            return None
        driver.execute_script("if (window.__ielts) { window.__ielts.dates = {}; window.__ielts.exams = {}; }")
        safe_click(driver, btn)
        pause(0.6, 1.4)
        return cur if visible(driver, By.ID, "select-location") else None
    except WebDriverException:
        return None


def check(driver: WebDriver, country: str, city: str, details: bool = True) -> CheckResult:
    """One check. Raises BlockedError / LayoutError / NotFoundError."""
    try:
        country_label = quick_country = quick_reopen_city(driver, country)
        if country_label:
            log.info("Light check (same page, re-pick city)")
        else:
            open_find_test(driver)
            country_label = select_country(driver, country)
        inp = wait_for(driver, lambda d: visible(d, By.ID, "select-location"), what="city field")[0]
        city_label = pick_option(driver, inp, city, "City")

        light = bool(quick_country)
        t0 = time.monotonic()

        def outcome(d):
            dates = read_dates(d)
            if dates is not None:
                return ("api", dates)
            if light and time.monotonic() - t0 < 10:
                return None  # light check: the old "no dates" text may still be on screen; wait for the API
            text = body_text(d)
            if any(m in text for m in NO_DATES_MARKERS):
                return ("text", [])
            return None

        _, dates = wait_for(driver, outcome, what="test dates")
        pause(1.0, 2.0)
        text = body_text(driver)
        if not dates and not any(m in text for m in NO_DATES_MARKERS) and "search for tests" in text:
            dates = ["(dates shown on the calendar)"]
        res = CheckResult(status="available" if dates else "none", country=country_label, city=city_label,
                          dates=dates)
        if dates and details:
            try:
                res.sessions = open_sessions(driver)
            except ScraperError as exc:  # dates are enough to alert; details are a bonus
                log.warning("Could not read session details: %s", exc)
                save_debug(driver, "details")
        return res
    except ScraperError:
        save_debug(driver, "error")
        raise
    except TimeoutException as exc:
        save_debug(driver, "timeout")
        check_blocked(driver)
        raise LayoutError(f"Page load timeout: {exc.msg}") from exc


def open_sessions(driver: WebDriver) -> list[Session]:
    all_dates = wait_for(driver, lambda d: button_with_text(d, "Show me all available dates")
                         or visible(d, By.XPATH, "//*[normalize-space(text())='Show me all available dates']"),
                         15, "'all available dates' option")
    safe_click(driver, all_dates[0] if isinstance(all_dates, list) else all_dates)
    pause()
    search = wait_for(driver, lambda d: button_with_text(d, "Search for tests"), 15, "'Search for tests' button")
    safe_click(driver, search)
    wait_for(driver, lambda d: "book-test" in d.current_url, what="results page")
    wait_for(driver, lambda d: parse_sessions(d) or any(m in body_text(d) for m in NO_DATES_MARKERS),
             what="test cards")
    # The page's own sessions answer carries the Speaking slots of every session: no extra clicks.
    try:
        api = wait_for(driver, sessions_from_api, 10, "sessions data")
    except LayoutError:
        api = None
        log.warning("Sessions data (with Speaking slots) not seen: using the page text only")
    pause(0.5, 1.2)
    return api or parse_sessions(driver)


if __name__ == "__main__":  # quick manual test (from backend/): python -m app.scraper Morocco Casablanca
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    c, ci = (sys.argv[1], sys.argv[2]) if len(sys.argv) > 2 else ("Morocco", "Casablanca")
    drv = make_driver()
    try:
        r = check(drv, c, ci)
        print(json.dumps({"status": r.status, "country": r.country, "city": r.city, "dates": r.dates,
                          "sessions": [s.to_dict() for s in r.sessions]}, indent=2, ensure_ascii=False))
    finally:
        drv.quit()
