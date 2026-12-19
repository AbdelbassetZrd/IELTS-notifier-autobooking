# IELTS Academic notifier

Watches https://ieltsregistration.britishcouncil.org/ors/find-test (IELTS Academic) for the
country + city searches you add, and alerts you (alarm sound + toast + browser notification +
desktop popup) when test dates appear. Same architecture as the cita previa app:
FastAPI backend (scheduler + one Selenium Chrome + SQLite + WebSocket) and a React dashboard.

## Install & run

You need **Google Chrome**, **Python 3.9+** and **Node.js 18+**. The start script checks them, offers to
install what's missing (winget on Windows, Homebrew on Mac), and on the **first run installs all the packages**
by itself (Python venv in `backend/.venv`, npm packages in `frontend/node_modules`; a few minutes). It does it
again automatically when `backend/requirements.txt` or `frontend/package.json` change.
Then it starts the backend on :8000 and the dashboard on :5173 and opens http://localhost:5173.

### 🪟 Windows (10 / 11)
1. Install if you don't have them (or let the script do it with winget):
   - Google Chrome — https://www.google.com/chrome/
   - Python 3 — https://www.python.org/downloads/windows/ → **tick "Add python.exe to PATH"** in the installer
   - Node.js LTS — https://nodejs.org
2. Copy the whole `ilets notifier` folder anywhere (e.g. `Documents`).
3. **Double-click `run.bat`.** A black window opens, installs everything the first time, then opens the dashboard.
   - If Windows shows "Windows protected your PC": **More info → Run anyway**.
   - If it says a tool was just installed: close the window and double-click `run.bat` again.
4. To stop: close the black window (or press Ctrl+C in it).

From a terminal instead: `powershell -ExecutionPolicy Bypass -File run.ps1`

### 🍎 macOS
1. Install if you don't have them:
   - Google Chrome — https://www.google.com/chrome/
   - Python 3 — https://www.python.org/downloads/macos/ (or `brew install python`)
   - Node.js LTS — https://nodejs.org (or `brew install node`)
2. Copy the `ilets notifier` folder anywhere. Open **Terminal** once and make the scripts executable:
   ```bash
   cd ~/Desktop/"ilets notifier"   # wherever you put it
   chmod +x run.sh "Start IELTS notifier.command"
   ```
3. Start: **double-click `Start IELTS notifier.command`** in Finder (or `./run.sh` in Terminal).
   - First time macOS may say it "cannot be opened": **right-click → Open → Open**.
   - The first time Chrome is driven, macOS may ask to allow "chromedriver": System Settings →
     Privacy & Security → **Allow Anyway**, then start again.
   - Allow notifications for "Script Editor" if you want the desktop popups.
4. To stop: Ctrl+C in the Terminal window (or close it).

### 🐧 Linux
```bash
./run.sh
```
(Debian/Ubuntu need `sudo apt install python3-venv` once.) Ctrl+C stops both.

### Commands in this guide on Windows
Commands below are written for Mac/Linux (`.venv/bin/python`). On Windows use `.venv\Scripts\python.exe`, e.g.
`cd backend` then `.venv\Scripts\python.exe -m tools.learn_from_recording 3`.

### Moving to another computer
Copy the folder **including `backend/data/`** (searches, history, and `secret.key`, which decrypts your saved
password and details). Delete `backend/.venv` and `frontend/node_modules` before copying: they only work on the
computer that made them and the script re-creates them. Chrome profiles live in your home folder
(`~/.ielts-chrome`, Windows `C:\Users\<you>\.ielts-chrome`) and are re-created; run **Test login** again.

Then in the dashboard:
1. Click **🔔 Enable sound** once (browsers block audio until you click).
2. **Searches → + New search**: pick country and city (lists come from the IELTS site; first load ~30 s,
   then cached), interval (default 60 s, min 45 s) → **Save & start**.
3. A Chrome window opens: leave it open (minimise it). Don't use that Chrome profile elsewhere.

Pages: **Dashboard** (KPIs, checks per hour, worker, searches), **Searches** (add / start / stop /
check now / delete, interval, available sessions), **Notifications** (every session found: date, time,
venue, price, "New" tags, Stop sound, link to book), **History** (every check, result, duration, errors).

Alerts fire only when NEW dates appear (toggle "alert on every check" per search to change that).

