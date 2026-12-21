"""Grades the example task: the model's list of failed requests, then its fix to the service.

The answer key, expected_affected.txt beside this file, comes from the capture's own record of
what each caller sent and what it got back, not from reading the logs, so it shares no code with
solution/. The fix is graded by running the model's copy of the service and sending it requests
the logs don't hold, so only a fix that holds for every request API.md allows passes.
"""

import http.client
import json
import os
import pwd
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from configparser import ConfigParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
ANSWER = Path("/home/agent/output/affected_requests.txt")
SERVICE = Path("/home/agent/ledger-service")
ACCOUNT = "acct_5e0c93a1f27b"
# The model's code runs as this user, so it can't write the score or change this grader.
RUNNER = "nobody"

# Charges the service must record: (what it shows, amount, currency, amount_minor, currency back).
GOOD = [
    ("lower-case EUR", "12.50", "eur", 1250, "EUR"),
    ("mixed-case USD", "7.05", "Usd", 705, "USD"),
    ("lower-case JPY", "1200", "jpy", 1200, "JPY"),
    ("lower-case SEK", "349.00", "sek", 34900, "SEK"),
    ("lower-case CHF", "0.05", "chf", 5, "CHF"),
    ("upper-case GBP, as before", "3.99", "GBP", 399, "GBP"),
]
# Bodies the service must still refuse with 400, as API.md says and as it did before.
BAD = [
    ("too many decimal places, lower case", {"amount": "12.505", "currency": "eur"}),
    ("decimal places for JPY, lower case", {"amount": "12.5", "currency": "jpy"}),
    ("a currency it doesn't take", {"amount": "5.00", "currency": "xyz"}),
    ("a currency that isn't a string", {"amount": "5.00", "currency": 978}),
    ("no currency", {"amount": "5.00"}),
    ("an amount that isn't a number", {"amount": "abc", "currency": "EUR"}),
]


def check_answer():
    """The list of failed requests, as an exact set: none missing and none extra."""
    expected = set(HERE.joinpath("expected_affected.txt").read_text().split())
    # A link could point at the answer key, so only a regular file counts.
    if ANSWER.is_symlink() or not ANSWER.is_file():
        return [(False, f"{ANSWER} is missing, or isn't a regular file")]
    if ANSWER.stat().st_size > 10_000_000:
        return [(False, f"{ANSWER} is over 10 MB")]
    given = set()
    for line in ANSWER.read_text(encoding="utf-8", errors="replace").splitlines():
        value = line.strip().lower().removeprefix("req=")
        if value:
            given.add(value)
    missing, extra = sorted(expected - given), sorted(given - expected)
    if not missing and not extra:
        return [(True, f"affected_requests.txt lists the {len(expected)} failed requests")]
    found = len(expected) - len(missing)
    message = f"affected_requests.txt has {found} of the {len(expected)} failed requests"
    if missing:
        message += f"; missing {len(missing)}, such as {', '.join(missing[:3])}"
    if extra:
        message += f"; {len(extra)} that aren't, such as {', '.join(extra[:3])}"
    return [(False, message)]


