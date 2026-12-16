#!/usr/bin/env python3
"""Keep Frigate running and analysing cameras.

Run every 2 minutes by frigate-watchdog.timer. On 2026-11-13 the Tapo stream
dropped ~900 times; each ffmpeg restart leaked ~13 MB in
frigate.capture:cameraOuest until the kernel OOM-killed it (12.3 GB). Frigate
then froze without logging: no detection and no recordings for two days.
On 2026-11-21 this watchdog's own restart left conmon inside its service;
systemd killed conmon when the run ended, the next restart failed ("conmon
process killed") and Frigate stayed stopped for four days, because stopped
containers were left alone: plates, Tapo turns and camera feeds were all down.

Start the container whenever it is stopped (unless STOP exists), at most once
per START_RETRY; a start that keeps failing is reported once an hour. Restart
it when, for CHECKS consecutive runs:
  - a frigate.capture/process child uses more than MAX_MEM (RAM + swap), or
  - a camera receives frames but no longer processes them, or
  - the stats API does not answer while the container runs.
At most one restart per COOLDOWN. Every run also sets OOM_SCORE_ADJ on
Frigate's processes (podman compose 1.5 has no oom_score_adj), so the kernel
kills other processes first when the host runs out of memory. Each start or
restart is published on MQTT homelab/frigate_watchdog through the mosquitto
container, so the alert also goes out while Frigate is down (Home Assistant
sends it to Discord).

To keep Frigate stopped on purpose: touch /var/lib/frigate-watchdog/STOP.
"""
import json
import os
import subprocess
import time
import urllib.request

import yaml

STATE_DIR = "/var/lib/frigate-watchdog"
STATE = STATE_DIR + "/state.json"
LOG = STATE_DIR + "/watchdog.log"
STOP = STATE_DIR + "/STOP"
CONFIG = "/chemin/vers/Frigate/DATAS/config/config.yml"
STATS = "http://127.0.0.1:5000/api/stats"
TOPIC = "homelab/frigate_watchdog"
MAX_MEM = 1500 * 2**20       # bytes; capture processes normally use ~140 MB
OOM_SCORE_ADJ = -500
CHECKS = 3                   # consecutive bad runs (6 min at 2 min)
COOLDOWN = 20 * 60
START_RETRY = 4 * 60


def log(msg):
    with open(LOG, "a") as f:
        f.write(time.strftime("%Y-%m-%dT%H:%M:%S ") + msg + "\n")


def notify(msg):
    m = yaml.safe_load(open(CONFIG))["mqtt"]
    r = subprocess.run(["podman", "exec", "mosquitto", "mosquitto_pub", "-h", "localhost",
                        "-p", str(m.get("port", 1883)), "-u", m["user"], "-P", m["password"],
                        "-t", TOPIC, "-m", msg], capture_output=True, text=True, timeout=30)
    if r.returncode:
        log("alerte MQTT impossible : " + (r.stdout + r.stderr).strip()[:200])


def problems():
    found = []
    ps = subprocess.run(["ps", "-eo", "pid=,args="], capture_output=True, text=True).stdout
    for line in ps.splitlines():
        pid, _, args = line.strip().partition(" ")
        if not args.startswith(("frigate.capture:", "frigate.process:")):
            continue
        try:  # a leak that went to swap does not show in RSS
            with open("/proc/%s/status" % pid) as f:
                kb = sum(int(l.split()[1]) for l in f if l.startswith(("VmRSS:", "VmSwap:")))
        except OSError:
            continue
        if kb * 1024 > MAX_MEM:
            found.append("%s %.1f Go" % (args.split()[0], kb / 2**20))
    try:
        with urllib.request.urlopen(STATS, timeout=15) as r:
            cams = json.load(r)["cameras"]
    except Exception as exc:
        return found + ["API stats muette (%s)" % type(exc).__name__]
    for name, s in cams.items():
        if (s.get("camera_fps") or 0) >= 1 and ((s.get("process_fps") or 0) < 0.5 or (s.get("skipped_fps") or 0) > 2):
            found.append("%s fige (camera %.1f, analyse %.1f, sautees %.1f i/s)"
                         % (name, s["camera_fps"], s.get("process_fps") or 0, s.get("skipped_fps") or 0))
    return found


def podman(*args):
    # Under a systemd service (INVOCATION_ID set) podman leaves conmon in the
    # caller's cgroup instead of its own libpod-conmon scope: systemd then killed
    # it once this oneshot ended, and the next restart failed ("conmon process
    # killed", 2026-11-21). Without the variable podman gives conmon its scope.
    env = {k: v for k, v in os.environ.items() if k != "INVOCATION_ID"}
    r = subprocess.run(["podman", *args], capture_output=True, text=True, env=env)
    return r.returncode == 0, (r.stdout + r.stderr).strip()


def protect():
    ok, out = podman("top", "frigate", "hpid")
    for pid in out.split()[1:] if ok else []:
        try:
            with open("/proc/%s/oom_score_adj" % pid, "r+") as f:
                if int(f.read()) != OOM_SCORE_ADJ:
                    f.seek(0)
                    f.write(str(OOM_SCORE_ADJ))
        except (OSError, ValueError):
            pass


def main():
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    try:
        with open(STATE) as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    now = time.time()
    ok, state = podman("inspect", "-f", "{{.State.Running}}", "frigate")
    if not (ok and state == "true"):
        st["bad"] = 0
        if not os.path.exists(STOP) and now - st.get("last_start", 0) >= START_RETRY:
            ok, out = podman("start", "frigate")
            st["last_start"] = now
            log("START (conteneur arrete) -> %s" % out[:200])
            if ok:
                st.pop("start_failed", None)
                notify("Frigate etait arrete : relance par le chien de garde")
            elif now - st.get("start_failed", 0) >= 3600:  # retried every 4 min, alert hourly
                st["start_failed"] = now
                notify("Frigate est arrete et ne redemarre pas : " + out[:200])
    else:
        protect()
        found = problems()
        st["bad"] = st.get("bad", 0) + 1 if found else 0
        if found:
            log("anomalie %d/%d : %s" % (st["bad"], CHECKS, "; ".join(found)))
        if st["bad"] >= CHECKS and now - st.get("last_restart", 0) >= COOLDOWN:
            reason = "; ".join(found)
            ok, out = podman("restart", "-t", "30", "frigate")
            st.update(bad=0, last_restart=now)
            log("RESTART (%s) -> %s" % (reason, out[:200]))
            # A failed restart leaves the container stopped: the next run starts it.
            notify("Frigate relance par le chien de garde : " + reason if ok
                   else "Relance de Frigate ratee (%s) : %s" % (reason, out[:200]))
    with open(STATE + ".tmp", "w") as f:
        json.dump(st, f)
    os.replace(STATE + ".tmp", STATE)


if __name__ == "__main__":
    main()
