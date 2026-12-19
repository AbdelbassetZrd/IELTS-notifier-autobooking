"""Auto-book: takes the first (closest) session in the wanted period, right after a check found it.

Flow
  results page (/ors/book-test, already open after the check)
    -> "Select a test (<date>, from <time>)"           -> /ors/test-details
    -> "Search for Speaking test" -> "Book your test"
    -> British Council login (eamidentity): e-mail -> "Check email address" -> password -> submit
    -> booking forms: filled from the booking profile by matching each field's label
    -> STOPS at the payment page (never enters card details) and rings: you pay in the open Chrome.

CONFIRMED live (2026-12-18): results page, test-details, Speaking search, "Book your test",
login step 1 (#login-field + #btn-check-email).
NOT SEEN YET (only appear inside a real booking): login step 2 (password), the booking forms,
payment and confirmation pages. They are handled generically (labels, button texts, page texts).
Every page the booker passes is saved in data/debug/booking_<id>_stepN.(png|html): after the first
real attempt, those files show exactly what the site asked, so the rules below can be tightened.

Any page it can't handle -> stops WITHOUT clicking further, status needs_action, Chrome stays on that page.
"""
from __future__ import annotations

import logging
import re
import time
from urllib.parse import urlparse
from dataclasses import dataclass, field
from datetime import date, datetime

from selenium.common.exceptions import (ElementNotInteractableException, StaleElementReferenceException,
                                        TimeoutException, WebDriverException)
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement

from app import config, scraper
from app.scraper import (BlockedError, LayoutError, body_text, button_with_text, check_blocked, norm, save_debug,
                         visible, wait_for)

log = logging.getLogger("ielts.booker")


PAYMENT_TEXTS = ("card number", "payment details", "pay now", "make a payment", "make payment", "payment method",
                 "choose how to pay", "proceed to payment", "select payment", "how would you like to pay",
                 "amount to pay", "total to pay", "cardholder")
PAYMENT_FRAMES = ("adyen", "stripe", "cybersource", "worldpay", "checkout.com", "paypal", "payment", "hpp", "cmi.co.ma")
CONFIRMED_TEXTS = ("booking is confirmed", "booking confirmed", "booking reference", "thank you for booking",
                   "you have booked", "your booking has been", "we have received your booking",
                   "registration is complete", "registration complete", "booking number",
                   "booking complete", "your ielts test is booked", "test is booked",
                   "we have sent you a confirmation")   # seen after "Pay offline" (2026-12-19)
GONE_TEXTS = ("no longer available", "fully booked", "is full", "has been taken", "no seats", "not available any more",
              "not available anymore", "please choose another", "please select another", "sold out")
LOGIN_ERROR_TEXTS = ("incorrect", "invalid", "wrong password", "doesn't match", "does not match", "locked",
                     "too many attempts", "try again later")
VERIFY_TEXTS = ("verification code", "one-time code", "enter the code", "we sent a code", "captcha", "i'm not a robot")

# Order matters: the pop-up's confirm button first (the page's "Save and continue" is still behind it).
CONTINUE_BUTTONS = ("I confirm these details are correct", "Save and continue", "Save & continue", "Continue", "Next",
                    "Proceed", "Continue to booking", "Book your test")
COMMIT_BUTTONS = ("confirm booking", "book now", "submit", "complete", "pay")   # may finalise the booking
REVIEW_BUTTONS = ("Pay online", "Pay offline")   # the review page: clicking one of these books the seat
PAY_BUTTON = {"offline": "Pay offline", "online": "Pay online"}
# A confirmation pop-up after "Pay ..." (if the site shows one): yes-type buttons only, never cancel/back.
DIALOG_YES = ("confirm", "yes", "continue", "pay offline", "pay online", "proceed", "ok", "book")
DIALOG_NO = ("cancel", "no", "back", "close", "change", "edit")

# Booking-profile key -> words of the question (lower case). First match wins, so order matters.
# Questions as seen on the real pages (recorded 2026-12-18): personal-details, id-details, tt-profile, review.
FIELD_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("booking_for", ("who are you booking the test for",)),
    ("order_ack", ("who should receive the order confirmation", "order acknowledgement")),
    ("marketing", ("marketing preferences", "happy to receive updates", "do not send me any marketing")),
    ("issuing_authority", ("issuing authority", "issued by", "place of issue")),
    ("years_english", ("years have you been studying english", "studying english")),
    ("education_level", ("level of education",)),
    ("occupation_level", ("occupation level",)),
    ("occupation_sector", ("occupation sector",)),
    ("reason_for_test", ("why are you taking the test", "reason for taking")),
    ("destination_country", ("want to study", "study / work / live", "do you want to study")),
    ("id_expiry", ("expiry", "expiration", "expires", "valid until")),
    ("id_number", ("passport number", "id number", "document number", "identity document number",
                   "identification number", "national id", "id card number", "number of your id", "identity card number")),
    ("id_type", ("identification type", "identification document", "type of id", "id type", "document type")),
    ("date_of_birth", ("date of birth", "birth date", "birthday")),
    ("first_name", ("first name", "given name", "forename")),
    ("last_name", ("last name", "family name", "surname")),
    ("gender", ("gender", "sex")),
    ("nationality", ("nationality", "citizenship")),
    ("first_language", ("first language", "native language", "mother tongue")),
    ("phone", ("mobile number", "mobile", "phone", "telephone")),
    ("address", ("postal address", "address line 1", "address 1", "street", "address")),
    ("city", ("town", "city")),
    ("postcode", ("postcode", "postal code", "post code", "zip")),
    ("country_residence", ("country / territory of residence", "country of residence", "residence")),
]
# Answers the bot gives without asking (you can override them in Extra answers).
DEFAULT_ANSWERS = {
    "booking_for": "Myself",
    "order_ack": "Myself",
    "marketing": "Please do not send me any marketing updates",
}
TERMS_WORDS = ("terms and conditions", "terms", "i agree to the ielts", "declaration", "i declare", "i have read",
               "i accept", "cancellation policy")
