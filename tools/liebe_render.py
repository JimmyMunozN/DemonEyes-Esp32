import math
import random
import numpy as np

W = H = 240
LS = 4
LW = W // LS
LH = H // LS

CORE_IDX = 230
HALO_MAX = 185.0
BLUR_R = 3
BLUR_PASSES = 2
CORE = (255, 12, 18)
HOT = (255, 100, 38)

SUBDIV = 3
NC = 64 * SUBDIV
BOIL_HZ = 11.0
SPARKS = 6
BAR_PITCH = 5
K = 5
NS = 10
PULSE_RIM_TOTAL = 1.45
PULSE_TOTAL = 2.30
SMOKE_DELAY = 0.10
_M32 = 0xFFFFFFFF


def clamp(v, a, b):
    return a if v < a else (b if v > b else v)


def smooth01(t):
    t = clamp(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def hash11(i, f, salt):
    """Mismo hash entero que liebe_fx.h (resultado en [-1, 1])."""
    x = (i * 374761393 + f * 668265263 + salt * 2246822519) & _M32
    x = ((x ^ (x >> 13)) * 1274126177) & _M32
    x ^= x >> 16
    return (x & 0xFFFF) / 32767.5 - 1.0


def u01(h):
    return (h + 1.0) * 0.5


def glitch_slot(t):
    return int(math.floor(t * 30.0))


def glitch_level(t):
    Tc = 1.9
    c = int(math.floor(t / Tc))
    ph = t - c * Tc
    s = 0.15 + 0.75 * u01(hash11(c, 1, 31))
    d = 0.16 + 0.34 * u01(hash11(c, 2, 31))
    if s <= ph < s + d:
        return 1.0
    if hash11(glitch_slot(t), 9, 32) > 0.94:
        return 0.5
    return 0.0


def build_palette():
    pal = np.zeros((256, 3), np.uint8)
    for i in range(256):
        if i <= CORE_IDX:
            t = i / CORE_IDX
            pal[i] = [int(CORE[c] * t + 0.5) for c in range(3)]
        else:
            t = (i - CORE_IDX) / (255 - CORE_IDX)
            t2 = t * t
            pal[i] = [int(CORE[0] + (HOT[0] - CORE[0]) * t + 0.5),
                      int(CORE[1] + (HOT[1] - CORE[1]) * t2 + 0.5),
                      int(CORE[2] + (HOT[2] - CORE[2]) * t2 + 0.5)]
    return pal


PALETTE = build_palette()
_BAYER = np.array([-4, 0, -3, 1, 2, -2, 3, -1, -3, 1, -4, 0, 3, -1, 2, -2], np.int64)
_CURVE = np.array([int(HALO_MAX * (g / 255.0) ** 0.80 + 0.5) for g in range(256)], np.int64)


def _axis_maps(n_full, n_low):
    p = (np.arange(n_full) + 0.5) / LS - 0.5
    i0 = np.floor(p).astype(np.int64)
    f = np.minimum(((p - i0) * 256).astype(np.int64), 255)
    return np.clip(i0, 0, n_low - 1), np.clip(i0 + 1, 0, n_low - 1), f


_XI0, _XI1, _XF = _axis_maps(W, LW)
_YI0, _YI1, _YF = _axis_maps(H, LH)


def fill_poly(p, ox, oy, sc, bw, bh, val, sub):
    X = (p[:, 0] + ox) * sc
    Y = (p[:, 1] + oy) * sc
    X1 = np.roll(X, -1)
    Y1 = np.roll(Y, -1)
    dy = Y1 - Y
    S = np.where(dy != 0, (X1 - X) / np.where(dy != 0, dy, 1.0), 0.0)
    ya = max(0, int(math.floor(Y.min())))
    yb = min(bh - 1, int(math.ceil(Y.max())))
    xa_ = max(0, int(math.floor(X.min())))
    xb_ = min(bw, int(math.ceil(X.max())) + 1)
    if yb < ya or xb_ <= xa_:
        return None
    rows = np.arange(ya, yb + 1)
    sy = (rows[:, None] + (np.arange(sub) + 0.5) / sub).ravel()
    a = Y[None, :] <= sy[:, None]
    b = Y1[None, :] <= sy[:, None]
    m = a != b
    xs = np.where(m, X[None, :] + (sy[:, None] - Y[None, :]) * S[None, :], np.inf)
    xs.sort(axis=1)
    npair = int(m.sum(1).max()) // 2
    if npair == 0:
        return None
    xl = xs[:, 0:2 * npair:2]
    xr = xs[:, 1:2 * npair:2]
    valid = np.isfinite(xl) & np.isfinite(xr)
    xl = np.clip(np.where(valid, xl, 0.0), 0, bw)
    xr = np.clip(np.where(valid, xr, 0.0), 0, bw)
    px = np.arange(xa_, xb_)
    cov = np.clip(np.minimum(xr[:, :, None], px + 1.0) - np.maximum(xl[:, :, None], px), 0, None).sum(1)
    cov = np.clip(cov.reshape(len(rows), sub, -1).sum(1) / sub, 0.0, 1.0)
    out = np.zeros((bh, bw), np.float32)
    out[ya:yb + 1, xa_:xb_] = cov * val
    return out


def capsule(buf, x0, y0, x1, y1, r, v0, v1):
    bh, bw = buf.shape
    ix0 = max(0, int(math.floor(min(x0, x1) - r - 1)))
    ix1 = min(bw - 1, int(math.ceil(max(x0, x1) + r + 1)))
    iy0 = max(0, int(math.floor(min(y0, y1) - r - 1)))
    iy1 = min(bh - 1, int(math.ceil(max(y0, y1) + r + 1)))
    if ix1 < ix0 or iy1 < iy0:
        return
    px, py = np.meshgrid(np.arange(ix0, ix1 + 1) + 0.5, np.arange(iy0, iy1 + 1) + 0.5)
    dx, dy = x1 - x0, y1 - y0
    l2 = dx * dx + dy * dy
    il2 = 1.0 / l2 if l2 > 1e-6 else 0.0
    qx, qy = px - x0, py - y0
    t = np.clip((qx * dx + qy * dy) * il2, 0.0, 1.0)
    d = np.hypot(qx - t * dx, qy - t * dy)
    cov = np.clip(r + 0.5 - d, 0.0, 1.0)
    v = np.minimum((v0 + (v1 - v0) * t) * cov, 255.0)
    sub = buf[iy0:iy1 + 1, ix0:ix1 + 1]
    np.maximum(sub, (v + 0.5).astype(np.uint8), out=sub)


def flush_capsules(buf, segs):
    if not segs:
        return
    S = np.array(segs, np.float64)
    bh, bw = buf.shape
    flat = buf.reshape(-1)
    x0, y0, x1, y1, r = S[:, 0], S[:, 1], S[:, 2], S[:, 3], S[:, 4]
    ix0 = np.floor(np.minimum(x0, x1) - r - 1).astype(np.int64)
    iy0 = np.floor(np.minimum(y0, y1) - r - 1).astype(np.int64)
    ix1 = np.ceil(np.maximum(x0, x1) + r + 1).astype(np.int64)
    iy1 = np.ceil(np.maximum(y0, y1) + r + 1).astype(np.int64)
    size = np.maximum(ix1 - ix0, iy1 - iy0)
    order = np.argsort(size)
    for c0 in range(0, len(order), 64):
        sel = order[c0:c0 + 64]
        Wb = int((ix1[sel] - ix0[sel]).max()) + 1
        Hb = int((iy1[sel] - iy0[sel]).max()) + 1
        px = ix0[sel][:, None, None] + np.arange(Wb)[None, None, :]
        py = iy0[sel][:, None, None] + np.arange(Hb)[None, :, None]
        X0, Y0 = x0[sel][:, None, None], y0[sel][:, None, None]
        dx, dy = (x1[sel] - x0[sel])[:, None, None], (y1[sel] - y0[sel])[:, None, None]
        l2 = dx * dx + dy * dy
        il2 = np.where(l2 > 1e-6, 1.0 / np.where(l2 > 1e-6, l2, 1.0), 0.0)
        qx, qy = px + 0.5 - X0, py + 0.5 - Y0
        t = np.clip((qx * dx + qy * dy) * il2, 0.0, 1.0)
        d = np.hypot(qx - t * dx, qy - t * dy)
        cov = np.clip(r[sel][:, None, None] + 0.5 - d, 0.0, 1.0)
        v = np.minimum((S[sel, 5][:, None, None] + (S[sel, 6] - S[sel, 5])[:, None, None] * t) * cov, 255.0)
        b = (v + 0.5).astype(np.uint8)
        ok = (px >= 0) & (px < bw) & (py >= 0) & (py < bh) & (b > 0)
        np.maximum.at(flat, (py * bw + px)[ok], b[ok])


def _box(a, axis, r):
    k = 2 * r + 1
    pad = [(r + 1, r) if ax == axis else (0, 0) for ax in (0, 1)]
    c = np.cumsum(np.pad(a.astype(np.int64), pad), axis=axis)
    n = a.shape[axis]
    hi = np.take(c, np.arange(k, k + n), axis=axis)
    lo = np.take(c, np.arange(0, n), axis=axis)
    return ((hi - lo) // k).astype(np.uint8)


def shift_rows(F, y0, h, dx, ghost, hot):
    ya, yb = max(0, y0), min(H, y0 + h)
    if yb <= ya:
        return
    blk = F[ya:yb].astype(np.int64)
    out = np.zeros_like(blk)
    if dx >= 0:
        out[:, dx:] = blk[:, :W - dx]
    else:
        out[:, :W + dx] = blk[:, -dx:]
    if ghost:
        gdx = int(dx / 2)
        g = np.zeros_like(blk)
        if gdx >= 0:
            g[:, :W - gdx] = (blk[:, gdx:] * 29) >> 6
        else:
            g[:, -gdx:] = (blk[:, :W + gdx] * 29) >> 6
        out = np.maximum(out, g)
    if hot:
        out = np.where(out >= 200, np.minimum(out + 24, 255), out)
    F[ya:yb] = out.astype(np.uint8)


class Strand:
    __slots__ = ("j", "len", "curl", "delay", "seed")


class Renderer:
    def __init__(self, seed=None):
        self.rng = random.Random(seed)
        self.pulse_t = -1.0
        self.pulse_s = 1.0
        self.pulse_hot = 0.0
        self.est_t = -1.0
        self.est_s = 1.0
        self.est_hot = 0.0
        self.pulse_count = 0
        self.st = [[Strand() for _ in range(K)] for _ in range(2)]
        self.cx = [None, None]
        self.cy = [None, None]
        self.pd = [None, None]
        self.area = [0.0, 0.0]
        self.ccx = [0.0, 0.0]
        self.ccy = [0.0, 0.0]
        self.tip = [0, 0]
        self.inner = [0, 0]
        self.F = None
        self.mask = None
        self.t_acc = 0.0
        self.sparks = [[], []]
        self.spark_acc = [0.0, 0.0]
        self.have_tip = False
        self.bar_depth, self.bar_speed = 0.7, 1.0

    # Pulse
    def trigger_pulse(self, strength, hot=0.0):
        self.pulse_t, self.pulse_s, self.pulse_hot = 0.0, strength, hot
        self.pulse_count += 1
        pc = self.pulse_count
        J = (-9, -4, 0, 4, 9)
        LEN = (32.0, 44.0, 66.0, 44.0, 32.0)
        for e in range(2):
            for k in range(K):
                s = self.st[e][k]
                s.j = J[k] + int(math.floor(1.5 * hash11(k, pc, 100 + e) + 0.5))
                s.len = LEN[k] * (1.0 + 0.2 * hash11(k, pc, 110 + e))
                s.curl = hash11(k, pc, 120 + e)
                s.delay = 0.0 if k == 2 else 0.04 + 0.28 * u01(hash11(k, pc, 130 + e))
                s.seed = 3.14159 * (hash11(k, pc, 140 + e) + 1.0)

    @property
    def pulse_active(self):
        return self.pulse_t >= 0.0

    def update(self, dt, spark_rate=0.0):
        self.t_acc += dt
        if self.pulse_t >= 0.0:
            self.pulse_t += dt
            if self.pulse_t > PULSE_TOTAL:
                self.pulse_t = -1.0
        self.est_t = self.pulse_t - SMOKE_DELAY if self.pulse_t >= SMOKE_DELAY else -1.0
        self.est_s, self.est_hot = self.pulse_s, self.pulse_hot
        for e in range(2):
            self.spark_acc[e] += spark_rate * dt
            while self.spark_acc[e] >= 1.0:
                self.spark_acc[e] -= 1.0
                self._spawn_spark(e)
            alive = []
            for q in self.sparks[e]:
                q["age"] += dt
                if q["age"] >= q["life"]:
                    continue
                q["x"] += (q["vx"] + math.sin(q["age"] * 9.0 + q["seed"]) * 8.0) * dt
                q["y"] += q["vy"] * dt
                alive.append(q)
            self.sparks[e] = alive

    def _spawn_spark(self, e):
        if not self.have_tip or len(self.sparks[e]) >= SPARKS:
            return
        r = self.rng
        n = len(self.cx[e])
        i = (self.tip[e] + int(round(r.uniform(-6, 6)))) % n
        self.sparks[e].append({
            "x": float(self.cx[e][i]), "y": float(self.cy[e][i]),
            "vy": -r.uniform(14, 34),
            "vx": (-1.0 if e == 0 else 1.0) * r.uniform(2, 10) + r.uniform(-4, 4),
            "life": r.uniform(0.5, 1.1), "age": 0.0, "seed": r.uniform(0, 6.283)})

    @staticmethod
    def _pulse_env(t):
        A = 0.14
        if t < A:
            return smooth01(t / A)
        u = (t - A) / (PULSE_RIM_TOTAL - A - 0.2)
        return 0.0 if u >= 1.0 else 1.0 - smooth01(u)

    # Render
    def render(self, L, R, ox, oy, halo=1.0, edge=0.5, bars=0.0, glitch=0.0, bar_depth=0.7, bar_speed=1.0):
        self.F = np.zeros((H, W), np.uint8)
        self._sF, self._sM = [], []
        penv = self._pulse_env(self.pulse_t) if self.pulse_t >= 0.0 else 0.0
        gain = halo * (1.0 + 0.95 * penv * self.pulse_s)
        self._build_contour(0, L, ox, oy, True, edge)
        self._build_contour(1, R, ox, oy, False, edge)
        self.bar_depth, self.bar_speed = clamp(bar_depth, 0.0, 1.0), bar_speed
        bars = clamp(bars, 0.0, 1.0)

        # 1) halo
        mv = 255.0 * (1.0 - 0.45 * bars)
        m = np.zeros((LH, LW), np.float32)
        for e in range(2):
            f = fill_poly(self.pd[e], 0.0, 0.0, 1.0 / LS, LW, LH, mv, 3)
            if f is not None:
                m = np.maximum(m, f)
        self.mask = (m + 0.5).astype(np.uint8)
        if self.est_t >= 0.0:
            self._smoke()
        flush_capsules(self.mask, self._sM)
        ys, xs = np.nonzero(self.mask)
        if len(ys) and gain > 0.01:
            mk = self.mask
            for _ in range(BLUR_PASSES):
                mk = _box(_box(mk, 1, BLUR_R), 0, BLUR_R)
            self.mask = mk
            mg = BLUR_R * BLUR_PASSES + 1
            X0 = max(0, (xs.min() - mg) * LS)
            X1 = min(W - 1, (xs.max() + mg + 1) * LS - 1)
            Y0 = max(0, (ys.min() - mg) * LS)
            Y1 = min(H - 1, (ys.max() + mg + 1) * LS - 1)
            self._upsample(X0, Y0, X1, Y1, gain)

        # 2) core
        solid = 1.0 - bars
        if solid > 0.01:
            for e in range(2):
                f = fill_poly(self.pd[e], 0.0, 0.0, 1.0, W, H, CORE_IDX * solid, 4)
                if f is not None:
                    np.maximum(self.F, (f + 0.5).astype(np.uint8), out=self.F)
        if bars > 0.01:
            self._bars(0, bars)
            self._bars(1, bars)

        # 3) pulse & sparks
        if self.pulse_t >= 0.0 and penv > 0.01:
            self._rim(0, penv)
            self._rim(1, penv)
        self._draw_sparks()
        flush_capsules(self.F, self._sF)

        # 4) glitch
        if glitch > 0.01:
            self._glitch(glitch)
        return self.F

    @staticmethod
    def _cap(lst, x0, y0, x1, y1, r, v0, v1):
        lst.append((x0, y0, x1, y1, r, v0, v1))

    def _upsample(self, X0, Y0, X1, Y1, gain):
        gq = int(gain * 256.0)
        xs = np.arange(X0, X1 + 1)
        ys = np.arange(Y0, Y1 + 1)
        mk = self.mask.astype(np.int64)
        r0 = mk[_YI0[ys]]
        r1 = mk[_YI1[ys]]
        fx = _XF[xs][None, :]
        fy = _YF[ys][:, None]
        top = r0[:, _XI0[xs]] * (256 - fx) + r0[:, _XI1[xs]] * fx
        bot = r1[:, _XI0[xs]] * (256 - fx) + r1[:, _XI1[xs]] * fx
        v = (top * (256 - fy) + bot * fy) >> 16
        g = np.minimum((v * gq) >> 8, 255)
        idx = _CURVE[g]
        dith = _BAYER[((ys[:, None] & 3) << 2) + (xs[None, :] & 3)]
        idx = np.where(idx > 0, np.clip(idx + dith, 0, 255), 0)
        self.F[Y0:Y1 + 1, X0:X1 + 1] = idx.astype(np.uint8)

    # geometry
    def _build_contour(self, e, p, ox, oy, is_left, edge):
        n = len(p)
        cx = p[:, 0].astype(np.float64) + ox
        cy = p[:, 1].astype(np.float64) + oy
        nx_, ny_ = np.roll(cx, -1), np.roll(cy, -1)
        a2 = float(np.sum(cx * ny_ - nx_ * cy))
        per = float(np.sum(np.hypot(nx_ - cx, ny_ - cy)))
        self.area[e] = a2
        self.ccx[e], self.ccy[e] = float(cx.mean()), float(cy.mean())
        s_tip = (cx if is_left else -cx) + 0.05 * cy
        s_in = (-cx if is_left else cx) - 0.05 * cy
        self.tip[e] = int(np.argmin(s_tip))
        self.inner[e] = int(np.argmin(s_in))
        self.have_tip = True

        j = np.arange(NC)
        s0 = j // SUBDIV
        s1 = (s0 + 1) % n
        f = (j % SUBDIV) / SUBDIV
        subx = cx[s0] + (cx[s1] - cx[s0]) * f
        suby = cy[s0] + (cy[s1] - cy[s0]) * f
        if edge < 0.01:
            self.pd[e] = np.stack([subx, suby], 1)
            self.cx[e], self.cy[e] = cx, cy
            return

        width = abs(a2) / per if per > 1 else 0.0
        t_scale = min(max((width - 1.0) / 6.0, 0.10), 1.0)
        ph = self.t_acc * BOIL_HZ
        f0 = int(math.floor(ph))
        w = smooth01(ph - math.floor(ph))
        coarse = np.array([hash11(k, f0, e * 2) + (hash11(k, f0 + 1, e * 2) - hash11(k, f0, e * 2)) * w
                           for k in range(NC // 6)])
        fine = np.array([hash11(k, f0, e * 2 + 1) + (hash11(k, f0 + 1, e * 2 + 1) - hash11(k, f0, e * 2 + 1)) * w
                         for k in range(NC // 2)])
        k0 = j // 6
        k1 = (k0 + 1) % (NC // 6)
        c = coarse[k0] + (coarse[k1] - coarse[k0]) * ((j % 6) / 6.0)
        q0 = j >> 1
        q1 = (q0 + 1) % (NC // 2)
        fi = fine[q0] + (fine[q1] - fine[q0]) * ((j & 1) * 0.5)
        spike = np.maximum(fi - 0.45, 0.0)
        nz = 0.5 * c + 0.7 * fi + 1.2 * spike
        dT = np.abs(j - SUBDIV * self.tip[e])
        dT = np.minimum(dT, NC - dT)
        dI = np.abs(j - SUBDIV * self.inner[e])
        dI = np.minimum(dI, NC - dI)
        A = (0.85 + 2.4 * np.exp(-(dT / 14.0) ** 2) + 1.2 * np.exp(-(dI / 14.0) ** 2)) * edge * t_scale
        tx = np.roll(subx, -1) - np.roll(subx, 1)
        ty = np.roll(suby, -1) - np.roll(suby, 1)
        l = np.maximum(np.hypot(tx, ty), 1e-4)
        tx, ty = tx / l, ty / l
        nxv, nyv = (ty, -tx) if a2 > 0 else (-ty, tx)
        d = np.clip(A * (0.05 + 0.95 * nz), -3.5, 6.0)
        self.pd[e] = np.stack([subx + nxv * d, suby + nyv * d], 1)
        self.cx[e] = self.pd[e][::SUBDIV, 0].copy()
        self.cy[e] = self.pd[e][::SUBDIV, 1].copy()

    def _normal(self, e, i):
        n = len(self.cx[e])
        a, b = (i - 1) % n, (i + 1) % n
        tx = self.cx[e][b] - self.cx[e][a]
        ty = self.cy[e][b] - self.cy[e][a]
        l = max(math.hypot(tx, ty), 1e-4)
        tx, ty = tx / l, ty / l
        return (ty, -tx) if self.area[e] > 0 else (-ty, tx)

    # Music bars
    def _bar_level(self, k):
        T = self.t_acc * self.bar_speed
        u1, u2 = u01(hash11(k, 3, 201)), u01(hash11(k, 4, 201))
        u3, u4 = u01(hash11(k, 5, 201)), u01(hash11(k, 6, 201))
        a = 0.5 + 0.5 * math.sin(6.283 * (1.4 + 1.6 * u1) * T + 6.283 * u2)
        b = 0.5 + 0.5 * math.sin(6.283 * (3.8 + 3.0 * u3) * T + 6.283 * u4)
        wv = 0.5 + 0.5 * math.sin(k * 0.55 - T * 4.2)
        ph = T / 0.55
        ph -= math.floor(ph)
        beat = math.exp(-5.0 * ph)
        v = 0.40 * a + 0.22 * b + 0.18 * wv + 0.30 * beat * (0.5 + 0.5 * u1)
        vn = clamp(v, 0.0, 1.0)
        return clamp(1.0 - self.bar_depth * (1.0 - vn), 0.08, 1.0)

    def _bars(self, e, mix):
        P = self.pd[e]
        n = len(P)
        minx, maxx = float(P[:, 0].min()), float(P[:, 0].max())
        k0, k1 = int(math.floor(minx / BAR_PITCH)), int(math.floor(maxx / BAR_PITCH))
        X, Y = P[:, 0], P[:, 1]
        X1, Y1 = np.roll(X, -1), np.roll(Y, -1)
        for k in range(k0, k1 + 1):
            bx = (k + 0.5) * BAR_PITCH
            if bx < minx or bx > maxx:
                continue
            m = (X <= bx) != (X1 <= bx)
            ys = np.sort((Y + (bx - X) * (Y1 - Y) / np.where(X1 - X != 0, X1 - X, 1.0))[m][:16])
            lv = self._bar_level(k)
            for q in range(0, len(ys) - 1, 2):
                ya, yb = float(ys[q]), float(ys[q + 1])
                Ls = yb - ya
                if Ls < 3.0:
                    continue
                ym = (ya + yb) * 0.5
                hh = min(max(2.6, Ls * lv), Ls)
                self._cap(self._sF, bx, ya + 1.1, bx, yb - 1.1, 1.0, 70.0 * mix, 70.0 * mix)
                v = CORE_IDX * (0.78 + 0.22 * lv) * mix
                self._cap(self._sF, bx, ym - hh * 0.5 + 1.1, bx, ym + hh * 0.5 - 1.1, 1.1, v, v)

    # glitch
    def _glitch(self, amt):
        lv = glitch_level(self.t_acc) * amt
        if lv <= 0.01:
            return
        slot = glitch_slot(self.t_acc)
        full = lv >= 0.99
        if full and hash11(slot, 3, 32) > 0.90:
            self.F[:] = 0
            return
        nb = 3 + int(u01(hash11(slot, 4, 32)) * 3.0) if full else 1
        for b in range(nb):
            y0 = 55 + int(u01(hash11(slot, 10 + b, 32)) * 135.0)
            hg = 4 + int(u01(hash11(slot, 20 + b, 32)) * 18.0)
            dx = int(u01(hash11(slot, 30 + b, 32)) * 48.0) - 24
            if 0 <= dx < 4:
                dx = 4
            if -4 < dx < 0:
                dx = -4
            shift_rows(self.F, y0, hg, dx, hash11(slot, 40 + b, 32) > 0.2, hash11(slot, 50 + b, 32) > 0.2)
        if full and hash11(slot, 60, 32) > 0.0:
            j = int(u01(hash11(slot, 61, 32)) * 13.0) - 6
            if j != 0:
                shift_rows(self.F, 0, H, j, False, False)
        if hash11(slot, 70, 32) > 0.1:
            ys = 60 + int(u01(hash11(slot, 71, 32)) * 90.0)
            for y in range(ys, min(ys + 40, H), 2):
                self.F[y] = ((self.F[y].astype(np.int64) * 35) >> 6).astype(np.uint8)

    # smoke
    def _strand_points(self, e, k):
        T = self.est_t
        n = len(self.cx[e])
        tip = self.tip[e]
        s = self.st[e][k]
        tk = T - s.delay
        if tk <= 0.0:
            return None
        env = smooth01(tk / 0.22) * (1.0 - smooth01((tk - 0.50) / 1.25)) * self.est_s
        if env <= 0.01:
            return None
        g = smooth01(tk / 0.70)
        peak = 190.0 + 55.0 * self.est_hot
        tipx, tipy = self.cx[e][tip], self.cy[e][tip]
        tdx, tdy = tipx - self.ccx[e], tipy - self.ccy[e]
        tl = max(math.hypot(tdx, tdy), 1e-3)
        tdx, tdy = tdx / tl, tdy / tl
        tnx, tny = self._normal(e, tip)
        i = (tip + s.j) % n
        nx, ny = self._normal(e, i)
        aj = abs(s.j)
        Ln = s.len
        sway = math.sin(T * 3.4 + s.seed) * 0.12 * Ln
        px, py = -tdy, tdx
        sg = 1.0 if s.j > 0 else (-1.0 if s.j < 0 else 0.0)
        if s.j == 0:
            ax, ay = tipx, tipy
            p1x = ax + tdx * Ln * 0.50 + px * (s.curl * Ln * 0.35 + sway * 0.5)
            p1y = ay + tdy * Ln * 0.50 + py * (s.curl * Ln * 0.35 + sway * 0.5) - Ln * 0.10
            p2x = ax + tdx * Ln * 0.9 + px * (s.curl * Ln * 0.30 + sway)
            p2y = ay + tdy * Ln * 0.9 + py * (s.curl * Ln * 0.30 + sway) - Ln * 0.30
            body = 1.0
        else:
            off = 1.8 + 0.35 * aj
            ax, ay = self.cx[e][i] + nx * off, self.cy[e][i] + ny * off
            p1x = tipx + tnx * (2.2 + 0.25 * aj) + tdx * Ln * 0.10
            p1y = tipy + tny * (2.2 + 0.25 * aj) + tdy * Ln * 0.10
            p2x = tipx + tdx * Ln * 0.75 + px * (sg * (4.0 + 1.0 * aj) + sway)
            p2y = tipy + tdy * Ln * 0.75 + py * (sg * (4.0 + 1.0 * aj) + sway) - Ln * 0.22
            body = 0.70
        pts = []
        for m in range(NS + 1):
            u = g * m / NS
            w = 1.0 - u
            pts.append((w * w * ax + 2 * w * u * p1x + u * u * p2x,
                        w * w * ay + 2 * w * u * p1y + u * u * p2y,
                        peak * env * w * math.sqrt(w) * (0.85 + 0.15 * math.sin(u * 9.0 - tk * 8.0)), u))
        return pts, body

    def _smoke(self):
        sc = 1.0 / LS
        for e in range(2):
            for k in range(K):
                r = self._strand_points(e, k)
                if r is None:
                    continue
                pts, body = r
                for m in range(1, len(pts)):
                    rad = (0.9 + 2.2 * pts[m][3]) * (1.25 if k == 2 else 1.0)
                    self._cap(self._sM, pts[m - 1][0] * sc, pts[m - 1][1] * sc, pts[m][0] * sc, pts[m][1] * sc,
                            rad, pts[m - 1][2] * 1.9 * body, pts[m][2] * 1.9 * body)

    # Pulse (border)
    def _rim(self, e, penv):
        cx, cy = self.cx[e], self.cy[e]
        n = len(cx)
        seg = np.hypot(np.roll(cx, -1) - cx, np.roll(cy, -1) - cy)
        cum = np.concatenate([[0.0], np.cumsum(seg)])
        P = max(cum[-1], 1.0)
        head = self.pulse_t / 0.80
        rim_peak = 244.0 + 11.0 * self.pulse_hot
        rim_lo = 125.0
        a = cum[:n] - cum[self.inner[e]]
        a = np.where(a < 0, a + P, a)
        d = np.minimum(a, P - a) / (P * 0.5)
        q = (d - head) / 0.22
        w = np.exp(-q * q)
        add = np.clip(penv * self.pulse_s * (0.30 + 0.85 * w + np.where(d < head, 0.15, 0.0)), 0.0, 1.0)
        val = rim_lo + (rim_peak - rim_lo) * add
        act = add > 0.06
        for i in range(n):
            j = (i + 1) % n
            if not act[i] and not act[j]:
                continue
            self._cap(self._sF, cx[i], cy[i], cx[j], cy[j], 1.10, val[i], val[j])
            self._cap(self._sF, cx[i], cy[i], cx[j], cy[j], 2.40, val[i] * 0.55, val[j] * 0.55)

    def _draw_sparks(self):
        for e in range(2):
            for q in self.sparks[e]:
                u = q["age"] / q["life"]
                w = 1.0 - u
                v = 235.0 * w * math.sqrt(w) * (0.75 + 0.25 * math.sin(q["age"] * 31.0 + q["seed"]))
                self._cap(self._sF, q["x"] - q["vx"] * 0.05, q["y"] - q["vy"] * 0.05, q["x"], q["y"], 0.75, v * 0.35, v)


def field_to_rgb(field):
    """campo uint8 (H,W) -> imagen RGB uint8 (H,W,3)"""
    return PALETTE[field]
