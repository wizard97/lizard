#ifndef LIZARD_I9_CONTROLS_H
#define LIZARD_I9_CONTROLS_H

#define I9_BUTTONS (*(volatile const uintptr_t *)0x20000000)
#define I9_MICROSECONDS (*(volatile const uintptr_t *)0x20000008)
#define I9_PRESENT (*(volatile uintptr_t *)0x20000010)
#define I9_DMA_FRAME (*(volatile uintptr_t *)0x20000018)
#define I9_DMA_DRAIN (*(volatile const uintptr_t *)0x20000020)
#define I9_PIXELS ((volatile uint64_t *)0x20010000)
#define I9_PALETTE ((volatile uint32_t *)0x20020000)

enum { I9_BUTTON_COUNT = 8 };

static const doom_key_t i9_button_keys[I9_BUTTON_COUNT] = {
    DOOM_KEY_UP_ARROW, DOOM_KEY_DOWN_ARROW, DOOM_KEY_LEFT_ARROW, DOOM_KEY_RIGHT_ARROW,
    DOOM_KEY_CTRL, DOOM_KEY_SPACE, DOOM_KEY_ESCAPE, DOOM_KEY_ENTER,
};

#endif