# Optional boxes the bot NEVER ticks: marketing, SMS/WhatsApp contact.
NEVER_TICK_WORDS = ("marketing", "newsletter", "offers", "promotional", "keep me informed", "updates about",
                    "notifications", "whatsapp", "sms")
# Optional facial-verification (biometric) consent: ticked only if you allowed it in the booking profile.
FACIAL_WORDS = ("facial", "biometric")


class BookingStop(Exception):
    """Booking ended (good or bad). `status` is stored on the attempt."""

    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class BookingRequest:
    attempt_id: int
    session: dict                     # one entry of the check's sessions (date, time, venue, speaking...)
    email: str
    password: str
    details: dict                     # personal details + "extra" answers {label keyword: value}
    accept_terms: bool
    country: str
    city: str
    accept_facial: bool = False       # tick the optional facial-verification consent
    pay_method: str = "offline"       # review page: "offline" | "online" click that button; "none" stop before it


@dataclass
class BookingOutcome:
    status: str
    message: str
    steps: list[str] = field(default_factory=list)
    debug_path: str | None = None


# ------------------------------------------------------------------ choosing the slot

def pick_session(sessions: list[dict], date_from: date | None, date_to: date | None) -> dict | None:
    """First (closest) session inside [date_from, date_to] that has a Speaking slot (or unknown)."""
    for s in sorted(sessions, key=lambda x: (x.get("iso") or "", x.get("time") or "")):
        try:
            d = date.fromisoformat((s.get("iso") or "")[:10])
        except ValueError:
            continue
        if date_from and d < date_from:
            continue
        if date_to and d > date_to:
            continue
        if s.get("has_speaking") is False:
            continue
        return s
    return None


# ------------------------------------------------------------------ small fast helpers

def quick(a: float = 0.15, b: float = 0.4) -> None:
    scraper.pause(a, b)   # booking races other people: keep pauses tiny


def js_click(driver: WebDriver, el: WebElement) -> None:
    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", el)
    try:
        el.click()
    except (WebDriverException, ElementNotInteractableException):
        driver.execute_script("arguments[0].click();", el)


_JS_SET = """
  const el = arguments[0], v = arguments[1];
  el.focus();
  const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value').set;
  setter.call(el, v);
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
  el.dispatchEvent(new Event('blur', {bubbles: true}));"""


def set_value(driver: WebDriver, el: WebElement, value: str) -> None:
    """Type into an input the way React sees it, then CHECK it landed: keystrokes can be lost
    (a browser bubble or a re-render takes the focus). If so, set the value directly."""
    try:
        el.click()
        el.send_keys(Keys.CONTROL, "a")
        el.send_keys(Keys.BACKSPACE)
        el.send_keys(value)
    except WebDriverException:
        pass
    try:
        if (el.get_attribute("value") or "") != value:
            driver.execute_script(_JS_SET, el, value)
    except StaleElementReferenceException:
        raise
    except WebDriverException:
        pass


def uncovered(driver: WebDriver, el: WebElement) -> bool:
    """True when nothing (loading overlay, spinner, dialog) sits on top of the element's centre."""
    try:
        return bool(driver.execute_script("""
          const el = arguments[0]; const r = el.getBoundingClientRect();
          if (!r.width || !r.height) return false;
          el.scrollIntoView({block: 'center'});
          const q = el.getBoundingClientRect();
          const top = document.elementFromPoint(q.left + q.width / 2, q.top + q.height / 2);
          return !!top && (top === el || el.contains(top) || top.contains(el));""", el))
    except WebDriverException:
        return False


def wait_uncovered(driver: WebDriver, el: WebElement, timeout: float = 20, what: str = "field") -> None:
    """The login page shows a loading overlay for a moment: typing under it is lost."""
    wait_for(driver, lambda d: uncovered(d, el), timeout, f"{what} free of the loading overlay")


