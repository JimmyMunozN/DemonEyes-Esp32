#pragma once
#include <stdint.h>
#include <string.h>
#include <math.h>
#include "liebe_shapes.h"

namespace liebefx {

constexpr int W  = 240;
constexpr int H  = 240;
constexpr int LS = 4;
constexpr int LW = W / LS;
constexpr int LH = H / LS;

constexpr int   CORE_IDX = 230;
constexpr float HALO_MAX = 185.0f;
constexpr int   BLUR_R      = 3;
constexpr int   BLUR_PASSES = 2;

// Colors
constexpr uint8_t CORE_R = 255, CORE_G = 12,  CORE_B = 18;
constexpr uint8_t HOT_R  = 255, HOT_G  = 100, HOT_B  = 38;

// Effect duration
constexpr float PULSE_TOTAL  = 1.45f;
constexpr float ESTELA_TOTAL = 2.00f;

struct EyeF { float x, y; };

static inline float clampf(float v, float a, float b) { return v < a ? a : (v > b ? b : v); }
static inline float smooth01(float t) { t = clampf(t, 0.f, 1.f); return t * t * (3.f - 2.f * t); }

// Palet color
static inline void paletteColor(int i, uint8_t& r, uint8_t& g, uint8_t& b) {
  if (i <= CORE_IDX) {
    float t = i / (float)CORE_IDX;
    r = (uint8_t)(CORE_R * t + 0.5f);
    g = (uint8_t)(CORE_G * t + 0.5f);
    b = (uint8_t)(CORE_B * t + 0.5f);
  } else {
    float t  = (i - CORE_IDX) / (float)(255 - CORE_IDX);
    float t2 = t * t;
    r = (uint8_t)(CORE_R + (HOT_R - CORE_R) * t + 0.5f);
    g = (uint8_t)(CORE_G + (HOT_G - CORE_G) * t2 + 0.5f);
    b = (uint8_t)(CORE_B + (HOT_B - CORE_B) * t2 + 0.5f);
  }
}

struct Rng {
  uint32_t s = 2463534242u;
  uint32_t next() { s ^= s << 13; s ^= s >> 17; s ^= s << 5; return s; }
  float f() { return (next() >> 8) * (1.0f / 16777216.0f); }
  float range(float a, float b) { return a + (b - a) * f(); }
};

class Renderer {
 public:
  void begin(uint8_t* field, uint32_t seed) {
    F = field;
    rng.s = seed ? seed : 0x9E3779B9u;
    for (int g = 0; g < 256; g++)
      curve[g] = (uint8_t)(HALO_MAX * powf(g / 255.0f, 0.80f) + 0.5f);
    for (int x = 0; x < W; x++) {
      float lx = (x + 0.5f) / LS - 0.5f;
      int i0 = (int)floorf(lx);
      float f = lx - i0;
      int w = (int)(f * 256.0f);
      xf[x]  = (uint8_t)(w > 255 ? 255 : w);
      int a = i0, b = i0 + 1;
      xi0[x] = (uint8_t)(a < 0 ? 0 : (a > LW - 1 ? LW - 1 : a));
      xi1[x] = (uint8_t)(b < 0 ? 0 : (b > LW - 1 ? LW - 1 : b));
    }
    memset(edgeAcc, 0, sizeof(edgeAcc));
    memset(runAcc,  0, sizeof(runAcc));
    memset(mask, 0, sizeof(mask));
    memset(tmp,  0, sizeof(tmp));
    pulseT = -1.f;
    estT   = -1.f;
  }

