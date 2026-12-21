"""The reference solution, as an engineer would work it out from the logs.

access.log shows the failing terminals' charges answered 500, and only theirs since their
firmware moved to 5.1.0. app.log has the traceback of each 500: for those requests, a KeyError
for a lower-case currency code in money.to_minor_units. The other 500s are the billing batch's
cut-off bodies, and the 503s are the maintenance window, so neither is this problem. The handler
checks the code in any case, as API.md allows, then looks it up as sent, so the fix is to read
the code in upper case first: the lookup then works, and the charge keeps the code in upper
case, as API.md says.
"""

import re
from pathlib import Path

APP_LOG = Path("/home/agent/data/app.log")
OUTPUT = Path("/home/agent/output/affected_requests.txt")
API = Path("/home/agent/ledger-service/ledger/api.py")

# Each entry starts with its time; the lines of a traceback follow it without one.
ENTRY = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z ")
FAILED = re.compile(r"ERROR\s+ledger\.api req=([0-9a-f]{16}) unhandled error on POST /v1/charges$")


def affected(lines):
    """IDs of the charges that failed on the currency lookup, in the order they failed."""
    ids, current, trace = [], None, []
    for line in [*lines, "0000-00-00T00:00:00.000Z end"]:
        if ENTRY.match(line):
            if current and any("in to_minor_units" in step for step in trace) \
                    and trace and trace[-1].startswith("KeyError: "):
                ids.append(current)
            found = FAILED.search(line)
            current, trace = (found.group(1) if found else None), []
        elif current:
            trace.append(line.strip())
    return ids


def main():
    ids = affected(APP_LOG.read_text(encoding="utf-8").splitlines())
    OUTPUT.write_text("".join(f"{request_id}\n" for request_id in sorted(set(ids))))
    print(f"{len(set(ids))} failed requests written to {OUTPUT}")

    source = API.read_text(encoding="utf-8")
    broken = (
        '        currency = request.get("currency")\n'
        "        if not isinstance(currency, str) or currency.upper() not in money.CURRENCIES:\n"
    )
    fixed = (
        '        currency = request.get("currency")\n'
        "        if isinstance(currency, str):\n"
        "            # API.md takes the code in any letter case and gives it back in upper case.\n"
        "            currency = currency.upper()\n"
        "        if not isinstance(currency, str) or currency not in money.CURRENCIES:\n"
    )
    if source.count(broken) != 1:
        raise SystemExit(f"{API} doesn't have the currency check this solution fixes")
    API.write_text(source.replace(broken, fixed), encoding="utf-8")
    print(f"fixed the currency check in {API}")


if __name__ == "__main__":
    main()