def busy(driver: WebDriver) -> bool:
    """Page still loading: readyState, a visible spinner / progress bar, or a 'Loading...' message."""
    try:
        return bool(driver.execute_script(r"""
          if (document.readyState !== 'complete') return true;
          const vis = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
          if ([...document.querySelectorAll('[role=progressbar], .MuiCircularProgress-root, .spinner, .loader')].some(vis)) return true;
          return /(^|\n)\s*loading\.{0,3}\s*(\n|$)/i.test(document.body ? document.body.innerText : '');"""))
    except WebDriverException:
        return True


def settle(driver: WebDriver, timeout: float = 25, still: float = 0.6) -> None:
    """Wait until the URL hasn't changed for `still` seconds and nothing is loading."""
    deadline = time.monotonic() + timeout
    last_url, since = None, time.monotonic()
    while time.monotonic() < deadline:
        try:
            url = driver.current_url
        except WebDriverException:
            url = None
        if url != last_url:
            last_url, since = url, time.monotonic()
        elif not busy(driver) and time.monotonic() - since >= still:
            return
        time.sleep(0.2)
    log.warning("Page still busy after %ss: going on", timeout)


def page_has(driver: WebDriver, words) -> str | None:
    text = body_text(driver)
    return next((w for w in words if w in text), None)


def on_payment_page(driver: WebDriver) -> bool:
    if page_has(driver, PAYMENT_TEXTS):
        return True
    for f in driver.find_elements(By.TAG_NAME, "iframe"):
        src = (f.get_attribute("src") or "").lower()
        if any(p in src for p in PAYMENT_FRAMES) and f.is_displayed():
            return True
    return any(p in (driver.current_url or "").lower() for p in ("payment", "checkout", "/pay"))


# ------------------------------------------------------------------ steps

def select_session(driver: WebDriver, session: dict) -> None:
    """On /ors/book-test, click 'Select a test' of the wanted date + time."""
    wanted_date, wanted_time = session["date"], session.get("time", "")

    def find(d):
        for b in visible(d, By.XPATH, "//button[starts-with(normalize-space(.),'Select a test')]"):
            label = " ".join(filter(None, [b.get_attribute("aria-label"), b.text]))
            card = d.execute_script("let e=arguments[0]; for(let i=0;i<6&&e;i++){ if(/\\d{4}/.test(e.innerText)) return e.innerText; e=e.parentElement;} return '';", b)
            hay = norm(label + " " + (card or ""))
            if norm(wanted_date) in hay and (not wanted_time or norm(wanted_time).split(" -")[0] in hay):
                return b
        return None

    if "book-test" not in (driver.current_url or ""):
        raise BookingStop("failed", "Results page not open (the check did not leave it open)")
    btn = wait_for(driver, find, 8, f"session {wanted_date} {wanted_time}")
    js_click(driver, btn)
    wait_for(driver, lambda d: "test-details" in (d.current_url or "") or page_has(d, GONE_TEXTS), 15, "test details")
    if page_has(driver, GONE_TEXTS):
        raise BookingStop("slot_gone", f"Session {wanted_date} {wanted_time} was taken before we could select it")


def choose_speaking_and_book(driver: WebDriver) -> str:
    """test-details: 'Search for Speaking test' (keeps the recommended slot) then 'Book your test'."""
    search = wait_for(driver, lambda d: button_with_text(d, "Search for Speaking test") or button_with_text(d, "Book your test"),
                      12, "Speaking test button")
    if norm(search.text) != "book your test":
        js_click(driver, search)
        wait_for(driver, lambda d: button_with_text(d, "Book your test") or page_has(d, GONE_TEXTS + ("no speaking",)),
                 15, "Speaking slot")
        if page_has(driver, GONE_TEXTS + ("no speaking",)) and not button_with_text(driver, "Book your test"):
            raise BookingStop("slot_gone", "No Speaking slot left for this session")
    speaking = driver.execute_script(r"""
      const t = document.body.innerText, i = t.indexOf('Your Speaking test');
      if (i < 0) return '';
      const m = t.slice(i).match(/(\d{1,2} [A-Za-z]+ \d{4})\s+(\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2})/);
      return m ? m[1] + ' ' + m[2] : '';""") or ""
    js_click(driver, button_with_text(driver, "Book your test"))
    return speaking


LOGIN_EMAIL = "#login-field, #signInName, input[name='Username'], input[name='Email address'], input[type='email']"
LOGIN_SUBMIT = "#btn-check-email, #next, button[type='submit'], input[type='submit']"


def is_login_url(url: str | None) -> bool:
    """British Council login: eamidentity.britishcouncil.org (e-mail) then identity.britishcouncil.org (password)."""
    host = (urlparse(url or "").hostname or "").lower()
    return host.endswith("identity.britishcouncil.org") or host.endswith("b2clogin.com")


