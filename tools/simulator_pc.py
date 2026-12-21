import json
import math
import os
import random

import numpy as np

import liebe_render as lr

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SHAPES_PATH = os.path.join(BASE_DIR, "shapes.json")
MANIFEST_PATH = os.path.normpath(os.path.join(BASE_DIR, "../assets/manifest.json"))

EXPR = {
    k: k for k in (
        "liebe_neutral", "liebe_neutral2", "liebe_blink", "liebe_blink2", "liebe_listen",
        "liebe_think", "liebe_happy", "liebe_alert", "liebe_alert2")
}


def ease(t, kind):
    if kind == "in":
        return t * t
    if kind == "out":
        u = 1.0 - t
        return 1.0 - u * u * u
    return t * t * (3.0 - 2.0 * t)


def smooth_damp(cur, target, vel, smooth_time, dt):
    omega = 2.0 / smooth_time
    x = omega * dt
    ex = 1.0 / (1.0 + x + 0.48 * x * x + 0.235 * x * x * x)
    change = cur - target
    temp = (vel + omega * change) * dt
    vel = (vel - omega * temp) * ex
    return target + (change + temp) * ex, vel


class LiebeSim:
    def __init__(self, seed=None):
        with open(SHAPES_PATH, "r", encoding="utf-8") as f:
            self.shapes = {k: np.array(v, np.float32) for k, v in json.load(f).items()}
        with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
            self.man = json.load(f)
        mo = self.man["motion"]
        self.base_oy = float(mo["base_offset_y"])
        self.look_x = float(mo["look_x"])
        self.look_y = float(mo["look_y"])
        self.speed = float(mo.get("speed", 1.0))
        self.asym_chance = float(mo["asym_chance"])
        self.asym_hold = mo["asym_hold_ms"] / 1000.0
        self.alert_surprise = mo["alert_surprise_ms"] / 1000.0
        self.gaze_t = float(mo.get("gaze_smooth_time", 0.10))
        self.dbl_blink = float(mo.get("double_blink_chance", 0.15))
        self.sacc_blink = float(mo.get("saccade_blink_chance", 0.25))
        self.neu_min = mo.get("neutral_hold_min_ms", 1600) / 1000.0
        self.neu_max = mo.get("neutral_hold_max_ms", 3400) / 1000.0
        self.sleep_min = mo["sleep_min_hold_ms"] / 1000.0
        self.sleep_max = mo["sleep_max_hold_ms"] / 1000.0
        self.sleep_b2 = mo["sleep_blink2_chance"]
        self.sleep_b2_min = mo["sleep_blink2_min_ms"] / 1000.0
        self.sleep_b2_max = mo["sleep_blink2_max_ms"] / 1000.0
        mp = self.man["morph"]
        self.default_speed = float(mp["default_speed"])
        self.close_speed = float(mp.get("blink_close_speed", 18.0))
        self.open_speed = float(mp.get("blink_open_speed", 9.0))

        self.rng = random.Random(seed)
        self.fx = lr.Renderer(seed)
        self.now = 0.0
        self.state = "neutral"
        self.neutral_idx = 0
        L = self.shapes["liebe_neutral_L"].copy()
        R = self.shapes["liebe_neutral_R"].copy()
        self.cur = [L, R]
        self.start = [L.copy(), R.copy()]
        self.target = [L.copy(), R.copy()]
        self.morph_t = 1.0
        self.morph_speed = self.default_speed
        self.morph_ease = "smooth"
        self.tgt_expr = ("liebe_neutral", "liebe_neutral")

        self.gx = self.gy = self.gvx = self.gvy = 0.0
        self.tgx = self.tgy = 0.0
        self.micro = [0.0, 0.0, 0.0, 0.0]  # x, y, tx, ty
        self.blink_phase = None
        self.blink_double = 0
        self.return_state = None
        self.return_at = 0.0
        self.alert2_at = 0.0
        self.asym_until = 0.0
        self.sleep_b2_on = False
        self.next_sleep = 0.0
        self.q_pulse = None
        self.q_est = None
        self.halo_cur = 1.0

        n = self.now
        self.next_neu_rot = n + self.rng.uniform(self.neu_min, self.neu_max)
        self.next_look_x = n + 0.9
        self.next_look_y = n + 1.6
        self.next_blink = n + self.rng.uniform(3.2, 6.5)
        self.next_micro = n + 0.3
        self._schedule_fx("neutral")

    # features
    def cfg(self, name=None):
        return self.man["states"][name or self.state]

    def fxcfg(self, name=None):
        return self.cfg(name).get("fx", {})

    def _shape(self, base, side):
        return self.shapes[f"{base}_{side}"]

    def _start_morph(self, vl, vr, speed, kind="smooth", background=True):
        self.start = [self.cur[0].copy(), self.cur[1].copy()]
        self.target = [self._shape(vl, "L").copy(), self._shape(vr, "R").copy()]
        self.morph_speed, self.morph_ease, self.morph_t = speed, kind, 0.0
        if background:
            self.tgt_expr = (vl, vr)

    def _schedule_fx(self, state):
        f = self.fxcfg(state)
        p, e = f.get("pulse_ms", [0, 0]), f.get("estela_ms", [0, 0])
        self.next_pulse = self.now + self.rng.uniform(p[0], p[1]) / 1000.0 if p[1] else 0.0
        self.next_est = self.now + self.rng.uniform(e[0], e[1]) / 1000.0 if e[1] else 0.0

    # state change
    def set_state(self, name, speed=None, force_asym=False):
        cfg = self.man["states"].get(name)
        if not cfg:
            return
        n = self.now
        self.state = name
        self.return_state = None
        self.alert2_at = 0.0
        self.asym_until = 0.0
        self.sleep_b2_on = False
        self.blink_phase = None
        self.blink_double = 0
        self.q_pulse = self.q_est = None
        if cfg.get("lock_x"):
            self.tgx = cfg.get("offset_x", 0.0)
        else:
            self.next_look_x = n + self.rng.uniform(0.5, 1.2)
        if cfg.get("lock_y"):
            self.tgy = cfg.get("offset_y", 0.0)
        else:
            self.next_look_y = n + self.rng.uniform(0.6, 1.4)
        self._schedule_fx(name)
        for kind, q in cfg.get("fx", {}).get("on_enter", {}).items():
            item = (n + q[0] / 1000.0, q[1], q[2])
            if kind == "pulse":
                self.q_pulse = item
            else:
                self.q_est = item

        v = cfg.get("variants", ["liebe_neutral"])
        sp = speed
        if name == "neutral":
            base = v[self.neutral_idx % len(v)]
            l = r = base
            if len(v) > 1 and (force_asym or self.rng.random() < self.asym_chance):
                alt = v[(self.neutral_idx + 1) % len(v)]
                if self.rng.random() < 0.5:
                    l = alt
                else:
                    r = alt
                self.asym_until = n + self.asym_hold
            self.next_neu_rot = n + self.rng.uniform(self.neu_min, self.neu_max)
            self.next_blink = n + self.rng.uniform(1.8, 4.5)
            self._start_morph(l, r, sp or self.default_speed)
        elif name == "sleep":
            self.next_sleep = n + self.rng.uniform(self.sleep_min, self.sleep_max)
            self._start_morph(v[0], v[0], sp or 3.0)
        elif name == "alert":
            self._start_morph(v[0], v[0], sp or self.default_speed)
            if len(v) > 1:
                self.alert2_at = n + self.alert_surprise
        else:
            self._start_morph(v[0], v[0], sp or self.default_speed)
        if cfg.get("return_to"):
            self.return_state = cfg["return_to"]
            self.return_at = n + cfg.get("hold_ms", 1800) / 1000.0

    def set_skill(self, skill):
        self.set_state(self.man.get("skill_map", {}).get(skill, skill))

    def begin_blink(self):
        self.blink_phase = "closing"
        b = self.cfg("blink")["variants"][0]
        self._start_morph(b, b, self.close_speed, "in", background=False)

    def request_blink(self):
        if self.state == "sleep":
            self.set_state("neutral")
        if self.blink_phase is None and self.morph_t >= 1.0:
            self.begin_blink()

    # simulation steps
    def step(self, dt):
        dt = min(max(dt, 0.001), 0.05)
        self.now += dt
        n = self.now
        cfg = self.cfg()
        fcfg = self.fxcfg()
        rng = self.rng

        if self.morph_t < 1.0:
            self.morph_t = min(1.0, self.morph_t + dt * self.morph_speed * self.speed)
            e = ease(self.morph_t, self.morph_ease)
            for i in range(2):
                self.cur[i] = self.start[i] + (self.target[i] - self.start[i]) * e

        if self.blink_phase is None and self.state == "neutral":
            v = cfg["variants"]
            base = v[self.neutral_idx % len(v)]
            if self.asym_until > 0 and n >= self.asym_until and self.morph_t >= 1.0:
                self.asym_until = 0.0
                self._start_morph(base, base, self.default_speed)
            elif n >= self.next_neu_rot and self.morph_t >= 1.0:
                self.asym_until = 0.0
                self.neutral_idx = (self.neutral_idx + 1) % len(v)
                base = v[self.neutral_idx]
                l = r = base
                if rng.random() < self.asym_chance:
                    alt = v[(self.neutral_idx + 1) % len(v)]
                    if rng.random() < 0.5:
                        l = alt
                    else:
                        r = alt
                    self.asym_until = n + self.asym_hold
                self._start_morph(l, r, 6.5)
                self.next_neu_rot = n + rng.uniform(self.neu_min, self.neu_max)

        if self.state == "alert" and self.alert2_at > 0 and n >= self.alert2_at:
            self.alert2_at = 0.0
            sec = cfg["variants"][1]
            self._start_morph(sec, sec, 6.5)

        if self.return_state and n >= self.return_at:
            nxt, self.return_state = self.return_state, None
            self.set_state(nxt)
            cfg, fcfg = self.cfg(), self.fxcfg()

        if self.state == "sleep" and n >= self.next_sleep:
            v = cfg["variants"]
            b1, b2 = v[0], (v[1] if len(v) > 1 else v[0])
            if not self.sleep_b2_on and rng.random() < self.sleep_b2:
                self.sleep_b2_on = True
                self._start_morph(b2, b2, 3.5)
                self.next_sleep = n + rng.uniform(self.sleep_b2_min, self.sleep_b2_max)
            else:
                self.sleep_b2_on = False
                self._start_morph(b1, b1, 2.8)
                self.next_sleep = n + rng.uniform(self.sleep_min, self.sleep_max)

        # look around
        prev_tgx = self.tgx
        if cfg.get("lock_x"):
            self.tgx = cfg.get("offset_x", 0.0)
        elif n >= self.next_look_x:
            if rng.random() < 0.45:
                self.tgx = cfg.get("offset_x", 0.0)
                self.next_look_x = n + rng.uniform(1.2, 2.0)
            else:
                self.tgx = cfg.get("offset_x", 0.0) + rng.randint(-int(self.look_x), int(self.look_x))
                self.next_look_x = n + rng.uniform(0.7, 1.8)
        if cfg.get("lock_y"):
            self.tgy = cfg.get("offset_y", 0.0)
        elif n >= self.next_look_y:
            r = rng.random()
            oy = cfg.get("offset_y", 0.0)
            if r < 0.62:
                self.tgy = oy
                self.next_look_y = n + rng.uniform(1.8, 4.5)
            elif r < 0.84:
                self.tgy = oy - rng.randint(2, int(self.look_y))
                self.next_look_y = n + rng.uniform(0.7, 1.8)
            else:
                self.tgy = oy + rng.randint(1, int(self.look_y * 0.85))
                self.next_look_y = n + rng.uniform(0.7, 1.7)
        if (self.state == "neutral" and abs(self.tgx - prev_tgx) > 9.0 and self.blink_phase is None
                and self.next_blink - n > 0.7 and rng.random() < self.sacc_blink):
            self.next_blink = n + 0.11

        if n >= self.next_micro:
            self.micro[2] = rng.uniform(-0.7, 0.7)
            self.micro[3] = rng.uniform(-0.5, 0.5)
            self.next_micro = n + rng.uniform(0.18, 0.52)
        km = min(1.0, dt * 14.0)
        self.micro[0] += (self.micro[2] - self.micro[0]) * km
        self.micro[1] += (self.micro[3] - self.micro[1]) * km

        st = self.gaze_t / self.speed
        self.gx, self.gvx = smooth_damp(self.gx, self.tgx, self.gvx, st, dt)
        self.gy, self.gvy = smooth_damp(self.gy, self.tgy, self.gvy, st, dt)

        # blink
        if self.blink_phase is None:
            if self.state == "neutral" and self.morph_t >= 1.0 and n >= self.next_blink:
                self.blink_double = 1 if rng.random() < self.dbl_blink else 0
                self.begin_blink()
        elif self.morph_t >= 1.0:
            if self.blink_phase == "closing":
                self.blink_phase = "opening"
                self._start_morph(self.tgt_expr[0], self.tgt_expr[1], self.open_speed, "out", background=False)
            else:
                self.blink_phase = None
                if self.blink_double > 0:
                    self.blink_double -= 1
                    self.begin_blink()
                else:
                    self.next_blink = n + rng.uniform(3.2, 6.5)

        # visual effects
        eyes_open = self.blink_phase is None
        if self.q_pulse and n >= self.q_pulse[0]:
            self.fx.trigger_pulse(self.q_pulse[1], self.q_pulse[2])
            self.q_pulse = None
        if self.q_est and n >= self.q_est[0]:
            self.fx.trigger_estela(self.q_est[1], self.q_est[2])
            self.q_est = None
        hot = fcfg.get("hot", 0.0)
        pm = fcfg.get("pulse_ms", [0, 0])
        em = fcfg.get("estela_ms", [0, 0])
        if eyes_open and pm[1] and self.next_pulse and n >= self.next_pulse:
            if not self.fx.pulse_active:
                self.fx.trigger_pulse(fcfg["pulse_strength"] * rng.uniform(0.85, 1.10), hot)
                if em[1] and not self.fx.estela_active and rng.random() < 0.35 and not self.q_est:
                    self.q_est = (n + 0.52, fcfg["estela_strength"], hot)
            self.next_pulse = n + rng.uniform(pm[0], pm[1]) / 1000.0
        if eyes_open and em[1] and self.next_est and n >= self.next_est:
            if not self.fx.estela_active:
                self.fx.trigger_estela(fcfg["estela_strength"] * rng.uniform(0.85, 1.10), hot)
            self.next_est = n + rng.uniform(em[0], em[1]) / 1000.0
        self.fx.update(dt)

        # composition
        ba, bs = cfg.get("breath_amp", 0.0), cfg.get("breath_speed", 0.0)
        phase = math.sin(n * bs) if ba > 0 else 0.0
        ox = self.gx + (0.0 if cfg.get("lock_x") else self.micro[0])
        oy = self.base_oy + self.gy + ba * phase + (0.0 if cfg.get("lock_y") else self.micro[1])
        target = fcfg.get("halo_base", 1.0) * (1.0 + fcfg.get("halo_breath", 0.0) * phase)
        self.halo_cur += (target - self.halo_cur) * min(1.0, dt * 4.0)
        self._pose = (ox, oy)

    def frame(self):
        """campo de intensidad uint8 (240,240)"""
        return self.fx.render(self.cur[0], self.cur[1], self._pose[0], self._pose[1], self.halo_cur)


