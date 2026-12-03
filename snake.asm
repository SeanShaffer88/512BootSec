; =====================================================================
; 512BootSec -- Snake that lives inside a 512-byte Master Boot Record
; ---------------------------------------------------------------------
; Assemble:  nasm -f bin snake.asm -o snake.bin
; Run:       qemu-system-i386 -drive format=raw,file=snake.bin
;
; Boot sector layout:
;   loaded by BIOS at 0000:7C00, runs before any operating system.
;   No DOS, no OS services -- only BIOS calls (int 10h video, int 16h
;   keyboard, int 19h reboot) and raw VGA text memory at B800:0000.
;
; Design notes (why it fits in 512 bytes):
;   * Snake body is a ring buffer of screen-cell offsets at 0000:0500
;     (free conventional RAM), so turning costs nothing but a pointer.
;   * Collision, food and growth detection read back the character
;     stored in VGA text memory at B800:xxxx -- the screen is the
;     game state, no separate board array exists.
;   * Only two screen cells are rewritten per frame (head/tail), so
;     there is no flicker and no full redraw.
;
; Controls: arrow keys steer. Eating a red diamond grows the snake
; and scores 10 points.
; Hitting a wall or yourself ends the run; any key reboots and
; restarts the game straight from the boot sector.
; =====================================================================

BITS 16
ORG 0x7C00

VID      equ 0xB800             ; VGA text segment
SNAKEBUF equ 0x0500             ; ring buffer of body cells (seg 0)
SNAKEEND equ 0x1500             ; = SNAKEBUF + 2048 cells * 2
SNAKEGW  equ 0x2A4F             ; 'O', light green on black
FOODW    equ 0x0C04             ; diamond, red on black
SPACEW   equ 0x0720             ; blank cell
SNAKEC   equ 0x4F               ; snake body character

start:
    cli
    xor ax, ax
    mov ds, ax
    mov ss, ax
    mov sp, 0x7C00
    sti
    cld

    mov ax, 0x0003              ; 80x25 text mode, clear screen
    int 0x10

    mov ax, [0x046C]            ; BIOS tick count -> random seed
    mov [seed], ax

    mov es, ax                  ; es = 0 while filling the ring buffer
    mov di, SNAKEEND-6          ; body sits at the ring's end so the tail
    mov ax, 12*80+38            ; pointer walks back through pushed slots
    stosw
    inc ax
    stosw
    inc ax
    stosw
    mov word [headpt], SNAKEEND-2
    mov word [tailpt], SNAKEEND-6
    mov byte [dirX], 1          ; start moving right

    mov ax, VID
    mov es, ax

    xor di, di                  ; top border row
    mov ax, 0x1FDB
    mov cx, 80
    rep stosw
    mov di, 24*160              ; bottom border row
    mov cx, 80
    rep stosw
    mov di, 160                 ; side borders, rows 1..23
.bd:
    mov [es:di], ax
    mov [es:di+158], ax
    add di, 160
    cmp di, 24*160
    jb .bd

    mov di, (12*80+38)*2        ; draw the starting body
    mov ax, SNAKEGW
    stosw
    stosw
    stosw

    mov si, title
    mov di, 4
    mov ah, 0x0B
    call printw

    call showscore
    call placefood

; ----------------------------- main loop -----------------------------
mainloop:
    call waittick               ; ~110 ms per frame
.inp:                           ; drain the keyboard buffer
    mov ah, 0x01
    int 0x16
    jz .ninp
    xor ah, ah
    int 0x16
    call dokey
    jmp .inp
.ninp:
    call step
    jmp mainloop

; print zero-terminated string ds:si -> es:di, attribute ah
printw:
.p:
    lodsb
    test al, al
    jz .d
    stosw
    jmp .p
.d:
    ret

; sleep until the BIOS tick count has advanced by 2
waittick:
    mov ax, [0x046C]
    add ax, 2
.w:
    cmp ax, [0x046C]
    ja .w
    ret

; keyboard handler: ah = scancode; dirX/dirY live in adjacent bytes
dokey:
    mov si, keytab
    mov cx, 4
