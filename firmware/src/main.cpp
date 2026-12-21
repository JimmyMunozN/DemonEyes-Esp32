// ============================================================================
//  Liebe Eyes  -  ESP32-S3 + GC9A01 (240x240 redonda)
//
//  Estados:   neutral, listen, think, happy, alert, sleep, music
//  Efectos:   halo suave permanente + ESTELA y PULSO ocasionales
//  Serial:    neutral | listen | think | happy | alert | sleep | music | blink
//             pulse | estela        (para probar los efectos a mano)
// ============================================================================
#include <Arduino.h>
#include <LovyanGFX.hpp>
#include <math.h>
#include <string.h>
#include "liebe_shapes.h"
#include "liebe_fx.h"

// ---------------------------------------------------------------------------
//  Opciones de compilacion
// ---------------------------------------------------------------------------
#ifndef LIEBE_SPI_HZ
#define LIEBE_SPI_HZ 80000000      // si ves ruido/lineas en la pantalla, baja a 40000000
#endif
#ifndef LIEBE_PALETTE_SPRITE
#define LIEBE_PALETTE_SPRITE 1     // 1: sprite 8 bits con paleta (rapido). 0: sprite RGB565 + LUT
#endif
#ifndef LIEBE_DEBUG_FPS
#define LIEBE_DEBUG_FPS 1          // imprime fps y ms de render cada 5 s por Serial
#endif

class LGFX_GC9A01 : public lgfx::LGFX_Device {
  lgfx::Panel_GC9A01 _panel_instance;
  lgfx::Bus_SPI _bus_instance;
public:
  LGFX_GC9A01() {
    auto cfg = _bus_instance.config();
    cfg.spi_host = SPI2_HOST;
    cfg.freq_write = LIEBE_SPI_HZ;
    cfg.pin_sclk = 12; // Ajustar a tu cableado ESP32-S3
    cfg.pin_mosi = 11; // Ajustar a tu cableado ESP32-S3
    cfg.pin_miso = -1;
    cfg.pin_dc   = 9;  // Ajustar a tu cableado ESP32-S3
    _bus_instance.config(cfg);
    _panel_instance.setBus(&_bus_instance);

    auto pcfg = _panel_instance.config();
    pcfg.panel_width = 240;
    pcfg.panel_height = 240;
    pcfg.pin_cs = 10;  // Ajustar a tu cableado ESP32-S3
    pcfg.pin_rst = 8;  // Ajustar a tu cableado ESP32-S3
    pcfg.invert = true;
    _panel_instance.config(pcfg);
    setPanel(&_panel_instance);
  }
};

enum LiebeState {
  STATE_NEUTRAL = 0,
  STATE_BLINK,        // solo se usa como indice de tabla; el parpadeo es una superposicion
  STATE_LISTEN,
  STATE_THINK,
  STATE_HAPPY,
  STATE_ALERT,
  STATE_SLEEP,
  STATE_MUSIC
};

enum EaseType { EASE_SMOOTH = 0, EASE_IN, EASE_OUT };
enum BlinkPhase { BP_NONE = 0, BP_CLOSING, BP_OPENING };

struct StateMotionCfg {
  float offsetX;
  float offsetY;
  bool lockX;
  bool lockY;
  float breathAmp;
  float breathSpeed;
};

// Cuando y como aparecen los efectos en cada estado.
//  haloBase   : brillo del halo permanente (1.0 = normal)
//  haloBreath : cuanto "respira" el halo siguiendo la respiracion del estado
//  pulse*     : pulso de energia aleatorio (ms entre pulsos; 0 = nunca solo)
//  est*       : estela aleatoria
//  hot        : 0 = rojo, 1 = brasa (mas caliente/naranja en el extremo)
struct StateFxCfg {
  float haloBase;
  float haloBreath;
  uint32_t pulseMinMs, pulseMaxMs;
  float pulseStr;
  uint32_t estMinMs, estMaxMs;
  float estStr;
  float hot;
};

