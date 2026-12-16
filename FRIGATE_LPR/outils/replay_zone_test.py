"""Replay Est recordings around gate openings through Frigate's SSD model (CPU copy).

Runs inside the frigate container (the USB Coral stays with Frigate):
  podman cp replay_zone_test.py frigate:/tmp/cartest/test.py
  podman exec frigate python3 /tmp/cartest/test.py <unix ts of gate openings>...
Results in /tmp/cartest/out (results.jsonl and one annotated frame per opening).
Keep ZONE and SUV equal to cameraEst's allee_est zone and suv_gare mask.

Mimics Frigate: square regions resized to 320, car min_score 0.5 / threshold 0.7
(median), zone test on the bottom centre of the box, car filter mask for the SUV,
stationary after 50 frames without real movement.
"""
import json, os, subprocess, sys, time, statistics
import cv2, numpy as np
from tflite_runtime.interpreter import Interpreter

ZONE = "0,0.15,0.35,0.15,0.56,0.18,0.62,0.45,0.7,0.45,0.7,0.68,0,0.68"
SUV = "0,0.85,0.6,0.85,0.6,1,0,1"
W, H, FPS = 1280, 720, 5
REGIONS = [(0, 0, 720), (280, 0, 720), (560, 0, 720)]  # x, y, size
OUT = "/tmp/cartest/out"

def poly(s):
    v = [float(x) for x in s.split(",")]
    return np.array([[v[i] * W, v[i + 1] * H] for i in range(0, len(v), 2)], np.float32)

zone, suv = poly(ZONE), poly(SUV)
labels = {}
for line in open("/labelmap.txt"):
    p = line.split(maxsplit=1)
    if len(p) == 2:
        labels[int(p[0])] = p[1].strip()
interp = Interpreter("/cpu_model.tflite", num_threads=4)
interp.allocate_tensors()
inp = interp.get_input_details()[0]
outs = interp.get_output_details()

def detect(frame):
    found = []
    for x0, y0, size in REGIONS:
        crop = cv2.cvtColor(frame[y0:y0 + size, x0:x0 + size], cv2.COLOR_BGR2RGB)
        interp.set_tensor(inp["index"], cv2.resize(crop, (320, 320))[None].astype(np.uint8))
        interp.invoke()
        boxes, classes, scores = (interp.get_tensor(o["index"])[0] for o in outs[:3])
        for b, c, s in zip(boxes, classes, scores):
            if s < 0.4:
                continue
            y1, x1, y2, x2 = b
            found.append((labels.get(int(c), str(int(c))), float(s),
                          [x0 + x1 * size, y0 + y1 * size, x0 + x2 * size, y0 + y2 * size]))
    # merge overlapping regions per label
    keep = []
    for f in sorted(found, key=lambda f: -f[1]):
        if all(f[0] != k[0] or iou(f[2], k[2]) < 0.5 for k in keep):
            keep.append(f)
    return keep

def iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0])); iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter + 1e-6)

def inside(p, pts):
    return cv2.pointPolygonTest(pts, p, False) >= 0

def draw(frame, dets, title):
    img = frame.copy()
    ov = img.copy()
    cv2.fillPoly(ov, [zone.astype(np.int32)], (60, 200, 60)); cv2.fillPoly(ov, [suv.astype(np.int32)], (40, 40, 220))
    img = cv2.addWeighted(ov, 0.25, img, 0.75, 0)
    for lab, s, b, z, m in dets:
        col = (0, 255, 0) if z and not m else (0, 165, 255) if not m else (0, 0, 255)
        cv2.rectangle(img, (int(b[0]), int(b[1])), (int(b[2]), int(b[3])), col, 3)
        bc = (int((b[0] + b[2]) / 2), int(b[3]))
        cv2.circle(img, bc, 9, col, -1)
        cv2.putText(img, "%s %.0f%%" % (lab, s * 100), (int(b[0]) + 4, int(b[1]) + 26), 0, 0.9, col, 2)
    cv2.putText(img, title, (20, H - 20), 0, 1.0, (0, 255, 255), 2)
    return img

