"""Closes a settlement batch at every interval: the charges per currency since the last one."""

import logging
import time

from .money import format_amount
from .store import utc_now

log = logging.getLogger("ledger.settlement")


def run(store, interval):
    batch = 0
    start = utc_now()
    while True:
        time.sleep(interval)
        batch += 1
        end = utc_now()
        began = time.monotonic()
        try:
            rows = store.totals_between(start, end)
        except Exception:
            log.exception("settlement batch %d failed, will retry its charges in the next one", batch)
            continue
        took = time.monotonic() - began
        totals = "; ".join(
            f"{row['currency']} {row['count']} charges {format_amount(row['total'], row['currency'])}"
            for row in rows
        )
        log.info("settlement batch %d closed (%s to %s): %s", batch, start, end, totals or "no charges")
        if took > 0.5:
            log.warning("settlement batch %d took %.2f s", batch, took)
        start = end