static LGFX_GC9A01 tft;
static LGFX_Sprite canvas(&tft);
static liebefx::Renderer fx;
#if !LIEBE_PALETTE_SPRITE
static uint8_t fieldFallback[liebefx::W * liebefx::H];
static uint16_t lut565[256];
#endif
static uint8_t* field = nullptr;

// ---------------------------------------------------------------------------
//  Parametros de movimiento (los mismos del manifest.json)
// ---------------------------------------------------------------------------
static constexpr float BASE_OFFSET_Y        = 8.0f;
static constexpr float DEFAULT_MORPH_SPEED  = 8.0f;
static constexpr float BLINK_CLOSE_SPEED    = 18.0f;   // cierre rapido
static constexpr float BLINK_OPEN_SPEED     = 9.0f;    // apertura un poco mas lenta
static constexpr float LOOK_X               = 13.0f;
static constexpr float LOOK_Y               = 6.0f;
static constexpr float MOTION_SPEED         = 1.0f;
static constexpr float GAZE_SMOOTH_TIME     = 0.10f;   // s (menor = sacadas mas bruscas)

static constexpr float ASYM_CHANCE          = 0.18f;
static constexpr uint32_t ASYM_HOLD_MS      = 900;
static constexpr uint32_t ALERT_SURPRISE_MS = 450;
static constexpr uint32_t NEUTRAL_HOLD_MIN_MS = 1600;
static constexpr uint32_t NEUTRAL_HOLD_MAX_MS = 3400;
static constexpr uint32_t HAPPY_HOLD_MS     = 1800;

static constexpr float DOUBLE_BLINK_CHANCE  = 0.15f;
static constexpr float SACCADE_BLINK_CHANCE = 0.25f;

static constexpr uint32_t SLEEP_MIN_HOLD_MS   = 3800;
static constexpr uint32_t SLEEP_MAX_HOLD_MS   = 8200;
static constexpr float SLEEP_BLINK2_CHANCE    = 0.35f;
static constexpr uint32_t SLEEP_BLINK2_MIN_MS = 450;
static constexpr uint32_t SLEEP_BLINK2_MAX_MS = 1100;

//                                          offX    offY   lockX  lockY  breathA breathS
static constexpr StateMotionCfg STATE_MOTION[8] = {
  /* STATE_NEUTRAL */ { 0.0f,   0.0f, false, false, 0.8f, 1.25f },
  /* STATE_BLINK   */ { 0.0f,   0.0f, true,  true,  0.0f, 0.0f  },
  /* STATE_LISTEN  */ { 0.0f,  16.0f, true,  true,  1.0f, 1.6f  },
  /* STATE_THINK   */ { 0.0f, -15.0f, true,  true,  1.0f, 1.6f  },
  /* STATE_HAPPY   */ { 0.0f,   0.0f, true,  true,  0.0f, 0.0f  },
  /* STATE_ALERT   */ { 0.0f,   0.0f, true,  true,  0.0f, 0.0f  },
  /* STATE_SLEEP   */ { 0.0f,   0.0f, true,  true,  2.2f, 1.1f  },
  /* STATE_MUSIC   */ { 0.0f,   0.0f, true,  true,  0.0f, 0.0f  }
};

//                                     halo  hBreath  pMin   pMax   pStr  eMin    eMax   eStr  hot
static constexpr StateFxCfg STATE_FX[8] = {
  /* STATE_NEUTRAL */ { 1.00f, 0.00f,  7000, 14000, 0.90f,  5000, 11000, 0.85f, 0.0f },
  /* STATE_BLINK   */ { 1.00f, 0.00f,     0,     0, 0.00f,     0,     0, 0.00f, 0.0f },
  /* STATE_LISTEN  */ { 1.15f, 0.06f,  6000, 10000, 0.70f, 11000, 20000, 0.60f, 0.0f },
  /* STATE_THINK   */ { 0.95f, 0.08f,  3500,  6500, 0.80f,  9000, 16000, 0.70f, 0.0f },
  /* STATE_HAPPY   */ { 1.05f, 0.00f,     0,     0, 0.00f,     0,     0, 0.00f, 0.0f },
  /* STATE_ALERT   */ { 1.10f, 0.00f,     0,     0, 0.00f,     0,     0, 0.00f, 1.0f },
  /* STATE_SLEEP   */ { 0.55f, 0.35f,  9000, 16000, 0.45f, 14000, 26000, 0.40f, 0.0f },
  /* STATE_MUSIC   */ { 1.00f, 0.00f,  1300,  1700, 0.45f,  8000, 14000, 0.60f, 0.0f }
};

