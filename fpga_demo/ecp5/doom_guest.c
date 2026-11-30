#include <stddef.h>
#include <stdint.h>

#define DOOM_IMPLEMENTATION
#include "PureDOOM.h"

enum { WAD_BYTES = 4196020, FRAME_BYTES = SCREENWIDTH * SCREENHEIGHT };
static const uintptr_t wad_base = 0x10000000;
#if defined(I9_PLAYABLE)
#include "i9_controls.h"
#else
static unsigned fake_tics;
#endif

#if defined(HOST_REFERENCE)
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static unsigned char host_wad[WAD_BYTES];

static void marker(unsigned tag, uint64_t payload)
{
    if (tag == 0x10) {
        putchar((int)payload);
    } else if (tag == 0x21) {
        const unsigned char *pixel = screens[0];
        uint64_t hash = UINT64_C(14695981039346656037);
        for (int i = 0; i < FRAME_BYTES; ++i) {
            hash ^= pixel[i];
            hash *= UINT64_C(1099511628211);
        }
        printf("reference,%lu,%016lx\n", (unsigned long)(payload >> 32),
               (unsigned long)hash);
    }
}
#else
extern unsigned char __heap_start[], __heap_end[];
#if defined(I9_PLAYABLE)
struct __attribute__((aligned(16))) heap_block {
    size_t size;
    struct heap_block *next;
};
static struct heap_block *free_blocks;
static uintptr_t heap_end_used;
#else
static uintptr_t next_alloc;
#endif

static void marker(unsigned tag, uint64_t payload)
{
    uint64_t word = ((uint64_t)tag << 56) | payload;
#if __riscv_xlen == 32
    *(volatile uint32_t *)0x30000004 = word >> 32;
    *(volatile uint32_t *)0x30000000 = word;
#else
    asm volatile ("csrw 0x7c0, %0" :: "r"(word) : "memory");
#endif
}
#endif

static void console(const char *message)
{
    while (*message)
        marker(0x10, (unsigned char)*message++);
}

static void terminate(int status)
{
#if defined(HOST_REFERENCE)
    exit(status);
#else
    marker(0xef, (unsigned)status);
    for (;;)
        asm volatile ("" ::: "memory");
#endif
}

static void *allocate(int bytes)
{
#if defined(HOST_REFERENCE)
    return malloc((size_t)bytes);
#elif defined(I9_PLAYABLE)
    if (bytes < 0)
        terminate(2);
    const size_t size = ((size_t)(bytes ? bytes : 1) + 15) & ~(size_t)15;
    struct heap_block **link = &free_blocks;
    while (*link && (*link)->size < size)
        link = &(*link)->next;
    struct heap_block *block = *link;
    if (block) {
        if (block->size - size >= sizeof(*block) + 16) {
            struct heap_block *tail = (void *)((unsigned char *)(block + 1) + size);
            tail->size = block->size - size - sizeof(*block);
            tail->next = block->next;
            *link = tail;
            block->size = size;
        } else {
            *link = block->next;
        }
    } else {
        if (!heap_end_used)
            heap_end_used = (uintptr_t)__heap_start;
        if (size + sizeof(*block) > (uintptr_t)__heap_end - heap_end_used)
            terminate(2);
        block = (void *)heap_end_used;
        block->size = size;
        heap_end_used += sizeof(*block) + size;
    }
    return block + 1;
#else
    if (!next_alloc)
        next_alloc = (uintptr_t)__heap_start;
    uintptr_t previous = next_alloc;
    if (bytes < 0 || (uintptr_t)bytes > (uintptr_t)__heap_end - previous)
        terminate(2);
    next_alloc = (previous + (unsigned)bytes + 15) & ~(uintptr_t)15;
    return (void *)previous;
#endif
}

static void release(void *ptr)
{
#if defined(HOST_REFERENCE)
    free(ptr);
#elif defined(I9_PLAYABLE)
    if (!ptr)
        return;
    struct heap_block *block = (struct heap_block *)ptr - 1;
    struct heap_block *previous = NULL;
    struct heap_block **link = &free_blocks;
    while (*link && (uintptr_t)*link < (uintptr_t)block) {
        previous = *link;
        link = &previous->next;
    }
    block->next = *link;
    *link = block;
    if (block->next == (void *)((unsigned char *)(block + 1) + block->size)) {
        block->size += sizeof(*block) + block->next->size;
        block->next = block->next->next;
    }
    if (previous &&
        (void *)block == (unsigned char *)(previous + 1) + previous->size) {
        previous->size += sizeof(*block) + block->size;
        previous->next = block->next;
    }
#else
    /* Doom's zone manages level allocations. This bump heap backs the
       short-lived benchmark, including the zone's one large allocation. */
    (void)ptr;
#endif
}

