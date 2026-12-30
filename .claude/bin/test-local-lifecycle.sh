#!/usr/bin/env bash
# Test for .claude/bin/local-lifecycle. It runs the wrapper in a throwaway
# git repository whose scripts/toolbox-run.sh is a stub that prints its
# arguments and the names of its environment variables, with stub docker and
# podman commands first in PATH, so nothing real runs.
set -uo pipefail

BIN="$(cd "$(dirname "$0")" && pwd)"
LL="$BIN/local-lifecycle"
TMP=$(cd "$(mktemp -d)" && pwd -P); trap 'rm -rf "$TMP"' EXIT
pass=0 fail=0
export TMP
unset CONTAINER_ENGINE DOCKER_CONFIG XDG_CONFIG_HOME XDG_DATA_HOME LOCAL_LIFECYCLE_PIDFILE

# The engine stubs. <engine>.world holds "<id> <name>" lines, with a third word
# "stopped" for a container that only `ps -a` shows; <engine>.toolboxes holds
# what inspect prints for the running ones. A file <engine>.down, <engine>.mute,
# <engine>.noids or <engine>.blind makes every command, `ps -a`, `ps -q` or
# `inspect` fail.
mkdir "$TMP/bin" "$TMP/home"
cat > "$TMP/bin/docker" <<'EOS'
#!/usr/bin/env bash
me="${0##*/}"
[ ! -e "$TMP/$me.down" ] || { echo "no daemon" >&2; exit 1; }
case "$1" in
  --version) echo "$me version 1" ;;
  ps)
    case " $* " in
      *" -q "*) [ ! -e "$TMP/$me.noids" ] || exit 1; echo id0; exit 0 ;;
      *" -a "*) [ ! -e "$TMP/$me.mute" ] || exit 1; cut -d' ' -f1,2 "$TMP/$me.world" 2>/dev/null ;;
      *) grep -v ' stopped$' "$TMP/$me.world" 2>/dev/null ;;
    esac ;;
  inspect) [ ! -e "$TMP/$me.blind" ] || exit 1; echo "db postgres:18 [docker-entrypoint.sh]"; cat "$TMP/$me.toolboxes" 2>/dev/null ;;
  run) printf 'RUN:%s\n' "$@"; env | sed 's/^/RUNENV:/' ;;
esac
exit 0
EOS
cp "$TMP/bin/docker" "$TMP/bin/podman"
chmod +x "$TMP/bin/"*
export PATH="$TMP/bin:$PATH"

# The toolbox stub: AFTER replaces the docker world, like a run would, and
# MEANWHILE the running toolbox containers.
git init -q "$TMP/main"
mkdir -p "$TMP/main/scripts"
cat > "$TMP/main/scripts/toolbox-run.sh" <<'EOS'
#!/usr/bin/env bash
echo "ARGS:$*"
echo "ENGINE:${CONTAINER_ENGINE:-}"
echo "PID:$$"
[ -z "${MEANWHILE:-}" ] || echo "$MEANWHILE" > "$TMP/docker.toolboxes"
[ -z "${AFTER+x}" ] || printf '%s' "$AFTER" > "$TMP/docker.world"
[ -z "${STUB_SLEEP:-}" ] || exec sleep "$STUB_SLEEP"   # like the exec of docker run
env | cut -d= -f1 | grep -E '^(AWS_|AZURE_|ARM_|GOOGLE_|CLOUDSDK_|KROPS_PROFILE$|GITHUB_|GIT_REPO_URL$|KEEP_ME$)' | sed 's/^/ENV:/'
exit "${STUB_RC:-0}"
EOS
chmod +x "$TMP/main/scripts/toolbox-run.sh"
git -C "$TMP/main" add -A
git -C "$TMP/main" -c user.name=t -c user.email=t@example.invalid -c commit.gpgsign=false commit -qm init
for wt in wt wt2 real; do git -C "$TMP/main" worktree add -q --detach "$TMP/$wt"; done
cp -R "$TMP/main/scripts" "$TMP/scripts"   # not in any git repository