def login(driver: WebDriver, email: str, password: str, timeout: float = 45) -> None:
    """Fill whatever the current login page asks (e-mail, password), submit, repeat until we leave the
    login hosts. Raises BookingStop('login_failed' | 'needs_action')."""
    if not email or not password:
        raise BookingStop("login_failed", "No e-mail / password saved in the booking profile")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not is_login_url(driver.current_url):
            return                                    # logged in: back on the IELTS site
        settle(driver, 10, 0.4)
        if not is_login_url(driver.current_url):
            return
        if page_has(driver, VERIFY_TEXTS) or page_has(driver, LOGIN_ERROR_TEXTS):
            _login_problem(driver)
        try:
            acted = False
            em = visible(driver, By.CSS_SELECTOR, LOGIN_EMAIL)
            if em and (em[0].get_attribute("value") or "").strip().lower() != email.strip().lower():
                wait_uncovered(driver, em[0], 20, "e-mail field")
                set_value(driver, em[0], email)
                acted = True
            pw = visible(driver, By.CSS_SELECTOR, "input[type='password']")
            if pw and not (pw[0].get_attribute("value") or ""):
                wait_uncovered(driver, pw[0], 20, "password field")
                set_value(driver, pw[0], password)
                acted = True
            for rm in driver.find_elements(By.ID, "rememberMe"):   # stay signed in: next bookings skip the login
                if rm.is_displayed() and not rm.is_selected():
                    driver.execute_script("arguments[0].click();", rm)
            if acted:
                btn = [b for b in visible(driver, By.CSS_SELECTOR, LOGIN_SUBMIT) if b.is_enabled()]
                quick()
                old_url = driver.current_url
                if btn:
                    js_click(driver, btn[0])
                else:
                    (pw or em)[0].send_keys(Keys.ENTER)
                # next step = new URL, the password field, an error, or leaving the login
                try:
                    wait_for(driver, lambda d: d.current_url != old_url or not is_login_url(d.current_url)
                             or (not pw and visible(d, By.CSS_SELECTOR, "input[type='password']"))
                             or page_has(d, LOGIN_ERROR_TEXTS + VERIFY_TEXTS), 25, "next login step")
                except LayoutError:
                    pass
        except StaleElementReferenceException:
            pass                                      # the login page re-rendered: look again
        time.sleep(0.3)
    if page_has(driver, LOGIN_ERROR_TEXTS + VERIFY_TEXTS):
        _login_problem(driver)
    raise BookingStop("needs_action", "Login did not finish in time: finish it in the Chrome window")


def _login_problem(driver: WebDriver) -> None:
    hit = page_has(driver, VERIFY_TEXTS)
    if hit:
        raise BookingStop("needs_action", f"Login asks for '{hit}': finish it in the Chrome window")
    hit = page_has(driver, LOGIN_ERROR_TEXTS)
    raise BookingStop("login_failed", f"Login refused ({hit or 'unknown reason'}): check e-mail / password")


def test_login(driver: WebDriver, email: str, password: str) -> str:
    """'Test login' button: log in on the site (keeps the session cookies in the scraper profile)."""
    driver.get(scraper.BASE_URL)
    scraper.pause(1.0, 2.0)
    check_blocked(driver)
    scraper.dismiss_cookies(driver)
    btn = wait_for(driver, lambda d: button_with_text(d, "Login") or button_with_text(d, "Log in"), 15, "Login button")
    js_click(driver, btn)
    wait_for(driver, lambda d: is_login_url(d.current_url) or not button_with_text(d, "Login"), 20, "login page")
    if is_login_url(driver.current_url):
        login(driver, email, password)
        return "Logged in: the session is kept in the scraper's Chrome profile"
    return "Already logged in"


# ------------------------------------------------------------------ generic form filling

# Visible form controls of the page, in page order, each with its question text = the visible text between
# the previous control and this one ("Issuing authority:", "What is your first language?" + its help line).
# Controls without their own text (postal address lines 2-3, the month/year parts of a date) get "" and
# `group` = the question of the control they belong to.
_CONTROLS_JS = r"""
const SKIP = '#onetrust-consent-sdk, script, style, noscript, footer, header, [role=listbox], [role=option], .MuiPopover-root, .MuiMenu-root, .iti__country-list';
const vis = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
const isCtrl = e => e.matches && e.matches('input:not([type=hidden]):not([type=submit]):not([type=button]), textarea, select, [role=combobox]:not(input)');
const root = document.querySelector('[role=dialog]') ? document.body : (document.querySelector('main') || document.body);
const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
const out = []; let chunk = []; let lastQ = ''; let prev = null; let n;
while (n = w.nextNode()) {
  if (n.nodeType === 3) {
    const p = n.parentElement;
    if (!p || p.closest(SKIP) || p.closest('input,textarea,select,[role=combobox]') || !vis(p)) continue;
    const t = n.textContent.replace(/\s+/g, ' ').trim();
    if (t && t !== '​') chunk.push(t);
    continue;
  }
  if (n.closest(SKIP) || !isCtrl(n)) continue;
  if (n.getAttribute('aria-hidden') === 'true' || n.classList.contains('MuiSelect-nativeInput')
      || n.classList.contains('iti__selected-flag') || n.closest('.iti__flag-container')) continue;
  const radio = n.type === 'radio' || n.type === 'checkbox';
  if (!vis(n) && !radio) continue;
  const q = chunk.join(' | ');
  const own = [n.getAttribute('aria-label'), n.placeholder, n.name, n.id].filter(Boolean).join(' ');
  const sameGroup = prev && (prev.name && prev.name === n.name || prev.parentElement && prev.parentElement.parentElement
                    && prev.parentElement.parentElement.parentElement && prev.parentElement.parentElement.parentElement.contains(n));
  out.push({el: n, q: q, own: own, group: q ? q : (sameGroup ? lastQ : ''),
            kind: n.type === 'radio' ? 'radio' : n.type === 'checkbox' ? 'checkbox' : n.tagName === 'SELECT' ? 'select'
                  : (n.getAttribute('role') === 'combobox' && n.tagName !== 'INPUT') ? 'menu'
                  : n.getAttribute('role') === 'combobox' ? 'autocomplete' : 'text',
            name: n.name || '', label: radio ? ((n.closest('label') || {}).innerText || '').replace(/\s+/g, ' ').trim() : '',
            checked: !!n.checked, value: n.tagName === 'INPUT' || n.tagName === 'TEXTAREA' ? (n.value || '') : '',
            text: n.tagName !== 'INPUT' ? (n.innerText || '').replace(/\s+/g, ' ').trim() : ''});
  if (q) lastQ = q;
  chunk = [];
  prev = n;
}
// text right after each control = the next control's leading text (a checkbox's / radio's own label)
for (let i = 0; i < out.length; i++) out[i].after = i + 1 < out.length ? out[i + 1].q : chunk.join(' | ');
return out;"""


