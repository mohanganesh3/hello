"""Bearer tokens, one for each calling service, from ledger.ini."""

import logging
from datetime import datetime, timezone

from .api import HTTPError

log = logging.getLogger("ledger.auth")


class Auth:
    def __init__(self, config):
        self.clients = {token: name for name, token in config.items("tokens")}
        self.expiry = {}
        if config.has_section("expiry"):
            self.expiry = {
                name: datetime.fromisoformat(value) for name, value in config.items("expiry")
            }

    def check(self, header, request_id):
        """The name of the service a request's Authorization header belongs to."""
        token = header[len("Bearer "):].strip() if header.startswith("Bearer ") else ""
        name = self.clients.get(token)
        if name is None:
            log.warning(
                "req=%s rejected request: %s", request_id, "unknown token" if token else "no token"
            )
            raise HTTPError(401, "missing or unknown token")
        ends = self.expiry.get(name)
        if ends is not None and datetime.now(timezone.utc) >= ends:
            log.warning(
                "req=%s rejected request from %s: token expired at %s",
                request_id, name, ends.strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
            raise HTTPError(401, "token expired")
        return name