ok()  { pass=$((pass+1)); }
bad() { fail=$((fail+1)); printf 'FAIL %s\n%s\n' "$1" "$2"; }

# run <name> <dir> <want-exit> <args...>: sets $out and $rc
run() {
  local name="$1" dir="$2" want="$3"; shift 3
  out=$(cd "$dir" && HOME="$TMP/home" AWS_PROFILE=prod AWS_SECRET_ACCESS_KEY=s AZURE_CLIENT_SECRET=s \
    ARM_CLIENT_SECRET=s GOOGLE_APPLICATION_CREDENTIALS=/k.json CLOUDSDK_CONFIG=/g \
    GITHUB_TOKEN=gh-token GITHUB_USER=gh-user GIT_REPO_URL=https://u:p@example.invalid/x \
    KROPS_PROFILE=aws KEEP_ME=1 "$LL" "$@" 2>&1)
  rc=$?
  if [ "$rc" -eq "$want" ]; then ok; else bad "$name: want exit $want, got $rc" "$out"; fi
}
has()    { if grep -qx -- "$2" <<<"$out"; then ok; else bad "$1: missing '$2'" "$out"; fi; }
hasnt()  { if grep -qE -- "$2" <<<"$out"; then bad "$1: unexpected '$2'" "$out"; else ok; fi; }
refused() { # <name> <dir> <args...>: exit 2, and the toolbox did not run
  local name="$1" dir="$2"; shift 2
  run "$name" "$dir" 2 "$@"; hasnt "$name" '^ARGS:'
}
world()  { printf '%s' "$1" > "$TMP/docker.world"; }
# Only the GitHub variables that toolbox-run.sh forwards: CI sets many others.
CREDS='^ENV:(AWS_|AZURE_|ARM_|GOOGLE_|CLOUDSDK_|KROPS_PROFILE$|GITHUB_TOKEN$|GITHUB_USER$|GIT_REPO_URL$)'
OURS=$'id1 krops-registry\nid2 mgmt-control-plane\n'
THEIRS=$'id8 krops-registry\nid9 mgmt-control-plane\n'

# Allowed forms reach the toolbox with every credential variable removed.
run "bootstrap local-host" "$TMP/wt" 0 bootstrap local-host
has   "bootstrap local-host" "ARGS:bootstrap local-host"
hasnt "bootstrap local-host" "$CREDS"
has   "bootstrap local-host" "ENV:KEEP_ME"

run "teardown local-host" "$TMP/wt" 0 teardown local-host
has   "teardown local-host" "ARGS:teardown local-host"

run "teardown --no-profile" "$TMP/wt" 0 teardown --no-profile
has   "teardown --no-profile" "ARGS:teardown"
hasnt "teardown --no-profile" "$CREDS"

# Refusals never reach the toolbox.
refused "bootstrap --no-profile" "$TMP/wt" bootstrap --no-profile
refused "bootstrap aws"          "$TMP/wt" bootstrap aws
refused "pivot local-host"       "$TMP/wt" pivot local-host
refused "one argument"           "$TMP/wt" bootstrap
refused "main checkout"          "$TMP/main" bootstrap local-host
refused "outside git"            "$TMP" bootstrap local-host
# git that fails for one question must not count as an answer
mkdir "$TMP/gitbin"
printf '#!/bin/sh\n[ "$2" != "$GIT_FAILS" ] || exit 128\nexec "%s" "$@"\n' "$(command -v git)" > "$TMP/gitbin/git"
chmod +x "$TMP/gitbin/git"
for q in --show-toplevel --absolute-git-dir --git-common-dir; do
  for dir in main wt; do
    PATH="$TMP/gitbin:$PATH" GIT_FAILS="$q" refused "git rev-parse $q fails in $dir" "$TMP/$dir" bootstrap local-host
  done