// ---------------------------------------------------------------------------
//  Estado de la animacion
// ---------------------------------------------------------------------------
using liebefx::EyeF;
static EyeF currL[EYE_POINTS], currR[EYE_POINTS];
static EyeF startL[EYE_POINTS], startR[EYE_POINTS];
static EyeF targetL[EYE_POINTS], targetR[EYE_POINTS];

static LiebeState currentState = STATE_NEUTRAL;
static int neutralVarIdx = 0;

static float morphT = 1.0f;
static float morphSpeed = DEFAULT_MORPH_SPEED;
static EaseType morphEase = EASE_SMOOTH;

// expresion "de fondo" (la que hay que restaurar despues de un parpadeo)
static int tgtExprL = EXPR_NEUTRAL, tgtExprR = EXPR_NEUTRAL;

static float gx = 0.0f, gy = 0.0f;       // mirada actual
static float gvx = 0.0f, gvy = 0.0f;     // velocidad (smooth damp)
static float tgx = 0.0f, tgy = 0.0f;     // mirada objetivo
static float microX = 0.0f, microY = 0.0f, microTX = 0.0f, microTY = 0.0f;

static BlinkPhase blinkPhase = BP_NONE;
static int blinkDoubleLeft = 0;
static bool hasReturnState = false;
static LiebeState returnState = STATE_NEUTRAL;
static uint32_t returnAtMs = 0;
static uint32_t alertStage2AtMs = 0;
static uint32_t asymUntilMs = 0;
static uint32_t nextNeutralRotMs = 0;

static bool sleepInBlink2 = false;
static uint32_t nextSleepEventMs = 0;

static uint32_t nextLookXMs = 0;
static uint32_t nextLookYMs = 0;
static uint32_t nextBlinkMs = 0;
static uint32_t nextMicroMs = 0;

// efectos
static uint32_t nextPulseMs = 0, nextEstelaMs = 0;
static bool qPulse = false, qEst = false;
static uint32_t qPulseAt = 0, qEstAt = 0;
static float qPulseStr = 0, qPulseHot = 0, qEstStr = 0, qEstHot = 0;
static float haloGainCur = 1.0f;

static float frand(float a, float b) { return a + (b - a) * (random(0, 10001) / 10000.0f); }
static uint32_t urand(uint32_t a, uint32_t b) { return (b <= a) ? a : (uint32_t)random((long)a, (long)b + 1); }

static float applyEase(float t, EaseType e) {
  switch (e) {
    case EASE_IN:  return t * t;
    case EASE_OUT: { float u = 1.0f - t; return 1.0f - u * u * u; }
    default:       return t * t * (3.0f - 2.0f * t);
  }
}

static void toFloat(const EyePoint* src, EyeF* dst) {
  for (int i = 0; i < EYE_POINTS; i++) { dst[i].x = (float)src[i].x; dst[i].y = (float)src[i].y; }
}
static void copyF(const EyeF* src, EyeF* dst) {
  for (int i = 0; i < EYE_POINTS; i++) dst[i] = src[i];
}

static int resolveExpr(int expr, int fallback) {
  if (expr >= 0 && expr < EXPR_COUNT && LIEBE_PAIRS[expr].L && LIEBE_PAIRS[expr].R) {
    return expr;
  }
  return fallback;
}

