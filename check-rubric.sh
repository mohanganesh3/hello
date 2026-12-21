#!/bin/bash
# Usage: ./check-rubric.sh claude <task-folder>   Claude Code reviews your task against rubric.toml.
#        ./check-rubric.sh codex <task-folder>    Codex reviews it.
#        ./check-rubric.sh openrouter <task-folder>   GPT-6.2 Sol reviews it, in opencode.
# Claude Code and Codex run on your Claude or ChatGPT plan, or on an API key if you've set one.
# openrouter needs no plan: it runs on your OpenRouter key, the one run-agent.sh uses too.
# It prints what blocks your submission separately from what doesn't, and the full report goes
# to jobs/<job>/check_report.json.
# To use another model, add it after the folder: ./check-rubric.sh claude my-task -m claude-opus-5-5
set -u

here=$(cd "$(dirname "$0")" && pwd)
usage="Usage: ./check-rubric.sh claude|codex|openrouter <task-folder>"
reviewer="${1:-}"
task="${2:-}"
case "$reviewer" in claude | codex | openrouter) ;; *) echo "$usage"; exit 2 ;; esac
[ -n "$task" ] || { echo "$usage"; exit 2; }
shift 2
task="${task%/}"
[ -f "$task/task.toml" ] || { echo "No task.toml in $task"; exit 2; }
harbor_version=0.25.0
command -v harbor >/dev/null || { echo "Harbor isn't installed. Run: uv tool install harbor==$harbor_version"; exit 2; }
found=$(harbor --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+[0-9A-Za-z.+-]*' | head -n 1)
[ "$found" = "$harbor_version" ] || { echo "This needs Harbor $harbor_version, and yours is version ${found:-unknown}. Run: uv tool install harbor==$harbor_version"; exit 2; }
docker info >/dev/null 2>&1 || { echo "Docker isn't running."; exit 2; }

# Harbor installs its own copy of the agent in a container and signs it in for you.
case "$reviewer" in
claude)
  if [ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}" ]; then
    # Use your Claude plan, even if ANTHROPIC_API_KEY is also set.
    export CLAUDE_FORCE_OAUTH=1
  elif [ -z "${ANTHROPIC_API_KEY:-}" ]; then
    echo "Claude Code needs a sign-in token. In a terminal, run: claude setup-token"
    echo "Then run: export CLAUDE_CODE_OAUTH_TOKEN=<the token it prints>"
    echo "No claude command? Install the Claude Code CLI first: https://code.claude.com/docs/en/setup"
    exit 2
  fi
  agent=(-a claude-code -m claude-sonnet-5-5)
  ;;
codex)
  # Codex's ChatGPT sign-in, shared by the VS Code extension and the CLI.
  auth="${CODEX_HOME:-$HOME/.codex}/auth.json"
  if [ -f "$auth" ]; then
    export CODEX_AUTH_JSON_PATH="$auth"
  elif [ -z "${OPENAI_API_KEY:-}" ]; then
    echo "Codex isn't signed in. Sign in with ChatGPT in the Codex panel in VS Code, then run this again."
    echo "Already signed in? Then Codex keeps your sign-in in the system keychain, which this can't read."
    echo "Use an OpenAI API key instead: export OPENAI_API_KEY=<your-key>"
    exit 2
  fi
  agent=(-a codex -m openai/gpt-6.2-sol)
  ;;
openrouter)
  [ -n "${OPENROUTER_API_KEY:-}" ] || { echo "Set your OpenRouter key first: export OPENROUTER_API_KEY=<your-openrouter-key>"; exit 2; }
  # opencode at the version run-agent.sh uses. The config tells it the model's limits and turns off
  # snapshots, which make runs end with an error.
  opencode_config='{"snapshot":false,"provider":{"openrouter":{"models":{"openai/gpt-6.2-sol":{"limit":{"context":1050000,"output":128000}}}}}}'
  agent=(-a opencode -m openrouter/openai/gpt-6.2-sol --ak version=1.19.6 --ak "opencode_config=$opencode_config")
  ;;
esac

# Installing the agent downloads hundreds of packages. Allow 18 minutes instead of Harbor's 6,
# and try again, up to 2 more times, if a download fails.
config=$(mktemp)
trap 'rm -f "$config"' EXIT
cat >"$config" <<'YAML'
agent_setup_timeout_multiplier: 3
retry:
  max_retries: 2
  include_exceptions: [NetworkConnectionError]
YAML

# Criteria that don't block a submission. rubric.toml is a placeholder for now, and its one
# criterion blocks, so none is listed. Every criterion not listed here blocks, and so does anything
# added to the rubric later.
advisory=""

# The agent reads a copy of your task in its own container, with internet so it can reach its
# model. It never runs your task. auto_mounting saves the agent's logs as it works.
job="rubric-$(date +%Y%m%d-%H%M%S)-$$"
harbor check -r "$here/rubric.toml" "${agent[@]}" -c "$config" --ek auto_mounting=true \
  --job-name "$job" "$@" "$task"
status=$?

# Sort the report into what blocks a submission and what doesn't, so a failed advisory criterion
# doesn't read like a rejection.
report=$(find . -maxdepth 4 -type f -name check_report.json -path "*/$job/*" 2>/dev/null | head -n 1)
[ -n "$report" ] || { echo "No check_report.json was written for job $job, so there's nothing to summarize."; exit "$status"; }
py=$(command -v python3 || command -v python) || {
  echo "Your results are in $report. Install python3 to get a summary printed here."
  exit "$status"
}

"$py" - "$report" "$advisory" <<'SUMMARY'
import json
import sys
import textwrap

report_path, advisory_names = sys.argv[1], sys.argv[2]
advisory = {name for name in advisory_names.split(",") if name}

with open(report_path) as handle:
    report = json.load(handle)

passed = not_applicable = 0
blocking, advice, errors = [], [], []

for result in report.get("results") or []:
    if result.get("error"):
        errors.append("%s: %s" % (result.get("task_name") or "task", result["error"]))
    for name, check in sorted((result.get("checks") or {}).items()):
        outcome = check.get("outcome")
        if outcome == "pass":
            passed += 1
        elif outcome == "not_applicable":
            not_applicable += 1
        elif outcome == "fail":
            why = " ".join((check.get("explanation") or "").split())
            if len(why) > 500:
                why = why[:497] + "..."
            (advice if name in advisory else blocking).append((name, why))


def show(items):
    for name, why in items:
        print("        %s" % name)
        for line in textwrap.wrap(why, 68) or ["(the reviewer gave no explanation)"]:
            print("            %s" % line)


print("")
print("Rubric summary: %d passed, %d not applicable, %d failed (%d blocking, %d advisory)" % (
    passed, not_applicable, len(blocking) + len(advice), len(blocking), len(advice)))

if blocking:
    print("")
    print("FAIL  fix these before you submit:")
    show(blocking)

if advice:
    print("")
    print("WARN  these don't block your submission. We'd raise them with you rather than")
    print("      reject the task, so use your judgement:")
    show(advice)

for error in errors:
    print("")
    print("WARN  the reviewing agent reported an error: %s" % error)

print("")
print("Full report: %s" % report_path)
if blocking:
    print("A blocking criterion failed. Fix those, then run this again.")
    sys.exit(1)
if errors and passed + not_applicable == 0:
    print("The review didn't finish, so nothing was graded. Run it again.")
    sys.exit(1)
if advice:
    print("No blocking criterion failed, so your task is submittable as it stands.")
else:
    print("Every criterion passed.")
sys.exit(0)
SUMMARY
summary=$?
[ "$status" -eq 0 ] || exit "$status"
exit "$summary"