done

# ── An existing world ────────────────────────────────────────────────────────
for name in krops-registry mgmt-control-plane local-management-x-y local-workload-lb; do
  world "id9 $name"
  refused "bootstrap over $name" "$TMP/wt" bootstrap local-host
  refused "teardown of a foreign $name" "$TMP/wt" teardown local-host
  refused "--no-profile with a foreign $name" "$TMP/wt" teardown --no-profile
done
world $'id8 krops-registry stopped\nid9 mgmt-control-plane stopped'
refused "bootstrap over a stopped world" "$TMP/wt" bootstrap local-host
refused "teardown of a stopped foreign world" "$TMP/wt" teardown local-host
world $'id7 krops-registry-a\nid6 my-mgmt-db'
run "unrelated containers" "$TMP/wt" 0 bootstrap local-host

# Our own world: no second bootstrap, teardown repeatable until it is gone.
world ''
AFTER="$OURS" run "bootstrap creates a world" "$TMP/wt" 0 bootstrap local-host
out=$(git -C "$TMP/wt" status --porcelain); hasnt "marker is invisible to git" .
refused "second bootstrap" "$TMP/wt" bootstrap local-host
refused "teardown from another worktree" "$TMP/wt2" teardown local-host
run "--no-profile on our world" "$TMP/wt" 0 teardown --no-profile
AFTER='id2 mgmt-control-plane' STUB_RC=1 run "teardown fails halfway" "$TMP/wt" 1 teardown local-host
AFTER='' run "teardown again" "$TMP/wt" 0 teardown local-host
run "teardown without a world" "$TMP/wt" 0 teardown local-host
world "$THEIRS"
refused "a new world after our teardown" "$TMP/wt" teardown local-host

# A failed bootstrap can be torn down; one that left nothing owns nothing.
world ''
AFTER="$OURS" STUB_RC=1 run "bootstrap fails" "$TMP/wt" 1 bootstrap local-host
AFTER='' run "teardown after a failed bootstrap" "$TMP/wt" 0 teardown local-host
STUB_RC=1 run "bootstrap fails before creating anything" "$TMP/wt" 1 bootstrap local-host
world "$THEIRS"
refused "a new world after an empty bootstrap" "$TMP/wt" teardown local-host

# Someone removed our world without the wrapper and made their own.
world ''
AFTER="$OURS" run "bootstrap again" "$TMP/wt" 0 bootstrap local-host
world "$THEIRS"
refused "a new world with our marker left" "$TMP/wt" teardown local-host
world ''
AFTER="$THEIRS" run "a new world during a teardown of nothing" "$TMP/wt" 0 teardown local-host
refused "that world is not ours" "$TMP/wt" teardown local-host

# ── Another toolbox run ──────────────────────────────────────────────────────
world ''
THEIR_RUN="x ghcr.io/polarsquad/krops-toolbox:latest [/usr/local/bin/toolbox-entrypoint.sh] /r/krops:/workspace"
for t in "$THEIR_RUN" "x localhost/krops-toolbox:dev [mise]" "x ghcr.io/polarsquad/krops-toolbox@sha256:ab []" \
  "x sha256:ab [/usr/local/bin/toolbox-entrypoint.sh]" "x my-image:1 /usr/local/bin/toolbox-entrypoint.sh"; do
  echo "$t" > "$TMP/docker.toolboxes"
  refused "bootstrap next to $t" "$TMP/wt" bootstrap local-host
  refused "teardown next to $t" "$TMP/wt" teardown local-host
