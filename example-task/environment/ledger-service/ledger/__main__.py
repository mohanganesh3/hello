"""Runs the ledger: python3 -m ledger [--config ledger.ini] [--port N] [--data-dir DIR] [--log-dir DIR]"""

import argparse
import configparser
import logging
import os
import threading
import time
from http.server import ThreadingHTTPServer

from . import __version__, logs, settlement
from .api import Handler
from .auth import Auth
from .store import Store

log = logging.getLogger("ledger")


def watch_maintenance(flag):
    """Logs each maintenance window: while its flag file exists, writes are paused."""
    active = False
    while True:
        present = os.path.exists(flag)
        if present and not active:
            try:
                with open(flag, encoding="utf-8") as handle:
                    reason = handle.read().strip()
            except OSError:
                reason = ""
            log.warning("maintenance window started, writes paused: %s", reason or "no reason given")
        elif active and not present:
            log.warning("maintenance window ended, writes resumed")
        active = present
        time.sleep(1)


def main():
    parser = argparse.ArgumentParser(prog="python3 -m ledger", description="Runs the ledger service.")
    parser.add_argument("--config", default="ledger.ini", help="its settings (default: ledger.ini)")
    parser.add_argument("--port", type=int, help="the port to listen on (default: the settings')")
    parser.add_argument("--data-dir", help="where the database and the maintenance flag go")
    parser.add_argument("--log-dir", help="where access.log and app.log go")
    args = parser.parse_args()
    config = configparser.ConfigParser()
    if not config.read(args.config):
        parser.error(f"can't read {args.config}")
    port = args.port or config.getint("server", "port")
    data_dir = args.data_dir or config.get("server", "data_dir")
    log_dir = args.log_dir or config.get("server", "log_dir")
    os.makedirs(data_dir, exist_ok=True)
    logs.setup(log_dir)

    Handler.store = Store(os.path.join(data_dir, "ledger.db"))
    Handler.auth = Auth(config)
    Handler.maintenance_flag = os.path.join(data_dir, "MAINTENANCE")
    interval = config.getint("server", "settlement_interval_seconds")
    threading.Thread(target=settlement.run, args=(Handler.store, interval), daemon=True).start()
    threading.Thread(target=watch_maintenance, args=(Handler.maintenance_flag,), daemon=True).start()

    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.daemon_threads = True
    log.info("ledger %s listening on port %d", __version__, port)
    server.serve_forever()


if __name__ == "__main__":
    main()
