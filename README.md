# 512BootSec

A playable **Snake** game written in x86 assembly that fits inside a single
512-byte Master Boot Record sector — boot signature `55 AA` included.
It runs directly on bare metal: power on, and the game is already running,
before any operating system exists.

```
██████████████████████████████████████████████████10█████
█                                                      █
█                                                      █
█                                                      █
█                                                                      ♦  █
█                                                      █
█                                                      █
█                                                      █
█                                                      █
█                                                      █
█                                                      █
█                                                      █
█                                                      █
█                                                      █
█                                                      █
█                                                      █
█                                          ██          █
█                                           █          █
█                                           █          █
█                                           █          █
█                                                      █
█                                                      █
█                                                      █
█████████████████████████████████████████████████████████
```

## Playing

| Key | Action |
| --- | --- |
| Arrow keys | Steer the snake |
| — | Eat `♦` to grow and score 10 points |
| — | Hit a wall or yourself and the run ends; any key reboots and restarts the game |

There is no OS to exit to — the boot sector is the whole machine.
U-turns are rejected, food never spawns on the snake, and the score is
shown top-right.

## Build

```
make            # nasm -f bin snake.asm -o snake.bin (exactly 512 bytes)
```

## Run

Emulator (recommended first):

```
qemu-system-i386 -drive format=raw,file=snake.bin
```

Real hardware — **this wipes the boot sector and partition table of the
target disk, and the image is a game, not a bootloader**: write it to a
spare USB stick or disk you do not care about, boot from it, and restore
with your OS installer/recovery tooling afterwards.

```
dd if=snake.bin of=/dev/sdX bs=512 count=1 conv=notrunc
```

## How it fits in 512 bytes

The final image is **502 bytes of code and data plus 8 bytes of zero
padding and the 2-byte boot signature**. The tricks that get a full game
into that budget:

- **The screen is the game state.** Collision, growth and food detection
  read the character back from VGA text RAM at `B800:xxxx` instead of
  maintaining a board array. Snake body is `'O'`, food is the diamond
  `04h`, empty floor is a space.
- **Ring-buffer body.** The snake lives in a ring of screen-cell offsets
  at `0000:0500` (free conventional RAM). Each frame pushes the new head
  and pops the tail, so turning costs nothing but two pointer bumps;
  growth is simply a skipped pop. The initial body is laid out at the end
  of the ring so the tail pointer always trails the head through pushed
  slots.
- **Two cells rewritten per frame** (old tail, new head) — no redraw, no
  flicker, no framebuffer copy.
- **AAM decimal score**, an LCG (`x = x*25173 + 13849`) seeded from the
  BIOS tick counter for food placement, `pushf`/`popf` to carry the
  ate-food flag across the tail update, and a byte-wise reversal check
  that rejects 180-degree turns.

Everything runs on BIOS services only: `int 10h` mode 3 for the
80x25 text screen, `int 16h` for the keyboard, and `int 19h` to reboot
after game over — which reloads the sector and restarts the game.

## Testing

`test/boot_test.py` boots the built image in a Unicorn-engine machine
with a minimal BIOS (video, keyboard, PIT tick counter) and plays the
game by injecting keystrokes, asserting on real VGA text RAM:

- boot state (border, title, starting body, score, exactly one food)
- steering, turning and 180-degree-turn rejection
- wall collision → GAME OVER → any-key reboot
- eating → score, growth, and a new food spawn

```
make test        # requires: pip install unicorn
```

## Files

- `snake.asm` — the game, heavily commented
- `snake.bin` — the built 512-byte boot sector image
- `test/boot_test.py` — emulator-based functional test suite
- `Makefile` — build, size check, test

## License

MIT — see [LICENSE](LICENSE).