static struct {
    int offset;
    int in_use;
} wad_files[4];

static void *wad_open(const char *name, const char *mode)
{
    const char *base = name;
    for (const char *ch = name; *ch; ++ch)
        if (*ch == '/' || *ch == '\\')
            base = ch + 1;
    if (*mode != 'r' || doom_strcmp(base, "doom1.wad"))
        return NULL;
    for (size_t i = 0; i < sizeof(wad_files) / sizeof(wad_files[0]); ++i) {
        if (!wad_files[i].in_use) {
            wad_files[i].offset = 0;
            wad_files[i].in_use = 1;
            return &wad_files[i];
        }
    }
    terminate(3);
    return NULL;
}

static void wad_close(void *handle)
{
    ((typeof(wad_files[0]) *)handle)->in_use = 0;
}

#if defined(WAD_WORD_IO) && !defined(HOST_REFERENCE)
static void copy_wad(unsigned char *out, const unsigned char *in, int count)
{
    // Keep all guest word accesses naturally aligned. WAD lumps can
    // start at any byte, so combine two aligned reads when necessary.
    while (count && ((uintptr_t)out & 7)) {
        *out++ = *in++;
        --count;
    }
    const unsigned shift = ((uintptr_t)in & 7) * 8;
    const uint64_t *word = (const uint64_t *)((uintptr_t)in & ~(uintptr_t)7);
    const uintptr_t limit = wad_base + WAD_BYTES;
    if (shift == 0) {
        while (count >= 8) {
            *(uint64_t *)out = *word++;
            out += 8;
            count -= 8;
        }
    } else {
        while (count >= 8 && (uintptr_t)word <= limit - 16) {
            *(uint64_t *)out = (word[0] >> shift) | (word[1] << (64 - shift));
            ++word;
            out += 8;
            count -= 8;
        }
    }
    doom_memcpy(out, (const unsigned char *)word + (shift / 8), count);
}
#endif

static int wad_read(void *handle, void *destination, int count)
{
    typeof(wad_files[0]) *file = handle;
    if (count < 0 || file->offset < 0 || file->offset > WAD_BYTES)
        terminate(4);
    if (count > WAD_BYTES - file->offset)
        count = WAD_BYTES - file->offset;
#if defined(HOST_REFERENCE)
    const unsigned char *source = host_wad + file->offset;
#else
    const unsigned char *source = (const unsigned char *)(wad_base + file->offset);
#endif
#if defined(WAD_WORD_IO) && !defined(HOST_REFERENCE)
    copy_wad(destination, source, count);
#else
    doom_memcpy(destination, source, count);
#endif
    file->offset += count;
    return count;
}

static int wad_write(void *handle, const void *data, int count)
{
    (void)handle;
    (void)data;
    (void)count;
    return 0;
}

static int wad_seek(void *handle, int offset, doom_seek_t mode)
{
    typeof(wad_files[0]) *file = handle;
    if (mode == DOOM_SEEK_CUR)
        offset += file->offset;
    else if (mode == DOOM_SEEK_END)
        offset += WAD_BYTES;
    if (offset < 0 || offset > WAD_BYTES)
        return -1;
    file->offset = offset;
    return 0;
}

static int wad_tell(void *handle)
{
    return ((typeof(wad_files[0]) *)handle)->offset;
}

static int wad_eof(void *handle)
{
    return wad_tell(handle) == WAD_BYTES;
}

static void game_time(int *seconds, int *useconds)
{
#if defined(I9_PLAYABLE)
    const uintptr_t elapsed = I9_MICROSECONDS;
    *seconds = 1 + elapsed / 1000000;
    *useconds = elapsed % 1000000;
#else
    *seconds = 1 + fake_tics / 35;
    *useconds = ((fake_tics % 35) * 1000000 + 34) / 35;
#endif
}

static char *get_environment(const char *variable)
{
    static char root[] = "/";
    return doom_strcmp(variable, "HOME") ? NULL : root;
}

static void init_game(int argc, char **arguments)
{
    mb_used = 6;
    doom_set_print(console);
    doom_set_malloc(allocate, release);
    doom_set_file_io(wad_open, wad_close, wad_read, wad_write, wad_seek,
                     wad_tell, wad_eof);
    doom_set_gettime(game_time);
    doom_set_exit(terminate);
    doom_set_getenv(get_environment);
#if defined(I9_PLAYABLE)
    doom_init(argc, arguments, DOOM_FLAG_HIDE_MOUSE_OPTIONS |
                              DOOM_FLAG_HIDE_SOUND_OPTIONS | DOOM_FLAG_HIDE_MUSIC_OPTIONS);
#else
    doom_init(argc, arguments, 0);
#endif
}

