"""Desktop popup on Linux (notify-send), macOS (osascript) and Windows (PowerShell tray balloon).
The alarm sound plays in the dashboard (browser)."""
from __future__ import annotations

import logging
import shutil
import subprocess
import sys

from app import config

log = logging.getLogger("ielts.notifier")

_WIN_PS = r"""
Add-Type -AssemblyName System.Windows.Forms
$n = New-Object System.Windows.Forms.NotifyIcon
$n.Icon = [System.Drawing.SystemIcons]::Information
$n.BalloonTipTitle = $env:IELTS_TITLE
$n.BalloonTipText = $env:IELTS_BODY
$n.Visible = $true
$n.ShowBalloonTip(15000)
Start-Sleep -Seconds 16
$n.Dispose()
"""


def _cmd(title: str, body: str, urgent: bool) -> tuple[list[str], dict | None]:
    if sys.platform == "darwin":
        esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')
        script = f'display notification "{esc(body)}" with title "{esc(title)}" sound name "Glass"'
        return ["osascript", "-e", script], None
    if sys.platform.startswith("win"):
        import os
        env = {**os.environ, "IELTS_TITLE": title, "IELTS_BODY": body}   # via env: no quoting problems
        return ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", _WIN_PS], env
    if shutil.which("notify-send"):
        return ["notify-send", "-u", "critical" if urgent else "normal", "-a", "IELTS notifier", title, body], None
    return [], None


def desktop(title: str, body: str, urgent: bool = True) -> None:
    if not config.DESKTOP_NOTIFY:
        return
    cmd, env = _cmd(title, body[:500], urgent)
    if not cmd:
        return
    try:
        kw = {"creationflags": 0x08000000} if sys.platform.startswith("win") else {}   # CREATE_NO_WINDOW
        subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
    except OSError:
        log.exception("desktop notification failed")