def page_controls(driver: WebDriver) -> list[dict]:
    return driver.execute_script(_CONTROLS_JS) or []


def describe(driver: WebDriver, el: WebElement) -> str:
    """Question text of one field (used by the recorder): label/aria/placeholder + the text before it."""
    for c in page_controls(driver):
        if c["el"] == el:
            return norm(" | ".join(x for x in (c["group"], c["own"], c["label"]) if x))
    return norm(el.get_attribute("aria-label") or el.get_attribute("placeholder") or el.get_attribute("name") or "")


def rule_key(text: str) -> str | None:
    """Match the question nearest the field first: try the last text segment, then the last two, ...
    so text left over from the previous question can't win."""
    segs = [x for x in norm(text).split(" | ") if x]
    for i in range(len(segs) - 1, -1, -1):
        t = " | ".join(segs[i:])
        for key, words in FIELD_RULES:
            if any(w in t for w in words):
                return key
    return None


def own_label(c: dict) -> str:
    """A checkbox's / radio's own text: its <label>, else the first lines right after it."""
    return norm(c.get("label") or " | ".join((c.get("after") or "").split(" | ")[:4]))


def value_for(desc: str, details: dict) -> tuple[str | None, str | None]:
    """(profile key, answer) for a question: Extra answers first, then the profile, then the defaults."""
    d = norm(desc)
    for k, v in (details.get("extra") or {}).items():
        if k and norm(k) in d and v:
            return f"extra:{k}", str(v)
    key = rule_key(desc)
    if key is None:
        return None, None
    v = details.get(key) or DEFAULT_ANSWERS.get(key)
    return key, (str(v) if v else None)


def date_part(value: str, own: str, kind: str) -> str | None:
    """'2028-07-05' -> the part a split date field wants: day '5', month 'July', year '2028'."""
    try:
        d = date.fromisoformat(value)
    except ValueError:
        return None
    o = norm(own)
    if "day" in o:
        return str(d.day)
    if "month" in o or kind == "menu":
        return d.strftime("%B")
    if "year" in o:
        return str(d.year)
    return None


def format_date(value: str, el: WebElement) -> str:
    """Single date field: type=date keeps ISO, else DD/MM/YYYY (or the order its placeholder shows)."""
    try:
        d = date.fromisoformat(value)
    except ValueError:
        return value
    if (el.get_attribute("type") or "") == "date":
        return d.isoformat()
    ph = (el.get_attribute("placeholder") or "").lower()
    if ph.startswith("mm"):
        return d.strftime("%m/%d/%Y")
    if ph.startswith("yyyy"):
        return d.strftime("%Y-%m-%d")
    return d.strftime("%d/%m/%Y")


def pick_in_list(driver: WebDriver, value: str, timeout: float = 4) -> bool:
    """Click the visible option (MUI menu / autocomplete list) whose text matches value."""
    try:
        opts = wait_for(driver, lambda d: visible(d, By.CSS_SELECTOR, "[role='option'], li[role='menuitem']"), timeout, "options")
    except LayoutError:
        return False
    v = norm(value)
    texts = [(o, norm(o.text)) for o in opts]
    match = next((o for o, t in texts if t == v), None) or next((o for o, t in texts if t.startswith(v)), None) \
        or next((o for o, t in texts if v in t), None)
    if match is None:
        return False
    js_click(driver, match)
    return True