#if defined(I9_PLAYABLE)
int main(void)
{
    char *arguments[] = {
        "doom", "-iwad", "doom1.wad", "-nosound", "-nomusic", "-nosfx",
        "-warp", "1", "1", NULL,
    };
    init_game((int)(sizeof(arguments) / sizeof(arguments[0])) - 1, arguments);
    wipegamestate = GS_LEVEL;
    marker(0x11, 0);
    unsigned previous_buttons = 0;
    unsigned frame = 0;
    for (;;) {
        const unsigned buttons = I9_BUTTONS;
        const unsigned changed = buttons ^ previous_buttons;
        for (unsigned bit = 0; bit < I9_BUTTON_COUNT; ++bit) {
            if (changed & (1u << bit)) {
                if (buttons & (1u << bit))
                    doom_key_down(i9_button_keys[bit]);
                else
                    doom_key_up(i9_button_keys[bit]);
            }
        }
        if (changed)
            marker(0x22, buttons);
        previous_buttons = buttons;
        doom_force_update();
        const mobj_t *player = players[consoleplayer].mo;
        if (player && gamestate == GS_LEVEL) {
            const uint64_t x = (uint32_t)(player->x >> FRACBITS) & 0x0fffffff;
            const uint64_t y = (uint32_t)(player->y >> FRACBITS) & 0x0fffffff;
            marker(0x23, (x << 28) | y);
        }
        while (I9_PRESENT)
            ;
#if defined(I9_FRAME_DMA)
        const unsigned char *framebuffer = __builtin_assume_aligned(screens[0], 16);
#else
        const unsigned char *framebuffer = __builtin_assume_aligned(screens[0], 8);
        for (unsigned word = 0; word < FRAME_BYTES / 8; ++word) {
            uint64_t pixels;
            __builtin_memcpy(&pixels, framebuffer + 8 * word, sizeof(pixels));
            I9_PIXELS[word] = pixels;
        }
#endif
        for (unsigned index = 0; index < 256; ++index) {
            const unsigned char *color = &screen_palette[3 * index];
            I9_PALETTE[index] = ((uint32_t)color[0] << 16) |
                                ((uint32_t)color[1] << 8) | color[2];
        }
#if defined(I9_FRAME_DMA)
        // Make cached pixels visible to SDRAM before starting the DMA.
        asm volatile ("fence rw, rw" ::: "memory");
        I9_DMA_FRAME = (uintptr_t)framebuffer;
        (void)I9_DMA_DRAIN;
#else
        I9_PRESENT = 1;
#endif
        marker(0x21, ((uint64_t)frame++ << 32) |
                     ((uintptr_t)framebuffer & UINT32_MAX));
    }
}
#else
static int run(unsigned total_frames)
{
    char *arguments[] = {
        "doom", "-iwad", "doom1.wad", "-nosound", "-nomusic", "-nosfx",
        NULL,
    };
    init_game(6, arguments);

    /* Use the stock DEMO1 lump and one game tic per render. Measure the
       level itself, so omit the screen melt that transitions into it. */
    G_DeferedPlayDemo("demo1");
    advancedemo = false;
    singletics = true;
    G_DoPlayDemo();
    wipegamestate = GS_LEVEL;
    marker(0x11, 0);
    // Advance past the demo's opening still tics before measuring motion.
    nodrawers = true;
    for (unsigned tic = 0; tic < 6; ++tic) {
        ++fake_tics;
        doom_force_update();
    }
    nodrawers = false;
    for (unsigned frame = 0; frame < total_frames; ++frame) {
        ++fake_tics;
        marker(0x20, frame);
        doom_force_update();
        if (gamestate != GS_LEVEL || !demoplayback || is_wiping_screen)
            terminate(5);
        marker(0x21, ((uint64_t)frame << 32) |
                     ((uintptr_t)screens[0] & UINT32_MAX));
    }
#if !defined(HOST_REFERENCE)
    marker(0x30, next_alloc - (uintptr_t)__heap_start);
#endif
    marker(0x31, 0);
    return 0;
}

#if defined(HOST_REFERENCE)
int main(int argc, char **argv)
{
    if (argc != 3)
        return 1;
    FILE *file = fopen(argv[1], "rb");
    if (!file || fread(host_wad, 1, sizeof(host_wad), file) != sizeof(host_wad))
        return 1;
    fclose(file);
    return run((unsigned)strtoul(argv[2], NULL, 10));
}
#else
int main(void)
{
    return run(65);
}
#endif
#endif
