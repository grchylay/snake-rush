"""
Snake Rush — A fast-paced Snake game where speed ramps up with every meal!
Arrow keys or WASD to move.  SPACE to restart.  ESC to quit.
"""

import pygame
import random
import sys
import math
import struct
import io
import wave
from enum import Enum


# ── Constants ──────────────────────────────────────────────
CELL_SIZE = 25
GRID_W = 30
GRID_H = 20
WIDTH = CELL_SIZE * GRID_W
HEIGHT = CELL_SIZE * GRID_H + 70
BASE_FPS = 60
SAMPLE_RATE = 22050

# Colours
BG        = (18, 18, 28)
GRID_LINE = (28, 28, 42)
HEAD      = (80, 220, 100)
BODY      = (50, 170, 60)
FOOD      = (255, 70, 80)
TEXT      = (230, 230, 230)
ACCENT    = (255, 200, 50)
HUD_BG    = (12, 12, 22)
WHITE     = (255, 255, 255)
RUSH_COL  = (255, 140, 30)
FIRE_COL  = (255, 60, 60)


class Dir(Enum):
    UP    = (0, -1)
    DOWN  = (0, 1)
    LEFT  = (-1, 0)
    RIGHT = (1, 0)


# ── Procedural audio helpers ───────────────────────────────

def _make_sound(samples: list[float], volume: float = 0.3) -> pygame.mixer.Sound:
    """Turn a list of float samples (-1…1) into a pygame Sound (16-bit mono WAV)."""
    buf = io.BytesIO()
    with wave.open(buf, "w") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        for s in samples:
            val = int(max(-32767, min(32767, s * volume * 32767)))
            wf.writeframesraw(struct.pack("<h", val))
    buf.seek(0)
    return pygame.mixer.Sound(file=buf)


def _tone(freq: float, duration: float, vol: float = 0.3, duty: float = 0.5) -> list[float]:
    """Generate a chiptune-style tone (square-ish wave)."""
    n = int(SAMPLE_RATE * duration)
    out = []
    for i in range(n):
        t = i / SAMPLE_RATE
        phase = (t * freq) % 1.0
        # Blend saw + pulse for a chiptune feel
        saw = 2 * phase - 1
        pulse = 1.0 if phase < duty else -1.0
        out.append(saw * 0.35 + pulse * 0.65)
    # Quick fade-out to avoid clicks
    fade = min(n, 200)
    for i in range(fade):
        out[-fade + i] *= 1.0 - (i / fade)
    return out


def _concat(*chunks: list[float]) -> list[float]:
    """Concatenate sample lists."""
    result = []
    for c in chunks:
        result.extend(c)
    return result


def _silence(duration: float) -> list[float]:
    return [0.0] * int(SAMPLE_RATE * duration)