done
rm "$TMP/docker.toolboxes"
touch "$TMP/docker.blind"
refused "engine does not describe containers" "$TMP/wt" bootstrap local-host
rm "$TMP/docker.blind"
touch "$TMP/docker.noids"
refused "engine does not list running containers" "$TMP/wt" bootstrap local-host
rm "$TMP/docker.noids"
# One that slipped in after the check and is still running: adopt nothing.
MEANWHILE="$THEIR_RUN" AFTER="$THEIRS" STUB_RC=1 run "collision" "$TMP/wt" 1 bootstrap local-host
rm "$TMP/docker.toolboxes"
refused "teardown after a collision" "$TMP/wt" teardown local-host
# The same from a worktree whose path starts with ours.
world ''
MEANWHILE="x krops-toolbox:dev [/usr/local/bin/toolbox-entrypoint.sh] $TMP/wt2:/workspace" AFTER="$THEIRS" \
  run "collision with wt2" "$TMP/wt" 0 bootstrap local-host
rm "$TMP/docker.toolboxes"
refused "teardown after a collision with wt2" "$TMP/wt" teardown local-host
# Our own container, still running after its client was killed, is no collision.
world ''
MEANWHILE="x krops-toolbox:issue-9 [/usr/local/bin/toolbox-entrypoint.sh] $TMP/wt:/workspace" AFTER="$OURS" STUB_RC=137 \
  run "client killed" "$TMP/wt" 137 bootstrap local-host
refused "teardown while our own run goes on" "$TMP/wt" teardown local-host
rm "$TMP/docker.toolboxes"
AFTER='' run "teardown when it has ended" "$TMP/wt" 0 teardown local-host
# The client lost its connection before our container had created anything.
MEANWHILE="x krops-toolbox:issue-9 [/usr/local/bin/toolbox-entrypoint.sh] $TMP/wt:/workspace" STUB_RC=1 \
  run "client disconnected" "$TMP/wt" 1 bootstrap local-host
rm "$TMP/docker.toolboxes"
world "$OURS"
AFTER='' run "teardown after a disconnected bootstrap" "$TMP/wt" 0 teardown local-host

# ── Engine ───────────────────────────────────────────────────────────────────
world ''
touch "$TMP/docker.mute"
refused "engine lists nothing, bootstrap" "$TMP/wt" bootstrap local-host
refused "engine lists nothing, teardown" "$TMP/wt" teardown local-host
rm "$TMP/docker.mute"
touch "$TMP/docker.down" "$TMP/podman.down"
refused "no engine" "$TMP/wt" bootstrap local-host
has "no engine" "local-lifecycle: no running container engine found (tried docker and podman)"
CONTAINER_ENGINE=docker refused "preset engine down" "$TMP/wt" bootstrap local-host
rm "$TMP/podman.down"
run "falls back to podman" "$TMP/wt" 0 bootstrap local-host
has "falls back to podman" "ENGINE:podman"
rm "$TMP/docker.down"
CONTAINER_ENGINE=podman run "preset engine" "$TMP/wt" 0 bootstrap local-host
has "preset engine" "ENGINE:podman"
cp "$TMP/bin/docker" "$TMP/bin/nerdctl"
CONTAINER_ENGINE=nerdctl refused "unsupported engine" "$TMP/wt" bootstrap local-host
AFTER="$OURS" run "docker world" "$TMP/wt" 0 bootstrap local-host
has "docker world" "ENGINE:docker"
CONTAINER_ENGINE=podman refused "teardown with the other engine" "$TMP/wt" teardown local-host
touch "$TMP/docker.down"
refused "fallback to the other engine" "$TMP/wt" teardown local-host
rm "$TMP/docker.down"
AFTER='' run "docker world gone" "$TMP/wt" 0 teardown local-host

run "from a subdirectory" "$TMP/wt/scripts" 0 teardown local-host
LOCAL_LIFECYCLE_PIDFILE="$TMP/pid" run "PID file after the run" "$TMP/wt" 0 teardown local-host
hasnt "PID file after the run" "^PID:$(cat "$TMP/pid")\$"

