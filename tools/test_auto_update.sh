#!/bin/bash
set -Eeu

updater="$(cd "$(dirname "$0")" && pwd)/auto_update.sh"
sandbox="$(mktemp -d /private/tmp/tomica-auto-test.XXXXXXXX)"
trap 'rm -rf "$sandbox"' EXIT
case_name='setup'
trap 'echo "FAIL: $case_name (line $LINENO)" >&2' ERR

cd "$sandbox"
export HOME="$sandbox/home" XDG_CONFIG_HOME="$sandbox/home"
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_COUNT=0
export GIT_ALLOW_PROTOCOL=file
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
mkdir "$HOME"
git config --file "$HOME/identity" user.name 'Offline Test'
git config --file "$HOME/identity" user.email 'offline@example.invalid'
export GIT_CONFIG_GLOBAL="$HOME/identity"
git init -q --bare --initial-branch=main origin.git
git clone -q "$sandbox/origin.git" auto
export TOMICA_REPO="$sandbox/auto" TOMICA_PY=/usr/bin/python3
export TOMICA_MAX_AGE_HOURS=12 TOMICA_NO_PUSH=0
printf '%s\n' '{"items":[1],"promos":[],"updated":"seed"}' > auto/data.json
git -C auto add data.json
git -C auto commit -qm seed
git -C auto push -q -u origin main
git clone -q "$sandbox/origin.git" peer

export TEST_ROOT="$sandbox"
cat > fake.py <<'PY'
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys

tool, mode, *options = sys.argv[1:]
root = Path(os.environ["TEST_ROOT"])
with (root / "calls").open("a") as calls:
    print(" ".join([tool, *options]), file=calls)
if mode == "fail":
    sys.exit(1)
if mode == "remote":
    peer = root / "peer"
    subprocess.run(["git", "pull", "-q", "--ff-only"], cwd=peer, check=True)
    (peer / "peer.txt").write_text("remote change\n")
    subprocess.run(["git", "add", "peer.txt"], cwd=peer, check=True)
    subprocess.run(["git", "commit", "-qm", "peer change"], cwd=peer, check=True)
    subprocess.run(["git", "push", "-q"], cwd=peer, check=True)

if mode == "lock-directory":
    directory = os.open(".", os.O_RDONLY)
    fcntl.flock(directory, fcntl.LOCK_EX)

path = Path("data.json")
data = json.loads(path.read_text())
if mode in ("change", "remote"):
    data["items"].append(2)
elif mode == "empty":
    data["items"] = []
data["updated"] += "-" + tool
path.write_text(json.dumps(data) + "\n")
PY

local_head() { git -C auto rev-parse HEAD; }
remote_head() { git --git-dir=origin.git rev-parse refs/heads/main; }
run_update() {
    local actual=0
    : > calls
    export TOMICA_PROMO="/usr/bin/python3 -I ../fake.py promo $2"
    export TOMICA_FETCH="/usr/bin/python3 -I ../fake.py fetch $3"
    /bin/bash "$updater" "${@:4}" > run.log 2>&1 || actual=$?
    if [[ "$actual" != "$1" ]]; then
        cat run.log >&2
        echo "FAIL: $case_name (expected exit $1, got $actual)" >&2
        exit 1
    fi
}
unchanged() {
    [[ "$(local_head)" == "$before" && "$(remote_head)" == "$before" ]]
    git -C auto diff --exit-code HEAD -- data.json
}
pushed() {
    [[ "$(local_head)" != "$before" && "$(local_head)" == "$(remote_head)" ]]
}

case_name='1 unchanged recent'
before="$(local_head)"
run_update 0 ok ok
unchanged
[[ "$(cat calls)" == $'promo\nfetch' ]]
echo "PASS: $case_name"

case_name='2 changed items pushed'
run_update 0 ok change
pushed
echo "PASS: $case_name"

case_name='3 unchanged refresh pushed'
before="$(local_head)"
TOMICA_MAX_AGE_HOURS=0 run_update 0 ok ok
pushed
[[ "$(git -C auto diff-tree --no-commit-id --name-only -r HEAD)" == data.json ]]
echo "PASS: $case_name"

case_name='4 one or both tools fail'
before="$(local_head)"
TOMICA_MAX_AGE_HOURS=0 run_update 2 fail ok
unchanged
[[ "$(cat calls)" == $'promo\nfetch' ]]
TOMICA_MAX_AGE_HOURS=0 run_update 2 fail fail
unchanged
[[ "$(cat calls)" == $'promo\nfetch' ]]
echo "PASS: $case_name"

case_name='5 empty items rejected'
run_update 3 ok empty
unchanged
echo "PASS: $case_name"

case_name='6 rejected push rebased and retried'
run_update 0 ok remote
pushed
grep -q 'rejected' run.log
[[ "$(git -C auto log -1 --format=%s HEAD^)" == 'peer change' ]]
echo "PASS: $case_name"

case_name='7 fresh lock skips tools'
before="$(local_head)"
mkdir auto/.auto_update.lock
run_update 0 ok change
unchanged
[[ ! -s calls && -d auto/.auto_update.lock ]]
echo "PASS: $case_name"

case_name='8 stale lock recovered and no-push honored'
touch -t 200001010000 auto/.auto_update.lock
TOMICA_NO_PUSH=1 run_update 0 ok change
[[ "$(local_head)" != "$before" && "$(remote_head)" == "$before" ]]
[[ ! -e auto/.auto_update.lock ]]
echo "PASS: $case_name"
case_name='9 pchome mode skips promo'
TOMICA_NO_PUSH=1 run_update 0 fail ok pchome
[[ "$(cat calls)" == 'fetch --only pchome' ]]
echo "PASS: $case_name"

case_name='10 funbox mode runs promo'
TOMICA_NO_PUSH=1 run_update 0 ok ok funbox
[[ "$(cat calls)" == $'promo\nfetch --only funbox' ]]
echo "PASS: $case_name"

case_name='11 no mode runs both without a fetch argument'
TOMICA_NO_PUSH=1 run_update 0 ok ok
[[ "$(cat calls)" == $'promo\nfetch' ]]
echo "PASS: $case_name"

case_name='12 fetch can lock the repo directory'
before="$(local_head)"
TOMICA_MAX_AGE_HOURS=0 TOMICA_NO_PUSH=1 \
TOMICA_FETCH='/usr/bin/python3 -I ../fake.py fetch lock-directory' \
    /usr/bin/python3 -I - "$updater" <<'PY'
import os
import signal
import subprocess
import sys

with subprocess.Popen(["/bin/bash", sys.argv[1], "pchome"],
                      start_new_session=True, stdout=subprocess.PIPE,
                      stderr=subprocess.STDOUT) as update:
    try:
        output, _ = update.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        os.killpg(update.pid, signal.SIGKILL)
        output, _ = update.communicate()
        sys.stderr.buffer.write(output)
        sys.exit("Updater timed out after 20 seconds")
    if update.returncode:
        sys.stderr.buffer.write(output)
        sys.exit(update.returncode)
PY
[[ "$(local_head)" != "$before" ]]
/usr/bin/python3 -I - "$before" <<'PY'
import json
import subprocess
import sys

previous = json.loads(subprocess.check_output(["git", "-C", "auto", "show",
                                              f"{sys.argv[1]}:data.json"]))
current = json.loads(subprocess.check_output(["git", "-C", "auto", "show",
                                             "HEAD:data.json"]))
assert current["items"] and current["items"] == previous["items"]
assert current["updated"] == previous["updated"] + "-fetch"
PY
echo "PASS: $case_name"
echo 'PASS: all 12 offline cases'