// Programa el morph hacia (exprL, exprR). Si `background` es true, esa pasa a ser
// la expresion que se restaura tras un parpadeo.
static void startMorph(int exprL, int exprR, float speed, EaseType ease, bool background) {
  exprL = resolveExpr(exprL, EXPR_NEUTRAL);
  exprR = resolveExpr(exprR, EXPR_NEUTRAL);
  copyF(currL, startL);
  copyF(currR, startR);
  toFloat(LIEBE_PAIRS[exprL].L, targetL);
  toFloat(LIEBE_PAIRS[exprR].R, targetR);
  morphSpeed = speed;
  morphEase = ease;
  morphT = 0.0f;
  if (background) { tgtExprL = exprL; tgtExprR = exprR; }
}
static void applyTargets(int exprL, int exprR, float speed) {
  startMorph(exprL, exprR, speed, EASE_SMOOTH, true);
}

static void syncStateAnchors(const StateMotionCfg& cfg, uint32_t now) {
  if (cfg.lockX) tgx = cfg.offsetX;
  else nextLookXMs = now + random(500, 1201);

  if (cfg.lockY) tgy = cfg.offsetY;
  else nextLookYMs = now + random(600, 1401);
}

// ---- efectos: programar disparos puntuales --------------------------------
static void queuePulse(uint32_t at, float str, float hot) {
  qPulse = true; qPulseAt = at; qPulseStr = str; qPulseHot = hot;
}
static void queueEstela(uint32_t at, float str, float hot) {
  qEst = true; qEstAt = at; qEstStr = str; qEstHot = hot;
}
static void scheduleRandomFx(LiebeState st, uint32_t now) {
  const StateFxCfg& f = STATE_FX[st];
  nextPulseMs  = f.pulseMaxMs ? now + urand(f.pulseMinMs, f.pulseMaxMs) : 0;
  nextEstelaMs = f.estMaxMs   ? now + urand(f.estMinMs,   f.estMaxMs)   : 0;
}

void setLiebeState(LiebeState st, float speed = DEFAULT_MORPH_SPEED) {
  uint32_t now = millis();
  currentState = st;
  hasReturnState = false;
  alertStage2AtMs = 0;
  asymUntilMs = 0;
  sleepInBlink2 = false;
  blinkPhase = BP_NONE;
  blinkDoubleLeft = 0;

  const StateMotionCfg& cfg = STATE_MOTION[st];
  syncStateAnchors(cfg, now);
  scheduleRandomFx(st, now);
  qPulse = qEst = false;

  int exprL = EXPR_NEUTRAL, exprR = EXPR_NEUTRAL;
  switch (st) {
    case STATE_NEUTRAL: {
      int base = (neutralVarIdx % 2 == 0) ? EXPR_NEUTRAL : EXPR_NEUTRAL2;
      exprL = exprR = base;
      if (random(0, 100) < (int)(ASYM_CHANCE * 100.0f)) {
        int alt = (base == EXPR_NEUTRAL) ? EXPR_NEUTRAL2 : EXPR_NEUTRAL;
        if (random(0, 2) == 0) exprL = alt;
        else exprR = alt;
        asymUntilMs = now + ASYM_HOLD_MS;
      }
      nextNeutralRotMs = now + urand(NEUTRAL_HOLD_MIN_MS, NEUTRAL_HOLD_MAX_MS);
      nextBlinkMs = now + urand(1800, 4500);
      break;
    }
    case STATE_BLINK:
      exprL = exprR = EXPR_BLINK;
      break;
    case STATE_LISTEN:
      exprL = exprR = EXPR_LISTEN;
      queuePulse(now + 60, 0.55f, 0.0f);                  // "te escuche"
      break;
    case STATE_THINK:
      exprL = exprR = EXPR_THINK;
      queuePulse(now + 60, 0.50f, 0.0f);
      break;
    case STATE_HAPPY:
      exprL = exprR = EXPR_HAPPY;
      hasReturnState = true;
      returnState = STATE_NEUTRAL;
      returnAtMs = now + HAPPY_HOLD_MS;
      queuePulse (now + 120, 1.15f, 0.0f);                // confirmacion: destello + estela
      queueEstela(now + 260, 0.95f, 0.0f);
      break;
    case STATE_ALERT:
      exprL = exprR = EXPR_ALERT2;
      alertStage2AtMs = now + ALERT_SURPRISE_MS;
      queuePulse (now,       1.00f, 1.0f);                // sorpresa: destello caliente + estela
      queueEstela(now + 100, 1.10f, 1.0f);
      break;
    case STATE_SLEEP:
      exprL = exprR = EXPR_BLINK;
      nextSleepEventMs = now + random(SLEEP_MIN_HOLD_MS, SLEEP_MAX_HOLD_MS + 1);
      break;
    case STATE_MUSIC:
      exprL = exprR = resolveExpr(EXPR_MUSIC, EXPR_NEUTRAL);
      break;
  }

  applyTargets(exprL, exprR, speed);
}