def _note(freq: float, duration: float, vol: float = 0.3) -> list[float]:
    """A note with a fast attack / slower decay envelope."""
    raw = _tone(freq, duration, vol)
    n = len(raw)
    attack = min(n // 4, 400)
    for i in range(n):
        env = 1.0
        if i < attack:
            env = i / attack
        else:
            env = 1.0 - 0.4 * (i - attack) / max(n - attack, 1)
        raw[i] *= env
    return raw


# ── Game ───────────────────────────────────────────────────
class SnakeRush:
    def __init__(self):
        pygame.init()
        pygame.mixer.init(frequency=SAMPLE_RATE, size=-16, channels=1, buffer=512)

        self.screen = pygame.display.set_mode((WIDTH, HEIGHT))
        pygame.display.set_caption("🐍 Snake Rush")
        self.clock = pygame.time.Clock()

        self.big_font   = pygame.font.Font(None, 52)
        self.font       = pygame.font.Font(None, 36)
        self.small_font = pygame.font.Font(None, 24)
        self.tiny_font  = pygame.font.Font(None, 20)

        # ── Generate sounds ────────────────────────────
        self.snd_eat   = self._gen_eat()
        self.snd_death = self._gen_death()
        self.snd_music = self._gen_music_loop()
        self._music_channel = None

        self.reset()
        self._start_music()

    # ── sound generators ───────────────────────────────
    def _gen_eat(self) -> pygame.mixer.Sound:
        """Quick ascending chirp."""
        samples = _concat(
            _note(520, 0.06, 0.25),
            _note(780, 0.08, 0.20),
        )
        return _make_sound(samples, 0.4)

    def _gen_death(self) -> pygame.mixer.Sound:
        """Dramatic game-over jingle — descending minor triad."""
        samples = _concat(
            _note(392, 0.18, 0.35),   # G4
            _silence(0.04),
            _note(330, 0.18, 0.35),   # E4
            _silence(0.04),
            _note(262, 0.20, 0.35),   # C4
            _silence(0.05),
            _note(131, 0.45, 0.40),   # C3 — low final thud
        )
        return _make_sound(samples, 0.55)

    def _gen_music_loop(self) -> pygame.mixer.Sound:
        """4-bar chiptune bass loop (8 beats, ~120 bpm)."""
        beat = 0.25  # seconds per beat
        # Bass line — C minor pentatonic-ish
        notes = [
            (131, 0.9),   # C3
            (131, 0.9),   # C3
            (165, 0.9),   # E3
            (131, 0.9),   # C3
            (196, 0.9),   # G3
            (165, 0.9),   # E3
            (131, 0.9),   # C3
            (110, 0.9),   # A2
        ]
        samples: list[float] = []
        for freq, dur_frac in notes:
            dur = beat * dur_frac
            gap = beat - dur
            samples.extend(_note(freq, dur, 0.18))
            samples.extend(_silence(gap))
        return _make_sound(samples, 0.5)

    def _start_music(self):
        if self._music_channel is None:
            self._music_channel = self.snd_music.play(loops=-1)
            if self._music_channel:
                self._music_channel.set_volume(0.45)

    # ── state helpers ──────────────────────────────────
    def reset(self):
        """Start / restart the game."""
        # Restore music volume
        if self._music_channel:
            self._music_channel.set_volume(0.45)
        cx, cy = GRID_W // 2, GRID_H // 2
        self.snake = [(cx, cy), (cx - 1, cy), (cx - 2, cy)]
        self.dir = Dir.RIGHT
        self.next_dir = Dir.RIGHT
        self.food = self._place_food()
        self.score = 0
        self.speed = 6
        self.dead = False
        self.move_accum = 0.0
        self.food_pulse = 0.0

        # Floating popups: each is {x, y, text, life, colour}
        self.popups: list[dict] = []

    def _place_food(self):
        """Pick a random cell that isn't occupied by the snake."""
        while True:
            pos = (random.randint(0, GRID_W - 1), random.randint(0, GRID_H - 1))
            if pos not in self.snake:
                return pos

    def _spawn_popup(self, x: int, y: int, text: str, colour: tuple = ACCENT):
        self.popups.append({"x": x, "y": y, "text": text, "life": 1.0, "colour": colour})

    # ── input ──────────────────────────────────────────
    def handle_events(self):
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                return False
            if event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    return False
                if event.key == pygame.K_SPACE and self.dead:
                    self.reset()

        keys = pygame.key.get_pressed()
        nd = self.dir
        if keys[pygame.K_UP] or keys[pygame.K_w]:
            nd = Dir.UP
        elif keys[pygame.K_DOWN] or keys[pygame.K_s]:
            nd = Dir.DOWN
        elif keys[pygame.K_LEFT] or keys[pygame.K_a]:
            nd = Dir.LEFT
        elif keys[pygame.K_RIGHT] or keys[pygame.K_d]:
            nd = Dir.RIGHT

        opposites = {Dir.UP: Dir.DOWN, Dir.DOWN: Dir.UP,
                     Dir.LEFT: Dir.RIGHT, Dir.RIGHT: Dir.LEFT}
        if nd != opposites.get(self.dir):
            self.next_dir = nd

        return True

    # ── update ─────────────────────────────────────────
    def update(self, dt: float):
        self.food_pulse += dt * 4

        # Animate popups
        for p in self.popups:
            p["life"] -= dt * 1.8
            p["y"]   -= dt * 55
        self.popups = [p for p in self.popups if p["life"] > 0]

        if self.dead:
            return

        self.move_accum += dt
        interval = 1.0 / self.speed

        while self.move_accum >= interval:
            self.move_accum -= interval
            self.dir = self.next_dir
            self._step()

    def _step(self):
        hx, hy = self.snake[0]
        dx, dy = self.dir.value
        nh = (hx + dx, hy + dy)

        if nh[0] < 0 or nh[0] >= GRID_W or nh[1] < 0 or nh[1] >= GRID_H:
            self._die()
            return

        if nh in self.snake:
            self._die()
            return

        self.snake.insert(0, nh)

        if nh == self.food:
            prev_speed = self.speed
            self.score += 10
            self.food = self._place_food()
            self.speed = min(6 + self.score // 20, 28)

            # ── floating score popup ──────────────────
            fx = nh[0] * CELL_SIZE + CELL_SIZE // 2
            fy = nh[1] * CELL_SIZE
            self._spawn_popup(fx, fy, "+10")

            # ── eat sound ─────────────────────────────
            self.snd_eat.play()

            # ── milestone notifications ────────────────
            if self.speed >= 26 and prev_speed < 26:
                self._spawn_popup(WIDTH // 2, HEIGHT // 2 - 60,
                                  "⚡  ON FIRE!", FIRE_COL)
                self.snd_eat.play()
            elif self.speed >= 20 and prev_speed < 20:
                self._spawn_popup(WIDTH // 2, HEIGHT // 2 - 60,
                                  "🔥  RUSH!", RUSH_COL)
                self.snd_eat.play()
            elif self.speed >= 14 and prev_speed < 14:
                self._spawn_popup(WIDTH // 2, HEIGHT // 2 - 60,
                                  "💨  FASTER!", ACCENT)
        else:
            self.snake.pop()

    def _die(self):
        self.dead = True
        # Duck the music so the game-over jingle stands out
        if self._music_channel:
            self._music_channel.set_volume(0.10)
        self.snd_death.play()

    # ── draw ───────────────────────────────────────────
    def draw(self):
        self.screen.fill(BG)

        # Subtle grid
        for x in range(0, WIDTH, CELL_SIZE):
            pygame.draw.line(self.screen, GRID_LINE, (x, 0), (x, GRID_H * CELL_SIZE))
        for y in range(0, GRID_H * CELL_SIZE, CELL_SIZE):
            pygame.draw.line(self.screen, GRID_LINE, (0, y), (WIDTH, y))

        # Food (pulsing)
        pulse = abs(self.food_pulse % 2 - 1)
        r = int(6 + 2 * pulse)
        fx, fy = self.food[0] * CELL_SIZE, self.food[1] * CELL_SIZE
        pygame.draw.rect(self.screen, FOOD,
                         (fx + 2, fy + 2, CELL_SIZE - 4, CELL_SIZE - 4),
                         border_radius=r)

        # Snake
        for i, (sx, sy) in enumerate(self.snake):
            col = HEAD if i == 0 else BODY
            pygame.draw.rect(self.screen, col,
                             (sx * CELL_SIZE + 2, sy * CELL_SIZE + 2,
                              CELL_SIZE - 4, CELL_SIZE - 4),
                             border_radius=5)

        # Eyes on the head
        hx, hy = self.snake[0]
        ex, ey = self._eye_offset()
        cx = hx * CELL_SIZE + CELL_SIZE // 2
        cy = hy * CELL_SIZE + CELL_SIZE // 2
        for ox, oy in [(-4, -4), (4, -4)]:
            pygame.draw.circle(self.screen, (20, 20, 20),
                               (cx + ox + ex, cy + oy + ey), 3)

        # ── Floating score popups ─────────────────────
        for p in self.popups:
            alpha = int(255 * p["life"])
            size = int(24 + 8 * p["life"])  # shrink as it fades
            font = pygame.font.Font(None, max(12, size))
            surf = font.render(p["text"], True, p["colour"])
            surf.set_alpha(max(0, min(255, alpha)))
            self.screen.blit(surf, (p["x"] - surf.get_width() // 2, int(p["y"])))

        # ── HUD ────────────────────────────────────────
        hud_y = GRID_H * CELL_SIZE
        pygame.draw.rect(self.screen, HUD_BG, (0, hud_y, WIDTH, 70))

        self.screen.blit(self.font.render(f"Score  {self.score}", True, TEXT),
                         (16, hud_y + 6))

        # Speed bar
        bar_w = 200
        bar_h = 14
        bar_x = WIDTH - bar_w - 16
        bar_y = hud_y + 12
        fill = (self.speed - 6) / (28 - 6)
        pygame.draw.rect(self.screen, (40, 40, 50), (bar_x, bar_y, bar_w, bar_h),
                         border_radius=4)
        if fill > 0:
            if fill < 0.5:
                bar_col = (80, 200, 80)
            elif fill < 0.8:
                bar_col = (255, 180, 40)
            else:
                bar_col = (255, 70, 70)
            pygame.draw.rect(self.screen, bar_col,
                             (bar_x, bar_y, int(bar_w * fill), bar_h),
                             border_radius=4)
        self.screen.blit(self.small_font.render(f"Speed  {self.speed}", True, TEXT),
                         (bar_x, bar_y + 16))

        # Rush / fire labels
        if self.speed >= 26:
            label = self.small_font.render("⚡ ON FIRE!", True, FIRE_COL)
        elif self.speed >= 20:
            label = self.small_font.render("🔥 RUSH!", True, RUSH_COL)
        elif self.speed >= 14:
            label = self.small_font.render("💨 Faster!", True, ACCENT)
        else:
            label = None

        if label:
            self.screen.blit(label, (WIDTH // 2 - label.get_width() // 2, hud_y + 30))

        # ── Game-over overlay ──────────────────────────
        if self.dead:
            shade = pygame.Surface((WIDTH, HEIGHT))
            shade.set_alpha(170)
            shade.fill((0, 0, 0))
            self.screen.blit(shade, (0, 0))

            over = self.big_font.render("GAME OVER", True, (255, 80, 80))
            final = self.font.render(f"Final Score: {self.score}", True, TEXT)
            hint  = self.small_font.render("Press SPACE to retry  ·  ESC to quit", True,
                                           (160, 160, 160))

            self.screen.blit(over,  (WIDTH // 2 - over.get_width() // 2,  HEIGHT // 2 - 60))
            self.screen.blit(final, (WIDTH // 2 - final.get_width() // 2, HEIGHT // 2 - 10))
            self.screen.blit(hint,  (WIDTH // 2 - hint.get_width() // 2,  HEIGHT // 2 + 35))

        pygame.display.flip()

    def _eye_offset(self):
        return {Dir.UP: (0, -2), Dir.DOWN: (0, 2),
                Dir.LEFT: (-2, 0), Dir.RIGHT: (2, 0)}.get(self.dir, (2, 0))

    # ── main loop ─────────────────────────────────────
    def run(self):
        running = True
        while running:
            dt = self.clock.tick(BASE_FPS) / 1000.0
            running = self.handle_events()
            self.update(dt)
            self.draw()

        pygame.quit()
        sys.exit()


if __name__ == "__main__":
    SnakeRush().run()
