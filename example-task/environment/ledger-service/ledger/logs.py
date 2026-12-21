"""The service's two logs: access.log, a line for each request, and app.log, everything else."""

import logging
import os
import time


class UTCFormatter(logging.Formatter):
    """Times in UTC to the millisecond, such as 2026-11-03T09:14:03.512Z."""

    converter = time.gmtime

    def formatTime(self, record, datefmt=None):
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S", self.converter(record.created))
        return f"{stamp}.{int(record.msecs):03d}Z"


def setup(log_dir):
    os.makedirs(log_dir, exist_ok=True)

    app = logging.getLogger("ledger")
    app.setLevel(logging.INFO)
    handler = logging.FileHandler(os.path.join(log_dir, "app.log"))
    handler.setFormatter(UTCFormatter("%(asctime)s %(levelname)-5s %(name)s %(message)s"))
    app.addHandler(handler)
    app.propagate = False

    access = logging.getLogger("access")
    access.setLevel(logging.INFO)
    handler = logging.FileHandler(os.path.join(log_dir, "access.log"))
    handler.setFormatter(UTCFormatter("%(asctime)s %(message)s"))
    access.addHandler(handler)
    access.propagate = False