void setLiebeSkillExpression(const char* skillExpr) {
  if (strcmp(skillExpr, "confirm") == 0 || strcmp(skillExpr, "success") == 0 || strcmp(skillExpr, "happy") == 0) {
    setLiebeState(STATE_HAPPY, DEFAULT_MORPH_SPEED);
  } else if (strcmp(skillExpr, "alert") == 0 || strcmp(skillExpr, "error") == 0) {
    setLiebeState(STATE_ALERT, DEFAULT_MORPH_SPEED);
  } else if (strcmp(skillExpr, "sleep") == 0) {
    setLiebeState(STATE_SLEEP, 3.0f);
  } else if (strcmp(skillExpr, "music") == 0 || strcmp(skillExpr, "spotify") == 0) {
    setLiebeState(STATE_MUSIC, DEFAULT_MORPH_SPEED);
  } else if (strcmp(skillExpr, "listen") == 0) {
    setLiebeState(STATE_LISTEN, DEFAULT_MORPH_SPEED);
  } else if (strcmp(skillExpr, "think") == 0) {
    setLiebeState(STATE_THINK, DEFAULT_MORPH_SPEED);
  } else {
    setLiebeState(STATE_NEUTRAL, DEFAULT_MORPH_SPEED);
  }
}

// ---- parpadeo como superposicion: no cambia de estado, ni la mirada ni los efectos
static void beginBlink() {
  blinkPhase = BP_CLOSING;
  startMorph(EXPR_BLINK, EXPR_BLINK, BLINK_CLOSE_SPEED, EASE_IN, false);
}

static void smoothDamp(float& cur, float target, float& vel, float smoothTime, float dt) {
  float omega = 2.0f / smoothTime;
  float x = omega * dt;
  float ex = 1.0f / (1.0f + x + 0.48f * x * x + 0.235f * x * x * x);
  float change = cur - target;
  float temp = (vel + omega * change) * dt;
  vel = (vel - omega * temp) * ex;
  cur = target + (change + temp) * ex;
}

static void pollSerialCommands() {
  if (!Serial.available()) return;
  String line = Serial.readStringUntil('\n');
  line.trim();
  line.toLowerCase();
  if (line.length() == 0) return;
  if (line == "blink") {
    if (currentState == STATE_SLEEP) setLiebeState(STATE_NEUTRAL);
    if (blinkPhase == BP_NONE && morphT >= 1.0f) beginBlink();
  } else if (line == "pulse") {
    fx.triggerPulse(1.0f);
  } else if (line == "estela") {
    fx.triggerEstela(1.0f);
  } else {
    setLiebeSkillExpression(line.c_str());
  }
}

static void initPalette() {
#if LIEBE_PALETTE_SPRITE
  for (int i = 0; i < 256; i++) {
    uint8_t r, g, b;
    liebefx::paletteColor(i, r, g, b);
    canvas.setPaletteColor(i, r, g, b);
  }
#else
  for (int i = 0; i < 256; i++) {
    uint8_t r, g, b;
    liebefx::paletteColor(i, r, g, b);
    uint16_t c = tft.color565(r, g, b);
    lut565[i] = (uint16_t)((c >> 8) | (c << 8));   // el buffer del sprite 16 bits va en big-endian
  }
#endif
}

// Convierte el campo de intensidad a pantalla y lo envia
static void presentFrame() {
#if !LIEBE_PALETTE_SPRITE
  uint16_t* dst = (uint16_t*)canvas.getBuffer();
  for (int i = 0; i < liebefx::W * liebefx::H; i++) dst[i] = lut565[field[i]];
#endif
  canvas.pushSprite(0, 0);
}