  // ---- disparadores (los llama la maquina de estados) --------------------
  // strength: 0..1.3   hot: 0 = rojo, 1 = brasa naranja (alert)
  void triggerPulse(float strength, float hot = 0.f) {
    pulseT = 0.f; pulseS = strength; pulseHot = hot;
  }
  void triggerEstela(float strength, float hot = 0.f) {
    static const int   J[K]   = { -9, -4, 0, 4, 9 };
    static const float LEN[K] = { 32.f, 44.f, 66.f, 44.f, 32.f };
    estT = 0.f; estS = strength; estHot = hot;
    for (int e = 0; e < 2; e++)
      for (int k = 0; k < K; k++) {
        Strand& s = st[e][k];
        s.j     = J[k] + (int)lroundf(rng.range(-1.5f, 1.5f));
        s.len   = LEN[k] * rng.range(0.80f, 1.20f);
        s.curl  = rng.range(-1.f, 1.f);
        s.delay = (k == 2) ? 0.f : rng.range(0.04f, 0.32f);
        s.seed  = rng.range(0.f, 6.283f);
      }
  }
  bool pulseActive()  const { return pulseT >= 0.f; }
  bool estelaActive() const { return estT >= 0.f; }
  float rand01() { return rng.f(); }

  void update(float dt) {
    if (pulseT >= 0.f) { pulseT += dt; if (pulseT > PULSE_TOTAL)  pulseT = -1.f; }
    if (estT   >= 0.f) { estT   += dt; if (estT   > ESTELA_TOTAL) estT   = -1.f; }
  }

  // Halo gain
  void render(const EyeF* L, const EyeF* R, float ox, float oy, float haloGain) {
    memset(F, 0, (size_t)W * H);

    float penv = pulseT >= 0.f ? pulseEnv(pulseT) : 0.f;
    float gain = haloGain * (1.0f + 0.95f * penv * pulseS);

    const bool fxOn = (estT >= 0.f || pulseT >= 0.f);
    if (fxOn) {
      prepContour(0, L, ox, oy, true);
      prepContour(1, R, ox, oy, false);
    }

    // 1) Halo
    memset(mask, 0, sizeof(mask));
    int bb[4] = { LW, LH, -1, -1 };
    fillPoly(L, ox, oy, 1.0f / LS, mask, LW, LH, 255.f, 3, bb);
    fillPoly(R, ox, oy, 1.0f / LS, mask, LW, LH, 255.f, 3, bb);
    if (estT >= 0.f) drawEstelaSmoke(bb);
    if (bb[2] >= 0 && gain > 0.01f) {
      for (int p = 0; p < BLUR_PASSES; p++) {
        boxBlur(mask, tmp, true);
        boxBlur(tmp, mask, false);
      }
      int m = BLUR_R * BLUR_PASSES + 1;
      int X0 = (bb[0] - m) * LS, X1 = (bb[2] + m + 1) * LS - 1;
      int Y0 = (bb[1] - m) * LS, Y1 = (bb[3] + m + 1) * LS - 1;
      upsampleHalo(X0, Y0, X1, Y1, gain);
    }

    // 2) Core
    fillPoly(L, ox, oy, 1.0f, F, W, H, (float)CORE_IDX, 4, nullptr);
    fillPoly(R, ox, oy, 1.0f, F, W, H, (float)CORE_IDX, 4, nullptr);

    // 3) Pulse
    if (fxOn) {
      if (estT >= 0.f) drawEstelaLines();
      if (pulseT >= 0.f && penv > 0.01f) { drawRim(0, penv); drawRim(1, penv); }
    }
  }

 private:
  static constexpr int N = EYE_POINTS;
  static constexpr int K = 5;

  struct Strand { int j; float len, curl, delay, seed; };

  uint8_t* F = nullptr;
  uint8_t  mask[LW * LH], tmp[LW * LH];
  uint8_t  curve[256];
  uint8_t  xi0[W], xi1[W], xf[W];
  Rng      rng;

  // Fillpoly scratch
  float edgeAcc[W + 2];
  int   runAcc[W + 3];
  float xsBuf[N];

  // effect status
  float pulseT = -1.f, pulseS = 1.f, pulseHot = 0.f;
  float estT   = -1.f, estS   = 1.f, estHot   = 0.f;
  Strand st[2][K];

  // outlines displaced
  float cx[2][N], cy[2][N];
  float area[2], ccx[2], ccy[2];
  int   tipIdx[2], innerIdx[2];

  static float pulseEnv(float t) {
    const float A = 0.14f;
    if (t < A) return smooth01(t / A);
    float u = (t - A) / (PULSE_TOTAL - A - 0.2f);
    return u >= 1.f ? 0.f : (1.f - smooth01(u));
  }