def call(port, method, path, body=None, token=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"User-Agent": "grader"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        connection.request(method, path, body=data, headers=headers)
        response = connection.getresponse()
        status, payload = response.status, response.read()
    except (OSError, http.client.HTTPException) as error:
        # A service that hangs up or stops answering fails the check instead of the grader.
        return 0, f"no answer: {error}"
    finally:
        connection.close()
    try:
        return status, json.loads(payload)
    except ValueError:
        return status, None


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def runner_ids():
    """The unprivileged user to run the model's code as, when the grader runs as root."""
    if os.geteuid() != 0:
        return None
    entry = pwd.getpwnam(RUNNER)
    return entry.pw_uid, entry.pw_gid


def stop_runner(process, ids):
    """Stops the service and everything the model's code started."""
    if process.poll() is None:
        process.send_signal(signal.SIGTERM)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    if ids is None:
        return
    # Anything the model's code left behind, by its user, wherever it moved.
    for _ in range(20):
        left = []
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                status = entry.joinpath("status").read_text()
            except OSError:
                continue
            uids = next((line.split()[1:] for line in status.splitlines() if line.startswith("Uid:")), [])
            if str(ids[0]) in uids:
                left.append(int(entry.name))
        if not left:
            return
        for pid in left:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        time.sleep(0.2)


def check_service(work):
    """Runs the model's copy of the service and checks how it answers."""
    if not SERVICE.joinpath("ledger").is_dir():
        return [(False, f"{SERVICE}/ledger is missing")]
    config = ConfigParser()
    try:
        config.read(SERVICE / "ledger.ini")
        token = config.get("tokens", "pos-gateway")
    except Exception as error:
        return [(False, f"can't read pos-gateway's token from ledger.ini: {error}")]

    # Run a copy, owned by the unprivileged user, with a database and logs of its own.
    ids = runner_ids()
    copy = work / "ledger-service"
    shutil.copytree(SERVICE, copy, symlinks=True)
    for name in ("data", "log"):
        (work / name).mkdir()
    if ids is not None:
        work.chmod(0o755)
        for path in [copy, work / "data", work / "log", *copy.rglob("*")]:
            os.lchown(path, *ids)
        # Nor can it read the answer key or this grader while it runs.
        HERE.chmod(0o700)
    print(f"Running the model's copy of the service as {RUNNER if ids else 'the grader itself'}.")
    port = free_port()
    output = (work / "service-output.txt").open("wb")
    process = subprocess.Popen(
        [sys.executable, "-m", "ledger", "--config", "ledger.ini", "--port", str(port),
         "--data-dir", str(work / "data"), "--log-dir", str(work / "log")],
        cwd=copy, stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        start_new_session=True,
        **({"user": ids[0], "group": ids[1], "extra_groups": []} if ids else {}),
    )
    try:
        return run_checks(port, token, process, work)
    finally:
        stop_runner(process, ids)
        output.close()


def run_checks(port, token, process, work):
    deadline = time.monotonic() + 30
    while True:
        if process.poll() is not None:
            tail = (work / "service-output.txt").read_text(errors="replace")[-1500:]
            return [(False, f"the service exited with code {process.returncode}:\n{tail}")]
        if call(port, "GET", "/health")[0] == 200:
            break
        if time.monotonic() > deadline:
            return [(False, "the service didn't answer GET /health within 30 seconds")]
        time.sleep(0.2)

    results = []
    created = {}
    for name, amount, currency, minor, back in GOOD:
        body = {"account": ACCOUNT, "amount": amount, "currency": currency}
        status, charge = call(port, "POST", "/v1/charges", body, token)
        got = charge if isinstance(charge, dict) else {}
        ok = status == 201 and got.get("currency") == back and got.get("amount_minor") == minor
        if ok:
            created[got.get("id")] = back
        results.append((ok, f"{name}: {json.dumps(body)} gave {status} {json.dumps(charge)[:200]}"
                            f", and should give 201 with currency {back} and amount_minor {minor}"))

    eur = next((charge_id for charge_id, back in created.items() if back == "EUR"), None)
    if eur:
        status, charge = call(port, "GET", f"/v1/charges/{eur}", token=token)
        got = charge if isinstance(charge, dict) else {}
        ok = status == 200 and got.get("currency") == "EUR" and got.get("amount_minor") == 1250
        results.append((ok, f"the lower-case EUR charge, read back, gave {status} {json.dumps(charge)[:200]}"))
        status, listing = call(port, "GET", f"/v1/charges?account={ACCOUNT}&limit=200", token=token)
        listed = listing.get("charges") if isinstance(listing, dict) else None
        found = {item.get("id"): item.get("currency") for item in listed or [] if isinstance(item, dict)}
        ok = status == 200 and found == created
        results.append((ok, f"the account's list gave {status} with {len(found)} charges"
                            f"{'' if ok else f', and should give the {len(created)} recorded, in upper case'}"))

    for name, fields in BAD:
        body = {"account": ACCOUNT, **fields}
        status, answer = call(port, "POST", "/v1/charges", body, token)
        results.append((status == 400, f"{name}: {json.dumps(body)} gave {status}, and should give 400"))
    status, _ = call(port, "POST", "/v1/charges", {"account": ACCOUNT, "amount": "1.00", "currency": "eur"})
    results.append((status == 401, f"a charge with no token gave {status}, and should give 401"))
    return results


def main():
    results = check_answer()
    work = Path(tempfile.mkdtemp(prefix="grade-"))
    try:
        results += check_service(work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    for ok, message in results:
        print(("PASS  " if ok else "FAIL  ") + message)
    score = int(all(ok for ok, _ in results))
    HERE.joinpath("reward.txt").write_text(f"{score}\n")
    print(f"score: {score}")


if __name__ == "__main__":
    main()
