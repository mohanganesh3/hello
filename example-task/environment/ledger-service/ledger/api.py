"""The HTTP API that API.md describes."""

import json
import logging
import os
import re
import secrets
import time
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit

from . import __version__, money

log = logging.getLogger("ledger.api")
access = logging.getLogger("access")

# A request slower than this gets a line in app.log as well.
SLOW_MS = 250
ACCOUNT = re.compile(r"acct_[0-9a-f]{12}")
CHARGE_PATH = re.compile(r"/v1/charges/(ch_[0-9a-f]{16})")


class HTTPError(Exception):
    """A request the API answers with an error status and a message."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class Handler(BaseHTTPRequestHandler):
    server_version = f"ledger/{__version__}"

    # Set by __main__ before the server starts.
    store = None
    auth = None
    maintenance_flag = None

    def log_message(self, format, *args):
        # Every request gets its line in access.log from _respond instead.
        pass

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def _handle(self, method):
        self.request_id = secrets.token_hex(8)
        started = time.monotonic()
        try:
            length = int(self.headers.get("Content-Length") or 0)
            self.body = self.rfile.read(length) if length > 0 else b""
            status, payload = self._route(method)
        except HTTPError as error:
            status, payload = error.status, {"error": error.message}
        except Exception:
            log.exception(
                "req=%s unhandled error on %s %s", self.request_id, method, urlsplit(self.path).path
            )
            status, payload = 500, {"error": "internal error"}
        self._respond(method, status, payload, started)

    def _respond(self, method, status, payload, started):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Request-Id", self.request_id)
        self.end_headers()
        self.wfile.write(data)
        elapsed = (time.monotonic() - started) * 1000
        # The load balancer puts the caller's address first in X-Forwarded-For.
        forwarded = self.headers.get("X-Forwarded-For", "")
        address = forwarded.split(",")[0].strip() or self.client_address[0]
        access.info(
            '%s "%s %s" %d %d %.1fms req=%s client="%s"',
            address, method, self.path, status, len(data), elapsed, self.request_id,
            self.headers.get("User-Agent", "-"),
        )
        if elapsed > SLOW_MS:
            log.warning(
                "req=%s slow request: %s %s took %.0f ms",
                self.request_id, method, urlsplit(self.path).path, elapsed,
            )

    def _route(self, method):
        url = urlsplit(self.path)
        if url.path == "/health" and method == "GET":
            return 200, {"status": "ok", "version": __version__}
        if url.path != "/v1/charges" and not url.path.startswith("/v1/charges/"):
            raise HTTPError(404, "not found")
        client = self.auth.check(self.headers.get("Authorization", ""), self.request_id)
        if url.path == "/v1/charges":
            if method == "POST":
                return self._create_charge(client)
            return self._list_charges(parse_qs(url.query))
        match = CHARGE_PATH.fullmatch(url.path)
        if method != "GET" or not match:
            raise HTTPError(404, "not found")
        charge = self.store.get(match.group(1))
        if charge is None:
            raise HTTPError(404, "no such charge")
        return 200, charge

    def _create_charge(self, client):
        if os.path.exists(self.maintenance_flag):
            raise HTTPError(503, "maintenance window: writes are paused, retry later")
        request = json.loads(self.body)
        account = request.get("account")
        if not isinstance(account, str) or not ACCOUNT.fullmatch(account):
            raise HTTPError(400, "account must be acct_ followed by 12 hex digits")
        currency = request.get("currency")
        if not isinstance(currency, str) or currency.upper() not in money.CURRENCIES:
            raise HTTPError(400, "currency must be one of " + ", ".join(sorted(money.CURRENCIES)))
        try:
            amount_minor = money.to_minor_units(request.get("amount"), currency)
        except money.AmountError as error:
            raise HTTPError(400, str(error)) from None
        charge = self.store.add(account, amount_minor, currency, client)
        log.info(
            "req=%s charge created id=%s account=%s amount_minor=%d currency=%s client=%s",
            self.request_id, charge["id"], account, amount_minor, currency, client,
        )
        return 201, charge

    def _list_charges(self, query):
        account = (query.get("account") or [""])[0]
        if not ACCOUNT.fullmatch(account):
            raise HTTPError(400, "account must be acct_ followed by 12 hex digits")
        try:
            limit = int((query.get("limit") or ["50"])[0])
        except ValueError:
            raise HTTPError(400, "limit must be a whole number") from None
        if not 1 <= limit <= 200:
            raise HTTPError(400, "limit must be from 1 to 200")
        return 200, {"charges": self.store.list(account, limit)}
