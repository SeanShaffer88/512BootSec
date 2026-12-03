#!/usr/bin/env python3
"""Functional test for the 512BootSec snake boot sector.

Emulates a minimal BIOS on top of Unicorn (video int 10h, keyboard
int 16h, reboot int 19h and the PIT tick counter at 0040:006C), boots
snake.bin exactly like real firmware would and then plays the game by
injecting keystrokes, asserting on the VGA text RAM at B800:0000.

Requires: pip install unicorn
Usage:    python3 test/boot_test.py [path/to/snake.bin]
"""

import struct
import sys
import os

from unicorn import (Uc, UcError, UC_ARCH_X86, UC_MODE_16,
                     UC_HOOK_INTR, UC_HOOK_CODE)
from unicorn.x86_const import (
    UC_X86_REG_EAX, UC_X86_REG_EFLAGS, UC_X86_REG_EIP,
    UC_X86_REG_CS, UC_X86_REG_DS, UC_X86_REG_ES,
    UC_X86_REG_SS, UC_X86_REG_SP,
)

VID = 0xB8000           # physical VGA text RAM (ES=0xB800 in real mode)
TICK = 0x46C            # 0040:006C BIOS tick counter
COLS, ROWS = 80, 25
CELLS = COLS * ROWS
TICK_EVERY = 5000       # emulated instructions per BIOS tick (18.2 Hz)
SETTLE = 3000           # instructions after a frame's ticks: drain+step

UP, DOWN, LEFT, RIGHT = 0x48, 0x50, 0x4B, 0x4D
KEY_FOR_MOVE = {(0, -1): UP, (0, 1): DOWN, (-1, 0): LEFT, (1, 0): RIGHT}

SNAKE_CH = 0x4F
FOOD_CH = 0x04
BLANK = (0x20, 0x07)