.k:
    cmp ah, [si]
    je .f
    add si, 3
    loop .k
    ret
.f:
    mov bx, [si+1]              ; bl = new dirX, bh = new dirY
    mov al, bl
    add al, [dirX]              ; mod-256 sum: zero only on a U-turn
    jnz .s
    mov al, bh
    add al, [dirY]
    jnz .s
    ret
.s:
    mov [dirX], bx
    ret

; advance the snake one cell
step:
    mov si, [headpt]
    mov bx, [si]                ; head cell = y*80 + x
    mov ax, bx
    xor dx, dx
    mov cx, 80
    div cx                      ; ax = y, dx = x
    mov bp, ax
    mov al, [dirY]
    cbw
    add bp, ax                  ; new y
    mov al, [dirX]
    cbw
    add dx, ax                  ; new x
    cmp dx, 1                   ; wall collision
    jb dead
    cmp dx, 78
    ja dead
    cmp bp, 1
    jb dead
    cmp bp, 23
    ja dead
    push dx
    mov ax, bp
    mov cx, 80
    mul cx
    pop dx
    add ax, dx                  ; ax = new head cell
    mov di, ax
    shl di, 1
    cmp byte [es:di], 0x04      ; food on the target cell?
    pushf                       ; remember ZF across the tail update
    je .grow                    ; eating: tail stays -> snake grows
    mov si, [tailpt]            ; erase and drop the tail cell
    mov bx, [si]
    shl bx, 1
    mov word [es:bx], SPACEW
    inc si
    inc si
    cmp si, SNAKEEND
    jb .t
    mov si, SNAKEBUF
.t:
    mov [tailpt], si
    cmp byte [es:di], SNAKEC    ; body collision (tail already moved)
    je dead
.grow:
    mov si, [headpt]            ; push the new head into the ring
    inc si
    inc si
    cmp si, SNAKEEND
    jb .h
    mov si, SNAKEBUF
.h:
    mov [headpt], si
    mov [si], ax
    mov word [es:di], SNAKEGW
    popf
    jnz .d                      ; no food eaten -> done
    add word [score], 10        ; ate: score, redraw, new food
    call showscore
    call placefood
.d:
    ret

dead:
    mov si, gomsg
    mov di, (12*80+35)*2
    mov ah, 0x4E
    call printw
    xor ah, ah                  ; wait for a key
    int 0x16
    int 0x19                    ; reboot -> restart the game

; print 2-digit score at row 0, col 70
showscore:
    mov ax, [score]
    aam                         ; ah = tens, al = ones
    mov dx, ax
    mov di, 70*2
    mov ax, 0x0A00
    mov al, dh                  ; tens digit first
    add al, '0'
    stosw
    mov al, dl
    add al, '0'
    stosw
    ret

; drop a diamond on a random free interior cell
placefood:
    mov ax, [seed]
    mov cx, 25173               ; 16-bit LCG: x = x*25173 + 13849
    mul cx
    add ax, 13849
    mov [seed], ax
    xor dx, dx
    mov cx, 78
    div cx
    inc dx                      ; x in 1..78
    push dx
    mov cx, 23
    xor dx, dx
    div cx
    inc dx                      ; y in 1..23
    mov ax, dx
    mov cx, 80
    mul cx
    pop dx
    add ax, dx                  ; cell = y*80 + x
    mov di, ax
    shl di, 1
    cmp byte [es:di], 0x20      ; must be free space
    jne placefood
    mov word [es:di], FOODW
    ret

title db "512BootSec Snake", 0
gomsg db "GAME OVER", 0

keytab db 0x48, 0, -1           ; up
       db 0x50, 0, 1            ; down
       db 0x4B, -1, 0           ; left
       db 0x4D, 1, 0            ; right

dirX   db 0                     ; dirY immediately follows dirX
dirY   db 0
seed   dw 0
score  dw 0
headpt dw 0
tailpt dw 0

times 510-($-$$) db 0
dw 0xAA55                       ; boot signature