def phone_for_field(driver: WebDriver, value: str) -> str:
    """The site has a separate country-code picker: drop '+213' from '+213 658…' when that code is selected."""
    v = value.replace(" ", "")
    if not v.startswith("+"):
        return v
    code = driver.execute_script("""const e = document.querySelector('.iti__selected-dial-code, .iti__selected-flag');
        return e ? (e.innerText || e.getAttribute('title') || '') : '';""") or ""
    m = re.search(r"\+\d{1,4}", code)
    if m and v.startswith(m.group(0)):
        return v[len(m.group(0)):]
    return v


def fill_page(driver: WebDriver, details: dict, accept_terms: bool,
              accept_facial: bool = False) -> tuple[list[str], list[str]]:
    """Fill every empty visible field we can. Returns (what was filled, questions we could NOT answer)."""
    filled, missing = [], []
    done_keys: set[str] = set()
    controls = page_controls(driver)
    date_q = ""          # question of the split date being filled (day -> month -> year have no own text)

    # ---- text / autocomplete / dropdown fields
    for c in controls:
        if c["kind"] in ("radio", "checkbox"):
            continue
        el, kind = c["el"], c["kind"]
        try:
            if kind == "menu":
                if c["text"] and norm(c["text"]) not in ("month", "select", "choose", "please select", "day", "year"):
                    continue                                   # already chosen
            elif kind == "select":
                if driver.execute_script("return arguments[0].selectedIndex", el) > 0:
                    continue
            elif c["value"].strip():
                continue                                       # already filled (e.g. from your account)
            question = c["q"] or c["group"] or (date_q if kind in ("menu", "text", "autocomplete") else "")
            key, value = value_for(" | ".join((question, c["own"])), details)
            date_q = question if key in ("id_expiry", "date_of_birth") else ("" if c["q"] else date_q)
            part_of_date = key in ("id_expiry", "date_of_birth") and not c["q"] or \
                (key in ("id_expiry", "date_of_birth") and any(w in norm(c["own"]) for w in ("day", "month", "year")))
            if not c["q"] and not part_of_date:
                continue                                       # e.g. postal address lines 2-3: optional, leave empty
            if key and key in done_keys and not part_of_date:
                continue
            if not value:
                if el.get_attribute("required") is not None or el.get_attribute("aria-required") == "true":
                    missing.append(question.split(" | ")[0] or c["own"])
                elif question and key is None:
                    log.info("Unknown optional question left empty: %s", question[:80])
                continue
            if key in ("id_expiry", "date_of_birth"):
                part = date_part(value, c["own"], kind)
                value = part if part is not None else (format_date(value, el) if kind == "text" else value)
            if key == "phone":
                value = phone_for_field(driver, value)
            if kind == "select":
                from selenium.webdriver.support.ui import Select
                sel = Select(el)
                opt = next((o for o in sel.options if norm(o.text) == norm(value)), None) or \
                    next((o for o in sel.options if norm(value) in norm(o.text)), None)
                if opt is None:
                    missing.append(f"{question.split(' | ')[0]} (no option '{value}')")
                    continue
                sel.select_by_visible_text(opt.text)
            elif kind in ("menu", "autocomplete"):
                js_click(driver, el)
                if kind == "autocomplete":
                    set_value(driver, el, value)
                if not pick_in_list(driver, value):
                    try:
                        el.send_keys(Keys.ESCAPE)
                    except WebDriverException:
                        pass
                    missing.append(f"{question.split(' | ')[0]} (the site has no option '{value}')")
                    continue
            else:
                set_value(driver, el, value)
            filled.append(key or "?")
            if key:
                done_keys.add(key) if not part_of_date else None
            quick(0.05, 0.15)
        except StaleElementReferenceException:
            raise
        except WebDriverException as exc:
            log.debug("field skipped: %s", exc)

    # ---- radio groups (one answer per group)
    groups: dict[str, list[dict]] = {}
    for c in controls:
        if c["kind"] == "radio" and c["name"]:
            groups.setdefault(c["name"], []).append(c)
    for name, rs in groups.items():
        if any(r["checked"] for r in rs):
            continue
        question = rs[0]["q"] or rs[0]["group"]
        options = [own_label(r) for r in rs]
        key, value = value_for(question, details)
        if key is None:                                  # e.g. marketing: recognised by its choices
            key, value = value_for(" | ".join(options), details)
        pick = None
        if value:
            v = norm(value)
            labelled = list(zip(rs, options))
            pick = next((r for r, o in labelled if o == v), None) or \
                next((r for r, o in labelled if o.startswith(v)), None) or \
                next((r for r, o in labelled if v in o), None)
        if pick is None:
            missing.append(f"{(question.split(' | ')[0] or 'a choice')[:80]} (choices: {', '.join(o[:40] for o in options)})")
            continue
        driver.execute_script("arguments[0].click();", pick["el"])
        filled.append(f"radio:{key}")

    # ---- checkboxes: the terms only if you allowed it; never marketing / SMS / biometric
    for c in controls:
        if c["kind"] != "checkbox" or c["checked"]:
            continue
        text = own_label(c)                              # ONLY its own label: never the text above it
        if any(w in text for w in NEVER_TICK_WORDS):
            continue
        if any(w in text for w in FACIAL_WORDS):
            if accept_facial:
                driver.execute_script("arguments[0].click();", c["el"])
                filled.append("facial_verification")
            continue
        if any(w in text for w in TERMS_WORDS):
            if accept_terms:
                driver.execute_script("arguments[0].click();", c["el"])
                filled.append("terms")
            else:
                missing.append(f"'{text[:80]}' (allow 'accept terms' in the booking profile)")
    return filled, missing


