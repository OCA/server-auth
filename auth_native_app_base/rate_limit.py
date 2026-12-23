# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

"""Requests per IP address and time window, per server process: a simple guard for
the public signup and sign-in routes."""

import logging
import threading
import time
from collections import defaultdict, deque

from odoo.exceptions import UserError
from odoo.http import request

_logger = logging.getLogger(__name__)

# Beyond this many keys, entries older than their window are dropped.
MAX_KEYS = 10000

_lock = threading.Lock()
requests_by_key = defaultdict(deque)


class RateLimitError(UserError):
    """Too many requests from one address."""


def check_rate_limit(kind, limit, window):
    """Raises RateLimitError if this IP address made ``limit`` requests of ``kind`` in
    the last ``window`` seconds; else counts this one."""
    ip = request.httprequest.remote_addr or "unknown"
    now = time.monotonic()
    with _lock:
        timestamps = requests_by_key[(kind, ip)]
        while timestamps and now - timestamps[0] > window:
            timestamps.popleft()
        if len(timestamps) >= limit:
            _logger.info("Rate limit (%s) hit by %s", kind, ip)
            raise RateLimitError(
                request.env._("Too many attempts. Please try again later.")
            )
        timestamps.append(now)
        if len(requests_by_key) > MAX_KEYS:
            for stale_key in [
                key
                for key, value in requests_by_key.items()
                if not value or now - value[-1] > window
            ]:
                del requests_by_key[stale_key]