void setup() {
  Serial.begin(115200);
  randomSeed(esp_random());

  tft.init();
  tft.setRotation(0);
  tft.fillScreen(TFT_BLACK);

#if LIEBE_PALETTE_SPRITE
  canvas.setColorDepth(lgfx::palette_8bit);
  canvas.createSprite(liebefx::W, liebefx::H);
  canvas.createPalette();                    // por si createSprite no la creo
  initPalette();
  field = (uint8_t*)canvas.getBuffer();
#else
  canvas.setColorDepth(16);
  canvas.createSprite(liebefx::W, liebefx::H);
  initPalette();
  field = fieldFallback;
#endif
  if (!field) {
    Serial.println("[liebe] ERROR: no hay memoria para el sprite");
    while (true) delay(1000);
  }
  fx.begin(field, esp_random());

  toFloat(shape_liebe_neutral_L, currL);
  toFloat(shape_liebe_neutral_R, currR);
  copyF(currL, startL); copyF(currR, startR);
  copyF(currL, targetL); copyF(currR, targetR);

  uint32_t now = millis();
  nextNeutralRotMs = now + urand(NEUTRAL_HOLD_MIN_MS, NEUTRAL_HOLD_MAX_MS);
  nextLookXMs = now + 900;
  nextLookYMs = now + 1600;
  nextBlinkMs = now + urand(3200, 6500);
  nextMicroMs = now + 300;
  scheduleRandomFx(STATE_NEUTRAL, now);
}