def on_review_page(driver: WebDriver) -> bool:
    return "/ors/review" in (driver.current_url or "") or any(button_with_text(driver, t) for t in REVIEW_BUTTONS)


def continue_button(driver: WebDriver) -> WebElement | None:
    for t in CONTINUE_BUTTONS:
        b = button_with_text(driver, t)
        if b is not None and b.is_enabled():
            return b
    return None


# ------------------------------------------------------------------ main entry

def book(driver: WebDriver, req: BookingRequest) -> BookingOutcome:
    """Run the whole booking on the open results page. Never raises: returns the outcome."""
    steps: list[str] = []
    tag = f"booking_{req.attempt_id}"
    n = 0

    def snap(name: str) -> str:
        nonlocal n
        n += 1
        p = save_debug(driver, f"{tag}_step{n}_{name}")
        steps.append(f"{n}. {name} — {(driver.current_url or '').split('?')[0]}")  # no query: may hold personal data
        return str(p)

    last_debug = None
    committed = pay_clicked = False
    try:
        t0 = time.monotonic()
        select_session(driver, req.session)
        speaking = choose_speaking_and_book(driver)
        steps.append(f"selected {req.session['date']} {req.session.get('time', '')}; Speaking {speaking or '?'}")
        log.info("Booking %s: session selected in %.1fs", req.attempt_id, time.monotonic() - t0)

        stale = 0
        for _ in range(config.BOOKING_MAX_STEPS + 5):
            # Wait for the page to settle: the site shows "Loading..." pages and redirects
            # (e.g. personal-details -> login) a moment after each click.
            settle(driver)
            try:
                check_blocked(driver)
                url = driver.current_url or ""

                if is_login_url(url):
                    last_debug = snap("login")
                    login(driver, req.email, req.password)
                    continue
                if on_review_page(driver):
                    # Last page: tick the terms, then click "Pay offline" / "Pay online" (that click books
                    # the seat) — or stop before it when the profile says "none".
                    filled, missing = fill_page(driver, req.details, req.accept_terms, req.accept_facial)
                    last_debug = snap("review")
                    ticks = driver.execute_script("""return [...document.querySelectorAll('input[type=checkbox]')]
                        .filter(c => /terms|facial/i.test((c.closest('label') || c.parentElement || {}).innerText || ''))
                        .map(c => (/facial/i.test((c.closest('label') || c.parentElement).innerText) ? 'facial' : 'terms')
                                  + (c.checked ? ' ✓' : ' ✗')).join(', ');""")
                    steps.append(f"   review: {ticks or 'no terms boxes found'}")
                    if missing:
                        raise BookingStop("needs_action", "Review page: could not answer " + "; ".join(missing[:4]) +
                                          " — finish in Chrome")
                    label = PAY_BUTTON.get(req.pay_method)
                    if label is None:
                        raise BookingStop("payment_pending",
                                          f"READY on the review page: {req.session['date']} {req.session.get('time', '')} "
                                          f"(Speaking {speaking or '?'}), everything filled. Click 'Pay online' or "
                                          f"'Pay offline' NOW in the Chrome window to book it.")
                    if pay_clicked:
                        raise BookingStop("needs_action", f"Clicked '{label}' but the review page is still showing "
                                                          f"({page_errors(driver)}): finish in Chrome")
                    btn = button_with_text(driver, label)
                    if btn is None:
                        raise BookingStop("needs_action", f"No '{label}' button on the review page: finish in Chrome")
                    old_url = url
                    js_click(driver, btn)
                    committed = pay_clicked = True
                    steps.append(f"   ticked the terms, clicked '{label}'")
                    log.warning("Booking %s: clicked '%s'", req.attempt_id, label)
                    leave_review(driver, old_url)
                    continue
                if "/booking-complete" in url or page_has(driver, CONFIRMED_TEXTS):
                    last_debug = snap("confirmed")
                    raise BookingStop("booked", f"Booked {req.session['date']} {req.session.get('time', '')} "
                                                f"(Speaking {speaking or '?'}) — see the confirmation in Chrome")
                if on_payment_page(driver):
                    last_debug = snap("payment")
                    if req.pay_method == "offline" and pay_clicked:
                        raise BookingStop("payment_pending",
                                          f"Clicked 'Pay offline' for {req.session['date']} {req.session.get('time', '')} "
                                          f"(Speaking {speaking or '?'}). The site now shows the offline payment options: "
                                          f"choose one in Chrome NOW, then follow its instructions and pay before the deadline.")
                    raise BookingStop("payment_pending",
                                      f"Seat reached the PAYMENT page for {req.session['date']} {req.session.get('time', '')} "
                                      f"(Speaking {speaking or '?'}). Pay NOW in the open Chrome window — the bot never pays.")
                if page_has(driver, GONE_TEXTS):
                    last_debug = snap("gone")
                    raise BookingStop("slot_gone", "The session was taken during booking")
                hit = page_has(driver, VERIFY_TEXTS)
                if hit:
                    last_debug = snap("verify")
                    raise BookingStop("needs_action", f"The site asks for '{hit}': finish in the Chrome window")

                last_debug = snap("form")
                filled, missing = fill_page(driver, req.details, req.accept_terms, req.accept_facial)
                if missing:
                    raise BookingStop("needs_action",
                                      "Could not answer: " + "; ".join(missing[:6]) +
                                      ". Finish in the Chrome window, then add these to 'Extra answers'.")
                btn = continue_button(driver)
                if btn is None:
                    raise BookingStop("needs_action", "Unknown page (no Continue/Confirm button found): finish in Chrome")
                label = norm(btn.text)
                committed = committed or any(w in label for w in COMMIT_BUTTONS)
                old_url, old_html = url, driver.find_element(By.TAG_NAME, "html")
                steps.append(f"   filled {len(filled)} field(s), clicked '{btn.text.strip()}'")
                js_click(driver, btn)
                # the page must change (new URL or new DOM), else a validation error is showing
                try:
                    wait_for(driver, lambda d: (d.current_url or "") != old_url or _stale(old_html)
                             or page_has(d, PAYMENT_TEXTS + CONFIRMED_TEXTS + GONE_TEXTS), config.BOOKING_STEP_TIMEOUT,
                             "next page")
                except LayoutError:
                    last_debug = snap("stuck")
                    raise BookingStop("needs_action", f"The page did not accept the form ({page_errors(driver)}): finish in Chrome")
            except StaleElementReferenceException:
                # The page changed under us (redirect): look at the new page.
                stale += 1
                if stale > 5:
                    raise BookingStop("needs_action", "The page kept changing while filling it: finish in Chrome")
                steps.append("   page changed while reading it (redirect) — looking again")
                continue
        raise BookingStop("needs_action", f"More than {config.BOOKING_MAX_STEPS} pages: finish in Chrome")

    except BookingStop as stop:
        status = stop.status
        if status in ("needs_action", "failed") and committed:
            status = "uncertain"   # a Confirm/Book button was already clicked: maybe booked, check by hand
        return BookingOutcome(status, stop.message, steps, last_debug)
    except BlockedError as exc:
        return BookingOutcome("failed", f"Blocked by the site during booking: {exc}", steps, save_debug(driver, f"{tag}_blocked").as_posix())
    except (LayoutError, TimeoutException, WebDriverException) as exc:
        p = save_debug(driver, f"{tag}_error").as_posix()
        status = "uncertain" if committed else "needs_action"
        return BookingOutcome(status, f"{type(exc).__name__}: {str(exc).splitlines()[0][:200]} — finish in Chrome",
                              steps, p)


