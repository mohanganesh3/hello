#!/bin/bash
# Usage: ./check.sh <task-folder>
# Runs the checks we run first. All of them must pass before you submit.
set -u

task="${1:?Usage: ./check.sh <task-folder>}"
task="${task%/}"
[ -f "$task/task.toml" ] || { echo "No task.toml in $task"; exit 2; }
# The one Harbor version tasks are checked with locally and in grading.
harbor_version=0.25.0
command -v harbor >/dev/null || { echo "Harbor isn't installed. Run: uv tool install harbor==$harbor_version"; exit 2; }
found=$(harbor --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+[0-9A-Za-z.+-]*' | head -n 1)
if [ "$found" != "$harbor_version" ]; then
  echo "Tasks are checked with Harbor $harbor_version, and yours ($(command -v harbor)) is version ${found:-unknown}. Run: uv tool install harbor==$harbor_version"
  exit 2
fi
docker info >/dev/null 2>&1 || { echo "Docker isn't running."; exit 2; }
# Major versions of Docker and Docker Compose required locally and in grading.
docker_major=29
compose_major=5
IFS='|' read -r docker_engine docker_platform docker_kernel < <(
  docker version --format '{{.Server.Version}}|{{.Server.Platform.Name}}|{{.Server.KernelVersion}}' 2>/dev/null)
compose_version=$(docker compose version --short 2>/dev/null)
compose_version=${compose_version#v}
if [ "${docker_engine%%.*}" != "$docker_major" ]; then
  echo "Tasks are checked with Docker $docker_major, and yours is version ${docker_engine:-unknown}. Use a Docker Desktop that has Docker $docker_major, or install Docker Engine $docker_major."
  exit 2
fi
if [ "${compose_version%%.*}" != "$compose_major" ]; then
  echo "Tasks are checked with Docker Compose $compose_major, and yours is version ${compose_version:-unknown}. Use a Docker Desktop that has it, or install version $compose_major of the Compose plugin."
  exit 2
fi
echo "Checking with Harbor $harbor_version, Docker ${docker_engine:-(version unknown)} (${docker_platform:+$docker_platform, }kernel ${docker_kernel:-unknown}) and Docker Compose ${compose_version:-(version unknown)}."
# Only check kernel firewall support when task.toml restricts network access (no-network / allowlist).
if grep -qE '^[[:space:]]*network_mode[[:space:]]*=[[:space:]]*"(no-network|allowlist)"' "$task/task.toml"; then
  docker run --rm alpine:3.23.4@sha256:5b10f432ef3da1b8d4c7eb6c487f2f5a8f096bc91145e68878dd4a5019afde11 \
    sh -c "[ ! -f /proc/config.gz ] || zcat /proc/config.gz | grep -qE '^CONFIG_NFT_FIB_INET=[ym]'" >/dev/null 2>&1 \
    || { echo "Your Docker can't enforce network_mode = \"no-network\"/\"allowlist\". Update Docker and try again."; exit 2; }
fi

work=$(mktemp -d)
failed=0

# Runs one agent, optionally several times, and checks the score of every run.
expect() {
  local label="$1" path="$2" agent="$3" want="$4" runs="${5:-1}"
  harbor run -p "$path" -a "$agent" -k "$runs" -o "$work/jobs" --job-name "$label" -y ${override_gpus:+--override-gpus "$override_gpus"} > "$work/$label.log" 2>&1
  local scores shown matches every=""
  scores=$(find "$work/jobs/$label" -path '*/verifier/reward.txt' -exec sh -c 'tr -d "[:space:]" < "$1"; echo' _ {} \; 2>/dev/null)
  shown=$(printf '%s' "$scores" | tr '\n' ' ')
  matches=$(printf '%s\n' "$scores" | grep -cx "$want")
  [ "$runs" -gt 1 ] && every=" in all $runs runs"
  if [ -n "$(find "$work/jobs/$label" -name exception.txt 2>/dev/null)" ]; then
    echo "FAIL  $label crashed (log: $work/$label.log)"
    failed=1
  elif [ "$matches" = "$runs" ]; then
    echo "PASS  $label scored $want$every"
  else
    echo "FAIL  $label scored '${shown:-no score}', expected $want$every (log: $work/$label.log)"
    failed=1
  fi
}

if harbor lint "$task" > "$work/lint.log" 2>&1; then
  echo "PASS  lint"
else
  echo "FAIL  lint (see below)"
  cat "$work/lint.log"
  if grep -q "could not load this configuration" "$work/lint.log"; then
    echo "If docker-compose.yaml looks right, your Docker Compose may be too old. Update Docker and try again."
  fi
  failed=1
fi

# A model should fail because the task is hard, not because it ran out of time.
min_timeout=14400
timeout=$(awk '
  /^[[:space:]]*\[/ { in_agent = /^[[:space:]]*\[agent\][[:space:]]*(#.*)?$/ }
  in_agent && /^[[:space:]]*timeout_sec[[:space:]]*=/ { sub(/^[^=]*=/, ""); print $0 + 0; exit }
' "$task/task.toml")
if [ -z "$timeout" ]; then
  echo "FAIL  agent timeout isn't set. Set [agent] timeout_sec in task.toml to $min_timeout or more"
  failed=1
elif awk -v t="$timeout" -v min="$min_timeout" 'BEGIN { exit !(t + 0 >= min + 0) }'; then
  echo "PASS  agent timeout is ${timeout}s"
else
  echo "FAIL  agent timeout is ${timeout}s. Set [agent] timeout_sec in task.toml to $min_timeout or more"
  failed=1
fi

# Grading runs in a sandbox of its own, Harbor's separate verifier mode, for the task or each step.
# Harbor's own lint rule decides it. --select picks the rules here, so a task's own
# [metadata.harbor.lint] can't switch it off.
if harbor lint --select shared-verifier --select invalid-task-config "$task" > "$work/separate.log" 2>&1; then
  echo "PASS  grading runs in a sandbox of its own"
else
  echo "FAIL  grading doesn't run in a sandbox of its own. Set [verifier] environment_mode = \"separate\" in task.toml, and no step's to \"shared\""
  cat "$work/separate.log"
  failed=1
fi

# Every Dockerfile must start with `# syntax=docker/dockerfile:1` at line 1 for build compatibility.
syntax_line='# syntax=docker/dockerfile:1'
directive='^#[[:space:]]*([A-Za-z][A-Za-z0-9]*)[[:space:]]*=[[:space:]]*(.*[^[:space:]])[[:space:]]*$'
parser='^(docker\.io/)?docker/dockerfile:1(\.[0-9]+){0,2}(-labs)?(@sha256:[0-9a-f]{64})?$'
dockerfiles=0
unasked=""
while IFS= read -r -d '' dockerfile; do
  dockerfiles=$((dockerfiles + 1))
  syntax=""
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    [[ $line =~ $directive ]] || break
    key="${BASH_REMATCH[1]}"
    value="${BASH_REMATCH[2]}"
    case "$(printf '%s' "$key" | tr '[:upper:]' '[:lower:]')" in
      syntax) syntax="$value"; break ;;
      escape|check) ;;
      *) break ;;
    esac
  done < <(LC_ALL=C sed $'1s/^\xEF\xBB\xBF//' "$dockerfile")
  [[ $syntax =~ $parser ]] || unasked="$unasked${dockerfile#"$task"/}"$'\n'
done < <(find "$task" -type f \( -iname Dockerfile -o -iname 'Dockerfile.*' -o -iname '*.Dockerfile' \) ! -iname '*.dockerignore' -print0)
if [ -n "$unasked" ]; then
  echo "FAIL  these Dockerfiles must start with $syntax_line on line 1:"
  printf '%s' "$unasked" | sed 's/^/        /'
  failed=1
elif [ "$dockerfiles" -gt 0 ]; then
  echo "PASS  every Dockerfile starts with $syntax_line"
fi

# The write-up goes beside instruction.md.
write_up="$task/SUBMISSION.md"
if [ -z "$(find "$task" -mindepth 1 -maxdepth 1 -type f -name SUBMISSION.md)" ]; then
  echo "FAIL  $write_up is missing. Copy the template from example-task and fill it in"
  failed=1
elif [ "$(wc -c < "$write_up")" -gt 100000 ]; then
  echo "FAIL  $write_up is over 100 KB"
  failed=1
elif [ "$(LC_ALL=C tr -d '\000' < "$write_up" | wc -c)" -ne "$(wc -c < "$write_up")" ] \
  || ! iconv -f UTF-8 -t UTF-8 < "$write_up" > /dev/null 2>&1; then
  echo "FAIL  $write_up isn't UTF-8 text"
  failed=1
elif ! LC_ALL=C grep -q '[^[:space:]]' "$write_up"; then
  echo "FAIL  $write_up is blank"
  failed=1
else
  echo "PASS  SUBMISSION.md"
fi
copies=$(find "$task/environment" -iname SUBMISSION.md 2>/dev/null)
if [ -n "$copies" ]; then
  echo "FAIL  keep SUBMISSION.md only beside instruction.md, never under environment/:"
  printf '%s\n' "$copies" | sed 's/^/        /'
  failed=1
fi

# RUN_ANALYSIS.md, beside the task folder, is a template for the run analysis you write on the
# portal after its model runs. It isn't uploaded, so this only warns.
analysis="$(cd "$task/.." && pwd)/RUN_ANALYSIS.md"
# SHA-256 of the blank RUN_ANALYSIS.md template. Update if the template changes:
#   tr -d '\r' < RUN_ANALYSIS.md | shasum -a 256
template_sha=ea0b5899c8b48fc39513ef6429fdb3a844d2784e44692fbf07c942e55624ca25
sha256() { if command -v sha256sum >/dev/null; then sha256sum; else shasum -a 256 2>/dev/null; fi | cut -d' ' -f1; }
if [ ! -f "$analysis" ] || ! LC_ALL=C grep -q '[^[:space:]]' "$analysis" \
  || [ "$(tr -d '\r' < "$analysis" | sha256)" = "$template_sha" ]; then
  echo "WARN  RUN_ANALYSIS.md isn't filled in. That's expected until the end: you write the run analysis last, after the portal's model runs, from their trajectories, and this file is a template for it (README section 6)."
else
  echo "PASS  RUN_ANALYSIS.md"
fi
inside=$(find "$task" -iname RUN_ANALYSIS.md)
if [ -n "$inside" ]; then
  echo "WARN  Keep RUN_ANALYSIS.md beside the task folder, not in it. The portal takes the run analysis in its Run analysis box, not as a file:"
  printf '%s\n' "$inside" | sed 's/^/        /'
fi

# The portal's own script, which it compares byte for byte and refuses otherwise. This is the
# SHA-256 of example-task/environment/fetch_datasets.py. Update it when the script is
# copied again from the portal.
fetch_sha=e64e5494dab474c00585060e4c1b72c7eccb9418740e57b6b17b63e0f297e021
fetch_script="$task/environment/fetch_datasets.py"
if [ -f "$fetch_script" ]; then
  if [ "$(sha256 < "$fetch_script")" = "$fetch_sha" ]; then
    echo "PASS  fetch_datasets.py is ours, unchanged"
  else
    echo "FAIL  $fetch_script isn't our script, byte for byte. Copy it again, unchanged, from the starter's example-task/environment/"
    failed=1
  fi
fi

# Logs, and every other input the model reads, go in environment/data/, and the line that runs
# fetch_datasets.py puts them in /home/agent/data/ (README section 3). The portal takes them apart
# from the rest of the task, from each one's link or from your browser, and refuses a task whose
# build can't put them in its image. This checks the same rules.
file_size() { stat -c %s "$1" 2>/dev/null || stat -f %z "$1" 2>/dev/null || echo 0; }
data_files=$(find "$task/environment/data" -type f ! -name .gitkeep ! -name .gitignore ! -iname .DS_Store \
  ! -name '*+partial' ! -path '*/.git/*' ! -ipath '*/__MACOSX/*' 2>/dev/null | LC_ALL=C sort)
if [ -z "$data_files" ]; then
  echo "WARN  environment/data/ has no logs. Put the logs the model reads there (README section 3)."
else
  data_count=$(printf '%s\n' "$data_files" | wc -l | tr -d ' ')
  data_bytes=0
  while IFS= read -r file; do
    data_bytes=$((data_bytes + $(file_size "$file")))
  done <<< "$data_files"
  data_mb=$(( (data_bytes + 1048575) / 1048576 ))
  data_faults=""
  fault() { data_faults="$data_faults$1"$'\n'; }
  [ "$data_count" -le 100 ] \
    || fault "environment/data/ holds $data_count files, and the portal takes 100 at most. Pack many small logs into one archive, such as a .tar.gz."
  [ "$data_bytes" -le 20000000000 ] \
    || fault "environment/data/ comes to $data_mb MB, and the portal takes 20 GB at most."
  [ ! -e "$task/environment/docker-compose.yaml" ] \
    || fault "environment/docker-compose.yaml: a task with logs in environment/data/ has to be one container for now. Run every service the system needs in that container."
  environment_value() {
    awk -v key="$1" '
      /^[[:space:]]*\[/ { in_env = /^[[:space:]]*\[[[:space:]]*environment[[:space:]]*\][[:space:]]*(#.*)?$/ }
      in_env && $0 ~ "^[[:space:]]*" key "[[:space:]]*=" { sub(/^[^=]*=[[:space:]]*/, ""); sub(/[[:space:]]*#.*$/, ""); gsub(/_/, ""); print; exit }
    ' "$task/task.toml"
  }
  [ -z "$(environment_value docker_image)" ] \
    || fault "task.toml sets [environment] docker_image, so Harbor never builds environment/Dockerfile, which puts the logs in. Take docker_image out."
  [ -f "$task/environment/fetch_datasets.py" ] \
    || fault "environment/fetch_datasets.py is missing. Copy it, unchanged, from the starter's example-task/environment/."
  dockerfile="$task/environment/Dockerfile"
  fetch_line='^[[:space:]]*[Rr][Uu][Nn] --mount=type=bind,target=/context python3 /context/fetch_datasets\.py /context (/[A-Za-z0-9._-]+)+[[:space:]]*$'
  if [ ! -f "$dockerfile" ]; then
    fault "environment/Dockerfile is missing, and it's what puts the logs in the image."
  elif ! tr -d '\r' < "$dockerfile" | grep -qE "$fetch_line"; then
    fault "environment/Dockerfile never runs fetch_datasets.py. Copy the line that does from the starter's example-task/environment/Dockerfile, on one line, changing only its last folder."
  else
    # COPY or ADD of the whole build folder, or of data/, would put the logs in the image on your
    # machine and not on the portal, which leaves environment/data/ out of the build.
    copied=$(tr -d '\r' < "$dockerfile" | awk '
      toupper($1) != "COPY" && toupper($1) != "ADD" { next }
      /--from=/ { next }
      {
        line = $0
        sub(/^[[:space:]]*[A-Za-z]+[[:space:]]+/, "", line)
        gsub(/[][",]/, " ", line)
        n = split(line, words, /[[:space:]]+/)
        count = 0
        for (i = 1; i <= n; i++) if (words[i] != "" && words[i] !~ /^--/) names[++count] = words[i]
        for (i = 1; i < count; i++) {
          plain = names[i]
          sub(/^\.\//, "", plain)
          sub(/\/+$/, "", plain)
          if (plain == "" || plain == "." || plain == "*" || plain == "data" || plain == "datasets.links.json" || plain ~ /^data\// || plain ~ /^data\*/)
            print names[i]
        }
      }')
    [ -z "$copied" ] \
      || fault "environment/Dockerfile copies $(printf '%s' "$copied" | tr '\n' ' ')into the image, which takes environment/data/ with it on your machine and not on the portal. Copy what the image needs by name, and leave the logs to fetch_datasets.py."
  fi
  # The disk and build time the logs need (storage_mb and build_timeout_sec) aren't checked: the
  # portal's upload window raises either one that's short in the copy of task.toml it uploads.
  if [ -n "$data_faults" ]; then
    echo "FAIL  the portal would refuse this task's logs:"
    printf '%s' "$data_faults" | sed 's/^/        /'
    failed=1
  else
    echo "PASS  environment/data/ holds $data_count files, $data_mb MB, and the build puts them in the image as the portal's does"
  fi

  # The logs reach the model and the portal as they are, so personal and sensitive data has to be
  # masked first. This finds only some of it, in text files, so it warns.
  sensitive=$(printf '%s\n' "$data_files" | tr '\n' '\0' | xargs -0 env LC_ALL=C grep -IlE -m 1 \
    -e '[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}' \
    -e '-----BEGIN ([A-Z]+ )*PRIVATE KEY-----' \
    -e '(AKIA|ASIA)[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{36}|xox[abposr]-[A-Za-z0-9-]{10,}|eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.' \
    -e '([Pp]ass(word|wd)?|[Ss]ecret|[Aa]pi[_-]?[Kk]ey|[Aa]ccess[_-]?[Tt]oken|[Aa]uthorization)["'"'"']?[[:space:]]*[:=][[:space:]]*["'"'"']?(Bearer |Basic )?[^[:space:]"'"'"',;&]{6,}' \
    2>/dev/null)
  if [ -n "$sensitive" ]; then
    echo "WARN  these logs hold what looks like an email address, a key, a token or a password. Mask personal and sensitive data before you upload (README section 3):"
    printf '%s\n' "$sensitive" | sed 's/^/        /'
  fi
fi

# Logs the model reads belong in environment/data/, not beside the Dockerfile or in the system's
# files, where the portal's upload would take them with the rest. Held-out files in tests/ and
# solution/ are fine.
stray=$(find "$task" -type f \( -iname '*.log' -o -iname '*.log.[0-9]*' -o -iname '*.jsonl' \
  -o -iname '*.ndjson' -o -iname '*.evtx' -o -iname '*.pcap' -o -iname '*.pcapng' -o -iname '*.journal' \
  -o -iname '*.gz' -o -iname '*.tgz' -o -iname '*.zst' -o -iname '*.xz' -o -iname '*.bz2' \) \
  ! -path "$task/environment/data/*" ! -path "$task/tests/*" ! -path "$task/solution/*" 2>/dev/null)
if [ -n "$stray" ]; then
  echo "WARN  these look like logs, outside environment/data/. Put every log the model reads in environment/data/ (README section 3). A file the system needs in order to run can stay:"
  printf '%s\n' "$stray" | sed 's/^/        /'
fi
# The rest of the task goes up as a zip of 100 MB at most.
rest_kb=$(find "$task" -type f ! -path "$task/environment/data/*" ! -path '*/.git/*' ! -iname .DS_Store \
  -exec du -k {} + 2>/dev/null | awk '{ total += $1 } END { print total + 0 }')
if [ "$rest_kb" -gt 100000 ]; then
  echo "WARN  the task comes to $((rest_kb / 1000)) MB without environment/data/, and the portal takes that part as a zip of 100 MB at most. Move logs and other large inputs into environment/data/."
fi

# The model can read everything in environment/data/, so it holds input data alone. Only the author
# can say so, so it's asked only in a terminal, and a coding agent running this can't answer it.
unconfirmed=0
if [ -t 0 ]; then
  answer=""
  read -r -p "Does $task/environment/data/ hold only input data for the model, such as its logs, and nothing else, such as answers, solutions, notes or scripts? [y/N] " answer || true
  case "$answer" in
    [Yy] | [Yy][Ee][Ss]) echo "PASS  you confirmed environment/data/ holds only input data" ;;
    *)
      echo "FAIL  move everything that isn't input data for the model out of $task/environment/data/, then run ./check.sh again"
      failed=1
      ;;
  esac
else
  unconfirmed=1
  echo "CONFIRM  only you can confirm that environment/data/ holds only input data for the model. Run ./check.sh yourself in a terminal, and it asks."
fi

# The agent run from ./run-agent.sh goes beside the task folder, in trajectories/. It stays on
# your machine: it isn't uploaded.
top="$(cd "$task/.." && pwd)"
runs=$(find "$top/trajectories" -mindepth 3 -maxdepth 3 -name result.json 2>/dev/null | wc -l | tr -d ' ')
if [ "$runs" = 0 ]; then
  echo "WARN  trajectories/ has no agent run. ./run-agent.sh does one, to show your task works end to end (README section 4.2)."
else
  passes=$(find "$top/trajectories" -mindepth 4 -maxdepth 4 -path '*/verifier/reward.txt' \
    -exec sh -c 'tr -d "[:space:]" < "$1"; echo' _ {} \; 2>/dev/null | grep -cx 1)
  # A run can record your OpenRouter key, for example when the model lists its environment variables.
  keyed=$(cd "$top" && {
    grep -rlE 'sk-or-v1-[0-9A-Za-z]{32,}' trajectories
    [ -z "${OPENROUTER_API_KEY:-}" ] || grep -rlF -f <(printf '%s\n' "$OPENROUTER_API_KEY") trajectories
  } 2>/dev/null | sort -u)
  if [ -n "$keyed" ]; then
    echo "FAIL  these runs hold an OpenRouter key. Replace it with asterisks by running the line below, from the top of the repo. If you've committed it already, also revoke the key on OpenRouter, because git history keeps it:"
    printf '%s\n' "$keyed" | sed 's/^/        /'
    echo "        find trajectories -type f -exec perl -pi -e 's/(?<=sk-or-v1-)[0-9A-Za-z]{32,}/\"*\" x length \$&/ge' {} +"
    failed=1
  fi
  [ -n "$keyed" ] || echo "PASS  trajectories/ has agent runs: $runs, of which $passes scored 1"
fi

# The portal takes the task folder as your browser reads it, and Chrome leaves out symbolic links
# without a word, so warn about any link in the task folder.
links=$(find "$task" -type l 2>/dev/null)
if [ -n "$links" ]; then
  echo "WARN  your browser may leave out these symbolic links when you upload the folder, as Chrome does. Copy the real file in place of each one:"
  printf '%s\n' "$links" | sed 's/^/        /'
fi

# Harbor asks Docker for a task's GPU as an NVIDIA device, which needs the NVIDIA Container
# Toolkit, whose setup adds an nvidia runtime to Docker. Without one, as on a Mac, the runs
# below go without a GPU, so they still check the rest. A task with no GPU runs as before.
override_gpus=""
asks_gpu=$(awk '
  /^[[:space:]]*\[/ { in_env = /^[[:space:]]*\[[[:space:]]*environment[[:space:]]*\][[:space:]]*(#.*)?$/ }
  in_env && /^[[:space:]]*gpus[[:space:]]*=/ { sub(/^[^=]*=[^0-9#]*/, ""); if ($0 + 0 > 0) print "yes"; exit }
' "$task/task.toml")
if [ "$asks_gpu" = yes ] && ! docker info --format '{{json .Runtimes}}' 2>/dev/null | grep -q '"nvidia"'; then
  override_gpus=0
  echo "WARN  task.toml asks for a GPU and your Docker shows no NVIDIA runtime, so the runs below go without a GPU (harbor run --override-gpus 0) and the GPU path wasn't checked. If your reference solution needs the GPU, it fails here: run ./check.sh where Docker has an NVIDIA GPU, or check it with the portal's Reference run."
fi

# Three runs of the reference catch a flaky check.
expect reference "$task" oracle 1 3
expect do-nothing "$task" nop 0

if [ "$failed" = 0 ] && [ "$unconfirmed" = 1 ]; then
  echo "All checks passed. Before you upload, run ./check.sh yourself in a terminal to confirm environment/data/ holds only input data."
elif [ "$failed" = 0 ]; then
  echo "All checks passed. Next: upload your task folder to the portal, which runs the models (README section 6)."
else
  echo "Fix the failures above before you upload your task."
fi
exit "$failed"