  // polygon fill
  void fillPoly(const EyeF* p, float ox, float oy, float sc,
                uint8_t* buf, int bw, int bh, float val, int sub, int* bb) {
    float X[N], Y[N], S[N];
    float ymin = 1e9f, ymax = -1e9f;
    for (int i = 0; i < N; i++) {
      X[i] = (p[i].x + ox) * sc;
      Y[i] = (p[i].y + oy) * sc;
      if (Y[i] < ymin) ymin = Y[i];
      if (Y[i] > ymax) ymax = Y[i];
    }
    for (int i = 0; i < N; i++) {
      int j = (i + 1) % N;
      float dy = Y[j] - Y[i];
      S[i] = (dy != 0.f) ? (X[j] - X[i]) / dy : 0.f;
    }
    int ya = (int)floorf(ymin); if (ya < 0) ya = 0;
    int yb = (int)ceilf(ymax);  if (yb > bh - 1) yb = bh - 1;
    const float invSub = 1.0f / sub;

    for (int y = ya; y <= yb; y++) {
      int rx0 = bw, rx1 = -1;
      for (int s = 0; s < sub; s++) {
        float sy = y + (s + 0.5f) * invSub;
        int c = 0;
        for (int i = 0; i < N; i++) {
          int j = (i + 1 == N) ? 0 : i + 1;
          bool a = Y[i] <= sy, b = Y[j] <= sy;
          if (a != b) xsBuf[c++] = X[i] + (sy - Y[i]) * S[i];
        }
        for (int a = 1; a < c; a++) {
          float v = xsBuf[a]; int b = a - 1;
          while (b >= 0 && xsBuf[b] > v) { xsBuf[b + 1] = xsBuf[b]; b--; }
          xsBuf[b + 1] = v;
        }
        for (int k = 0; k + 1 < c; k += 2) {
          float xa = clampf(xsBuf[k],     0.f, (float)bw);
          float xb = clampf(xsBuf[k + 1], 0.f, (float)bw);
          if (xb <= xa) continue;
          int ia = (int)xa, ib = (int)xb;
          if (ib >= bw) { ib = bw - 1; xb = (float)bw; }
          if (ia < rx0) rx0 = ia;
          if (ib > rx1) rx1 = ib;
          if (ia == ib) {
            edgeAcc[ia] += xb - xa;
          } else {
            edgeAcc[ia] += (ia + 1) - xa;
            edgeAcc[ib] += xb - ib;
            runAcc[ia + 1] += 1;
            runAcc[ib]     -= 1;
          }
        }
      }
      if (rx1 >= 0) {
        int run = 0;
        uint8_t* row = buf + (size_t)y * bw;
        for (int x = rx0; x <= rx1; x++) {
          run += runAcc[x];
          float cov = (edgeAcc[x] + run) * invSub;
          edgeAcc[x] = 0.f; runAcc[x] = 0;
          if (cov <= 0.002f) continue;
          if (cov > 1.f) cov = 1.f;
          uint8_t v = (uint8_t)(cov * val + 0.5f);
          if (v > row[x]) row[x] = v;
          if (bb && v > 0) {
            if (x < bb[0]) bb[0] = x;
            if (y < bb[1]) bb[1] = y;
            if (x > bb[2]) bb[2] = x;
            if (y > bb[3]) bb[3] = y;
          }
        }
        runAcc[rx1 + 1] = 0; runAcc[rx1 + 2] = 0;
      }
    }
  }

  // Blur
  static void boxBlur(const uint8_t* src, uint8_t* dst, bool horiz) {
    constexpr int R = BLUR_R, D = 2 * R + 1;
    const int len  = horiz ? LW : LH;
    const int lines = horiz ? LH : LW;
    const int step = horiz ? 1 : LW;
    const int lstep = horiz ? LW : 1;
    for (int l = 0; l < lines; l++) {
      const uint8_t* s = src + l * lstep;
      uint8_t* d = dst + l * lstep;
      int sum = 0;
      for (int i = 0; i <= R && i < len; i++) sum += s[i * step];
      for (int i = 0; i < len; i++) {
        d[i * step] = (uint8_t)(sum / D);
        int add = i + R + 1, sub = i - R;
        if (add < len) sum += s[add * step];
        if (sub >= 0)  sum -= s[sub * step];
      }
    }
  }

