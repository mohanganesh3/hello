#!/bin/bash
# Usage: ./run-agent.sh <task-folder>   Do one cheap agent run on your task, to see that it works.
# It shows that the image builds, your data is in /home/agent/data/, an agent can work and write its
# output, and the grader scores it. Pass or fail doesn't matter: the portal runs the real evaluation
# (README section 6).
# Set your key first: export OPENROUTER_API_KEY=<your-openrouter-key>
# The run is saved in trajectories/, on your machine only: you don't upload it. To see it: harbor view trajectories
set -u

task="${1:?Usage: ./run-agent.sh <task-folder>}"
shift
task="${task%/}"
[ -f "$task/task.toml" ] || { echo "No task.toml in $task"; exit 2; }
[ -n "${OPENROUTER_API_KEY:-}" ] || { echo "Set your OpenRouter key first: export OPENROUTER_API_KEY=<your-openrouter-key>"; exit 2; }
harbor_version=0.25.0
command -v harbor >/dev/null || { echo "Harbor isn't installed. Run: uv tool install harbor==$harbor_version"; exit 2; }
found=$(harbor --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+[0-9A-Za-z.+-]*' | head -n 1)
[ "$found" = "$harbor_version" ] || { echo "This needs Harbor $harbor_version, and yours is version ${found:-unknown}. Run: uv tool install harbor==$harbor_version"; exit 2; }
docker info >/dev/null 2>&1 || { echo "Docker isn't running."; exit 2; }

# The agent is DeepSeek V4.1 Flash in opencode, through OpenRouter, the model and agent the portal
# also runs, at the opencode version we test with. The config tells opencode the model's context
# limit, so it can shorten a conversation before it gets too long. The model names no output
# limit, so the config gives opencode's own 32,000, as the portal does: opencode takes no context
# limit without one. As on the portal, it turns off snapshots, which copy the working folder into
# the logs and make runs end with an error, session titles, which opencode would ask a second model
# for, and the task tool, which starts subagents.
config='{"snapshot":false,"agent":{"title":{"disable":true}},"permission":{"task":"deny"},"provider":{"openrouter":{"models":{"deepseek/deepseek-v4.1-flash-1017":{"limit":{"context":1048576,"output":32000}}}}}}'
agent=(-a opencode -m openrouter/deepseek/deepseek-v4.1-flash-1017 --ak version=1.19.6 --ak "opencode_config=$config")

# Your task stays offline: while it works, the model can reach only OpenRouter.
# Harbor installs opencode before the model starts. That setup may use the Debian and Ubuntu
# package servers, GitHub, Node.js and npm. The model can't reach them.
setup_hosts=(deb.debian.org archive.ubuntu.com security.ubuntu.com ports.ubuntu.com
  github.com raw.githubusercontent.com nodejs.org registry.npmjs.org)
hosts=(--allow-agent-host openrouter.ai)
for host in "${setup_hosts[@]}"; do hosts+=(--allow-environment-host "$host"); done

# Harbor installs opencode at the start of the run. If your Dockerfile lacks curl, nodejs and
# npm, it installs those first, which can take longer than Harbor's 6 minutes. Allow 18, and try
# again, up to 2 more times, if a download fails.
setup=(--agent-setup-timeout-multiplier 3 --max-retries 2 --retry-include NetworkConnectionError)

# -k 1 runs your task once. The run is saved in trajectories/, beside your task folder. Ctrl-C
# stops the run, and the step below still happens.
runs_dir="$(cd "$task/.." && pwd)/trajectories"
trap : INT
harbor run -p "$task" "${agent[@]}" -k 1 -o "$runs_dir" "${hosts[@]}" "${setup[@]}" "$@"
status=$?
trap - INT

# A run can record your key, for example when the model lists its environment variables. Replace
# it with as many asterisks in every saved run, so no file changes size, before you commit.
if [ -d "$runs_dir" ]; then
  find "$runs_dir" -type f -exec perl -pi -e \
    's/\Q$ENV{OPENROUTER_API_KEY}\E/"*" x length $&/ge; s/(?<=sk-or-v1-)[0-9A-Za-z]{32,}/"*" x length $&/ge' {} + \
    || echo "Couldn't check every saved run for your key. Run ./check.sh before you commit: it fails if it finds one."
fi
exit "$status"
