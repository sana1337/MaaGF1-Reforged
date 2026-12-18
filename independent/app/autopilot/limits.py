"""Limits grouped by operation. The game and worker have distinct budgets."""
from pathlib import Path

STARTUP_SECONDS = 180
LAUNCH_SECONDS = 150
LOGIN_RECENT_RETRY = 6
LOGIN_PAGE_LIMIT = 15
LOGIN_RESULT_LIMIT = 75
SPLASH_RETRIES = 2
SPLASH_INTERVAL = 15
DIALOG_CLOSE_LIMIT = 12
NAVIGATION_ATTEMPTS = 2
NAVIGATION_POLLS = 54
NAVIGATION_INTERVAL = .6
HEARTBEAT_LIMIT = 90
PROGRESS_LIMIT = 180
ROUTINE_LIMIT = 360
RETRY_DELAYS = (0, 0, 30, 60, 120, 240, 300)
DISPATCH_RETRY = 15
GUARD_POLL = 5
RESTART_WINDOW = 3600
ESCALATION_WINDOW = 900
LOOP_COOLDOWN = 1800


def stop_requested(root):
    return any((Path(root)/'state'/name).exists() for name in ('stop.request','pause.request'))