  // mask
  void upsampleHalo(int X0, int Y0, int X1, int Y1, float gain) {
    static const int8_t bayer[16] = { -4,  0, -3,  1,   2, -2,  3, -1,
                                      -3,  1, -4,  0,   3, -1,  2, -2 };
    if (X0 < 0) X0 = 0;
    if (Y0 < 0) Y0 = 0;
    if (X1 > W - 1) X1 = W - 1;
    if (Y1 > H - 1) Y1 = H - 1;
    int gq = (int)(gain * 256.0f);
    for (int y = Y0; y <= Y1; y++) {
      float ly = (y + 0.5f) / LS - 0.5f;
      int iy = (int)floorf(ly);
      int fy = (int)((ly - iy) * 256.0f); if (fy > 255) fy = 255;
      int a = iy < 0 ? 0 : (iy > LH - 1 ? LH - 1 : iy);
      int b = iy + 1 < 0 ? 0 : (iy + 1 > LH - 1 ? LH - 1 : iy + 1);
      const uint8_t* r0 = mask + a * LW;
      const uint8_t* r1 = mask + b * LW;
      uint8_t* out = F + y * W;
      for (int x = X0; x <= X1; x++) {
        int fx = xf[x];
        int i0 = xi0[x], i1 = xi1[x];
        int top = r0[i0] * (256 - fx) + r0[i1] * fx;
        int bot = r1[i0] * (256 - fx) + r1[i1] * fx;
        int v = (int)(((int64_t)top * (256 - fy) + (int64_t)bot * fy) >> 16);
        int g = (v * gq) >> 8; if (g > 255) g = 255;
        int idx = curve[g];
        if (idx > 0) {
          idx += bayer[(x & 3) + ((y & 3) << 2)];
          if (idx < 0) idx = 0;
          if (idx > 255) idx = 255;
        }
        out[x] = (uint8_t)idx;
      }
    }
  }

  // Border style
  static void capsuleBuf(uint8_t* buf, int bw, int bh, int* bb,
                         float x0, float y0, float x1, float y1,
                         float r, float v0, float v1) {
    int ix0 = (int)floorf(fminf(x0, x1) - r - 1.f); if (ix0 < 0) ix0 = 0;
    int ix1 = (int)ceilf (fmaxf(x0, x1) + r + 1.f); if (ix1 > bw - 1) ix1 = bw - 1;
    int iy0 = (int)floorf(fminf(y0, y1) - r - 1.f); if (iy0 < 0) iy0 = 0;
    int iy1 = (int)ceilf (fmaxf(y0, y1) + r + 1.f); if (iy1 > bh - 1) iy1 = bh - 1;
    float dx = x1 - x0, dy = y1 - y0;
    float l2 = dx * dx + dy * dy;
    float il2 = l2 > 1e-6f ? 1.f / l2 : 0.f;
    for (int py = iy0; py <= iy1; py++) {
      for (int px = ix0; px <= ix1; px++) {
        float qx = px + 0.5f - x0, qy = py + 0.5f - y0;
        float t = clampf((qx * dx + qy * dy) * il2, 0.f, 1.f);
        float ex = qx - t * dx, ey = qy - t * dy;
        float cov = r + 0.5f - sqrtf(ex * ex + ey * ey);
        if (cov <= 0.f) continue;
        if (cov > 1.f) cov = 1.f;
        float v = (v0 + (v1 - v0) * t) * cov;
        if (v > 255.f) v = 255.f;
        uint8_t bv = (uint8_t)(v + 0.5f);
        if (bv == 0) continue;
        uint8_t* q = &buf[py * bw + px];
        if (*q < bv) {
          *q = bv;
          if (bb) {
            if (px < bb[0]) bb[0] = px;
            if (py < bb[1]) bb[1] = py;
            if (px > bb[2]) bb[2] = px;
            if (py > bb[3]) bb[3] = py;
          }
        }
      }
    }
  }
  void capsule(float x0, float y0, float x1, float y1, float r, float v0, float v1) {
    capsuleBuf(F, W, H, nullptr, x0, y0, x1, y1, r, v0, v1);
  }