# ── Azure login cache (#951), with the real toolbox-run.sh ───────────────────
cp "$BIN/../../scripts/toolbox-run.sh" "$TMP/real/scripts/toolbox-run.sh"
run "real toolbox-run.sh" "$TMP/real" 0 bootstrap local-host
has   "azure mount" "RUN:$TMP/main/.git/worktrees/real/krops-local-lifecycle/home/.krops-azure:/root/.azure"
hasnt "azure mount" "^RUN:$TMP/home"
if [ -e "$TMP/home/.krops-azure" ]; then bad "azure mount" "created in the real HOME"; else ok; fi
hasnt "github values" 'gh-token|gh-user|u:p@'
has   "docker configuration" "RUNENV:DOCKER_CONFIG=$TMP/home/.docker"
has   "podman configuration" "RUNENV:XDG_CONFIG_HOME=$TMP/home/.config"
has   "podman storage" "RUNENV:XDG_DATA_HOME=$TMP/home/.local/share"

# ── Stopping a run ───────────────────────────────────────────────────────────
# The PID in LOCAL_LIFECYCLE_PIDFILE is the run itself: started the way
# lifecycle-verifier starts it, a TERM to that PID ends the toolbox process,
# and the shell around it still logs the exit code.
world ''
(cd "$TMP/wt" && HOME="$TMP/home" STUB_SLEEP=60 LOCAL_LIFECYCLE_PIDFILE="$TMP/run.pid" \
  nohup sh -c "$LL bootstrap local-host; echo exit=\$?" > "$TMP/run.log" 2>&1 &)
for _ in $(seq 50); do
  pid=$(cat "$TMP/run.pid" 2>/dev/null) && [ "$(ps -o comm= -p "${pid:-0}" 2>/dev/null)" = sleep ] && break
  sleep 0.1
done
out="pid=${pid:-none} is '$(ps -o comm= -p "${pid:-0}" 2>/dev/null)', not the toolbox process"
case "$out" in *"'sleep'"*) ok ;; *) bad "pidfile" "$out" ;; esac
[ -n "${pid:-}" ] && kill "$pid"
for _ in $(seq 50); do grep -q '^exit=' "$TMP/run.log" && break; sleep 0.1; done
out=$(cat "$TMP/run.log")
has "stopped by pidfile" "exit=143"
if kill -0 "${pid:-0}" 2>/dev/null; then bad "stopped by pidfile" "still running"; else ok; fi
# A container that shows up after the kill is still ours.
world "$OURS"
AFTER='' run "teardown after a killed bootstrap" "$TMP/wt" 0 teardown local-host

# A hanging engine means no run, and the PID file can stop the wrapper.
mv "$TMP/bin/docker" "$TMP/docker.stub"
printf '#!/bin/sh\n[ "$1" != ps ] || exec sleep 8\n' > "$TMP/bin/docker"; chmod +x "$TMP/bin/docker"
rm "$TMP/run.pid"
(cd "$TMP/wt" && HOME="$TMP/home" LOCAL_LIFECYCLE_PIDFILE="$TMP/run.pid" \
  nohup sh -c "$LL bootstrap local-host; echo exit=\$?" > "$TMP/run.log" 2>&1 &)
for _ in $(seq 50); do [ -s "$TMP/run.pid" ] && break; sleep 0.1; done
sleep 0.5
kill "$(cat "$TMP/run.pid")"
for _ in $(seq 50); do grep -q '^exit=' "$TMP/run.log" && break; sleep 0.1; done
out=$(cat "$TMP/run.log")
hasnt "hanging engine" '^ARGS:'
if grep -q '^exit=[1-9]' <<<"$out"; then ok; else bad "hanging engine" "$out"; fi
mv "$TMP/docker.stub" "$TMP/bin/docker"

touch "$TMP/wt/.env"
refused ".env present" "$TMP/wt" bootstrap local-host

echo "passed=$pass failed=$fail"; [ "$fail" -eq 0 ]