# display simulation
def main():
    import pygame

    size = lr.W
    scale = 2
    pygame.init()
    screen = pygame.display.set_mode((size * scale, size * scale))
    pygame.display.set_caption("Liebe Eyes Simulator")
    clock = pygame.time.Clock()
    sim = LiebeSim()

    yy, xx = np.mgrid[0:size, 0:size]
    inside = ((xx - size / 2 + 0.5) ** 2 + (yy - size / 2 + 0.5) ** 2) <= (size / 2) ** 2
    bg_gray = True
    keys = {pygame.K_1: "neutral", pygame.K_2: "listen", pygame.K_3: "think", pygame.K_4: "happy",
            pygame.K_5: "alert", pygame.K_6: "sleep", pygame.K_7: "music"}
    print("Controles: [1] neutral [2] listen [3] think [4] happy [5] alert [6] sleep [7] music "
          "[A] asym [B] blink [P] pulso [E] estela [F] fondo")

    running = True
    while running:
        dt = clock.tick(60) / 1000.0
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                running = False
            elif ev.type == pygame.KEYDOWN:
                if ev.key == pygame.K_ESCAPE:
                    running = False
                elif ev.key in keys:
                    sim.set_state(keys[ev.key])
                elif ev.key == pygame.K_a:
                    sim.set_state("neutral", force_asym=True)
                elif ev.key == pygame.K_b:
                    sim.request_blink()
                elif ev.key == pygame.K_p:
                    sim.fx.trigger_pulse(1.0)
                elif ev.key == pygame.K_e:
                    sim.fx.trigger_estela(1.0)
                elif ev.key == pygame.K_f:
                    bg_gray = not bg_gray
        sim.step(dt)
        rgb = lr.field_to_rgb(sim.frame())
        img = np.where(inside[:, :, None], rgb, np.uint8(30 if bg_gray else 0))
        surf = pygame.surfarray.make_surface(np.ascontiguousarray(img.transpose(1, 0, 2)))
        screen.blit(pygame.transform.smoothscale(surf, (size * scale, size * scale)), (0, 0))
        pygame.display.flip()
    pygame.quit()


if __name__ == "__main__":
    main()