  // outline geometry
  void prepContour(int e, const EyeF* p, float ox, float oy, bool isLeft) {
    float sx = 0, sy = 0, a2 = 0;
    for (int i = 0; i < N; i++) {
      cx[e][i] = p[i].x + ox;
      cy[e][i] = p[i].y + oy;
      sx += cx[e][i]; sy += cy[e][i];
    }
    for (int i = 0; i < N; i++) {
      int j = (i + 1) % N;
      a2 += cx[e][i] * cy[e][j] - cx[e][j] * cy[e][i];
    }
    area[e] = a2; ccx[e] = sx / N; ccy[e] = sy / N;
    float bestTip = 1e9f, bestIn = 1e9f;
    for (int i = 0; i < N; i++) {
      float sTip = (isLeft ? cx[e][i] : -cx[e][i]) + 0.05f * cy[e][i];
      float sIn  = (isLeft ? -cx[e][i] : cx[e][i]) - 0.05f * cy[e][i];
      if (sTip < bestTip) { bestTip = sTip; tipIdx[e] = i; }
      if (sIn  < bestIn)  { bestIn  = sIn;  innerIdx[e] = i; }
    }
  }

  void normalAt(int e, int i, float& nx, float& ny) const {
    int a = (i + N - 1) % N, b = (i + 1) % N;
    float tx = cx[e][b] - cx[e][a], ty = cy[e][b] - cy[e][a];
    float l = sqrtf(tx * tx + ty * ty); if (l < 1e-4f) l = 1e-4f;
    tx /= l; ty /= l;
    if (area[e] > 0.f) { nx = ty;  ny = -tx; }
    else               { nx = -ty; ny = tx;  }
  }

  // smoke trail
  static constexpr int NS = 10;
  struct Pt { float x, y, v, u; };

  int strandPoints(int e, int k, Pt* out, float& body) const {
    const float T = estT;
    const int tip = tipIdx[e];
    const Strand& s = st[e][k];
    float tk = T - s.delay;
    if (tk <= 0.f) return 0;
    float env = smooth01(tk / 0.22f) * (1.f - smooth01((tk - 0.50f) / 1.25f)) * estS;
    if (env <= 0.01f) return 0;
    float g = smooth01(tk / 0.70f);                         // cuanto "crece" la hebra
    const float peak = 190.f + 55.f * estHot;

    float tdx = cx[e][tip] - ccx[e], tdy = cy[e][tip] - ccy[e];
    float tl = sqrtf(tdx * tdx + tdy * tdy); if (tl < 1e-3f) tl = 1e-3f;
    tdx /= tl; tdy /= tl;
    float tnx, tny; normalAt(e, tip, tnx, tny);
    const float tipx = cx[e][tip], tipy = cy[e][tip];

    int i = ((tip + s.j) % N + N) % N;
    float nx, ny; normalAt(e, i, nx, ny);
    const float aj = fabsf((float)s.j);
    const float Ln = s.len;
    const float sway = sinf(T * 3.4f + s.seed) * 0.12f * Ln;
    const float px = -tdy, py = tdx;
    const float sg = (s.j > 0) ? 1.f : (s.j < 0 ? -1.f : 0.f);

    float ax, ay, p1x, p1y, p2x, p2y;
    if (s.j == 0) {
      ax = tipx; ay = tipy;
      p1x = ax + tdx * Ln * 0.50f + px * (s.curl * Ln * 0.35f + sway * 0.5f);
      p1y = ay + tdy * Ln * 0.50f + py * (s.curl * Ln * 0.35f + sway * 0.5f) - Ln * 0.10f;
      p2x = ax + tdx * Ln * 0.9f + px * (s.curl * Ln * 0.30f + sway);
      p2y = ay + tdy * Ln * 0.9f + py * (s.curl * Ln * 0.30f + sway) - Ln * 0.30f;
      body = 1.00f;
    } else {
      float off = 1.8f + 0.35f * aj;
      ax = cx[e][i] + nx * off; ay = cy[e][i] + ny * off;
      p1x = tipx + tnx * (2.2f + 0.25f * aj) + tdx * Ln * 0.10f;
      p1y = tipy + tny * (2.2f + 0.25f * aj) + tdy * Ln * 0.10f;
      p2x = tipx + tdx * Ln * 0.75f + px * (sg * (4.0f + 1.0f * aj) + sway);
      p2y = tipy + tdy * Ln * 0.75f + py * (sg * (4.0f + 1.0f * aj) + sway) - Ln * 0.22f;
      body = 0.70f;
    }
    for (int m = 0; m <= NS; m++) {
      float u = g * m / NS, w = 1.f - u;
      out[m].x = w * w * ax + 2.f * w * u * p1x + u * u * p2x;
      out[m].y = w * w * ay + 2.f * w * u * p1y + u * u * p2y;
      out[m].v = peak * env * w * sqrtf(w) * (0.85f + 0.15f * sinf(u * 9.f - tk * 8.f));
      out[m].u = u;
    }
    return NS + 1;
  }