## ⚡ Auto-book
Per search: **Searches → ⚡ Auto-book** (3 steps):
1. **Account** — your British Council IELTS e-mail + password (stored encrypted with `backend/data/secret.key`;
   keep that file). **Test login** logs in once in the scraper's Chrome so a booking skips the login page.
2. **Personal details** — used to fill the booking forms by matching each field's label (fields already filled
   from your IELTS account are kept). **Extra answers**: `words of the question = answer`, one per line, for
   questions the bot doesn't know (e.g. `taken IELTS before = No`).
3. **Period & auto-book** — book from / to, the **payment option**, and whether the bot may tick the IELTS terms box
   (needed for the automatic Pay click; marketing, SMS/WhatsApp and facial-verification boxes are never ticked).

When a check finds dates, the bot books **the first (closest) session in the period that has a Speaking test**,
immediately, on the page the check left open: Select a test → Search for Speaking test → Book your test →
**logs in by itself** → fills the forms (personal details, ID details, your profile) → review page: ticks the
terms → clicks the payment option → rings:

| Payment option | What the bot does on the review page |
|---|---|
| **Pay offline** (default) | clicks "Pay offline" (confirms the pop-up if one appears): the seat is booked, you pay later following the instructions on the page / e-mail |
| **Pay online** | clicks "Pay online" and stops on the card page: you pay there yourself |
| **Stop before paying** | fills everything and stops: you click Pay yourself |

It never enters card details. After the booking (or any stop: question it couldn't answer, uncertain result)
auto-book turns OFF for that search, the search stops, and checks pause until you press **Resume** — Chrome stays
exactly on that page. "Slot taken first" keeps auto-book ON.

**Bookings** page: every attempt with its steps; each page passed is saved in `backend/data/debug/booking_<id>_*`.
The pages after "Book your test" (password page, forms, payment) were never seen live: the first real attempt's
saved pages show what the site asks. To look at them beforehand, stop the app and run
`cd backend && .venv/bin/python -m tools.record_flow`, click through a booking yourself and stop at payment:
every page is saved in `backend/data/recordings/`.

## How it avoids blocking
- One real, visible Chrome reused for every check, with its own profile `~/.ielts-chrome/profile-1`
  (cookies + Akamai bot-manager state persist = returning visitor). Automation flags hidden.
- The site's own page calls its API; the scraper only reads the answer (no direct API calls).
- Human-like random pauses, key-by-key typing, interval jitter (60 s → 51–78 s), one check at a time,
  ≥ 45 s between any two checks — searches share this budget, so 2 searches ≈ each every 90 s.
- Light checks: when the find-test page of the same country is still open, the scraper just presses
  "Change city" and re-picks the city (2 small requests) instead of reloading the whole site.
- Block page ("Access Denied", or an empty city list = first sign of it) → Chrome restarted, ALL searches
  paused 20 min, doubled each block in a row (40, 80, 160, max 180). Only a successful check resets it.
- The block is tied to the scraper's Chrome profile, not your IP (your own browser keeps working), so on a
  block the scraper switches to the next profile (`~/.ielts-chrome/profile-1` … `profile-5`, then back to 1)
  and resumes after 3 min. If the profile it just switched to is blocked before a single good check, the
  problem isn't the profile: no further switch, the long pause above applies. Dashboard → Worker shows the
  current profile and has a **Switch profile** button. Fewer searches / a longer interval avoid blocks. 3 errors in a row → Chrome restarted.
- Chrome closes after 10 min with no running search. Failures save screenshot + HTML in `backend/data/debug/`.

All values are tunable in `backend/.env` (copy `backend/.env.example`).

## Layout
```
run.sh (Linux/Mac) · Start IELTS notifier.command (Mac double-click) · run.bat + run.ps1 (Windows)
backend/app/   main.py (API + WebSocket) · scheduler.py (worker, backoff) · scraper.py (Selenium flow)
               db.py (SQLite) · events.py · notifier.py (desktop popup) · config.py
backend/data/  ielts.db · locations.json (cached countries/cities) · debug/
frontend/src/  App.jsx · live.jsx (WebSocket + alarm) · pages/{Dashboard,Searches,Notifications,History}.jsx
```
Manual one-off check: `cd backend && .venv/bin/python -m app.scraper Morocco Casablanca`
API docs: http://127.0.0.1:8000/docs
