#include <stddef.h>
#include <stdint.h>

#define DOOM_IMPLEMENTATION
#include "PureDOOM.h"

enum { WAD_BYTES = 4196020, FRAME_BYTES = SCREENWIDTH * SCREENHEIGHT };
static const uintptr_t wad_base = 0x10000000;
static unsigned fake_tics;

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
static uintptr_t next_alloc;

static void marker(unsigned tag, uint64_t payload)
{
    uint64_t word = ((uint64_t)tag << 56) | payload;
    asm volatile ("csrw 0x7c0, %0" :: "r"(word) : "memory");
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
    *seconds = 1 + fake_tics / 35;
    *useconds = ((fake_tics % 35) * 1000000 + 34) / 35;
}

static char *get_environment(const char *variable)
{
    static char root[] = "/";
    return doom_strcmp(variable, "HOME") ? NULL : root;
}

static int run(unsigned total_frames)
{
    char *arguments[] = {
        "doom", "-iwad", "doom1.wad", "-nosound", "-nomusic", "-nosfx",
        NULL,
    };
    mb_used = 6;
    doom_set_print(console);
    doom_set_malloc(allocate, release);
    doom_set_file_io(wad_open, wad_close, wad_read, wad_write, wad_seek,
                     wad_tell, wad_eof);
    doom_set_gettime(game_time);
    doom_set_exit(terminate);
    doom_set_getenv(get_environment);
    doom_init(6, arguments, 0);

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