  void drawEstelaSmoke(int* bb) {
    Pt pts[NS + 1];
    const float sc = 1.0f / LS;
    for (int e = 0; e < 2; e++)
      for (int k = 0; k < K; k++) {
        float body;
        int n = strandPoints(e, k, pts, body);
        for (int m = 1; m < n; m++) {
          float r  = (0.9f + 2.2f * pts[m].u) * (k == 2 ? 1.25f : 1.0f);
          float v0 = pts[m - 1].v * 1.9f * body, v1 = pts[m].v * 1.9f * body;
          capsuleBuf(mask, LW, LH, bb, pts[m - 1].x * sc, pts[m - 1].y * sc,
                     pts[m].x * sc, pts[m].y * sc, r, v0, v1);
        }
      }
  }

  void drawEstelaLines() {
    Pt pts[NS + 1];
    for (int e = 0; e < 2; e++)
      for (int k = 0; k < K; k++) {
        float body;
        int n = strandPoints(e, k, pts, body);
        for (int m = 1; m < n; m++)
          capsule(pts[m - 1].x, pts[m - 1].y, pts[m].x, pts[m].y, 0.80f,
                  pts[m - 1].v * 1.05f, pts[m].v * 1.05f);
      }
  }

  // light pulse
  void drawRim(int e, float penv) {
    float cum[N + 1]; cum[0] = 0.f;
    for (int i = 0; i < N; i++) {
      int j = (i + 1) % N;
      float dx = cx[e][j] - cx[e][i], dy = cy[e][j] - cy[e][i];
      cum[i + 1] = cum[i] + sqrtf(dx * dx + dy * dy);
    }
    const float P = cum[N] > 1.f ? cum[N] : 1.f;
    const float head = pulseT / 0.80f;
    const float rimPeak = 244.f + 11.f * pulseHot, rimLo = 125.f;
    float val[N]; bool act[N];
    for (int i = 0; i < N; i++) {
      float a = cum[i] - cum[innerIdx[e]]; if (a < 0.f) a += P;
      float d = fminf(a, P - a) / (P * 0.5f);
      float q = (d - head) / 0.22f;
      float w = expf(-q * q);
      float add = penv * pulseS * (0.30f + 0.85f * w + (d < head ? 0.15f : 0.f));
      add = clampf(add, 0.f, 1.f);
      val[i] = rimLo + (rimPeak - rimLo) * add;
      act[i] = add > 0.06f;
    }
    for (int i = 0; i < N; i++) {
      int j = (i + 1) % N;
      if (!act[i] && !act[j]) continue;
      capsule(cx[e][i], cy[e][i], cx[e][j], cy[e][j], 1.10f, val[i], val[j]);
      capsule(cx[e][i], cy[e][i], cx[e][j], cy[e][j], 2.40f, val[i] * 0.55f, val[j] * 0.55f);
    }
  }
};

}
