#!/bin/bash
set -u
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
export TZ=Asia/Taipei

repo=${TOMICA_REPO:-"$HOME/tomica-sale-auto"}
python=${TOMICA_PY:-/usr/bin/python3}
printf -v quoted_python '%q' "$python"
promo=${TOMICA_PROMO:-"$quoted_python -I tools/promo.py"}
fetch=${TOMICA_FETCH:-"$quoted_python -I tools/fetch.py"}
max_age=${TOMICA_MAX_AGE_HOURS:-12}
no_push=${TOMICA_NO_PUSH:-0}

log() { printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S %Z')" "$*"; }
finish() {
    local status=$1
    shift
    log "done $*"
    exit "$status"
}
run_logged() {
    "$@" 2>&1 | while IFS= read -r line || [[ -n "$line" ]]; do
        log "$line"
    done
    return "${PIPESTATUS[0]}"
}

mode=${1-}
case "$#:$mode" in
    0:|1:pchome|1:funbox) ;;
    *) finish 1 '用法：auto_update.sh [pchome|funbox]' ;;
esac
if [[ -n "$mode" ]]; then
    fetch="$fetch --only $mode"
fi

# Lock a dedicated file rather than the repo directory because fetch.py and
# promo.py flock the directory themselves, which would deadlock.
# This also protects a live run that exceeds 30 minutes.
if ! { exec 9>>"$repo/.auto_update.flock"; } 2>/dev/null; then
    finish 1 'fail: cannot open repository directory'
fi
lock="$repo/.auto_update.lock"
/usr/bin/python3 -I - "$lock" 2>/dev/null <<'PY'
import fcntl
import os
import sys
import time

lock = sys.argv[1]
try:
    fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(10)

try:
    try:
        os.mkdir(lock)
    except FileExistsError:
        if time.time() - os.lstat(lock).st_mtime <= 30 * 60:
            sys.exit(10)
        os.rmdir(lock)
        os.mkdir(lock)
except OSError:
    sys.exit(11)
PY
case $? in
    0) ;;
    10) finish 0 'skip: update lock is held' ;;
    *) finish 1 'fail: cannot acquire update lock' ;;
esac
# Keep the lock path valid after cd, including for relative repo overrides.
lock="$(cd "$repo" && pwd -P)/.auto_update.lock"
trap 'rmdir "$lock" 2>/dev/null' EXIT
trap 'finish 1 "fail: interrupted"' HUP INT TERM

if ! cd "$repo" || [[ "$(git rev-parse --show-prefix 2>/dev/null)" != '' ]] ||
    [[ "$(git rev-parse --is-inside-work-tree 2>/dev/null)" != true ]] ||
    ! git remote get-url origin >/dev/null 2>&1; then
    finish 1 'fail: expected a Git worktree root with an origin remote'
fi
if ! run_logged git pull --ff-only; then
    finish 1 'fail: fast-forward pull failed'
fi

promo_status=0
fetch_status=0
if [[ "$mode" != pchome ]]; then
    run_logged /bin/bash -c "$promo" || promo_status=$?
fi
run_logged /bin/bash -c "$fetch" || fetch_status=$?
log "tools: promo=$promo_status fetch=$fetch_status"

restore() {
    run_logged git checkout -- data.json || finish 3 'fail: could not restore data.json'
}

decision=$(/usr/bin/python3 -I - "$max_age" "$promo_status" "$fetch_status" 2>/dev/null <<'PY'
import json
import subprocess
import sys
import time

def reject_constant(value):
    raise ValueError(f"Invalid JSON constant: {value}")


try:
    with open("data.json", encoding="utf-8") as file:
        working = json.load(file, parse_constant=reject_constant)
    if (not isinstance(working, dict) or
            not isinstance(working.get("items"), list) or
            not working["items"] or not working.get("updated")):
        sys.exit(3)
    head = json.loads(subprocess.check_output(
        ["git", "show", "HEAD:data.json"], stderr=subprocess.DEVNULL
    ))
    if any(working.get(field) != head.get(field) for field in ("items", "promos")):
        print("items or promos changed")
    elif sys.argv[2:] == ["0", "0"]:
        commit_time = int(subprocess.check_output(["git", "log", "-1", "--format=%ct"]))
        if time.time() - commit_time >= float(sys.argv[1]) * 3600:
            print("refresh due")
except (OSError, ValueError, AttributeError, subprocess.CalledProcessError):
    sys.exit(3)
PY
)
if [[ $? != 0 ]]; then
    restore
    finish 3 'fail: data.json validation or comparison failed'
fi
if [[ -z "$decision" ]]; then
    restore
    if (( promo_status != 0 || fetch_status != 0 )); then
        finish 2 'fail: a tool failed and items and promos are unchanged'
    fi
    finish 0 'skip: items and promos are unchanged and refresh is not due'
fi

if ! run_logged git add -- data.json ||
    ! run_logged git -c user.name=shen780910-dot \
        -c user.email=shen780910-dot@users.noreply.github.com \
        commit --only --allow-empty -m "data: 自動更新 $(date '+%Y-%m-%d %H:%M')" -- data.json; then
    finish 1 'fail: could not commit data.json'
fi
if [[ "$no_push" == 1 ]]; then
    finish 0 "commit: $decision (push disabled)"
fi
if ! run_logged git push; then
    log 'push failed; trying one rebase and push'
    if ! run_logged git pull --rebase; then
        if [[ -d "$(git rev-parse --git-path rebase-merge)" ||
              -d "$(git rev-parse --git-path rebase-apply)" ]]; then
            run_logged git rebase --abort
        fi
        finish 4 'fail: push failed and rebase did not succeed'
    fi
    if ! run_logged git push; then
        finish 4 'fail: push retry failed'
    fi
fi
finish 0 "commit: $decision (pushed)"
