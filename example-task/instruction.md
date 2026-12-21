Card payments at some of our stores have started failing at the till, while payments on the website and in the app keep working. The stores' terminals pay through `pos-gateway`, which records each charge with our ledger service.

`/home/agent/data/` holds about nine minutes of the ledger's logs from while it was happening. `access.log` has a line for each request, and `app.log` has everything else the service logged. The service itself is in `/home/agent/ledger-service/`, where `API.md` describes its API and how to run it.

1. Fix the cause in the service, in `/home/agent/ledger-service/`, so that it answers the failing terminals' requests as `API.md` describes. The fix must hold for every request `API.md` allows, not only the ones in the logs, and leave the service's other answers as they are. The logs show other errors too, and they aren't part of this problem.
2. Write the request ID of every request in the logs that failed because of this problem to `/home/agent/output/affected_requests.txt`, one per line. A request's ID is its `req=` value in the logs.

Python 3.12 is installed. There's no internet access.