void loop() {
  uint32_t frameStart = millis();
  pollSerialCommands();

  static uint32_t lastMs = millis();
  uint32_t now = millis();
  float dt = (now - lastMs) / 1000.0f;
  lastMs = now;
  if (dt > 0.05f) dt = 0.05f;                 // tras una pausa larga no "saltar"
  if (dt <= 0.0f) dt = 0.001f;

  const StateMotionCfg& cfg = STATE_MOTION[currentState];
  const StateFxCfg& fcfg = STATE_FX[currentState];

  // ---- morph de formas -----------------------------------------------------
  if (morphT < 1.0f) {
    morphT = min(1.0f, morphT + dt * morphSpeed * MOTION_SPEED);
    float e = applyEase(morphT, morphEase);
    for (int i = 0; i < EYE_POINTS; i++) {
      currL[i].x = startL[i].x + (targetL[i].x - startL[i].x) * e;
      currL[i].y = startL[i].y + (targetL[i].y - startL[i].y) * e;
      currR[i].x = startR[i].x + (targetR[i].x - startR[i].x) * e;
      currR[i].y = startR[i].y + (targetR[i].y - startR[i].y) * e;
    }
  }

  // ---- neutral: rotar variantes, asimetria ---------------------------------
  if (blinkPhase == BP_NONE && currentState == STATE_NEUTRAL) {
    int base = (neutralVarIdx % 2 == 0) ? EXPR_NEUTRAL : EXPR_NEUTRAL2;
    if (asymUntilMs != 0 && (int32_t)(now - asymUntilMs) >= 0 && morphT >= 1.0f) {
      asymUntilMs = 0;
      applyTargets(base, base, DEFAULT_MORPH_SPEED);
    } else if ((int32_t)(now - nextNeutralRotMs) >= 0 && morphT >= 1.0f) {
      asymUntilMs = 0;
      neutralVarIdx = (neutralVarIdx + 1) % 2;
      base = (neutralVarIdx == 0) ? EXPR_NEUTRAL : EXPR_NEUTRAL2;
      int exprL = base, exprR = base;
      if (random(0, 100) < (int)(ASYM_CHANCE * 100.0f)) {
        int alt = (base == EXPR_NEUTRAL) ? EXPR_NEUTRAL2 : EXPR_NEUTRAL;
        if (random(0, 2) == 0) exprL = alt;
        else exprR = alt;
        asymUntilMs = now + ASYM_HOLD_MS;
      }
      applyTargets(exprL, exprR, 6.5f);
      nextNeutralRotMs = now + urand(NEUTRAL_HOLD_MIN_MS, NEUTRAL_HOLD_MAX_MS);
    }
  }

  // ---- alert: segunda fase (de alert2 a alert) ------------------------------
  if (currentState == STATE_ALERT && alertStage2AtMs != 0 && (int32_t)(now - alertStage2AtMs) >= 0) {
    alertStage2AtMs = 0;
    applyTargets(EXPR_ALERT, EXPR_ALERT, 6.5f);
  }

  // ---- happy: volver a neutral ----------------------------------------------
  if (hasReturnState && (int32_t)(now - returnAtMs) >= 0) {
    LiebeState nxt = returnState;
    hasReturnState = false;
    setLiebeState(nxt, DEFAULT_MORPH_SPEED);
  }

  // ---- sleep: ciclo de parpadeo lento -----------------------------------------
  if (currentState == STATE_SLEEP && (int32_t)(now - nextSleepEventMs) >= 0) {
    if (!sleepInBlink2 && random(0, 100) < (int)(SLEEP_BLINK2_CHANCE * 100.0f)) {
      sleepInBlink2 = true;
      applyTargets(EXPR_BLINK2, EXPR_BLINK2, 3.5f);
      nextSleepEventMs = now + random(SLEEP_BLINK2_MIN_MS, SLEEP_BLINK2_MAX_MS + 1);
    } else {
      sleepInBlink2 = false;
      applyTargets(EXPR_BLINK, EXPR_BLINK, 2.8f);
      nextSleepEventMs = now + random(SLEEP_MIN_HOLD_MS, SLEEP_MAX_HOLD_MS + 1);
    }
  }

  // ---- mirada ---------------------------------------------------------------------
  float prevTgx = tgx;
  if (cfg.lockX) {
    tgx = cfg.offsetX;
  } else if ((int32_t)(now - nextLookXMs) >= 0) {
    long r = random(0, 100);
    if (r < 45) {
      tgx = cfg.offsetX;
      nextLookXMs = now + random(1200, 2001);
    } else {
      tgx = cfg.offsetX + (float)random(-(int)LOOK_X, (int)LOOK_X + 1);
      nextLookXMs = now + random(700, 1801);
    }
  }
  if (cfg.lockY) {
    tgy = cfg.offsetY;
  } else if ((int32_t)(now - nextLookYMs) >= 0) {
    long r = random(0, 100);
    if (r < 62) {
      tgy = cfg.offsetY;
      nextLookYMs = now + random(1800, 4501);
    } else if (r < 84) {
      tgy = cfg.offsetY - (float)random(2, (int)LOOK_Y + 1);
      nextLookYMs = now + random(700, 1801);
    } else {
      tgy = cfg.offsetY + (float)random(1, (int)(LOOK_Y * 0.85f) + 1);
      nextLookYMs = now + random(700, 1701);
    }
  }
  // las personas parpadean justo despues de un cambio grande de mirada
  if (currentState == STATE_NEUTRAL && fabsf(tgx - prevTgx) > 9.0f &&
      blinkPhase == BP_NONE && (int32_t)(nextBlinkMs - now) > 700 &&
      random(0, 100) < (int)(SACCADE_BLINK_CHANCE * 100.0f)) {
    nextBlinkMs = now + 110;
  }

  // micro-sacadas: temblor casi imperceptible que da "vida" (solo ejes libres)
  if ((int32_t)(now - nextMicroMs) >= 0) {
    microTX = frand(-0.7f, 0.7f);
    microTY = frand(-0.5f, 0.5f);
    nextMicroMs = now + urand(180, 520);
  }
  float km = min(1.0f, dt * 14.0f);
  microX += (microTX - microX) * km;
  microY += (microTY - microY) * km;

  float st = GAZE_SMOOTH_TIME / MOTION_SPEED;
  smoothDamp(gx, tgx, gvx, st, dt);
  smoothDamp(gy, tgy, gvy, st, dt);

  // ---- parpadeo (superposicion) -------------------------------------------------
  if (blinkPhase == BP_NONE) {
    if (currentState == STATE_NEUTRAL && morphT >= 1.0f && (int32_t)(now - nextBlinkMs) >= 0) {
      blinkDoubleLeft = (random(0, 100) < (int)(DOUBLE_BLINK_CHANCE * 100.0f)) ? 1 : 0;
      beginBlink();
    }
  } else if (morphT >= 1.0f) {
    if (blinkPhase == BP_CLOSING) {
      blinkPhase = BP_OPENING;
      startMorph(tgtExprL, tgtExprR, BLINK_OPEN_SPEED, EASE_OUT, false);
    } else {
      blinkPhase = BP_NONE;
      if (blinkDoubleLeft > 0) {
        blinkDoubleLeft--;
        beginBlink();
      } else {
        nextBlinkMs = now + urand(3200, 6500);
      }
    }
  }

  // ---- efectos: estela y pulso ----------------------------------------------------
  const bool eyesOpen = (blinkPhase == BP_NONE);
  if (qPulse && (int32_t)(now - qPulseAt) >= 0) { fx.triggerPulse(qPulseStr, qPulseHot); qPulse = false; }
  if (qEst   && (int32_t)(now - qEstAt)   >= 0) { fx.triggerEstela(qEstStr, qEstHot);    qEst   = false; }

  if (eyesOpen && fcfg.pulseMaxMs && nextPulseMs && (int32_t)(now - nextPulseMs) >= 0) {
    if (!fx.pulseActive()) {
      fx.triggerPulse(fcfg.pulseStr * frand(0.85f, 1.10f), fcfg.hot);
      // a veces el pulso "arrastra" una estela cuando llega a la punta
      if (fcfg.estMaxMs && !fx.estelaActive() && random(0, 100) < 35 && !qEst)
        queueEstela(now + 520, fcfg.estStr, fcfg.hot);
    }
    nextPulseMs = now + urand(fcfg.pulseMinMs, fcfg.pulseMaxMs);
  }
  if (eyesOpen && fcfg.estMaxMs && nextEstelaMs && (int32_t)(now - nextEstelaMs) >= 0) {
    if (!fx.estelaActive()) fx.triggerEstela(fcfg.estStr * frand(0.85f, 1.10f), fcfg.hot);
    nextEstelaMs = now + urand(fcfg.estMinMs, fcfg.estMaxMs);
  }
  fx.update(dt);

  // ---- composicion final -----------------------------------------------------------
  float breathPhase = (cfg.breathAmp > 0.0f) ? sinf((now * 0.001f) * cfg.breathSpeed) : 0.0f;
  float breathY = cfg.breathAmp * breathPhase;

  float ox = gx + (cfg.lockX ? 0.0f : microX);
  float oy = BASE_OFFSET_Y + gy + breathY + (cfg.lockY ? 0.0f : microY);

  float haloTarget = fcfg.haloBase * (1.0f + fcfg.haloBreath * breathPhase);
  haloGainCur += (haloTarget - haloGainCur) * min(1.0f, dt * 4.0f);

  uint32_t t0 = micros();
  fx.render(currL, currR, ox, oy, haloGainCur);
  uint32_t t1 = micros();
  presentFrame();
  uint32_t t2 = micros();

#if LIEBE_DEBUG_FPS
  static uint32_t statFrames = 0, statRender = 0, statPush = 0, statSince = millis();
  statFrames++; statRender += (t1 - t0); statPush += (t2 - t1);
  if (millis() - statSince >= 5000) {
    Serial.printf("[liebe] %.1f fps | render %.2f ms | push %.2f ms\n",
                  statFrames * 1000.0f / (millis() - statSince),
                  statRender / 1000.0f / statFrames, statPush / 1000.0f / statFrames);
    statFrames = statRender = statPush = 0; statSince = millis();
  }
#else
  (void)t0; (void)t1; (void)t2;
#endif

  // ~60 fps maximo; si el frame tardo mas, no se duerme
  uint32_t spent = millis() - frameStart;
  if (spent < 16) delay(16 - spent); else yield();
}