class Bios:
    """Tiny BIOS: mode-3 clear screen, keyboard queue, tick counter."""

    def __init__(self):
        self.uc = Uc(UC_ARCH_X86, UC_MODE_16)
        self.uc.mem_map(0, 1 << 20)
        self.keys = []
        self.tick = 0
        self.icount = 0
        self.tick_enabled = True
        self.rebooted = False
        self.waiting_key = False
        self.uc.hook_add(UC_HOOK_INTR, self._intr)
        self.uc.hook_add(UC_HOOK_CODE, self._code)

    def _code(self, uc, _address, _size, _data):
        self.icount += 1
        if self.tick_enabled and self.icount % TICK_EVERY == 0:
            self.tick += 1
            uc.mem_write(TICK, struct.pack("<H", self.tick & 0xFFFF))

    def _intr(self, uc, intno, _data):
        # EIP already points past the int instruction; stop so the
        # scheduler keeps control (also blocks real IVT dispatch).
        ax = uc.reg_read(UC_X86_REG_EAX)
        ah = ax >> 8
        if intno == 0x10:
            if ah == 0x00:
                uc.mem_write(VID, struct.pack("<H", 0x0720) * CELLS)
        elif intno == 0x16:
            flags = uc.reg_read(UC_X86_REG_EFLAGS)
            if ah == 0x01:                      # poll
                if self.keys:
                    sc, ascii_ = self.keys[0]
                    uc.reg_write(UC_X86_REG_EAX, (sc << 8) | ascii_)
                    flags &= ~0x40
                else:
                    flags |= 0x40
            elif ah == 0x00:                    # blocking read
                if self.keys:
                    sc, ascii_ = self.keys.pop(0)
                    uc.reg_write(UC_X86_REG_EAX, (sc << 8) | ascii_)
                    flags &= ~0x40
                else:
                    self.waiting_key = True
            uc.reg_write(UC_X86_REG_EFLAGS, flags)
        elif intno == 0x19:
            self.rebooted = True
        uc.emu_stop()

    def boot(self, image):
        self.uc.mem_write(0x7C00, image)
        self.tick = 0
        self.uc.mem_write(TICK, struct.pack("<H", 0))
        for reg, val in [(UC_X86_REG_CS, 0), (UC_X86_REG_DS, 0),
                         (UC_X86_REG_ES, 0), (UC_X86_REG_SS, 0),
                         (UC_X86_REG_SP, 0x7C00), (UC_X86_REG_EIP, 0x7C00)]:
            self.uc.reg_write(reg, val)
        self.tick_enabled = False
        self.run(20000)             # init; then spins in the first waittick
        self.tick_enabled = True

    def run(self, instructions):
        target = self.icount + instructions
        while self.icount < target:
            if self.rebooted or (self.waiting_key and not self.keys):
                return
            eip = self.uc.reg_read(UC_X86_REG_EIP)
            try:
                self.uc.emu_start(eip, 1 << 32,
                                  count=min(2000, target - self.icount))
            except UcError as exc:
                raise AssertionError(
                    "emulation fault at EIP=0x%x: %s\n%s"
                    % (self.uc.reg_read(UC_X86_REG_EIP), exc, self.text())) \
                    from exc

    def frame(self):
        """exactly one game frame: two BIOS ticks, then drain+step settle"""
        target = self.tick + 2
        deadline = self.icount + 500000
        while self.tick < target:
            if self.rebooted or (self.waiting_key and not self.keys):
                return
            eip = self.uc.reg_read(UC_X86_REG_EIP)
            self.uc.emu_start(eip, 1 << 32, count=1000)
            if self.icount > deadline:
                raise AssertionError("frame did not complete (stuck?)")
        saved = self.tick_enabled
        self.tick_enabled = False
        self.run(SETTLE)            # finish input drain + step, park in waittick
        self.tick_enabled = saved

    def press(self, scancode):
        self.keys.append((scancode, 0))

    # ---------------- screen helpers ----------------
    def cell(self, x, y):
        off = (y * COLS + x) * 2
        ch, attr = struct.unpack("<BB", self.uc.mem_read(VID + off, 2))
        return ch, attr

    def find(self, ch):
        data = self.uc.mem_read(VID, CELLS * 2)
        return [(i % COLS, i // COLS)
                for i in range(CELLS) if data[i * 2] == ch]

    def snake(self):
        return set(self.find(SNAKE_CH))

    def score(self):
        top = self.cell(70, 0)[0], self.cell(71, 0)[0]
        text = "".join(chr(c) for c in top).strip()
        try:
            return int(text)
        except ValueError:
            return 0 if not text else -1

    def text(self):
        data = self.uc.mem_read(VID, CELLS * 2)
        return "\n".join(
            "".join(chr(data[(y * COLS + x) * 2]) for x in range(COLS))
            for y in range(ROWS))


class TestFailure(AssertionError):
    pass


def check(cond, msg, bios=None):
    if not cond:
        extra = "\n--- screen ---\n%s" % bios.text() if bios else ""
        raise TestFailure(msg + extra)


def fresh_boot(path):
    bios = Bios()
    with open(path, "rb") as fh:
        image = fh.read()
    check(len(image) == 512, "image must be exactly 512 bytes")
    check(image[510] == 0x55 and image[511] == 0xAA,
          "boot signature 55 AA missing")
    bios.boot(image)
    check(not bios.rebooted, "game rebooted during init", bios)
    return bios


def test_boot_state(b):
    for x, y in [(0, 0), (79, 0), (0, 24), (79, 24), (40, 0), (40, 24),
                 (0, 12), (79, 12)]:
        check(b.cell(x, y) == (0xDB, 0x1F),
              "border missing at (%d,%d)" % (x, y), b)
    check(b.cell(5, 5) == BLANK, "interior not blank", b)
    for x in (38, 39, 40):
        check(b.cell(x, 12) == (SNAKE_CH, 0x2A),
              "snake body missing at (%d,12)" % x, b)
    check(b.cell(41, 12) == BLANK, "stray snake cell at (41,12)", b)
    title = b.cell(2, 0)[0:1] + b.cell(3, 0)[0:1]
    check(b"".join(bytes([c]) for c in title) == b"51",
          "title not rendered", b)
    check(b.score() == 0, "score should start at 0", b)
    food = b.find(FOOD_CH)
    check(len(food) == 1, "exactly one food item expected", b)
    fx, fy = food[0]
    check(b.cell(fx, fy) == (FOOD_CH, 0x0C), "food attribute wrong", b)
    check(1 <= fx <= 78 and 1 <= fy <= 23, "food outside playfield", b)
    print("  boot state OK (food at %d,%d)" % (fx, fy))


def test_movement(b):
    moves = [((0, -1), (40, 11), {(38, 12)}),
             ((-1, 0), (39, 11), set()),
             ((0, 1), (39, 12), set()),
             ((1, 0), (40, 12), set())]
    head = (40, 12)
    for move, expect_head, gone in moves:
        olds = b.snake()
        b.press(KEY_FOR_MOVE[move])
        head = advance(b, head, move)
        check(head == expect_head,
              "move %s: head at %s, expected %s" % (move, head, expect_head), b)
        for g in gone:
            check(b.cell(*g) == BLANK, "tail not erased at %s" % (g,), b)
    # 180-degree turn must be ignored: snake keeps moving right
    b.press(LEFT)
    head = advance(b, head, (1, 0))
    check(head == (41, 12), "U-turn blocked; head should be (41,12)", b)
    check((39, 11) not in b.snake(), "tail should have advanced", b)
    print("  movement/turning OK")


def advance(b, head, move):
    """press was already queued; run frames until the head moves."""
    olds = b.snake()
    for _ in range(4):
        b.frame()
        diff = b.snake() - olds
        if diff:
            return max(diff, key=lambda c: (c[0] - head[0]) * move[0]
                       + (c[1] - head[1]) * move[1])
    raise TestFailure("snake did not move after key press", b)


def test_wall_death(path):
    b = fresh_boot(path)
    for _ in range(60):
        b.frame()
        if "GAME OVER" in b.text():
            break
    check("GAME OVER" in b.text(), "wall crash should end the game", b)
    check(b.waiting_key or b.rebooted,
          "game should wait for a key after death", b)
    b.press(0x1C)
    for _ in range(10):
        b.run(20000)
    check(b.rebooted, "key press after death should reboot (int 19h)", b)
    print("  wall collision -> game over -> reboot OK")


def test_eating(path):
    b = fresh_boot(path)
    head = (40, 12)
    cur_dir = (1, 0)
    for _ in range(300):
        if b.score() > 0:
            break
        check("GAME OVER" not in b.text(), "crashed while steering", b)
        food = b.find(FOOD_CH)
        check(len(food) == 1, "food vanished while steering", b)
        head, cur_dir = steer_once(b, head, cur_dir, food[0])
    check(b.score() == 10, "score should be 10 after first food", b)
    check(len(b.snake()) == 4, "snake should grow to 4 cells", b)
    check(len(b.find(FOOD_CH)) == 1, "a new food must appear", b)
    b.frame()
    b.frame()
    check(len(b.snake()) == 4, "growth must persist after moving", b)
    print("  eating: score=%d, length=4 OK" % b.score())


def steer_once(b, head, cur_dir, food):
    dx, dy = food[0] - head[0], food[1] - head[1]
    toward_x = (1 if dx > 0 else -1, 0) if dx else None
    toward_y = (0, 1 if dy > 0 else -1) if dy else None
    reverse = (-cur_dir[0], -cur_dir[1])
    order = ([toward_x, toward_y] if abs(dx) >= abs(dy)
             else [toward_y, toward_x])
    move = next((m for m in order if m and m != reverse), None)
    if move is None:
        move = next(m for m in ((0, -1), (0, 1), (-1, 0), (1, 0))
                    if m != reverse and (m[0] == 0) != (cur_dir[0] == 0))
    olds = b.snake()
    b.press(KEY_FOR_MOVE[move])
    for _ in range(4):
        b.frame()
        diff = b.snake() - olds
        if diff:
            new_head = max(diff, key=lambda c: (c[0] - head[0]) * move[0]
                           + (c[1] - head[1]) * move[1])
            return new_head, (new_head[0] - head[0], new_head[1] - head[1])
    raise TestFailure("snake stalled during steering", b)


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(__file__), "..", "snake.bin")
    path = os.path.abspath(path)
    print("testing %s" % path)
    b = fresh_boot(path)
    test_boot_state(b)
    test_movement(b)
    test_wall_death(path)
    test_eating(path)
    print("all boot-sector tests passed")


if __name__ == "__main__":
    main()