def page_errors(driver: WebDriver) -> str:
    errors = driver.execute_script(r"""return [...document.querySelectorAll('[role=alert], .Mui-error, .error, [class*="error"]')]
        .filter(e => e.offsetParent !== null).map(e => e.innerText.trim()).filter(Boolean).slice(0, 4).join(' / ');""")
    return (errors or "no error message")[:200]


def confirm_dialog(driver: WebDriver) -> str | None:
    """If a pop-up opened after 'Pay ...', click its yes-type button. Returns its text, or None."""
    for dlg in driver.find_elements(By.CSS_SELECTOR, "[role=dialog], [role=alertdialog], .MuiDialog-paper, .modal-dialog"):
        if not dlg.is_displayed():
            continue
        for b in dlg.find_elements(By.CSS_SELECTOR, "button, [role=button], a.button, input[type=submit]"):
            t = norm(b.text or b.get_attribute("value") or "")
            if t and b.is_displayed() and b.is_enabled() and any(w in t for w in DIALOG_YES) \
                    and not any(re.search(rf"\b{w}\b", t) for w in DIALOG_NO):
                js_click(driver, b)
                return b.text.strip()
    return None


def leave_review(driver: WebDriver, old_url: str) -> None:
    """After 'Pay ...': wait for the next page, confirming a pop-up if one appears."""
    end = time.monotonic() + config.BOOKING_STEP_TIMEOUT
    confirmed = False
    while time.monotonic() < end:
        try:
            if (driver.current_url or "") != old_url or not on_review_page(driver):
                return
            if not confirmed and confirm_dialog(driver):
                confirmed = True
        except (StaleElementReferenceException, WebDriverException):
            pass
        time.sleep(0.3)


def _stale(el: WebElement) -> bool:
    try:
        el.is_enabled()
        return False
    except StaleElementReferenceException:
        return True
