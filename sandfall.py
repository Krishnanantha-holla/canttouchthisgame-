#!/usr/bin/env python3
"""
SANDFALL — A 24-bit truecolor falling-sand & living ecosystem terrarium
for your terminal. Zero external dependencies (pure Python 3 stdlib).

Uses Unicode upper-half blocks (▀) with RGB foreground/background to achieve
2x vertical pixel resolution, diff-rendered with synchronized output for smooth
flicker-free frames.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import random
import select
import shutil
import signal
import sys
import termios
import time
import tty
import zlib
from dataclasses import asdict, dataclass

# ---------------------------------------------------------------------------
# Element IDs
# ---------------------------------------------------------------------------
EMPTY = 0
SAND = 1
WATER = 2
STONE = 3
WOOD = 4
FIRE = 5
SMOKE = 6
STEAM = 7
LAVA = 8
OBSIDIAN = 9
OIL = 10
ACID = 11
POWDER = 12
PLANT = 13
SEED = 14
ICE = 15
GLASS = 16
FLOWER = 17
SPARK = 18
ASH = 19

# Density: higher sinks through lower (liquids/powders/gases)
DENSITY = (
    0,    # EMPTY
    90,   # SAND
    50,   # WATER
    255,  # STONE
    255,  # WOOD
    -15,  # FIRE
    -25,  # SMOKE
    -20,  # STEAM
    65,   # LAVA
    255,  # OBSIDIAN
    30,   # OIL (lighter than water -> floats!)
    55,   # ACID
    85,   # POWDER
    255,  # PLANT
    80,   # SEED
    255,  # ICE
    255,  # GLASS
    255,  # FLOWER
    -10,  # SPARK
    40,   # ASH
)

ELEMENT_NAMES = (
    "Empty", "Sand", "Water", "Stone", "Wood", "Fire", "Smoke", "Steam",
    "Lava", "Obsidian", "Oil", "Acid", "Powder", "Plant", "Seed", "Ice",
    "Glass", "Flower", "Spark", "Ash",
)

# Palette shown in the bottom HUD: (element_id, hotkey_label, short_name, swatch_rgb)
BRUSH_PALETTE = (
    (SAND,   "1", "Sand",   0xE5C168),
    (WATER,  "2", "Water",  0x2FA4E7),
    (STONE,  "3", "Stone",  0x8C929C),
    (WOOD,   "4", "Wood",   0x9A6338),
    (FIRE,   "5", "Fire",   0xFF6B2B),
    (LAVA,   "6", "Lava",   0xFF3E14),
    (OIL,    "7", "Oil",    0x5B4B3A),
    (ACID,   "8", "Acid",   0x62FF3B),
    (POWDER, "9", "Powdr",  0x575259),
    (SEED,   "0", "Seed",   0x6AD15B),
    (ICE,    "i", "Ice",    0x9CE5FF),
    (GLASS,  "g", "Glass",  0xC5EEF5),
    (EMPTY,  "x", "Erase",  0x2A2D34),
)

KEY_TO_BRUSH = {item[1]: idx for idx, item in enumerate(BRUSH_PALETTE)}

FLAMMABLE = frozenset((WOOD, OIL, PLANT, SEED, FLOWER))
ACID_MELTABLE = frozenset((SAND, STONE, WOOD, PLANT, SEED, FLOWER, ICE, POWDER, ASH))
ACID_SLOW_MELT = frozenset((OBSIDIAN,))
SOLID_GROUND = frozenset((SAND, STONE, WOOD, OBSIDIAN, GLASS, ICE, ASH))
STATIC_SOLIDS = frozenset((STONE, WOOD, OBSIDIAN, PLANT, ICE, GLASS, FLOWER))

PRESET_NAMES = ("Volcanic Oasis", "Acid Cavern", "Alchemist Hourglass", "Empty Sky")
WEATHER_NAMES = ("Clear", "Rain", "Storm")
SAVE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "saved_scene.json")

# Sky themes: (name, zenith_rgb, mid_rgb, horizon_rgb, star_chance, sun_moon_rgb_or_None, glow_strength)
SKY_THEMES = (
    ("Twilight", (16, 20, 44),  (44, 38, 78),   (126, 72, 92),  0.022, (245, 224, 190), 1.0),
    ("Daylight", (46, 114, 196),(104, 170, 232),(194, 226, 248),0.0,   (255, 244, 198), 0.45),
    ("Sunset",   (28, 22, 60),  (138, 56, 78),  (234, 134, 72), 0.008, (255, 196, 112), 0.85),
    ("Midnight", (6, 10, 22),   (14, 26, 48),   (28, 48, 74),   0.042, (214, 230, 255), 1.25),
)

FLOWER_COLORS = (0xF2647D, 0xFFD166, 0xC896FF, 0xFF9664, 0xFFEDF5)
FISH_PALETTE = (
    (0xFF8C42, 0xFFD166),  # Koi orange / gold
    (0xFF5D8F, 0xFFC2D4),  # Coral rose
    (0xF8F9FA, 0xFF6B35),  # Calico koi
    (0x5CE1E6, 0xB8F2E6),  # Lagoon tetra
)
BIRD_COLORS = (0x1E2235, 0x2F354D, 0x3D2E3B, 0xE8EEF8)


def pack_rgb(r: int, g: int, b: int) -> int:
    if r < 0:
        r = 0
    elif r > 255:
        r = 255
    if g < 0:
        g = 0
    elif g > 255:
        g = 255
    if b < 0:
        b = 0
    elif b > 255:
        b = 255
    return (r << 16) | (g << 8) | b


def lerp_rgb(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


@dataclass
class Emitter:
    x: int
    y: int
    mat: int
    period: int
    phase: int = 0


@dataclass
class LightningBolt:
    points: list[tuple[int, int]]
    ttl: int


@dataclass
class Cloud:
    x: float
    y: int
    w: int
    h: int
    speed: float
    seed: int = 0


@dataclass
class Bird:
    x: float
    y: float
    vx: float
    vy: float
    wing_phase: float
    perch_timer: int = 0
    color: int = 0x1E2235


@dataclass
class Fish:
    x: float
    y: float
    vx: float
    vy: float
    phase: float
    color: int = 0xFF8C42
    fin_color: int = 0xFFD166
    dry_ticks: int = 0


@dataclass
class Ant:
    x: int
    y: int
    dx: int = 1
    carrying_seed: bool = False
    carry_ticks: int = 0


@dataclass
class Firefly:
    x: float
    y: float
    vx: float
    vy: float
    phase: float


# ---------------------------------------------------------------------------
# Simulation Engine
# ---------------------------------------------------------------------------
class SandWorld:
    def __init__(self, width: int, height: int, seed: int | None = None) -> None:
        self.w = max(24, width)
        self.h = max(16, height)
        n = self.w * self.h
        self.mat = bytearray(n)
        self.life = bytearray(n)
        self.var = bytearray(n)
        self.stamp = bytearray(n)
        self._zeros = bytes(n)
        self.rng = random.Random(seed)
        self.tick = 0
        self.emitters: list[Emitter] = []
        self.bolts: list[LightningBolt] = []
        self.flash_frames = 0
        self.particle_count = 0
        self.preset_idx = 0
        self.weather = 0  # 0=Clear, 1=Rain, 2=Storm
        self.wind = 0.0
        self.clouds: list[Cloud] = []
        self.birds: list[Bird] = []
        self.fish: list[Fish] = []
        self.ants: list[Ant] = []
        self.fireflies: list[Firefly] = []
        self._init_clouds()

    def clear(self) -> None:
        self.mat[:] = self._zeros
        self.life[:] = self._zeros
        self.var[:] = self._zeros
        self.emitters.clear()
        self.bolts.clear()
        self.birds.clear()
        self.fish.clear()
        self.ants.clear()
        self.fireflies.clear()
        self.flash_frames = 0
        self.particle_count = 0

    def resize(self, new_w: int, new_h: int) -> None:
        new_w = max(24, new_w)
        new_h = max(16, new_h)
        if new_w == self.w and new_h == self.h:
            return
        old_w, old_h = self.w, self.h
        old_mat, old_life, old_var = self.mat, self.life, self.var
        old_emitters = self.emitters

        self.w, self.h = new_w, new_h
        n = new_w * new_h
        self.mat = bytearray(n)
        self.life = bytearray(n)
        self.var = bytearray(n)
        self.stamp = bytearray(n)
        self._zeros = bytes(n)
        self.bolts.clear()

        # Copy bottom-aligned centered slice so existing terrain stays grounded
        copy_w = min(old_w, new_w)
        copy_h = min(old_h, new_h)
        src_x0 = (old_w - copy_w) // 2
        dst_x0 = (new_w - copy_w) // 2
        src_y0 = old_h - copy_h
        dst_y0 = new_h - copy_h

        for row in range(copy_h):
            s0 = (src_y0 + row) * old_w + src_x0
            d0 = (dst_y0 + row) * new_w + dst_x0
            self.mat[d0:d0 + copy_w] = old_mat[s0:s0 + copy_w]
            self.life[d0:d0 + copy_w] = old_life[s0:s0 + copy_w]
            self.var[d0:d0 + copy_w] = old_var[s0:s0 + copy_w]

        self.emitters = []
        dx = dst_x0 - src_x0
        dy = dst_y0 - src_y0
        for em in old_emitters:
            nx, ny = em.x + dx, em.y + dy
            if 0 <= nx < new_w and 0 <= ny < new_h:
                self.emitters.append(Emitter(nx, ny, em.mat, em.period, em.phase))
        self.fish = [f for f in self.fish if 0 <= (f.x + dx) < new_w and 0 <= (f.y + dy) < new_h]
        for f in self.fish:
            f.x += dx
            f.y += dy
        self.birds = [b for b in self.birds if 0 <= (b.y + dy) < new_h - 2]
        for b in self.birds:
            b.x = (b.x + dx) % new_w
            b.y = max(1.0, b.y + dy)
        self.ants = [a for a in self.ants if 0 <= (a.x + dx) < new_w and 0 <= (a.y + dy) < new_h]
        for a in self.ants:
            a.x += dx
            a.y += dy
        self.fireflies = [ff for ff in self.fireflies if 0 <= (ff.x + dx) < new_w and 0 <= (ff.y + dy) < new_h]
        for ff in self.fireflies:
            ff.x += dx
            ff.y += dy
        self._init_clouds()

    def set_cell(self, x: int, y: int, m: int, life: int | None = None) -> None:
        if 0 <= x < self.w and 0 <= y < self.h:
            i = y * self.w + x
            self.mat[i] = m
            if life is None:
                if m == FIRE:
                    life = self.rng.randint(24, 52)
                elif m == SMOKE:
                    life = self.rng.randint(60, 140)
                elif m == STEAM:
                    life = self.rng.randint(85, 195)
                elif m == ACID:
                    life = self.rng.randint(120, 220)
                elif m == SPARK:
                    life = self.rng.randint(8, 22)
                elif m == SEED:
                    life = self.rng.randint(0, 40)
                elif m == PLANT:
                    life = self.rng.randint(10, 45)
                elif m == FLOWER:
                    life = self.rng.randrange(len(FLOWER_COLORS))
                else:
                    life = 0
            self.life[i] = life
            self.var[i] = self.rng.randrange(256)

    def paint_circle(self, cx: int, cy: int, radius: int, m: int) -> None:
        r2 = radius * radius
        rng = self.rng
        w, h = self.w, self.h
        if m == EMPTY:
            # Erasing also removes emitters inside the brush
            self.emitters = [
                em for em in self.emitters
                if (em.x - cx) * (em.x - cx) + (em.y - cy) * (em.y - cy) > r2
            ]
        scatter = m in (SAND, WATER, OIL, ACID, POWDER, SEED, FIRE, LAVA, SMOKE, STEAM)
        for dy in range(-radius, radius + 1):
            y = cy + dy
            if not (0 <= y < h):
                continue
            for dx in range(-radius, radius + 1):
                x = cx + dx
                if not (0 <= x < w):
                    continue
                if dx * dx + dy * dy > r2:
                    continue
                if scatter and radius > 1 and rng.random() > 0.62:
                    continue
                if m == EMPTY or self.mat[y * w + x] == EMPTY or m in (FIRE, LAVA, ACID) or m in STATIC_SOLIDS:
                    self.set_cell(x, y, m)

    def paint_line(self, x0: int, y0: int, x1: int, y1: int, radius: int, m: int) -> None:
        steps = max(abs(x1 - x0), abs(y1 - y0), 1)
        for s in range(steps + 1):
            t = s / steps
            self.paint_circle(int(round(x0 + (x1 - x0) * t)), int(round(y0 + (y1 - y0) * t)), radius, m)

    def _swap(self, a: int, b: int) -> None:
        mat, life, var, stamp = self.mat, self.life, self.var, self.stamp
        mat[a], mat[b] = mat[b], mat[a]
        life[a], life[b] = life[b], life[a]
        var[a], var[b] = var[b], var[a]
        stamp[a] = 1
        stamp[b] = 1

    def _explode(self, cx: int, cy: int, radius: int = 5) -> None:
        w, h = self.w, self.h
        mat = self.mat
        rng = self.rng
        r2 = radius * radius
        for dy in range(-radius, radius + 1):
            y = cy + dy
            if not (0 <= y < h - 1):
                continue
            for dx in range(-radius, radius + 1):
                x = cx + dx
                if not (0 <= x < w):
                    continue
                d2 = dx * dx + dy * dy
                if d2 > r2:
                    continue
                i = y * w + x
                m = mat[i]
                if m == GLASS or m == OBSIDIAN:
                    if d2 <= 4 and rng.random() < 0.25:
                        self.set_cell(x, y, SPARK)
                    continue
                if m == POWDER and d2 > 1:
                    self.set_cell(x, y, FIRE, rng.randint(25, 50))
                    continue
                if m == STONE and d2 > r2 * 0.48:
                    continue
                if d2 <= r2 * 0.55:
                    roll = rng.random()
                    if roll < 0.52:
                        self.set_cell(x, y, FIRE, rng.randint(20, 44))
                    elif roll < 0.78:
                        self.set_cell(x, y, SPARK, rng.randint(10, 24))
                    else:
                        self.set_cell(x, y, SMOKE, rng.randint(60, 120))
                elif m == EMPTY or m in FLAMMABLE or m == WATER:
                    if m == WATER:
                        self.set_cell(x, y, STEAM, rng.randint(90, 160))
                    elif rng.random() < 0.65:
                        self.set_cell(x, y, SMOKE if rng.random() < 0.5 else FIRE)
        self.startle(cx, cy, radius * 3.5)

    def strike_lightning(self, target_x: int | None = None) -> None:
        w, h = self.w, self.h
        rng = self.rng
        if target_x is None:
            target_x = rng.randint(w // 6, max(w // 6, (5 * w) // 6))
        x = max(2, min(w - 3, target_x))
        points: list[tuple[int, int]] = [(x, 0)]
        branch_points: list[tuple[int, int]] = []
        mat = self.mat

        y = 0
        while y < h - 1:
            # Slight pull toward tall terrain near current column
            best_pull = 0
            for dx in range(-4, 5):
                tx = x + dx
                if 1 <= tx < w - 1 and y + 2 < h and mat[(y + 2) * w + tx] != EMPTY:
                    if abs(dx) < abs(best_pull) or best_pull == 0:
                        best_pull = dx
            step = rng.choice((-2, -1, -1, 0, 1, 1, 2))
            if best_pull and rng.random() < 0.35:
                step += 1 if best_pull > 0 else -1
            x = max(1, min(w - 2, x + step))
            y += rng.randint(1, 2)
            y = min(y, h - 1)
            points.append((x, y))

            # Occasional side fork
            if len(branch_points) == 0 and h // 4 < y < (2 * h) // 3 and rng.random() < 0.22:
                bx, by = x, y
                bpts = [(bx, by)]
                for _ in range(rng.randint(5, 10)):
                    bx = max(1, min(w - 2, bx + rng.choice((-2, -1, 1, 2))))
                    by = min(h - 1, by + 1)
                    bpts.append((bx, by))
                    if mat[by * w + bx] != EMPTY:
                        break
                self.bolts.append(LightningBolt(bpts, ttl=4))
                branch_points = bpts

            hit = mat[y * w + x]
            if hit != EMPTY and hit not in (SMOKE, STEAM, FIRE, SPARK):
                self._lightning_impact(x, y)
                break

        self.bolts.append(LightningBolt(points, ttl=5))
        self.flash_frames = 3
        self.startle(points[-1][0], points[-1][1], 24.0)

    def _lightning_impact(self, cx: int, cy: int) -> None:
        w, h = self.w, self.h
        mat = self.mat
        rng = self.rng
        for dy in range(-3, 4):
            y = cy + dy
            if not (0 <= y < h):
                continue
            for dx in range(-3, 4):
                x = cx + dx
                if not (0 <= x < w):
                    continue
                d2 = dx * dx + dy * dy
                if d2 > 10:
                    continue
                i = y * w + x
                m = mat[i]
                if m == SAND and d2 <= 5:
                    # Fulgurite! Lightning fuses sand into shimmering glass
                    self.set_cell(x, y, GLASS)
                elif m == POWDER:
                    self._explode(x, y, 6)
                elif m == WATER and d2 <= 6:
                    self.set_cell(x, y, STEAM, rng.randint(100, 180))
                elif m in FLAMMABLE and rng.random() < 0.8:
                    self.set_cell(x, y, FIRE, rng.randint(35, 65))
                elif m == EMPTY and d2 <= 4 and rng.random() < 0.6:
                    self.set_cell(x, y, SPARK, rng.randint(10, 22))
                elif m == ICE and d2 <= 6:
                    self.set_cell(x, y, WATER)

    def _spawn_tree(self, base_x: int, base_y: int, max_h: int) -> None:
        rng = self.rng
        x = base_x
        y = base_y
        trunk_h = max(4, min(max_h, rng.randint(6, 11)))
        for s in range(trunk_h):
            if y < 3:
                break
            if 0 <= x < self.w:
                self.set_cell(x, y, WOOD)
                if s < 2 and x + 1 < self.w and rng.random() < 0.35:
                    self.set_cell(x + 1, y, WOOD)
            if s > 1 and rng.random() < 0.3:
                x = max(1, min(self.w - 2, x + rng.choice((-1, 1))))
            y -= 1
            if s > trunk_h // 2 and rng.random() < 0.45:
                bx = x + rng.choice((-2, -1, 1, 2))
                if 0 <= bx < self.w and 0 <= y < self.h:
                    self.set_cell(bx, y, PLANT, rng.randint(25, 45))
        # Leafy crown
        rad = rng.randint(2, 4)
        for dy in range(-rad, rad):
            for dx in range(-rad - 1, rad + 2):
                if dx * dx * 0.7 + dy * dy <= rad * rad + 0.5:
                    lx, ly = x + dx, y + dy
                    if 1 <= lx < self.w - 1 and 1 <= ly < self.h - 1:
                        if self.mat[ly * self.w + lx] == EMPTY and rng.random() < 0.82:
                            if rng.random() < 0.08:
                                self.set_cell(lx, ly, FLOWER)
                            else:
                                self.set_cell(lx, ly, PLANT, rng.randint(15, 45))

    def _init_clouds(self) -> None:
        rng = self.rng
        count = max(3, self.w // 28)
        self.clouds = []
        for k in range(count):
            cw = rng.randint(max(10, self.w // 9), max(16, self.w // 5))
            ch = rng.randint(3, 5)
            cx = (k / count) * self.w + rng.uniform(-6.0, 6.0)
            cy = rng.randint(1, max(2, min(8, self.h // 8)))
            speed = rng.uniform(0.035, 0.085)
            self.clouds.append(Cloud(cx, cy, cw, ch, speed, rng.randrange(1000)))

    def _populate_wildlife(self) -> None:
        w, h = self.w, self.h
        mat = self.mat
        rng = self.rng

        # Fish: spawn inside roomy water pockets (all presets with water)
        water_spots: list[tuple[int, int]] = []
        for y in range(2, h - 2):
            row = y * w
            for x in range(2, w - 2):
                if (
                    mat[row + x] == WATER
                    and mat[row + x - 1] == WATER
                    and mat[row + x + 1] == WATER
                    and mat[row - w + x] == WATER
                ):
                    water_spots.append((x, y))
        if water_spots:
            n_fish = min(9, max(4, len(water_spots) // 45))
            for _ in range(n_fish):
                fx, fy = rng.choice(water_spots)
                col, fin = rng.choice(FISH_PALETTE)
                vx = rng.choice((-1.0, 1.0)) * rng.uniform(0.18, 0.34)
                self.fish.append(Fish(float(fx), float(fy), vx, 0.0, rng.uniform(0.0, 6.28), col, fin))

        # Birds: glide across the sky (Oasis, Hourglass, Empty Sky)
        if self.preset_idx in (0, 2, 3):
            n_birds = 6 if self.preset_idx == 0 else 3
            for _ in range(n_birds):
                bx = rng.uniform(4.0, max(5.0, w - 5.0))
                by = rng.uniform(3.0, max(4.0, h * 0.32))
                vx = rng.choice((-1.0, 1.0)) * rng.uniform(0.28, 0.52)
                self.birds.append(
                    Bird(bx, by, vx, 0.0, rng.uniform(0.0, 6.28), 0, rng.choice(BIRD_COLORS))
                )

        # Ants: crawl along natural ground surfaces
        if self.preset_idx in (0, 1):
            ground_spots: list[tuple[int, int]] = []
            for x in range(2, w - 2):
                for y in range(4, h - 3):
                    m_here = mat[y * w + x]
                    m_below = mat[(y + 1) * w + x]
                    if m_here == EMPTY and m_below in (SAND, STONE, WOOD):
                        ground_spots.append((x, y))
                        break
            if ground_spots:
                rng.shuffle(ground_spots)
                for ax, ay in ground_spots[:7]:
                    self.ants.append(Ant(ax, ay, rng.choice((-1, 1))))

        # Fireflies: luminous specks hovering over trees & lagoon at dusk/night
        if self.preset_idx in (0, 2):
            n_ff = min(14, max(6, w // 9))
            for _ in range(n_ff):
                fx = rng.uniform(w * 0.12, w * 0.88)
                fy = rng.uniform(h * 0.35, h * 0.74)
                self.fireflies.append(
                    Firefly(fx, fy, rng.uniform(-0.12, 0.12), rng.uniform(-0.08, 0.08), rng.uniform(0.0, 6.28))
                )

    def startle(self, cx: float, cy: float, radius: float = 14.0) -> None:
        r2 = radius * radius
        for b in self.birds:
            dx = b.x - cx
            dy = b.y - cy
            if dx * dx + dy * dy <= r2 * 2.2:
                b.perch_timer = 0
                b.vx = (1.0 if dx >= 0 else -1.0) * max(0.55, abs(b.vx) * 1.4)
                b.vy = -0.45
        for f in self.fish:
            dx = f.x - cx
            dy = f.y - cy
            if dx * dx + dy * dy <= r2:
                f.vx = (1.0 if dx >= 0 else -1.0) * 0.58
                f.vy = -0.18 if dy < 0 else 0.18
        for ff in self.fireflies:
            dx = ff.x - cx
            dy = ff.y - cy
            if dx * dx + dy * dy <= r2:
                ff.vx = (1.0 if dx >= 0 else -1.0) * 0.38
                ff.vy = -0.25

    def _update_weather(self) -> None:
        w, h = self.w, self.h
        rng = self.rng
        base_amp = 0.25 if self.weather == 0 else (0.75 if self.weather == 1 else 1.45)
        self.wind = math.sin(self.tick * 0.015) * base_amp

        drift_mult = 1.0 if self.weather == 0 else (2.1 if self.weather == 1 else 3.4)
        for c in self.clouds:
            c.x += (c.speed * drift_mult + self.wind * 0.04)
            if c.x > w + c.w * 0.6:
                c.x = -c.w * 0.6
            elif c.x < -c.w * 0.6:
                c.x = w + c.w * 0.6

        if self.weather >= 1 and self.clouds:
            drops = max(1, w // (55 if self.weather == 1 else 24))
            prob = 0.55 if self.weather == 1 else 0.92
            for _ in range(drops):
                if rng.random() > prob:
                    continue
                cloud = rng.choice(self.clouds)
                rx = int(cloud.x + rng.uniform(-cloud.w * 0.44, cloud.w * 0.44))
                ry = cloud.y + cloud.h
                if 0 <= rx < w and 0 <= ry < h - 2 and self.mat[ry * w + rx] == EMPTY:
                    self.set_cell(rx, ry, WATER)
            # Storm auto-lightning (~1 dramatic bolt every ~1.8s at 30fps)
            if self.weather == 2 and rng.random() < 0.018:
                cloud = rng.choice(self.clouds)
                lx = int(cloud.x + rng.uniform(-cloud.w * 0.3, cloud.w * 0.3))
                self.strike_lightning(max(2, min(w - 3, lx)))

    def _update_creatures(self) -> None:
        w, h = self.w, self.h
        mat = self.mat
        rng = self.rng

        # --- Fish ---
        alive_fish: list[Fish] = []
        for f in self.fish:
            f.phase += 0.28 + abs(f.vx) * 0.8
            ix, iy = int(f.x), int(f.y)
            in_water = 0 <= ix < w and 0 <= iy < h and mat[iy * w + ix] == WATER
            if not in_water:
                f.dry_ticks += 1
                # Try hopping back into adjacent water within 2 px
                rescued = False
                for oy in (1, 0, -1, 2):
                    for ox in (-1, 1, 0, -2, 2):
                        nx, ny = ix + ox, iy + oy
                        if 0 <= nx < w and 0 <= ny < h and mat[ny * w + nx] == WATER:
                            f.x, f.y = float(nx), float(ny)
                            f.dry_ticks = 0
                            rescued = True
                            break
                    if rescued:
                        break
                if not rescued and f.dry_ticks > 32:
                    continue
                if not rescued:
                    if iy + 1 < h and mat[(iy + 1) * w + ix] == EMPTY:
                        f.y += 0.45
                    alive_fish.append(f)
                    continue
            else:
                f.dry_ticks = 0

            # Avoid lava / acid / fire nearby
            for oy in (-2, 0, 2):
                for ox in (-3, 0, 3):
                    nx, ny = ix + ox, iy + oy
                    if 0 <= nx < w and 0 <= ny < h and mat[ny * w + nx] in (LAVA, ACID, FIRE):
                        f.vx = -0.55 if ox >= 0 else 0.55
                        f.vy = -0.15 if oy >= 0 else 0.15

            # Gentle schooling nudge toward nearby fish
            if len(self.fish) > 1 and rng.random() < 0.25:
                peer = rng.choice(self.fish)
                dx = peer.x - f.x
                dy = peer.y - f.y
                if 36.0 < dx * dx + dy * dy < 400.0:
                    f.vx += 0.015 if dx > 0 else -0.015
                    f.vy += 0.008 if dy > 0 else -0.008

            # Clamp speed & wander gently
            f.vy += math.sin(f.phase * 0.3) * 0.008
            spd = max(0.14, min(0.55, abs(f.vx)))
            f.vx = spd if f.vx >= 0 else -spd
            f.vy = max(-0.18, min(0.18, f.vy * 0.96))

            nx_f = f.x + f.vx
            ny_f = f.y + f.vy
            nx_i, ny_i = int(nx_f), int(ny_f)
            if 1 <= nx_i < w - 1 and 1 <= ny_i < h - 1 and mat[ny_i * w + nx_i] == WATER:
                f.x, f.y = nx_f, ny_f
            else:
                # Reverse off shoreline/wall cleanly
                if 1 <= nx_i < w - 1 and mat[iy * w + nx_i] != WATER:
                    f.vx = -f.vx
                else:
                    f.vx = -f.vx
                f.vy = -f.vy * 0.6
            alive_fish.append(f)
        self.fish = alive_fish

        # --- Birds ---
        for b in self.birds:
            b.wing_phase += 0.36
            ix, iy = max(0, min(w - 1, int(b.x))), max(0, min(h - 1, int(b.y)))
            if b.perch_timer > 0:
                b.perch_timer -= 1
                below_ok = iy + 1 < h and mat[(iy + 1) * w + ix] in (PLANT, WOOD, FLOWER)
                here_bad = mat[iy * w + ix] in (FIRE, LAVA, ACID, WATER)
                if not below_ok or here_bad or self.weather == 2:
                    b.perch_timer = 0
                    b.vy = -0.35
                elif b.perch_timer == 0:
                    b.vx = rng.choice((-1.0, 1.0)) * rng.uniform(0.32, 0.48)
                    b.vy = -0.25
                continue

            b.x += b.vx + self.wind * 0.06
            b.y += b.vy + math.sin(b.wing_phase * 0.4) * 0.05
            b.vy *= 0.94

            # Wrap horizontally like open sky
            if b.x < -2:
                b.x = float(w + 1)
            elif b.x > w + 2:
                b.x = -1.0

            # Keep inside comfortable sky band
            if b.y < 2.0:
                b.vy = abs(b.vy) + 0.08
            elif b.y > h * 0.56:
                b.vy -= 0.09

            # Look for a calm tree canopy pixel right beneath to perch
            cx_i, cy_i = int(b.x), int(b.y)
            if (
                self.weather == 0
                and 1 <= cx_i < w - 1
                and 2 <= cy_i < h - 2
                and mat[cy_i * w + cx_i] == EMPTY
                and mat[(cy_i + 1) * w + cx_i] in (PLANT, FLOWER)
                and rng.random() < 0.045
            ):
                b.x, b.y = float(cx_i), float(cy_i)
                b.perch_timer = rng.randint(70, 170)
                continue

            # Avoid flying straight into volcano/cliffs
            nx_i = int(b.x + (2.0 if b.vx >= 0 else -2.0))
            if 0 <= nx_i < w and 0 <= cy_i < h and mat[cy_i * w + nx_i] in (STONE, SAND, LAVA, FIRE):
                b.vy -= 0.25
                if rng.random() < 0.2:
                    b.vx = -b.vx

        # --- Ants ---
        alive_ants: list[Ant] = []
        if (self.tick & 1) == 0:
            for a in self.ants:
                if not (0 <= a.x < w and 0 <= a.y < h):
                    continue
                if mat[a.y * w + a.x] in (FIRE, LAVA, ACID, WATER):
                    continue
                # Fall gently if ground disappeared beneath ant
                if a.y + 1 < h and mat[(a.y + 1) * w + a.x] == EMPTY:
                    a.y += 1
                    alive_ants.append(a)
                    continue
                # Occasional direction flip
                if rng.random() < 0.02:
                    a.dx = -a.dx
                # Pick up nearby seed
                if not a.carrying_seed:
                    for ox in (0, a.dx, -a.dx):
                        sx = a.x + ox
                        if 0 <= sx < w and mat[a.y * w + sx] == SEED:
                            mat[a.y * w + sx] = EMPTY
                            a.carrying_seed = True
                            a.carry_ticks = 0
                            break
                else:
                    a.carry_ticks += 1
                    if a.carry_ticks > 28 and mat[a.y * w + a.x] == EMPTY:
                        below_m = mat[(a.y + 1) * w + a.x] if a.y + 1 < h else EMPTY
                        if below_m == SAND and rng.random() < 0.09:
                            self.set_cell(a.x, a.y, SEED, 28)
                            a.carrying_seed = False
                            a.carry_ticks = 0

                # Walk horizontally along terrain surface (step up/down 1 px)
                nx = a.x + a.dx
                if 1 <= nx < w - 1:
                    moved = False
                    for dy in (0, -1, 1):
                        ny = a.y + dy
                        if 1 <= ny < h - 1:
                            here_m = mat[ny * w + nx]
                            below_m = mat[(ny + 1) * w + nx]
                            if here_m == EMPTY and below_m in (SAND, STONE, WOOD, PLANT, OBSIDIAN, GLASS, ICE):
                                a.x, a.y = nx, ny
                                moved = True
                                break
                            if here_m in (FIRE, LAVA, ACID):
                                break
                    if not moved:
                        a.dx = -a.dx
                else:
                    a.dx = -a.dx
                alive_ants.append(a)
            self.ants = alive_ants

        # --- Fireflies ---
        for ff in self.fireflies:
            ff.phase += 0.14
            ff.vx += rng.uniform(-0.025, 0.025) + self.wind * 0.008
            ff.vy += rng.uniform(-0.022, 0.022) + math.sin(ff.phase) * 0.012
            ff.vx = max(-0.26, min(0.26, ff.vx * 0.94))
            ff.vy = max(-0.20, min(0.20, ff.vy * 0.94))
            nx_f = ff.x + ff.vx
            ny_f = ff.y + ff.vy
            if nx_f < 2.0 or nx_f > w - 3.0:
                ff.vx = -ff.vx
            if ny_f < h * 0.22 or ny_f > h * 0.80:
                ff.vy = -ff.vy
            ix, iy = max(0, min(w - 1, int(nx_f))), max(0, min(h - 1, int(ny_f)))
            if mat[iy * w + ix] in (EMPTY, PLANT, FLOWER):
                ff.x = max(1.0, min(w - 2.0, nx_f))
                ff.y = max(2.0, min(h - 3.0, ny_f))
            else:
                ff.vx = -ff.vx
                ff.vy = -abs(ff.vy) - 0.06

    def to_dict(self, theme_idx: int) -> dict:
        def enc(b: bytearray) -> str:
            return base64.b64encode(zlib.compress(bytes(b), level=6)).decode("ascii")

        return {
            "version": 1,
            "w": self.w,
            "h": self.h,
            "preset_idx": self.preset_idx,
            "theme_idx": theme_idx,
            "weather": self.weather,
            "tick": self.tick,
            "mat": enc(self.mat),
            "life": enc(self.life),
            "var": enc(self.var),
            "emitters": [asdict(e) for e in self.emitters],
            "clouds": [asdict(c) for c in self.clouds],
            "birds": [asdict(b) for b in self.birds],
            "fish": [asdict(f) for f in self.fish],
            "ants": [asdict(a) for a in self.ants],
            "fireflies": [asdict(ff) for ff in self.fireflies],
        }

    def load_dict(self, data: dict, target_w: int, target_h: int) -> int:
        def dec(s: str) -> bytearray:
            return bytearray(zlib.decompress(base64.b64decode(s.encode("ascii"))))

        w = int(data["w"])
        h = int(data["h"])
        n = w * h
        mat = dec(data["mat"])
        life = dec(data["life"])
        var = dec(data["var"])
        if len(mat) != n or len(life) != n or len(var) != n:
            raise ValueError("Corrupt scene dimensions")

        self.w, self.h = w, h
        self.mat, self.life, self.var = mat, life, var
        self.stamp = bytearray(n)
        self._zeros = bytes(n)
        self.preset_idx = int(data.get("preset_idx", 0)) % len(PRESET_NAMES)
        self.weather = int(data.get("weather", 0)) % len(WEATHER_NAMES)
        self.tick = int(data.get("tick", 0))
        self.bolts.clear()
        self.flash_frames = 0
        self.emitters = [Emitter(**e) for e in data.get("emitters", [])]
        self.clouds = [Cloud(**c) for c in data.get("clouds", [])] or []
        if not self.clouds:
            self._init_clouds()
        self.birds = [Bird(**b) for b in data.get("birds", [])]
        self.fish = [Fish(**f) for f in data.get("fish", [])]
        self.ants = [Ant(**a) for a in data.get("ants", [])]
        self.fireflies = [Firefly(**ff) for ff in data.get("fireflies", [])]
        if w != target_w or h != target_h:
            self.resize(target_w, target_h)
        return int(data.get("theme_idx", 0)) % len(SKY_THEMES)

    def save_to_file(self, theme_idx: int, path: str = SAVE_PATH) -> None:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(theme_idx), fh)
        os.replace(tmp, path)

    def load_from_file(self, path: str = SAVE_PATH) -> int:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return self.load_dict(data, self.w, self.h)

    def load_preset(self, idx: int) -> None:
        self.clear()
        self.preset_idx = idx % len(PRESET_NAMES)
        if self.preset_idx == 0:
            self._build_volcanic_oasis()
        elif self.preset_idx == 1:
            self._build_acid_cavern()
        elif self.preset_idx == 2:
            self._build_hourglass()
        # idx == 3 is Empty Sky
        self._init_clouds()
        self._populate_wildlife()

    def _build_volcanic_oasis(self) -> None:
        w, h = self.w, self.h
        rng = self.rng
        base_water_y = int(h * 0.76)

        # Generate terrain profile
        for x in range(w):
            nx = x / max(1, w - 1)
            if nx < 0.34:
                # Left volcano cone rising toward nx=0.165
                dist = abs(nx - 0.165) / 0.165
                top_y = int(h * (0.28 + 0.44 * (dist ** 1.32)))
                if 0.125 <= nx <= 0.205:
                    top_y = int(h * 0.40)  # deep glowing caldera bowl
                noise = int(math.sin(x * 0.35) * 1.2)
                top_y = max(6, min(h - 6, top_y + noise))
                for y in range(top_y, h):
                    if y < top_y + 2 and nx > 0.26:
                        self.set_cell(x, y, SAND)
                    else:
                        self.set_cell(x, y, STONE)
                # Fill deep caldera with glowing magma
                if 0.125 <= nx <= 0.205:
                    for y in range(int(h * 0.33), top_y):
                        self.set_cell(x, y, LAVA)
            elif nx < 0.72:
                # Central lagoon basin with gentle dune banks
                t = (nx - 0.34) / 0.38
                dip = math.sin(t * math.pi)
                bed_y = int(h * (0.72 + 0.16 * dip))
                for y in range(bed_y, h):
                    if y < bed_y + 4:
                        self.set_cell(x, y, SAND)
                    else:
                        self.set_cell(x, y, STONE)
                # Lagoon water
                if bed_y > base_water_y:
                    for y in range(base_water_y, bed_y):
                        self.set_cell(x, y, WATER)
            else:
                # Right terraced sandstone cliff & waterfall chute
                t = (nx - 0.72) / 0.28
                if t < 0.14:
                    cliff_y = int(h * (0.72 - 0.24 * (t / 0.14)))
                elif t < 0.56:
                    # Gently sloping rock chute so waterfall pours cleanly into lagoon
                    cliff_y = int(h * (0.48 - 0.05 * ((t - 0.14) / 0.42)))
                else:
                    cliff_y = int(h * (0.43 - 0.14 * ((t - 0.56) / 0.44)))
                for y in range(cliff_y, h):
                    if y < cliff_y + 2 and t >= 0.56:
                        self.set_cell(x, y, SAND)
                    else:
                        self.set_cell(x, y, STONE)
                # Moss strip along cliff terrace edge
                if 0.08 <= t <= 0.52 and x % 2 == 0:
                    self.set_cell(x, cliff_y - 1, PLANT, rng.randint(15, 35))

        # Carve open magma spillway along right caldera rim so lava cascades visibly
        spout_x0 = int(w * 0.195)
        spout_x1 = int(w * 0.255)
        spout_y = int(h * 0.34)
        for sx in range(spout_x0, spout_x1):
            drop = (sx - spout_x0) // 2
            for dy in range(-1, 3):
                yy = spout_y + drop + dy
                if 0 <= yy < h - 4:
                    self.set_cell(sx, yy, EMPTY)
        self.emitters.append(Emitter(int(w * 0.165), int(h * 0.31), LAVA, period=12, phase=0))
        self.emitters.append(Emitter(int(w * 0.205), int(h * 0.35), LAVA, period=20, phase=7))

        # Waterfall spring emerging from upper cliff ledge, flowing unimpeded into lagoon
        spring_x = int(w * 0.87)
        spring_y = int(h * 0.39)
        for dx in range(-2, 3):
            for dy in range(-2, 2):
                self.set_cell(spring_x + dx, spring_y + dy, EMPTY)
        self.emitters.append(Emitter(spring_x, spring_y - 1, WATER, period=2, phase=0))

        # Wooden pier / arch across edge of lagoon
        dock_x0 = int(w * 0.59)
        dock_x1 = min(w - 2, int(w * 0.70))
        dock_y = base_water_y - 1
        for x in range(dock_x0, dock_x1):
            self.set_cell(x, dock_y, WOOD)
            if (x - dock_x0) % 4 == 0:
                for py in range(dock_y + 1, min(h - 1, dock_y + 8)):
                    if self.mat[py * w + x] in (EMPTY, WATER):
                        self.set_cell(x, py, WOOD)

        # Anchor living miniature trees cleanly into the terrain (no floating trunks!)
        for tx_frac in (0.31, 0.94):
            tx = int(w * tx_frac)
            for ty in range(4, h - 2):
                if self.mat[ty * w + tx] in SOLID_GROUND:
                    # Root tree 1-2 px into ground so shifting sand never leaves it floating
                    self.set_cell(tx, ty, WOOD)
                    self._spawn_tree(tx, ty - 1, max_h=max(5, h // 6))
                    break

        # Floating initial steam puffs high in the sky so rain cycle begins right away
        for _ in range(max(18, w // 3)):
            sx = rng.randint(w // 5, (4 * w) // 5)
            sy = rng.randint(2, max(4, h // 5))
            if self.mat[sy * w + sx] == EMPTY:
                self.set_cell(sx, sy, STEAM, rng.randint(50, 130))

        # Scatter a few sprouting seeds along the damp shore
        for sx in range(int(w * 0.28), int(w * 0.72), 6):
            for sy in range(base_water_y - 6, base_water_y + 3):
                if 0 <= sy < h - 1 and self.mat[sy * w + sx] == EMPTY and self.mat[(sy + 1) * w + sx] == SAND:
                    self.set_cell(sx, sy, SEED, rng.randint(10, 40))
                    break

    def _build_acid_cavern(self) -> None:
        w, h = self.w, self.h
        rng = self.rng
        # Solid stone frame with carved organic chambers
        for y in range(h):
            for x in range(w):
                if y >= int(h * 0.16):
                    self.set_cell(x, y, STONE)

        chambers = [
            (w * 0.25, h * 0.34, w * 0.15, h * 0.11),
            (w * 0.50, h * 0.44, w * 0.18, h * 0.13),
            (w * 0.76, h * 0.36, w * 0.14, h * 0.11),
            (w * 0.36, h * 0.72, w * 0.22, h * 0.14),
            (w * 0.68, h * 0.74, w * 0.18, h * 0.13),
        ]
        for cx, cy, rx, ry in chambers:
            for y in range(max(1, int(cy - ry)), min(h - 2, int(cy + ry))):
                for x in range(max(1, int(cx - rx)), min(w - 2, int(cx + rx))):
                    nx = (x - cx) / max(1, rx)
                    ny = (y - cy) / max(1, ry)
                    if nx * nx + ny * ny <= 1.0 + 0.12 * math.sin(x * 0.4 + y * 0.3):
                        self.set_cell(x, y, EMPTY)

        # Fill top left chamber with acid slowly eating through sandstone floor
        for y in range(int(h * 0.32), int(h * 0.44)):
            for x in range(int(w * 0.15), int(w * 0.35)):
                if self.mat[y * w + x] == EMPTY:
                    self.set_cell(x, y, ACID)
        # Middle chamber has a water pool with floating oil layer
        for y in range(int(h * 0.46), int(h * 0.56)):
            for x in range(int(w * 0.35), int(w * 0.65)):
                if self.mat[y * w + x] == EMPTY:
                    self.set_cell(x, y, OIL if y < int(h * 0.49) else WATER)
        # Right chamber holds gunpowder cache + dangling lit wood fuse
        for y in range(int(h * 0.36), int(h * 0.46)):
            for x in range(int(w * 0.68), int(w * 0.84)):
                if self.mat[y * w + x] == EMPTY:
                    self.set_cell(x, y, POWDER)
        # Glass safety wall around acid bottom-left trap
        for x in range(int(w * 0.15), int(w * 0.58)):
            self.set_cell(x, h - 3, GLASS)
        # Slow acid dripper above left chamber
        self.emitters.append(Emitter(int(w * 0.25), int(h * 0.20), ACID, period=18))
        # Subtle glowing embers floating above gunpowder right side? No, let user ignite it!
        # Instead add a few moss clusters on floor of lower chambers
        for _ in range(18):
            mx = rng.randint(int(w * 0.2), int(w * 0.82))
            for my in range(int(h * 0.6), h - 4):
                if self.mat[my * w + mx] == EMPTY and self.mat[(my + 1) * w + mx] == STONE:
                    self.set_cell(mx, my, PLANT, 30)
                    break

    def _build_hourglass(self) -> None:
        w, h = self.w, self.h
        cx = w // 2
        top_y = int(h * 0.10)
        mid_y = int(h * 0.48)
        bot_y = int(h * 0.88)
        half_w = min(w // 3, 28)

        # Glass hourglass walls
        for y in range(top_y, bot_y + 1):
            if y <= mid_y:
                t = (mid_y - y) / max(1, mid_y - top_y)
            else:
                t = (y - mid_y) / max(1, bot_y - mid_y)
            span = int(2 + (half_w - 2) * (t ** 0.85))
            for thick in range(2):
                self.set_cell(cx - span - thick, y, GLASS)
                self.set_cell(cx + span + thick, y, GLASS)
            if y in (top_y, bot_y):
                for x in range(cx - span - 1, cx + span + 2):
                    self.set_cell(x, y, GLASS)

        # Fill top bulb with alternating sand & oil/water ribbons
        for y in range(top_y + 3, mid_y - 3):
            t = (mid_y - y) / max(1, mid_y - top_y)
            span = int(2 + (half_w - 2) * (t ** 0.85)) - 2
            for x in range(cx - span, cx + span + 1):
                if y < top_y + (mid_y - top_y) * 0.48:
                    self.set_cell(x, y, SAND)
                elif (x + y) % 9 < 3:
                    self.set_cell(x, y, SAND)
                else:
                    self.set_cell(x, y, WATER if y % 2 == 0 else OIL)

        # Wooden logs & crackling fire bed beneath hourglass for warm glow
        for x in range(cx - half_w - 6, cx + half_w + 7):
            self.set_cell(x, bot_y + 1, STONE)
            self.set_cell(x, bot_y + 2, STONE)
        for side in (-1, 1):
            bx = cx + side * (half_w + 5)
            for dx in range(-2, 3):
                self.set_cell(bx + dx, bot_y, WOOD)
                self.set_cell(bx + dx, bot_y - 1, FIRE)
        # Ice side chalices
        for side in (-1, 1):
            ox = cx + side * (half_w + 8)
            if 4 < ox < w - 5:
                for y in range(mid_y - 3, mid_y + 2):
                    self.set_cell(ox - 2, y, ICE)
                    self.set_cell(ox + 2, y, ICE)
                self.set_cell(ox, mid_y + 2, ICE)
                self.set_cell(ox - 1, mid_y + 2, ICE)
                self.set_cell(ox + 1, mid_y + 2, ICE)

    def step(self) -> None:
        self.tick += 1
        w, h = self.w, self.h
        mat = self.mat
        life = self.life
        var = self.var
        stamp = self.stamp
        stamp[:] = self._zeros
        rng = self.rng
        rand_b = rng.random
        dens = DENSITY

        # Update weather (wind, clouds, rain, storm lightning) & transient emitters
        self._update_weather()
        for em in self.emitters:
            if (self.tick + em.phase) % em.period == 0:
                if 0 <= em.x < w and 0 <= em.y < h:
                    idx = em.y * w + em.x
                    if mat[idx] == EMPTY or mat[idx] in (STEAM, SMOKE):
                        self.set_cell(em.x, em.y, em.mat)

        # Fade lightning bolts & flash
        if self.bolts:
            self.bolts = [b for b in self.bolts if b.ttl > 1]
            for b in self.bolts:
                b.ttl -= 1
        if self.flash_frames > 0:
            self.flash_frames -= 1

        # Bottom-to-top scan for falling particles; alternate X direction to avoid drift bias
        left_to_right = (self.tick & 1) == 0
        xs_range = range(w) if left_to_right else range(w - 1, -1, -1)
        count = 0

        for y in range(h - 1, -1, -1):
            row = y * w
            below_ok = y + 1 < h
            above_ok = y > 0
            for x in xs_range:
                i = row + x
                m = mat[i]
                if m == EMPTY:
                    continue
                count += 1
                if stamp[i]:
                    continue

                if m == SAND or m == POWDER or m == ASH:
                    if m == POWDER:
                        # Ignite immediately if touching heat (even mid-air)
                        detonated = False
                        for oy, ox in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                            ax, ay = x + ox, y + oy
                            if 0 <= ax < w and 0 <= ay < h:
                                if mat[ay * w + ax] in (FIRE, LAVA, SPARK):
                                    self._explode(x, y, 5)
                                    detonated = True
                                    break
                        if detonated:
                            continue
                    if below_ok:
                        bi = i + w
                        bm = mat[bi]
                        if bm == EMPTY or dens[bm] < dens[m]:
                            self._swap(i, bi)
                            continue
                        d = 1 if (rng.random() < 0.5) else -1
                        for s in (d, -d):
                            nx = x + s
                            if 0 <= nx < w:
                                di = bi + s
                                dm = mat[di]
                                if dm == EMPTY or dens[dm] < dens[m]:
                                    self._swap(i, di)
                                    break
                    continue

                if m == SEED:
                    if below_ok:
                        bi = i + w
                        bm = mat[bi]
                        if bm == EMPTY or bm in (WATER, OIL, STEAM, SMOKE):
                            self._swap(i, bi)
                            continue
                        if bm in (SAND, PLANT, WOOD):
                            # Check for nearby water or damp air to sprout
                            moist = life[i] > 20
                            if not moist:
                                for oy in range(-2, 3):
                                    ay = y + oy
                                    if 0 <= ay < h:
                                        ar = ay * w
                                        for ox in range(-4, 5):
                                            ax = x + ox
                                            if 0 <= ax < w and mat[ar + ax] == WATER:
                                                moist = True
                                                break
                                    if moist:
                                        break
                            if moist:
                                if rand_b() < 0.045:
                                    # Sprout!
                                    mat[i] = PLANT
                                    life[i] = rng.randint(16, 36)
                                    stamp[i] = 1
                            else:
                                # Slowly gain chance to sprout even from ambient humidity
                                if rand_b() < 0.008 and life[i] < 250:
                                    life[i] += 1
                    continue

                if m == WATER:
                    # Reactions with neighbors
                    reacted = False
                    if above_ok:
                        ai = i - w
                        am = mat[ai]
                        if am == FIRE:
                            self.set_cell(x, y - 1, STEAM)
                            if rand_b() < 0.45:
                                mat[i] = STEAM
                                life[i] = rng.randint(85, 175)
                            reacted = True
                        elif am == LAVA:
                            self.set_cell(x, y - 1, OBSIDIAN)
                            mat[i] = STEAM
                            life[i] = rng.randint(95, 185)
                            reacted = True
                    if reacted:
                        continue
                    for ox in (-1, 1):
                        nx = x + ox
                        if 0 <= nx < w:
                            nm = mat[row + nx]
                            if nm == FIRE:
                                self.set_cell(nx, y, STEAM)
                                if rand_b() < 0.35:
                                    mat[i] = STEAM
                                    life[i] = rng.randint(90, 170)
                                reacted = True
                                break
                            if nm == LAVA:
                                self.set_cell(nx, y, OBSIDIAN)
                                mat[i] = STEAM
                                life[i] = rng.randint(95, 185)
                                reacted = True
                                break
                            if nm == ICE and rand_b() < 0.0012:
                                # Tiny chance to frost when bordered by cold ice
                                ice_n = 0
                                for oy2, ox2 in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                                    ax, ay = x + ox2, y + oy2
                                    if 0 <= ax < w and 0 <= ay < h and mat[ay * w + ax] == ICE:
                                        ice_n += 1
                                if ice_n >= 3:
                                    mat[i] = ICE
                                    reacted = True
                                    break
                    if reacted:
                        continue

                    if below_ok:
                        bi = i + w
                        bm = mat[bi]
                        if bm == EMPTY or bm in (OIL, FIRE, STEAM, SMOKE, SPARK):
                            if bm == FIRE:
                                self.set_cell(x, y + 1, STEAM)
                            else:
                                self._swap(i, bi)
                            continue
                        d = 1 if left_to_right else -1
                        if rand_b() < 0.5:
                            d = -d
                        moved = False
                        for s in (d, -d):
                            nx = x + s
                            if 0 <= nx < w:
                                di = bi + s
                                dm = mat[di]
                                if dm == EMPTY or dm in (OIL, STEAM, SMOKE):
                                    self._swap(i, di)
                                    moved = True
                                    break
                        if moved:
                            continue
                    # Lateral flow (spread up to 4 cells for nice leveling pools)
                    d = 1 if (rand_b() < 0.5) else -1
                    for dist in range(1, 5):
                        nx = x + d * dist
                        if not (0 <= nx < w):
                            break
                        tm = mat[row + nx]
                        if tm == EMPTY or tm in (STEAM, SMOKE):
                            self._swap(i, row + nx)
                            break
                        if tm != WATER:
                            break
                    continue

                if m == OIL:
                    if below_ok:
                        bi = i + w
                        bm = mat[bi]
                        if bm == EMPTY or bm in (STEAM, SMOKE):
                            self._swap(i, bi)
                            continue
                        d = 1 if (rand_b() < 0.5) else -1
                        moved = False
                        for s in (d, -d):
                            nx = x + s
                            if 0 <= nx < w and mat[bi + s] == EMPTY:
                                self._swap(i, bi + s)
                                moved = True
                                break
                        if moved:
                            continue
                    # Spread laterally
                    d = 1 if (rand_b() < 0.5) else -1
                    for dist in range(1, 4):
                        nx = x + d * dist
                        if not (0 <= nx < w):
                            break
                        if mat[row + nx] == EMPTY:
                            self._swap(i, row + nx)
                            break
                        if mat[row + nx] != OIL:
                            break
                    continue

                if m == ACID:
                    pot = life[i]
                    if pot <= 1:
                        mat[i] = SMOKE
                        life[i] = rng.randint(25, 55)
                        continue
                    # Try corroding neighbors
                    corroded = False
                    for oy, ox in ((1, 0), (0, -1), (0, 1), (-1, 0)):
                        ax, ay = x + ox, y + oy
                        if 0 <= ax < w and 0 <= ay < h:
                            ti = ay * w + ax
                            tm = mat[ti]
                            if tm in ACID_MELTABLE and rand_b() < 0.14:
                                mat[ti] = SPARK if rand_b() < 0.3 else STEAM
                                life[ti] = rng.randint(20, 48)
                                stamp[ti] = 1
                                life[i] = max(1, pot - rng.randint(10, 22))
                                corroded = True
                                break
                            if tm in ACID_SLOW_MELT and rand_b() < 0.015:
                                mat[ti] = STEAM
                                life[ti] = rng.randint(25, 45)
                                life[i] = max(1, pot - 35)
                                corroded = True
                                break
                    if corroded and life[i] <= 1:
                        mat[i] = EMPTY
                        continue
                    if below_ok:
                        bi = i + w
                        if mat[bi] == EMPTY or mat[bi] in (STEAM, SMOKE):
                            self._swap(i, bi)
                            continue
                        d = 1 if (rand_b() < 0.5) else -1
                        for s in (d, -d):
                            nx = x + s
                            if 0 <= nx < w and mat[bi + s] == EMPTY:
                                self._swap(i, bi + s)
                                break
                        else:
                            for dist in range(1, 3):
                                nx = x + d * dist
                                if 0 <= nx < w and mat[row + nx] == EMPTY:
                                    self._swap(i, row + nx)
                                    break
                                if not (0 <= nx < w) or mat[row + nx] != ACID:
                                    break
                    continue

                if m == LAVA:
                    # Interact with neighbors: water->obsidian+steam, ignite flammables, melt ice/stone
                    solidified = False
                    for oy, ox in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                        ax, ay = x + ox, y + oy
                        if 0 <= ax < w and 0 <= ay < h:
                            ti = ay * w + ax
                            tm = mat[ti]
                            if tm == WATER:
                                mat[i] = OBSIDIAN
                                mat[ti] = STEAM
                                life[ti] = rng.randint(95, 190)
                                stamp[ti] = 1
                                solidified = True
                                break
                            if tm in FLAMMABLE and rand_b() < 0.25:
                                self.set_cell(ax, ay, FIRE, rng.randint(30, 56))
                            elif tm == ICE and rand_b() < 0.3:
                                mat[ti] = WATER
                                life[ti] = 0
                            elif tm == POWDER:
                                self._explode(ax, ay, 5)
                            elif tm == STONE and rand_b() < 0.0007:
                                mat[ti] = LAVA
                                life[ti] = 0
                            elif tm == SAND and rand_b() < 0.0012:
                                mat[ti] = GLASS
                                life[ti] = 0
                    if solidified:
                        continue
                    # Occasional ember spark above lava
                    if above_ok and mat[i - w] == EMPTY and rand_b() < 0.012:
                        self.set_cell(x, y - 1, SPARK if rand_b() < 0.55 else SMOKE)
                    # Viscous flow (slower than water)
                    if rand_b() < 0.55:
                        continue
                    if below_ok:
                        bi = i + w
                        bm = mat[bi]
                        if bm == EMPTY or bm in (OIL, STEAM, SMOKE, FIRE):
                            self._swap(i, bi)
                            continue
                        d = 1 if (rand_b() < 0.5) else -1
                        for s in (d, -d):
                            nx = x + s
                            if 0 <= nx < w and mat[bi + s] == EMPTY:
                                self._swap(i, bi + s)
                                break
                        else:
                            nx = x + d
                            if 0 <= nx < w and mat[row + nx] == EMPTY:
                                self._swap(i, row + nx)
                    continue

                if m == PLANT:
                    # Living flora: drinks nearby water and grows upward/outward!
                    energy = life[i]
                    if energy > 0 and rand_b() < 0.025:
                        # Check for adjacent water to boost growth
                        if any(
                            0 <= x + ox < w and 0 <= y + oy < h and mat[(y + oy) * w + x + ox] == WATER
                            for oy, ox in ((-1, 0), (1, 0), (0, -1), (0, 1))
                        ):
                            energy = min(60, energy + 6)
                        # Count nearby plant neighbors to avoid dense solid blobs
                        pn = 0
                        for oy, ox in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                            ax, ay = x + ox, y + oy
                            if 0 <= ax < w and 0 <= ay < h and mat[ay * w + ax] in (PLANT, WOOD, FLOWER):
                                pn += 1
                        if pn < 3 and y > 4:
                            ox = rng.choice((-1, 0, 0, 1))
                            oy = -1 if rand_b() < 0.72 else 0
                            nx, ny = x + ox, y + oy
                            if 0 <= nx < w and 1 <= ny < h:
                                ni = ny * w + nx
                                if mat[ni] == EMPTY:
                                    if energy <= 4 and rand_b() < 0.25:
                                        self.set_cell(nx, ny, FLOWER)
                                    else:
                                        self.set_cell(nx, ny, PLANT, max(0, energy - rng.randint(2, 5)))
                                    life[i] = max(0, energy - 4)
                    continue

                if m == FIRE or m == SPARK:
                    lf = life[i]
                    if lf <= 1:
                        if m == FIRE and rand_b() < 0.30:
                            mat[i] = SMOKE
                            life[i] = rng.randint(45, 95)
                        else:
                            mat[i] = EMPTY
                            life[i] = 0
                        continue
                    life[i] = lf - (1 if m == FIRE else rng.randint(1, 2))
                    # Spread heat / ignite flammables / boil water / melt ice
                    for oy, ox in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                        ax, ay = x + ox, y + oy
                        if 0 <= ax < w and 0 <= ay < h:
                            ti = ay * w + ax
                            tm = mat[ti]
                            if tm in FLAMMABLE:
                                chance = 0.38 if tm == OIL else (0.14 if tm in (PLANT, FLOWER, SEED) else 0.045)
                                if rand_b() < chance:
                                    self.set_cell(ax, ay, FIRE, rng.randint(28, 56))
                            elif tm == WATER and rand_b() < 0.22:
                                self.set_cell(ax, ay, STEAM)
                                if m == FIRE:
                                    mat[i] = STEAM
                                    break
                            elif tm == ICE and rand_b() < 0.16:
                                mat[ti] = WATER
                                life[ti] = 0
                            elif tm == POWDER:
                                self._explode(ax, ay, 5)
                    # Buoyant rising motion
                    if above_ok and rand_b() < (0.78 if m == FIRE else 0.85):
                        ox = rng.choice((-1, 0, 0, 1))
                        nx = x + ox
                        if 0 <= nx < w:
                            ai = i - w + ox
                            if mat[ai] == EMPTY or mat[ai] == SMOKE:
                                self._swap(i, ai)
                    continue

                if m == SMOKE:
                    lf = life[i]
                    if lf <= 1 or y == 0:
                        mat[i] = EMPTY
                        life[i] = 0
                        continue
                    life[i] = lf - 1
                    if above_ok and rand_b() < 0.65:
                        ox = rng.choice((-1, -1, 0, 1, 1))
                        nx = x + ox
                        if 0 <= nx < w:
                            ai = i - w + ox
                            if mat[ai] == EMPTY:
                                self._swap(i, ai)
                    continue

                if m == STEAM:
                    lf = life[i]
                    if lf <= 1:
                        # Condense back into raindrop near the cool upper sky!
                        if y < h // 3 and rand_b() < 0.68:
                            mat[i] = WATER
                            life[i] = 0
                        else:
                            mat[i] = EMPTY
                            life[i] = 0
                        continue
                    life[i] = lf - 1
                    if y <= 2:
                        # Upper atmosphere condensation — completes the water cycle!
                        if rand_b() < 0.045:
                            mat[i] = WATER
                            life[i] = 0
                            continue
                        ox = rng.choice((-1, 1))
                        nx = x + ox
                        if 0 <= nx < w and mat[row + nx] == EMPTY:
                            self._swap(i, row + nx)
                        continue
                    if above_ok and rand_b() < 0.7:
                        ox = rng.choice((-1, 0, 1))
                        nx = x + ox
                        if 0 <= nx < w and mat[i - w + ox] == EMPTY:
                            self._swap(i, i - w + ox)
                    elif rand_b() < 0.45:
                        ox = rng.choice((-1, 1))
                        nx = x + ox
                        if 0 <= nx < w and mat[row + nx] == EMPTY:
                            self._swap(i, row + nx)
                    continue

        self._update_creatures()
        self.particle_count = count


# ---------------------------------------------------------------------------
# Color Shading & Half-Block Truecolor Renderer
# ---------------------------------------------------------------------------
class TerminalRenderer:
    def __init__(self) -> None:
        self.prev_top: list[int] = []
        self.prev_bot: list[int] = []
        self.prev_w = 0
        self.prev_rows = 0
        self.theme_idx = 0
        self.sky_cache_key: tuple[int, int, int] | None = None
        self.sky_rgb: list[int] = []
        self.stars: list[tuple[int, int, int]] = []  # (idx, base_lum, phase)
        self.prev_hud = ""

    def invalidate(self) -> None:
        self.prev_w = 0
        self.prev_rows = 0
        self.prev_hud = ""

    def _build_sky(self, w: int, h: int) -> None:
        key = (w, h, self.theme_idx)
        if key == self.sky_cache_key:
            return
        self.sky_cache_key = key
        _, zen, mid, hor, star_chance, sun_rgb, _ = SKY_THEMES[self.theme_idx]
        sky = [0] * (w * h)
        stars: list[tuple[int, int, int]] = []
        rng = random.Random(1337 + self.theme_idx * 97 + w * 13)

        sun_x = int(w * 0.74)
        sun_y = int(h * 0.20)
        sun_r = max(3, min(w, h) // 11)
        sun_r2 = sun_r * sun_r

        for y in range(h):
            t = y / max(1, h - 1)
            if t < 0.55:
                base_r, base_g, base_b = lerp_rgb(zen, mid, t / 0.55)
            else:
                base_r, base_g, base_b = lerp_rgb(mid, hor, (t - 0.55) / 0.45)
            row = y * w
            for x in range(w):
                r, g, b = base_r, base_g, base_b
                if sun_rgb is not None:
                    dx = x - sun_x
                    dy = (y - sun_y) * 1.15
                    d2 = dx * dx + dy * dy
                    if d2 <= sun_r2:
                        r, g, b = sun_rgb
                    elif d2 <= sun_r2 * 14:
                        glow = math.exp(-d2 / (sun_r2 * 5.2)) * 0.34
                        r = int(r + (sun_rgb[0] - r) * glow)
                        g = int(g + (sun_rgb[1] - g) * glow)
                        b = int(b + (sun_rgb[2] - b) * glow)
                sky[row + x] = pack_rgb(r, g, b)
                if star_chance > 0.0 and y < int(h * 0.52) and rng.random() < star_chance:
                    stars.append((row + x, rng.randint(140, 245), rng.randrange(256)))

        self.sky_rgb = sky
        self.stars = stars

    def _compute_glow_map(self, world: SandWorld, rows: int) -> tuple[list[int], list[int], list[int]]:
        w, h = world.w, world.h
        mat = world.mat
        n_cells = w * rows
        lr = [0] * n_cells
        lg = [0] * n_cells
        lb = [0] * n_cells
        strength = SKY_THEMES[self.theme_idx][6]
        if strength <= 0:
            return lr, lg, lb

        # Stamp small radial glow around emissive pixels (subsampled for speed)
        s_lava = int(52 * strength)
        s_fire = int(42 * strength)
        s_acid = int(20 * strength)
        s_spark = int(38 * strength)

        for y in range(0, h):
            ry = y >> 1
            row = y * w
            for x in range(w):
                m = mat[row + x]
                if m == LAVA:
                    cr, cg, cb = s_lava, s_lava >> 1, s_lava >> 4
                    rad_x, rad_y = 3, 2
                elif m == FIRE:
                    cr, cg, cb = s_fire, int(s_fire * 0.55), s_fire >> 4
                    rad_x, rad_y = 2, 1
                elif m == SPARK:
                    cr, cg, cb = s_spark, int(s_spark * 0.8), int(s_spark * 0.25)
                    rad_x, rad_y = 2, 1
                elif m == ACID and (x & 1) == 0:
                    cr, cg, cb = s_acid >> 2, s_acid, s_acid >> 3
                    rad_x, rad_y = 2, 1
                else:
                    continue
                y0 = max(0, ry - rad_y)
                y1 = min(rows - 1, ry + rad_y)
                x0 = max(0, x - rad_x)
                x1 = min(w - 1, x + rad_x)
                for gy in range(y0, y1 + 1):
                    dy = abs(gy - ry)
                    gr = gy * w
                    for gx in range(x0, x1 + 1):
                        dx = abs(gx - x)
                        fall = 1.0 / (1.0 + dx * 0.75 + dy * 1.1)
                        ci = gr + gx
                        nv = lr[ci] + int(cr * fall)
                        lr[ci] = nv if nv < 110 else 110
                        nv = lg[ci] + int(cg * fall)
                        lg[ci] = nv if nv < 90 else 90
                        nv = lb[ci] + int(cb * fall)
                        lb[ci] = nv if nv < 80 else 80

        # Bioluminescent firefly halos (warm golden-lime glow at dusk/night)
        if world.fireflies and self.theme_idx != 1:
            ff_amp = 42.0 * min(1.3, strength)
            for ff in world.fireflies:
                pulse = 0.5 + 0.5 * math.sin(ff.phase)
                if pulse < 0.25:
                    continue
                gx0 = max(0, min(w - 1, int(ff.x)))
                gy0 = max(0, min(rows - 1, int(ff.y) >> 1))
                gr_val = int(ff_amp * pulse * 0.72)
                gg_val = int(ff_amp * pulse)
                gb_val = int(ff_amp * pulse * 0.22)
                for gy in range(max(0, gy0 - 1), min(rows, gy0 + 2)):
                    gr_row = gy * w
                    for gx in range(max(0, gx0 - 1), min(w, gx0 + 2)):
                        f = 1.0 if (gx == gx0 and gy == gy0) else 0.42
                        ci = gr_row + gx
                        nv = lr[ci] + int(gr_val * f)
                        lr[ci] = nv if nv < 115 else 115
                        nv = lg[ci] + int(gg_val * f)
                        lg[ci] = nv if nv < 105 else 105
                        nv = lb[ci] + int(gb_val * f)
                        lb[ci] = nv if nv < 80 else 80
        return lr, lg, lb

    def _overlay_atmosphere_and_wildlife(self, world: SandWorld, pixels: list[int], t: int) -> None:
        w, h = world.w, world.h
        mat = world.mat

        # Soft drifting clouds (only over EMPTY sky pixels)
        if world.clouds:
            if world.weather == 2:
                cloud_rgb = (56, 62, 84)
            elif world.weather == 1:
                cloud_rgb = (92, 102, 126) if self.theme_idx != 1 else (152, 168, 192)
            elif self.theme_idx == 1:
                cloud_rgb = (232, 240, 250)
            elif self.theme_idx == 2:
                cloud_rgb = (212, 134, 124)
            else:
                cloud_rgb = (92, 86, 122)

            for c in world.clouds:
                rx = max(2.0, c.w * 0.5)
                ry = max(1.5, c.h * 0.55)
                cy = c.y + ry
                y0 = max(0, int(c.y))
                y1 = min(h - 1, int(c.y + c.h + 1))
                x0 = max(0, int(c.x - rx - 1))
                x1 = min(w - 1, int(c.x + rx + 1))
                for y in range(y0, y1 + 1):
                    dy = (y - cy) / ry
                    row = y * w
                    for x in range(x0, x1 + 1):
                        idx = row + x
                        if mat[idx] != EMPTY:
                            continue
                        dx = (x - c.x) / rx
                        # Soft puffy silhouette using two harmonic lobes
                        lobe = 0.25 * math.sin(dx * 3.1 + c.seed) + 0.14 * math.cos(dx * 5.2 - c.seed)
                        d2 = dx * dx + dy * dy
                        if d2 <= 0.92 + lobe:
                            alpha = max(0.0, min(0.72, (1.0 - d2 * 0.62) * (0.78 if world.weather >= 1 else 0.52)))
                            bg = pixels[idx]
                            br, bgg, bb = (bg >> 16) & 255, (bg >> 8) & 255, bg & 255
                            shade = 1.0 - max(0.0, dy) * 0.22
                            cr, cg, cb = cloud_rgb[0] * shade, cloud_rgb[1] * shade, cloud_rgb[2] * shade
                            pixels[idx] = pack_rgb(
                                int(br + (cr - br) * alpha),
                                int(bgg + (cg - bgg) * alpha),
                                int(bb + (cb - bb) * alpha),
                            )

        # Fish (drawn inside water pixels)
        for f in world.fish:
            ix, iy = int(round(f.x)), int(round(f.y))
            if 0 <= ix < w and 0 <= iy < h and mat[iy * w + ix] == WATER:
                pixels[iy * w + ix] = f.color
                tail_dir = -1 if f.vx >= 0 else 1
                tx = ix + tail_dir
                ty = iy + (1 if math.sin(f.phase) > 0.65 else 0)
                if 0 <= tx < w and 0 <= ty < h and mat[ty * w + tx] == WATER:
                    pixels[ty * w + tx] = f.fin_color

        # Ants (tiny crimson-amber specks on terrain surfaces, carrying bright green seed)
        for a in world.ants:
            if 0 <= a.x < w and 0 <= a.y < h and mat[a.y * w + a.x] == EMPTY:
                pixels[a.y * w + a.x] = 0xB84A39
                if a.carrying_seed and a.y > 0 and mat[(a.y - 1) * w + a.x] == EMPTY:
                    pixels[(a.y - 1) * w + a.x] = 0x8CE864

        # Fireflies (bioluminescent drifting dots at dusk/sunset/midnight)
        if world.fireflies and self.theme_idx != 1:
            for ff in world.fireflies:
                ix, iy = int(round(ff.x)), int(round(ff.y))
                if 0 <= ix < w and 0 <= iy < h and mat[iy * w + ix] in (EMPTY, PLANT):
                    pulse = 0.5 + 0.5 * math.sin(ff.phase)
                    if pulse > 0.25:
                        lum = int(165 + 90 * pulse)
                        pixels[iy * w + ix] = pack_rgb(lum, min(255, lum + 15), int(70 + 80 * pulse))

        # Birds (flapping V-wing silhouettes in sky or perched dots on trees)
        for b in world.birds:
            ix, iy = int(round(b.x)), int(round(b.y))
            if not (0 <= ix < w and 0 <= iy < h):
                continue
            if mat[iy * w + ix] == EMPTY:
                pixels[iy * w + ix] = b.color
            if b.perch_timer == 0:
                flap = -1 if math.sin(b.wing_phase) > 0.15 else (1 if math.sin(b.wing_phase) < -0.55 else 0)
                for ox in (-1, 1):
                    wx, wy = ix + ox, iy + flap
                    if 0 <= wx < w and 0 <= wy < h and mat[wy * w + wx] == EMPTY:
                        pixels[wy * w + wx] = b.color

    def _pixel_color(self, world: SandWorld, x: int, y: int, i: int, t: int) -> int:
        m = world.mat[i]
        if m == EMPTY:
            return self.sky_rgb[i]
        v = world.var[i]
        lf = world.life[i]
        w = world.w

        if m == SAND:
            sh = (v & 31) - 15
            return pack_rgb(224 + sh, 190 + sh, 108 + (sh >> 1))
        if m == WATER:
            # Sparkling raindrop glint when falling freely in air
            above_air = y > 0 and world.mat[i - w] in (EMPTY, STEAM, SMOKE)
            below_air = y + 1 < world.h and world.mat[i + w] == EMPTY
            if above_air and below_air:
                return pack_rgb(168, 226, 255)
            # Specular foam highlight when open sky sits above water
            shimmer = int(math.sin(t * 0.16 + x * 0.45 + v * 0.1) * 14)
            if above_air:
                return pack_rgb(122 + shimmer, 212 + shimmer, 248)
            depth = 0
            if y >= 2 and world.mat[i - w] == WATER and world.mat[i - 2 * w] == WATER:
                depth = 18
            return pack_rgb(30 + (shimmer >> 1), 118 - depth + shimmer, 198 - (depth >> 1))
        if m == STONE:
            band = ((y + (v >> 5)) % 5) * 3
            sh = (v & 31) - 14
            return pack_rgb(104 + sh + band, 109 + sh + band, 120 + sh + band)
        if m == WOOD:
            grain = ((x + (v >> 4)) % 3) * 10
            sh = (v & 15) - 7
            return pack_rgb(138 - grain + sh, 88 - (grain >> 1) + sh, 50 + sh)
        if m == OBSIDIAN:
            sh = v & 15
            return pack_rgb(34 + sh, 28 + sh, 46 + (sh << 1))
        if m == OIL:
            sheen = ((x + y + t // 4) & 7) == 0
            return pack_rgb(66, 56, 74) if sheen else pack_rgb(44 + (v & 7), 38 + (v & 7), 34)
        if m == ACID:
            pulse = ((t + v) & 15)
            return pack_rgb(90 + (pulse << 1), 232 + (pulse & 15), 48 + (pulse << 1))
        if m == POWDER:
            sh = (v & 15) - 7
            return pack_rgb(76 + sh, 72 + sh, 80 + sh)
        if m == PLANT:
            sh = (v & 31) - 12
            return pack_rgb(56 + (sh >> 1), 168 + sh, 66 + (sh >> 1))
        if m == SEED:
            return pack_rgb(154, 196, 86)
        if m == FLOWER:
            return FLOWER_COLORS[lf % len(FLOWER_COLORS)]
        if m == ICE:
            sh = (v & 15)
            return pack_rgb(162 + sh, 224 + (sh >> 1), 252)
        if m == GLASS:
            sheen = ((x - y) % 9 == 0)
            return pack_rgb(220, 248, 255) if sheen else pack_rgb(148, 206, 220)
        if m == LAVA:
            wave = int(math.sin(t * 0.22 + v * 0.2 + x * 0.3) * 32)
            core = (v & 7) > 4
            if core:
                return pack_rgb(255, 202 + (wave >> 1), 62)
            return pack_rgb(255, 86 + wave, 18)
        if m == FIRE:
            ratio = lf / 48.0
            if ratio > 0.72:
                return pack_rgb(255, 246, 178)
            if ratio > 0.42:
                return pack_rgb(255, 168 + (v & 31), 36)
            return pack_rgb(224 + (v & 31), 66, 20)
        if m == SPARK:
            return pack_rgb(255, 245, 150) if (t & 1) == 0 else pack_rgb(255, 180, 60)
        if m == SMOKE:
            base = 56 + (v & 15) + min(40, lf // 3)
            return pack_rgb(base, base, base + 6)
        if m == STEAM:
            base = 178 + (v & 31)
            return pack_rgb(base, base + 6, min(255, base + 14))
        if m == ASH:
            sh = (v & 15)
            return pack_rgb(112 + sh, 108 + sh, 104 + sh)
        return 0xFF00FF

    def _apply_glow(self, rgb: int, gr: int, gg: int, gb: int) -> int:
        if gr == 0 and gg == 0 and gb == 0:
            return rgb
        return pack_rgb(((rgb >> 16) & 255) + gr, ((rgb >> 8) & 255) + gg, (rgb & 255) + gb)

    def render_frame(
        self,
        world: SandWorld,
        *,
        full_redraw: bool = False,
        cursor: tuple[int, int] | None = None,
        show_cursor: bool = False,
        brush_radius: int = 2,
        brush_rgb: int = 0xE5C168,
        hud_line: str = "",
        help_overlay: bool = False,
    ) -> str:
        w = world.w
        h = world.h
        rows = h // 2
        self._build_sky(w, h)

        # Twinkling stars overlay on sky pixels
        t = world.tick
        pixels = [0] * (w * h)
        for y in range(h):
            row = y * w
            for x in range(w):
                i = row + x
                pixels[i] = self._pixel_color(world, x, y, i, t)

        if self.stars:
            for idx, lum, phase in self.stars:
                if world.mat[idx] == EMPTY:
                    tw = lum + int(math.sin(t * 0.14 + phase) * 45)
                    tw = max(90, min(255, tw))
                    pixels[idx] = pack_rgb(tw, tw, min(255, tw + 18))

        # Atmosphere (drifting clouds) & living wildlife (fish, ants, fireflies, birds)
        self._overlay_atmosphere_and_wildlife(world, pixels, t)

        # Lightning bolts & sky flash
        if world.flash_frames > 0:
            boost = 28 * world.flash_frames
            for idx in range(w * h):
                if world.mat[idx] == EMPTY:
                    c = pixels[idx]
                    pixels[idx] = pack_rgb(((c >> 16) & 255) + boost, ((c >> 8) & 255) + boost, (c & 255) + boost + 18)

        for bolt in world.bolts:
            bolt_col = 0xF4FAFF if bolt.ttl >= 3 else 0x8CE2FF
            glow_col = 0x62B6FF
            pts = bolt.points
            for k in range(len(pts) - 1):
                x0, y0 = pts[k]
                x1, y1 = pts[k + 1]
                steps = max(abs(x1 - x0), abs(y1 - y0), 1)
                for s in range(steps + 1):
                    px = int(round(x0 + (x1 - x0) * s / steps))
                    py = int(round(y0 + (y1 - y0) * s / steps))
                    if 0 <= px < w and 0 <= py < h:
                        pixels[py * w + px] = bolt_col
                        if px + 1 < w:
                            pixels[py * w + px + 1] = glow_col

        # Soft additive glow around lava / fire / spark / acid
        lr, lg, lb = self._compute_glow_map(world, rows)

        # Draw subtle brush reticle when active (keyboard mode or mouse hover)
        if show_cursor and cursor is not None:
            cx, cy = cursor
            r2_hi = (brush_radius + 0.5) ** 2
            r2_lo = max(0, brush_radius - 0.5) ** 2
            for dy in range(-brush_radius - 1, brush_radius + 2):
                py = cy + dy
                if not (0 <= py < h):
                    continue
                for dx in range(-brush_radius - 1, brush_radius + 2):
                    px = cx + dx
                    if not (0 <= px < w):
                        continue
                    d2 = dx * dx + dy * dy
                    if (dx == 0 and dy == 0) or (r2_lo <= d2 <= r2_hi):
                        pixels[py * w + px] = brush_rgb if ((t >> 2) & 1) == 0 else 0xFFFFFF

        # Reset diff buffer on resize or explicit redraw
        need_full = full_redraw or w != self.prev_w or rows != self.prev_rows
        if need_full:
            self.prev_w = w
            self.prev_rows = rows
            self.prev_top = [-1] * (w * rows)
            self.prev_bot = [-1] * (w * rows)
            self.prev_hud = ""

        out: list[str] = ["\x1b[?2026h"]
        cur_fg = -2
        cur_bg = -2
        prev_top = self.prev_top
        prev_bot = self.prev_bot

        for ry in range(rows):
            top_row = (ry * 2) * w
            bot_row = top_row + w
            cell_row = ry * w
            last_x = -2
            for x in range(w):
                ci = cell_row + x
                gr, gg, gb = lr[ci], lg[ci], lb[ci]
                top_c = self._apply_glow(pixels[top_row + x], gr, gg, gb)
                bot_c = self._apply_glow(pixels[bot_row + x], gr, gg, gb)
                if not need_full and top_c == prev_top[ci] and bot_c == prev_bot[ci]:
                    continue
                prev_top[ci] = top_c
                prev_bot[ci] = bot_c
                if x != last_x + 1:
                    out.append(f"\x1b[{ry + 1};{x + 1}H")
                if top_c != cur_fg:
                    out.append(f"\x1b[38;2;{(top_c >> 16) & 255};{(top_c >> 8) & 255};{top_c & 255}m")
                    cur_fg = top_c
                if bot_c != cur_bg:
                    out.append(f"\x1b[48;2;{(bot_c >> 16) & 255};{(bot_c >> 8) & 255};{bot_c & 255}m")
                    cur_bg = bot_c
                out.append("▀")
                last_x = x

        if help_overlay:
            out.append(self._render_help_overlay(w, rows))

        if hud_line and (need_full or hud_line != self.prev_hud):
            self.prev_hud = hud_line
            out.append(f"\x1b[{rows + 1};1H\x1b[0m\x1b[48;2;18;20;28m{hud_line}\x1b[K\x1b[0m")

        out.append("\x1b[0m\x1b[?2026l")
        return "".join(out)

    def _render_help_overlay(self, w: int, rows: int) -> str:
        lines = (
            " SANDFALL — Controls ",
            " Mouse: Left drag paint | Right drag erase | Wheel brush | Click HUD swatch ",
            " Keys:  1-0, i Ice, g Glass, x Erase | Tab/Shift+Tab cycle element          ",
            "        WASD/Arrows move cursor | Space paint | [ / ] brush size            ",
            "        R Weather (Clear/Rain/Storm) | L Lightning | N Preset | T Sky theme ",
            "        K Save scene | O Load scene | P Pause | . Step | C Clear | Q Quit   ",
        )
        box_w = max(len(s) for s in lines)
        start_col = max(1, (w - box_w) // 2)
        start_row = max(2, (rows - len(lines)) // 2)
        parts: list[str] = ["\x1b[48;2;20;24;38m\x1b[38;2;230;235;248m"]
        for i, line in enumerate(lines):
            parts.append(f"\x1b[{start_row + i};{start_col}H{line.ljust(box_w)[:w - start_col + 1]}")
        return "".join(parts)

    def render_plain_snapshot(self, world: SandWorld) -> str:
        """Non-interactive ANSI snapshot suitable for printing to stdout directly."""
        w, h = world.w, world.h
        rows = h // 2
        self._build_sky(w, h)
        t = world.tick
        pixels = [self._pixel_color(world, x, y, y * w + x, t) for y in range(h) for x in range(w)]
        for idx, lum, phase in self.stars:
            if world.mat[idx] == EMPTY:
                tw = max(100, min(255, lum + int(math.sin(t * 0.14 + phase) * 40)))
                pixels[idx] = pack_rgb(tw, tw, min(255, tw + 18))
        self._overlay_atmosphere_and_wildlife(world, pixels, t)
        lr, lg, lb = self._compute_glow_map(world, rows)
        lines: list[str] = []
        for ry in range(rows):
            parts: list[str] = []
            prev_fg = prev_bg = -1
            for x in range(w):
                ci = ry * w + x
                top_c = self._apply_glow(pixels[(ry * 2) * w + x], lr[ci], lg[ci], lb[ci])
                bot_c = self._apply_glow(pixels[(ry * 2 + 1) * w + x], lr[ci], lg[ci], lb[ci])
                if top_c != prev_fg:
                    parts.append(f"\x1b[38;2;{(top_c >> 16) & 255};{(top_c >> 8) & 255};{top_c & 255}m")
                    prev_fg = top_c
                if bot_c != prev_bg:
                    parts.append(f"\x1b[48;2;{(bot_c >> 16) & 255};{(bot_c >> 8) & 255};{bot_c & 255}m")
                    prev_bg = bot_c
                parts.append("▀")
            parts.append("\x1b[0m")
            lines.append("".join(parts))
        return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# HUD & Input Parsing
# ---------------------------------------------------------------------------
def build_hud(
    term_w: int,
    brush_idx: int,
    brush_radius: int,
    preset_idx: int,
    theme_idx: int,
    weather_idx: int,
    paused: bool,
    fps: float,
    particles: int,
    toast: str = "",
) -> tuple[str, list[tuple[int, int, int]]]:
    """Return (ansi_hud_line, clickable_spans[(x0, x1, brush_idx), ...])."""
    spans: list[tuple[int, int, int]] = []
    segs: list[str] = []
    col = 1

    # Compact swatch bar
    for idx, (mat_id, key, name, rgb) in enumerate(BRUSH_PALETTE):
        r, g, b = (rgb >> 16) & 255, (rgb >> 8) & 255, rgb & 255
        selected = idx == brush_idx
        label = f"{key}:{name}" if term_w >= 132 else f"{key}"
        text = f" {label} " if selected else f"{label} "
        if col + len(text) + 2 > term_w - 28 and term_w >= 64:
            break
        if selected:
            segs.append(f"\x1b[48;2;{r};{g};{b}m\x1b[38;2;15;17;22m\x1b[1m{text}\x1b[0m\x1b[48;2;18;20;28m")
        else:
            segs.append(f"\x1b[38;2;{r};{g};{b}m●\x1b[38;2;200;206;220m{text}")
        width_added = len(text) + (0 if selected else 1)
        spans.append((col, col + width_added - 1, idx))
        col += width_added

    if toast:
        right = f" [{toast}]"
        avail = term_w - col + 1
        if avail > 4:
            pad = max(1, avail - len(right))
            if len(right) > avail:
                right = right[-avail:]
                pad = 0
            segs.append(" " * pad + f"\x1b[38;2;255;214;112m\x1b[1m{right}\x1b[0m\x1b[48;2;18;20;28m")
        return "".join(segs), spans

    state = "PAUSE" if paused else f"{fps:4.1f}fps"
    wx = WEATHER_NAMES[weather_idx]
    right = f" r:{brush_radius} | {PRESET_NAMES[preset_idx][:10]} | {SKY_THEMES[theme_idx][0][:5]} | {wx} | {particles:4d}p | {state} | H:help Q:quit"
    avail = term_w - col + 1
    if avail > 6:
        pad = max(1, avail - len(right))
        if len(right) > avail:
            right = right[-avail:]
            pad = 0
        segs.append(" " * pad + f"\x1b[38;2;150;160;180m{right}")
    return "".join(segs), spans


def parse_events(buf: bytearray) -> tuple[list[tuple], bytearray]:
    """Parse raw stdin bytes into structured key/mouse events."""
    events: list[tuple] = []
    i = 0
    n = len(buf)
    while i < n:
        ch = buf[i]
        if ch == 0x1B:  # ESC
            if i + 1 >= n:
                # Lone ESC -> quit event (caller waits briefly for multi-byte sequences)
                events.append(("key", "ESC"))
                i += 1
                continue
            nxt = buf[i + 1]
            if nxt == ord("["):
                # CSI sequence
                if i + 2 >= n:
                    break  # incomplete
                c2 = buf[i + 2]
                if c2 == ord("<"):
                    # SGR mouse event: \x1b[<b;x;yM or m
                    end = i + 3
                    while end < n and buf[end] not in (ord("M"), ord("m")):
                        end += 1
                    if end >= n:
                        break  # incomplete
                    body = buf[i + 3:end].decode("ascii", errors="ignore")
                    kind = "press" if buf[end] == ord("M") else "release"
                    parts = body.split(";")
                    if len(parts) == 3:
                        try:
                            b, mx, my = int(parts[0]), int(parts[1]), int(parts[2])
                            events.append(("mouse", b, mx, my, kind))
                        except ValueError:
                            pass
                    i = end + 1
                    continue
                if c2 == ord("A"):
                    events.append(("key", "UP"))
                    i += 3
                    continue
                if c2 == ord("B"):
                    events.append(("key", "DOWN"))
                    i += 3
                    continue
                if c2 == ord("C"):
                    events.append(("key", "RIGHT"))
                    i += 3
                    continue
                if c2 == ord("D"):
                    events.append(("key", "LEFT"))
                    i += 3
                    continue
                if c2 == ord("Z"):
                    events.append(("key", "SHIFT_TAB"))
                    i += 3
                    continue
                # Skip any other CSI sequence
                end = i + 2
                while end < n and not (0x40 <= buf[end] <= 0x7E):
                    end += 1
                if end >= n:
                    break
                i = end + 1
                continue
            # Unknown escape pair -> emit ESC and continue
            events.append(("key", "ESC"))
            i += 1
            continue
        if ch in (3,):  # Ctrl-C
            events.append(("key", "CTRL_C"))
            i += 1
        elif ch in (9,):
            events.append(("key", "TAB"))
            i += 1
        elif ch in (10, 13):
            events.append(("key", "ENTER"))
            i += 1
        elif 32 <= ch < 127:
            events.append(("key", chr(ch)))
            i += 1
        else:
            i += 1
    return events, buf[i:]


# ---------------------------------------------------------------------------
# Main Interactive Loop
# ---------------------------------------------------------------------------
def run_interactive(args: argparse.Namespace) -> int:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("sandfall requires an interactive TTY. Try --snapshot 40 for a preview.", file=sys.stderr)
        return 1

    term_size = shutil.get_terminal_size((100, 32))
    term_w = max(40, term_size.columns)
    term_h = max(12, term_size.lines)
    sim_rows = term_h - 1
    world = SandWorld(term_w, sim_rows * 2)
    world.weather = args.weather % len(WEATHER_NAMES)
    world.load_preset(args.preset - 1)

    renderer = TerminalRenderer()
    renderer.theme_idx = args.theme % len(SKY_THEMES)

    brush_idx = 0
    brush_radius = 2
    paused = False
    help_overlay = False
    toast = ""
    toast_until = 0.0

    def show_toast(msg: str, seconds: float = 1.8) -> None:
        nonlocal toast, toast_until
        toast = msg
        toast_until = time.monotonic() + seconds
    cursor_x, cursor_y = world.w // 2, world.h // 3
    show_cursor = False
    mouse_down_btn: int | None = None
    last_mouse_px: tuple[int, int] | None = None
    hud_spans: list[tuple[int, int, int]] = []

    resized = False

    def on_winch(_sig: int, _frame: object) -> None:
        nonlocal resized
        resized = True

    running = True

    def on_term(_sig: int, _frame: object) -> None:
        nonlocal running
        running = False

    old_winch = signal.signal(signal.SIGWINCH, on_winch)
    old_sigterm = signal.signal(signal.SIGTERM, on_term)
    fd = sys.stdin.fileno()
    old_termios = termios.tcgetattr(fd)

    # Enter alt screen, hide cursor, enable SGR mouse click/drag reporting
    sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[2J\x1b[?1000h\x1b[?1002h\x1b[?1006h")
    sys.stdout.flush()

    target_dt = 1.0 / max(10.0, min(60.0, float(args.fps)))
    fps_smooth = float(args.fps)
    full_redraw = True
    pending = bytearray()
    last_frame = time.monotonic()

    try:
        tty.setraw(fd)
        while running:
            frame_start = time.monotonic()

            if resized:
                resized = False
                sz = shutil.get_terminal_size((100, 32))
                term_w = max(40, sz.columns)
                term_h = max(12, sz.lines)
                sim_rows = term_h - 1
                world.resize(term_w, sim_rows * 2)
                cursor_x = min(cursor_x, world.w - 1)
                cursor_y = min(cursor_y, world.h - 1)
                sys.stdout.write("\x1b[2J")
                full_redraw = True

            # Non-blocking read of all available input bytes
            while True:
                rlist, _, _ = select.select([fd], [], [], 0.0)
                if not rlist:
                    break
                chunk = os.read(fd, 4096)
                if not chunk:
                    running = False
                    break
                pending.extend(chunk)

            if pending:
                # If a bare ESC just arrived, wait up to 15ms to distinguish arrow/mouse seq from Esc press
                if len(pending) == 1 and pending[0] == 0x1B:
                    rlist, _, _ = select.select([fd], [], [], 0.015)
                    if rlist:
                        pending.extend(os.read(fd, 4096))
                events, pending = parse_events(pending)
                for ev in events:
                    if ev[0] == "key":
                        k = ev[1]
                        kl = k.lower()
                        if kl in ("q",) or k in ("CTRL_C", "ESC"):
                            running = False
                            break
                        elif k in KEY_TO_BRUSH:
                            brush_idx = KEY_TO_BRUSH[k]
                        elif kl in KEY_TO_BRUSH:
                            brush_idx = KEY_TO_BRUSH[kl]
                        elif k == "TAB":
                            brush_idx = (brush_idx + 1) % len(BRUSH_PALETTE)
                        elif k == "SHIFT_TAB":
                            brush_idx = (brush_idx - 1) % len(BRUSH_PALETTE)
                        elif k in ("[", "-"):
                            brush_radius = max(1, brush_radius - 1)
                        elif k in ("]", "=", "+"):
                            brush_radius = min(8, brush_radius + 1)
                        elif kl == "p":
                            paused = not paused
                        elif k == ".":
                            world.step()
                        elif kl == "c":
                            world.clear()
                        elif kl == "n":
                            world.load_preset(world.preset_idx + 1)
                            show_toast(f"Preset: {PRESET_NAMES[world.preset_idx]}")
                            full_redraw = True
                        elif kl == "t":
                            renderer.theme_idx = (renderer.theme_idx + 1) % len(SKY_THEMES)
                            show_toast(f"Sky: {SKY_THEMES[renderer.theme_idx][0]}")
                            full_redraw = True
                        elif kl == "r":
                            world.weather = (world.weather + 1) % len(WEATHER_NAMES)
                            show_toast(f"Weather: {WEATHER_NAMES[world.weather]}")
                        elif kl == "k":
                            try:
                                world.save_to_file(renderer.theme_idx)
                                show_toast("Saved scene")
                            except OSError as exc:
                                show_toast(f"Save err: {exc.strerror or exc}")
                        elif kl == "o":
                            if not os.path.exists(SAVE_PATH):
                                show_toast("No saved scene yet")
                            else:
                                try:
                                    renderer.theme_idx = world.load_from_file()
                                    show_toast("Loaded scene")
                                    full_redraw = True
                                except (OSError, ValueError, KeyError, json.JSONDecodeError):
                                    show_toast("Failed to load scene")
                        elif kl == "l":
                            world.strike_lightning(cursor_x if show_cursor else None)
                        elif kl == "h":
                            help_overlay = not help_overlay
                            full_redraw = True
                        elif k == "LEFT" or kl == "a":
                            show_cursor = True
                            cursor_x = max(0, cursor_x - 2)
                        elif k == "RIGHT" or kl == "d":
                            show_cursor = True
                            cursor_x = min(world.w - 1, cursor_x + 2)
                        elif k == "UP" or kl == "w":
                            show_cursor = True
                            cursor_y = max(0, cursor_y - 2)
                        elif k == "DOWN" or kl == "s":
                            show_cursor = True
                            cursor_y = min(world.h - 1, cursor_y + 2)
                        elif k == " " or k == "ENTER":
                            show_cursor = True
                            world.paint_circle(cursor_x, cursor_y, brush_radius, BRUSH_PALETTE[brush_idx][0])
                        elif kl == "e":
                            show_cursor = True
                            world.paint_circle(cursor_x, cursor_y, brush_radius + 1, EMPTY)
                    elif ev[0] == "mouse":
                        _, b, mx, my, kind = ev
                        # Scroll wheel changes brush size
                        if b == 64:
                            brush_radius = min(8, brush_radius + 1)
                            continue
                        if b == 65:
                            brush_radius = max(1, brush_radius - 1)
                            continue
                        base_btn = b & 3
                        is_motion = (b & 32) != 0
                        # Clicking on bottom HUD selects a brush swatch
                        if my == term_h and kind == "press" and not is_motion and base_btn == 0:
                            for x0, x1, bidx in hud_spans:
                                if x0 <= mx <= x1:
                                    brush_idx = bidx
                                    break
                            continue
                        px = max(0, min(world.w - 1, mx - 1))
                        py = max(0, min(world.h - 1, (my - 1) * 2))
                        cursor_x, cursor_y = px, py
                        show_cursor = False
                        if kind == "release":
                            mouse_down_btn = None
                            last_mouse_px = None
                        elif not is_motion:
                            mouse_down_btn = base_btn
                            mat_to_paint = EMPTY if base_btn == 2 else BRUSH_PALETTE[brush_idx][0]
                            rad = brush_radius + (1 if base_btn == 2 else 0)
                            world.paint_circle(px, py, rad, mat_to_paint)
                            world.startle(px, py, 10.0)
                            last_mouse_px = (px, py)
                        elif mouse_down_btn is not None:
                            mat_to_paint = EMPTY if mouse_down_btn == 2 else BRUSH_PALETTE[brush_idx][0]
                            rad = brush_radius + (1 if mouse_down_btn == 2 else 0)
                            lx, ly = last_mouse_px if last_mouse_px is not None else (px, py)
                            world.paint_line(lx, ly, px, py, rad, mat_to_paint)
                            world.startle(px, py, 9.0)
                            last_mouse_px = (px, py)

            if not running:
                break

            if not paused:
                world.step()

            active_toast = toast if time.monotonic() < toast_until else ""
            hud_line, hud_spans = build_hud(
                term_w,
                brush_idx,
                brush_radius,
                world.preset_idx,
                renderer.theme_idx,
                world.weather,
                paused,
                fps_smooth,
                world.particle_count,
                toast=active_toast,
            )
            frame = renderer.render_frame(
                world,
                full_redraw=full_redraw,
                cursor=(cursor_x, cursor_y),
                show_cursor=show_cursor,
                brush_radius=brush_radius,
                brush_rgb=BRUSH_PALETTE[brush_idx][3],
                hud_line=hud_line,
                help_overlay=help_overlay,
            )
            full_redraw = False
            sys.stdout.write(frame)
            sys.stdout.flush()

            now = time.monotonic()
            dt = now - last_frame
            last_frame = now
            if dt > 0:
                fps_smooth = fps_smooth * 0.85 + (1.0 / dt) * 0.15

            elapsed = now - frame_start
            sleep_for = target_dt - elapsed
            if sleep_for > 0:
                time.sleep(sleep_for)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_termios)
        sys.stdout.write("\x1b[?1006l\x1b[?1002l\x1b[?1000l\x1b[0m\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()
        signal.signal(signal.SIGWINCH, old_winch)
        signal.signal(signal.SIGTERM, old_sigterm)

    return 0


def run_benchmark(width: int, height: int, ticks: int) -> int:
    world = SandWorld(width, height, seed=42)
    world.load_preset(0)
    renderer = TerminalRenderer()
    t0 = time.perf_counter()
    for _ in range(ticks):
        world.step()
    t1 = time.perf_counter()
    frames = 10
    r0 = time.perf_counter()
    for k in range(frames):
        world.step()
        renderer.render_frame(world, full_redraw=(k == 0))
    r1 = time.perf_counter()
    step_ms = (t1 - t0) * 1000.0 / ticks
    rend_ms = (r1 - r0) * 1000.0 / frames
    print(f"Grid: {width}x{height} ({width * height} pixels, {world.particle_count} active)")
    print(f"Physics: {step_ms:.2f} ms/tick | Step+Render: {rend_ms:.2f} ms/frame")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="SANDFALL — 24-bit truecolor falling-sand & living ecosystem terrarium."
    )
    parser.add_argument("--preset", type=int, default=1, choices=(1, 2, 3, 4),
                        help="Starting diorama: 1=Volcanic Oasis, 2=Acid Cavern, 3=Hourglass, 4=Empty")
    parser.add_argument("--theme", type=int, default=0, choices=(0, 1, 2, 3),
                        help="Sky theme: 0=Twilight, 1=Daylight, 2=Sunset, 3=Midnight")
    parser.add_argument("--weather", type=int, default=0, choices=(0, 1, 2),
                        help="Starting weather: 0=Clear, 1=Rain, 2=Storm")
    parser.add_argument("--fps", type=int, default=30, help="Target frame rate (10-60)")
    parser.add_argument("--snapshot", type=int, metavar="TICKS",
                        help="Run TICKS headless and print a truecolor ANSI snapshot to stdout")
    parser.add_argument("--width", type=int, default=96, help="Width for --snapshot/--bench")
    parser.add_argument("--height", type=int, default=56, help="Pixel height (even) for --snapshot/--bench")
    parser.add_argument("--bench", action="store_true", help="Run a headless performance benchmark")
    args = parser.parse_args()

    if args.bench:
        return run_benchmark(args.width, max(16, args.height & ~1), 120)

    if args.snapshot is not None:
        world = SandWorld(args.width, max(16, args.height & ~1), seed=7)
        world.weather = args.weather % len(WEATHER_NAMES)
        world.load_preset(args.preset - 1)
        for _ in range(max(0, args.snapshot)):
            world.step()
        renderer = TerminalRenderer()
        renderer.theme_idx = args.theme % len(SKY_THEMES)
        sys.stdout.write(renderer.render_plain_snapshot(world))
        return 0

    return run_interactive(args)


if __name__ == "__main__":
    raise SystemExit(main())
