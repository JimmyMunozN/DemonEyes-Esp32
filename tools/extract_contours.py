import json
import os
import re
import xml.etree.ElementTree as ET
import cv2
import numpy as np

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RAW_DIR = os.path.normpath(os.path.join(BASE_DIR, "../assets/raw"))
MANIFEST_PATH = os.path.normpath(os.path.join(BASE_DIR, "../assets/manifest.json"))
OUT_JSON = os.path.join(BASE_DIR, "shapes.json")
OUT_HEADER = os.path.normpath(os.path.join(BASE_DIR, "../firmware/include/liebe_shapes.h"))

NUM_POINTS = 64
CANVAS_SIZE = 240

if os.path.exists(MANIFEST_PATH):
    with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
        manifest = json.load(f)
    NUM_POINTS = int(manifest.get("morph", {}).get("points", 64))
    CANVAS_SIZE = int(manifest.get("display", {}).get("width", 240))


def resample_contour(contour, n_points):
    pts = contour.reshape(-1, 2).astype(np.float32)
    pts = np.vstack([pts, pts[0]])
    diffs = np.diff(pts, axis=0)
    cumdist = np.insert(np.cumsum(np.hypot(diffs[:, 0], diffs[:, 1])), 0, 0)
    if cumdist[-1] == 0:
        return np.zeros((n_points, 2), dtype=np.int16).tolist()
    target = np.linspace(0, cumdist[-1], n_points, endpoint=False)
    x = np.interp(target, cumdist, pts[:, 0])
    y = np.interp(target, cumdist, pts[:, 1])
    return np.column_stack([x, y]).astype(np.int16).tolist()


def align_start_point(pts):
    arr = np.array(pts)
    idx = int(np.argmin(arr[:, 0]))
    return np.roll(arr, -idx, axis=0).tolist()


def parse_viewbox(root):
    vb = root.attrib.get("viewBox")
    if vb:
        parts = [float(v) for v in re.split(r"[\s,]+", vb.strip()) if v]
        if len(parts) == 4:
            return parts[0], parts[1], parts[2], parts[3]
    w = float(re.sub(r"[^\d.]", "", root.attrib.get("width", str(CANVAS_SIZE))) or CANVAS_SIZE)
    h = float(re.sub(r"[^\d.]", "", root.attrib.get("height", str(CANVAS_SIZE))) or CANVAS_SIZE)
    return 0.0, 0.0, w, h


def svg_to_mask(path):
    tree = ET.parse(path)
    root = tree.getroot()
    vx, vy, vw, vh = parse_viewbox(root)
    scale_x = CANVAS_SIZE / (vw if vw else CANVAS_SIZE)
    scale_y = CANVAS_SIZE / (vh if vh else CANVAS_SIZE)

    mask = np.zeros((CANVAS_SIZE, CANVAS_SIZE), dtype=np.uint8)
    drew_something = False

    for elem in root.iter():
        tag = elem.tag.split("}")[-1].lower()
        if tag == "path":
            from svg.path import parse_path   # solo se necesita para SVG con <path>
            d = elem.attrib.get("d")
            if not d:
                continue
            parsed = parse_path(d)
            pts = []
            for seg in parsed:
                steps = max(8, int(seg.length(error=1e-2) / 4) if hasattr(seg, "length") else 16)
                for i in range(steps):
                    pt = seg.point(i / steps)
                    x = (pt.real - vx) * scale_x
                    y = (pt.imag - vy) * scale_y
                    pts.append([x, y])
            if len(pts) >= 3:
                poly = np.round(np.array(pts, dtype=np.float32)).astype(np.int32)
                cv2.fillPoly(mask, [poly], 255)
                drew_something = True
        elif tag == "polygon":
            raw_pts = elem.attrib.get("points", "").strip()
            coords = [float(v) for v in re.split(r"[\s,]+", raw_pts) if v]
            if len(coords) >= 6:
                pts = [
                    [(coords[i] - vx) * scale_x, (coords[i + 1] - vy) * scale_y]
                    for i in range(0, len(coords) - 1, 2)
                ]
                cv2.fillPoly(mask, [np.round(np.array(pts)).astype(np.int32)], 255)
                drew_something = True

    return mask if drew_something else None


def load_mask(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".svg":
        return svg_to_mask(path)
    img = cv2.imread(path, cv2.IMREAD_UNCHANGED)
    if img is None:
        return None
    if img.ndim == 3 and img.shape[2] == 4:
        return img[:, :, 3]
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img


shapes = {}
if os.path.isdir(RAW_DIR):
    for fname in sorted(os.listdir(RAW_DIR)):
        if not fname.lower().endswith((".svg", ".png")):
            continue
        name = os.path.splitext(fname)[0]
        mask = load_mask(os.path.join(RAW_DIR, fname))
        if mask is None:
            print(f"[!] No se pudo leer/dibujar {fname}")
            continue
        _, thresh = cv2.threshold(mask, 127, 255, cv2.THRESH_BINARY)
        contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        if not contours:
            print(f"[!] Sin contorno en {fname}")
            continue
        largest = max(contours, key=cv2.contourArea)
        shapes[name] = align_start_point(resample_contour(largest, NUM_POINTS))
        print(f"[OK] {name} ({len(shapes[name])} pts)")

with open(OUT_JSON, "w", encoding="utf-8") as f:
    json.dump(shapes, f)

os.makedirs(os.path.dirname(OUT_HEADER), exist_ok=True)
ordered = [
    "liebe_neutral",
    "liebe_neutral2",
    "liebe_blink",
    "liebe_error",
    "liebe_listen",
    "liebe_think",
    "liebe_happy",
    "liebe_alert",
    "liebe_alert2",
    "liebe_music",
]

with open(OUT_HEADER, "w", encoding="utf-8") as f:
    f.write("#pragma once\n#include <stdint.h>\n\n")
    f.write(f"#define EYE_POINTS {NUM_POINTS}\n")
    f.write("struct EyePoint { int16_t x; int16_t y; };\n\n")
    for name, pts in shapes.items():
        f.write(f"const EyePoint shape_{name}[EYE_POINTS] = {{\n  ")
        f.write(", ".join(f"{{{p[0]}, {p[1]}}}" for p in pts))
        f.write("\n};\n\n")
    f.write("struct EyePair { const EyePoint* L; const EyePoint* R; };\n")
    f.write(
        "enum LiebeExpr {\n"
        "  EXPR_NEUTRAL = 0,\n"
        "  EXPR_NEUTRAL2,\n"
        "  EXPR_BLINK,\n"
        "  EXPR_ERROR,\n"
        "  EXPR_LISTEN,\n"
        "  EXPR_THINK,\n"
        "  EXPR_HAPPY,\n"
        "  EXPR_ALERT,\n"
        "  EXPR_ALERT2,\n"
        "  EXPR_MUSIC,\n"
        "  EXPR_COUNT\n"
        "};\n\n"
    )
    f.write("const EyePair LIEBE_PAIRS[EXPR_COUNT] = {\n")
    for k in ordered:
        if f"{k}_L" in shapes and f"{k}_R" in shapes:
            f.write(f"  {{shape_{k}_L, shape_{k}_R}},\n")
        else:
            f.write("  {nullptr, nullptr},\n")
    f.write("};\n")

print(f"\nListo! JSON en {OUT_JSON} y Header en {OUT_HEADER}")