# syntax=docker/dockerfile:1

FROM python:3.12-slim@sha256:aa943ce411423c7582288f18707ff66eddcbaeb510502d747a72aeb34f30d159

# For the agent run on your machine: run-agent.sh runs the agent in opencode, which searches files
# with ripgrep and can't download it offline. Harbor installs opencode at the start of the run,
# using curl, nodejs and npm. Installing them here saves the run several minutes of downloads,
# which can make it time out.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ripgrep curl ca-certificates nodejs npm \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home agent \
    && mkdir -p /logs/artifacts /home/agent/data \
    && chown agent:agent /logs/artifacts

# The model saves its answer in /home/agent/output/. Leave this line as it is.
RUN ln -s /logs/artifacts /home/agent/output

# The system the model fixes: the ledger service, copied by name, which the model may change.
# task.toml's artifacts list hands this folder, as the model leaves it, to the grader.
COPY --chown=agent:agent ledger-service/ /home/agent/ledger-service/

# Every log goes in environment/data/. This line runs fetch_datasets.py to put each one in
# /home/agent/data/. Only files the model may see go there, never held-out answers or tests. It
# needs Python 3.11 or later. Keep the line exactly as it is.
RUN --mount=type=bind,target=/context python3 /context/fetch_datasets.py /context /home/agent/data

WORKDIR /home/agent
