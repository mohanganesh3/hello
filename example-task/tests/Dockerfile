# syntax=docker/dockerfile:1

FROM python:3.12-slim@sha256:aa943ce411423c7582288f18707ff66eddcbaeb510502d747a72aeb34f30d159

# The grader runs the model's copy of the ledger service, which needs only Python's standard
# library, on the same Python as the model's image.
WORKDIR /app
COPY . /tests/