def run(t_open, before=75, after=105):
    start, end = int(t_open - before), int(t_open + after)
    clip = "/tmp/cartest/clip.mp4"
    subprocess.run(["curl", "-s", "-m", "120", "-o", clip,
                    "http://127.0.0.1:5000/api/cameraEst/start/%d/end/%d/clip.mp4" % (start, end)], check=True)
    proc = subprocess.Popen(["/usr/lib/ffmpeg/8.0/bin/ffmpeg", "-v", "error", "-threads", "4", "-i", clip, "-vf", "fps=%d,scale=%d:%d" % (FPS, W, H),
                             "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE)
    tracks = []  # each: dict(box, scores, first, last, zone_frames, still, moved)
    best_zone = best_any = None
    n = 0
    others = {}
    while True:
        raw = proc.stdout.read(W * H * 3)
        if len(raw) < W * H * 3:
            break
        frame = np.frombuffer(raw, np.uint8).reshape(H, W, 3)
        ts = start + n / FPS
        n += 1
        dets = []
        for lab, s, b in detect(frame):
            if lab != "car":
                if s >= 0.5:
                    others[lab] = max(others.get(lab, 0), s)
                continue
            if s < 0.5:
                continue
            bc = ((b[0] + b[2]) / 2, min(b[3], H - 1))  # Frigate clamps to the frame
            z, m = inside(bc, zone), inside(bc, suv)
            dets.append((lab, s, b, z, m))
            if m:
                continue  # filtered by the SUV mask, as in Frigate
            t = next((t for t in tracks if iou(t["box"], b) > 0.2 and ts - t["last"] < 2), None)
            if t is None:
                t = {"box": b, "scores": [], "first": ts, "last": ts, "zone_moving": [], "anchor": b, "still": 0, "tp": False}
                tracks.append(t)
            moved = iou(t["anchor"], b) < 0.6
            if moved:
                t["anchor"], t["still"] = b, 0
            else:
                t["still"] += 1
            t.update(box=b, last=ts)
            t["scores"].append(s)
            if statistics.median(t["scores"][-10:]) >= 0.7:
                t["tp"] = True
            if z and t["still"] < 50 and t["tp"]:
                t["zone_moving"].append(ts)
            if z and (best_zone is None or s > best_zone[0]):
                best_zone = (s, frame.copy(), list(dets), ts)
        if dets and (best_any is None or max(d[1] for d in dets) > best_any[0]):
            best_any = (max(d[1] for d in dets), frame.copy(), list(dets), ts)
    proc.wait()
    os.remove(clip)
    res = {"open": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t_open)), "frames": n, "cars": [], "masked_suv_frames": 0, "others": {k: round(v, 2) for k, v in others.items()}}
    for t in tracks:
        if len(t["scores"]) < 3:
            continue
        med = statistics.median(t["scores"])
        res["cars"].append({"from": round(t["first"] - t_open), "to": round(t["last"] - t_open), "frames": len(t["scores"]),
                            "median": round(med, 2), "max": round(max(t["scores"]), 2), "true_positive": t["tp"],
                            "zone_moving_s": [round(t["zone_moving"][0] - t_open), round(t["zone_moving"][-1] - t_open)] if t["zone_moving"] else None})
    tag = time.strftime("%m%d-%H%M%S", time.localtime(t_open))
    pick = best_zone or best_any
    if pick:
        title = "%s  %s  t%+ds" % (tag, "voiture dans la zone" if best_zone else "pas dans la zone", round(pick[3] - t_open))
        cv2.imwrite("%s/%s.jpg" % (OUT, tag), cv2.resize(draw(pick[1], pick[2], title), (640, 360)))
    return res

os.makedirs(OUT, exist_ok=True)
for t in [float(x) for x in sys.argv[1:]]:
    r = run(t)
    print(json.dumps(r, ensure_ascii=False), flush=True)
    with open(OUT + "/results.jsonl", "a") as f:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
