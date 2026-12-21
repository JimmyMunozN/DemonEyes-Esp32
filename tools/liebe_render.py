"""
liebe_render.py - Port a numpy de firmware/include/liebe_fx.h

Mismo algoritmo que el firmware (campo de intensidad de 8 bits + paleta):
  - relleno con antialias por cobertura exacta (sub-pixel)
  - halo = mascara a 1/4 de resolucion, desenfoque de caja x2, subida bilineal + dither
  - estela: "humo" dentro de la mascara + hilo fino encima
  - pulso: borde iluminado que recorre el contorno + bloom del halo
Si cambias constantes aqui, cambialas tambien en liebe_fx.h (y viceversa).
"""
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
PULSE_TOTAL = 1.45
ESTELA_TOTAL = 2.00
K = 5
NS = 10


def clamp(v, a, b):
    return a if v < a else (b if v > b else v)


def smooth01(t):
    t = clamp(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def build_palette():
    pal = np.zeros((256, 3), np.uint8)
    for i in range(256):
        if i <= CORE_IDX:
            t = i / CORE_IDX
            pal[i] = [int(CORE[c] * t + 0.5) for c in range(3)]
        else:
            t = (i - CORE_IDX) / (255 - CORE_IDX)
            t2 = t * t
            pal[i] = [
                int(CORE[0] + (HOT[0] - CORE[0]) * t + 0.5),
                int(CORE[1] + (HOT[1] - CORE[1]) * t2 + 0.5),
                int(CORE[2] + (HOT[2] - CORE[2]) * t2 + 0.5),
            ]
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


def _box(a, axis, r):
    k = 2 * r + 1
    pad = [(r + 1, r) if ax == axis else (0, 0) for ax in (0, 1)]
    c = np.cumsum(np.pad(a.astype(np.int64), pad), axis=axis)
    n = a.shape[axis]
    hi = np.take(c, np.arange(k, k + n), axis=axis)
    lo = np.take(c, np.arange(0, n), axis=axis)
    return ((hi - lo) // k).astype(np.uint8)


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
        self.st = [[Strand() for _ in range(K)] for _ in range(2)]
        self.cx = [None, None]
        self.cy = [None, None]
        self.area = [0.0, 0.0]
        self.ccx = [0.0, 0.0]
        self.ccy = [0.0, 0.0]
        self.tip = [0, 0]
        self.inner = [0, 0]
        self.F = None
        self.mask = None

    # Emitters
    def trigger_pulse(self, strength, hot=0.0):
        self.pulse_t, self.pulse_s, self.pulse_hot = 0.0, strength, hot

    def trigger_estela(self, strength, hot=0.0):
        J = (-9, -4, 0, 4, 9)
        LEN = (32.0, 44.0, 66.0, 44.0, 32.0)
        self.est_t, self.est_s, self.est_hot = 0.0, strength, hot
        r = self.rng
        for e in range(2):
            for k in range(K):
                s = self.st[e][k]
                s.j = J[k] + int(round(r.uniform(-1.5, 1.5)))
                s.len = LEN[k] * r.uniform(0.80, 1.20)
                s.curl = r.uniform(-1.0, 1.0)
                s.delay = 0.0 if k == 2 else r.uniform(0.04, 0.32)
                s.seed = r.uniform(0.0, 6.283)

    @property
    def pulse_active(self):
        return self.pulse_t >= 0.0

    @property
    def estela_active(self):
        return self.est_t >= 0.0

    def update(self, dt):
        if self.pulse_t >= 0.0:
            self.pulse_t += dt
            if self.pulse_t > PULSE_TOTAL:
                self.pulse_t = -1.0
        if self.est_t >= 0.0:
            self.est_t += dt
            if self.est_t > ESTELA_TOTAL:
                self.est_t = -1.0

    @staticmethod
    def _pulse_env(t):
        A = 0.14
        if t < A:
            return smooth01(t / A)
        u = (t - A) / (PULSE_TOTAL - A - 0.2)
        return 0.0 if u >= 1.0 else 1.0 - smooth01(u)

    # Render
    def render(self, L, R, ox, oy, halo_gain):
        """L, R: arrays (64,2) float. Devuelve campo uint8 (240,240)."""
        self.F = np.zeros((H, W), np.uint8)
        penv = self._pulse_env(self.pulse_t) if self.pulse_t >= 0.0 else 0.0
        gain = halo_gain * (1.0 + 0.95 * penv * self.pulse_s)
        fx_on = self.est_t >= 0.0 or self.pulse_t >= 0.0
        if fx_on:
            self._prep(0, L, ox, oy, True)
            self._prep(1, R, ox, oy, False)

        # 1) halo
        m = np.zeros((LH, LW), np.float32)
        for p in (L, R):
            f = fill_poly(p, ox, oy, 1.0 / LS, LW, LH, 255.0, 3)
            if f is not None:
                m = np.maximum(m, f)
        self.mask = (m + 0.5).astype(np.uint8)
        if self.est_t >= 0.0:
            self._estela_smoke()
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
        for p in (L, R):
            f = fill_poly(p, ox, oy, 1.0, W, H, float(CORE_IDX), 4)
            if f is not None:
                np.maximum(self.F, (f + 0.5).astype(np.uint8), out=self.F)

        # 3) trails & pulse
        if fx_on:
            if self.est_t >= 0.0:
                self._estela_lines()
            if self.pulse_t >= 0.0 and penv > 0.01:
                self._rim(0, penv)
                self._rim(1, penv)
        return self.F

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
    def _prep(self, e, p, ox, oy, is_left):
        cx = p[:, 0] + ox
        cy = p[:, 1] + oy
        self.cx[e], self.cy[e] = cx, cy
        self.area[e] = float(np.sum(cx * np.roll(cy, -1) - np.roll(cx, -1) * cy))
        self.ccx[e], self.ccy[e] = float(cx.mean()), float(cy.mean())
        s_tip = (cx if is_left else -cx) + 0.05 * cy
        s_in = (-cx if is_left else cx) - 0.05 * cy
        self.tip[e] = int(np.argmin(s_tip))
        self.inner[e] = int(np.argmin(s_in))

    def _normal(self, e, i):
        n = len(self.cx[e])
        a, b = (i - 1) % n, (i + 1) % n
        tx = self.cx[e][b] - self.cx[e][a]
        ty = self.cy[e][b] - self.cy[e][a]
        l = max(math.hypot(tx, ty), 1e-4)
        tx, ty = tx / l, ty / l
        return (ty, -tx) if self.area[e] > 0 else (-ty, tx)

    # eye trail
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
            x = w * w * ax + 2 * w * u * p1x + u * u * p2x
            y = w * w * ay + 2 * w * u * p1y + u * u * p2y
            v = peak * env * w * math.sqrt(w) * (0.85 + 0.15 * math.sin(u * 9.0 - tk * 8.0))
            pts.append((x, y, v, u))
        return pts, body

    def _estela_smoke(self):
        sc = 1.0 / LS
        for e in range(2):
            for k in range(K):
                r = self._strand_points(e, k)
                if r is None:
                    continue
                pts, body = r
                for m in range(1, len(pts)):
                    rad = (0.9 + 2.2 * pts[m][3]) * (1.25 if k == 2 else 1.0)
                    capsule(self.mask, pts[m - 1][0] * sc, pts[m - 1][1] * sc, pts[m][0] * sc, pts[m][1] * sc,
                            rad, pts[m - 1][2] * 1.9 * body, pts[m][2] * 1.9 * body)

    def _estela_lines(self):
        for e in range(2):
            for k in range(K):
                r = self._strand_points(e, k)
                if r is None:
                    continue
                pts, _ = r
                for m in range(1, len(pts)):
                    capsule(self.F, pts[m - 1][0], pts[m - 1][1], pts[m][0], pts[m][1], 0.80,
                            pts[m - 1][2] * 1.05, pts[m][2] * 1.05)

    # energy pulse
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
            capsule(self.F, cx[i], cy[i], cx[j], cy[j], 1.10, val[i], val[j])
            capsule(self.F, cx[i], cy[i], cx[j], cy[j], 2.40, val[i] * 0.55, val[j] * 0.55)


def field_to_rgb(field):
    """campo uint8 (H,W) -> imagen RGB uint8 (H,W,3)"""
    return PALETTE[field]
