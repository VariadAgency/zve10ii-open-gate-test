/*
 * zve10iiread: READ-ONLY helper for the ZV-E10 II (ILCE-ZVE10M2) firmware 1.02 port of the open-gate state.
 * Ported from a6700read.c.
 *
 * NOT RUN ON A CAMERA YET. Loaded the same way: the service file-write command writes /tmp/jiritsu/libJit.so
 * and loads it at once; loading runs the constructor below, once.
 *
 * What it does, complete. Every step only reads; the one file it creates is its result on the RAM disk.
 *   A  copies a fixed list of /proc files (and, in the dump build, /sys/module/liro/parameters and
 *      each file in /log)
 *   B  identity: for each library found in /proc/self/maps, the SHA-256 of the file, printed next to the
 *      value of the 1.02 firmware; and representative 4 KB pages of coprocessor code/data, the same way
 *   C  coprocessor sites: for every site of the coprocessor designs (sensor cells, image-mode records,
 *      stored drive-parameter records, output-size word, screen/LCD-fill settings) what the camera holds
 *      now: STOCK, TARGET, or OTHER (with the bytes for small sites)
 *   D  main-processor sites of the encoder-side design (each span STOCK, or TARGET, or OTHER):
 *      libmpr.so where it is mapped in this process, av-cam.bin through read-only /dev/mem mapping
 *   E  dump build only: whole 4 KB pages of coprocessor memory at fixed addresses, as hex
 *
 * Coprocessor memory is read with the camera's transfer function, direction 0 only. This file contains
 * no call with another direction, no writable mapping, no write to any file but the result.
 * If the result file already exists it does nothing at all.
 *
 * Build: aarch64-linux-gnu-gcc -O2 -nostdlib -shared -fPIC -DDUMP=0 -o zve10iiread.so zve10iiread.c
 */
#include "zve10ii_expected.h"

#ifndef DUMP
#define DUMP 0
#endif
#define RESULT_PATH "/tmp_wbshd/readcheck_result.txt"
#define FILE_CAP   (64 * 1024)
#define MAPS_CAP   (384 * 1024)
#define TOTAL_CAP  (DUMP ? 1536 * 1024 : 640 * 1024)
#define CP_PAGE 4096U
#define RAM_LO 0x400000000UL
#define RAM_HI 0x500000000UL

typedef unsigned char u8;
typedef unsigned int u32;
typedef unsigned long u64;
typedef long i64;

/* ------------------------------------------------------------------ system calls (AArch64 Linux) */
#define NR_openat 56
#define NR_close 57
#define NR_lseek 62
#define NR_getdents64 61
#define NR_read 63
#define NR_write 64
#define NR_munmap 215
#define NR_mmap 222
static i64 sc(i64 n, i64 a, i64 b, i64 c, i64 d, i64 e, i64 f)
{
    register i64 x8 __asm__("x8") = n;
    register i64 x0 __asm__("x0") = a;
    register i64 x1 __asm__("x1") = b;
    register i64 x2 __asm__("x2") = c;
    register i64 x3 __asm__("x3") = d;
    register i64 x4 __asm__("x4") = e;
    register i64 x5 __asm__("x5") = f;
    __asm__ volatile("svc #0" : "+r"(x0) : "r"(x8), "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x5) : "memory", "cc");
    return x0;
}
#define AT_FDCWD (-100)
#define F_RDONLY 0
#define F_RDONLY_SYNC (0 | 0x101000)
#define F_DIR (0 | 0x4000)
#define F_NEW (1 | 0x40 | 0x80)
static i64 sys_open(const char *p, int flags, int mode) { return sc(NR_openat, AT_FDCWD, (i64)p, flags, mode, 0, 0); }
static i64 sys_read(int fd, void *b, u64 n) { return sc(NR_read, fd, (i64)b, (i64)n, 0, 0, 0); }
static i64 sys_write(int fd, const void *b, u64 n) { return sc(NR_write, fd, (i64)b, (i64)n, 0, 0, 0); }
static i64 sys_close(int fd) { return sc(NR_close, fd, 0, 0, 0, 0, 0); }
static i64 sys_mmap_ro(int fd, u64 len, u64 off)
{
    i64 r = sc(NR_mmap, 0, (i64)len, 1, 1, fd, (i64)off);
    return (r < 0 && r > -4096) ? -1 : r;
}
static i64 sys_munmap(void *p, u64 len) { return sc(NR_munmap, (i64)p, (i64)len, 0, 0, 0, 0); }
#if DUMP
static i64 sys_getdents64(int fd, void *b, u64 n) { return sc(NR_getdents64, fd, (i64)b, (i64)n, 0, 0, 0); }
#endif

/* ------------------------------------------------------------------ output */
static int out_fd = -1;
static u64 out_total;
static u64 slen(const char *s) { u64 n = 0; while (s[n]) n++; return n; }
static void put(const void *b, u64 n)
{
    if (out_fd < 0 || out_total >= TOTAL_CAP) return;
    if (n > TOTAL_CAP - out_total) n = TOTAL_CAP - out_total;
    const u8 *p = b;
    while (n) {
        i64 w = sys_write(out_fd, p, n);
        if (w <= 0) { out_fd = -1; return; }
        p += w; n -= (u64)w; out_total += (u64)w;
    }
}
static void puts_(const char *s) { put(s, slen(s)); }
static void putnum(i64 v)
{
    char t[24]; int i = 23; int neg = v < 0; u64 u = neg ? (u64)(-v) : (u64)v;
    t[i] = 0;
    do { t[--i] = (char)('0' + u % 10); u /= 10; } while (u);
    if (neg) t[--i] = '-';
    puts_(t + i);
}
static void puthex(const u8 *b, u64 n)
{
    static const char d[] = "0123456789abcdef";
    char line[128]; u64 k = 0;
    for (u64 i = 0; i < n; i++) {
        line[k++] = d[b[i] >> 4]; line[k++] = d[b[i] & 15];
        if (k == sizeof line) { put(line, k); k = 0; }
    }
    if (k) put(line, k);
}
static void putaddr(u64 v)
{
    u8 a[8]; int k = 0;
    for (int i = 0; i < 8; i++) a[i] = (u8)(v >> (8 * (7 - i)));
    while (k < 7 && !a[k]) k++;
    puts_("0x"); puthex(a + k, (u64)(8 - k));
}
static int same(const u8 *a, const u8 *b, u64 n) { for (u64 i = 0; i < n; i++) if (a[i] != b[i]) return 0; return 1; }

/* ------------------------------------------------------------------ SHA-256 */
struct sha { u32 h[8]; u8 block[64]; u64 len; u32 fill; };
static const u32 K[64] = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
    0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
    0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
    0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2 };
static u32 ror(u32 x, int n) { return (x >> n) | (x << (32 - n)); }
static void sha_block(struct sha *s, const u8 *p)
{
    u32 w[64], a, b, c, d, e, f, g, h;
    for (int i = 0; i < 16; i++) w[i] = (u32)p[4 * i] << 24 | (u32)p[4 * i + 1] << 16 | (u32)p[4 * i + 2] << 8 | p[4 * i + 3];
    for (int i = 16; i < 64; i++)
        w[i] = w[i - 16] + (ror(w[i - 15], 7) ^ ror(w[i - 15], 18) ^ (w[i - 15] >> 3)) + w[i - 7] + (ror(w[i - 2], 17) ^ ror(w[i - 2], 19) ^ (w[i - 2] >> 10));
    a = s->h[0]; b = s->h[1]; c = s->h[2]; d = s->h[3]; e = s->h[4]; f = s->h[5]; g = s->h[6]; h = s->h[7];
    for (int i = 0; i < 64; i++) {
        u32 t1 = h + (ror(e, 6) ^ ror(e, 11) ^ ror(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + w[i];
        u32 t2 = (ror(a, 2) ^ ror(a, 13) ^ ror(a, 22)) + ((a & b) ^ (a & c) ^ (b & c));
        h = g; g = f; f = e; e = d + t1; d = c; c = b; b = a; a = t1 + t2;
    }
    s->h[0] += a; s->h[1] += b; s->h[2] += c; s->h[3] += d; s->h[4] += e; s->h[5] += f; s->h[6] += g; s->h[7] += h;
}
static void sha_init(struct sha *s)
{
    static const u32 iv[8] = { 0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19 };
    for (int i = 0; i < 8; i++) s->h[i] = iv[i];
    s->len = 0; s->fill = 0;
}
static void sha_add(struct sha *s, const u8 *p, u64 n)
{
    s->len += n;
    while (n) {
        s->block[s->fill++] = *p++; n--;
        if (s->fill == 64) { sha_block(s, s->block); s->fill = 0; }
    }
}
static void sha_end(struct sha *s, u8 out[32])
{
    u64 bits = s->len * 8;
    u8 pad = 0x80;
    sha_add(s, &pad, 1);
    pad = 0;
    while (s->fill != 56) sha_add(s, &pad, 1);
    for (int i = 7; i >= 0; i--) { u8 b = (u8)(bits >> (8 * i)); sha_add(s, &b, 1); }
    for (int i = 0; i < 8; i++) { out[4 * i] = (u8)(s->h[i] >> 24); out[4 * i + 1] = (u8)(s->h[i] >> 16); out[4 * i + 2] = (u8)(s->h[i] >> 8); out[4 * i + 3] = (u8)s->h[i]; }
}

/* ------------------------------------------------------------------ A: files */
static u8 iobuf[4096];
static void copy_file(const char *path, u64 cap)
{
    puts_("== file "); puts_(path); puts_("\n");
    i64 fd = sys_open(path, F_RDONLY, 0);
    if (fd < 0) { puts_("!! open failed "); putnum(fd); puts_("\n"); return; }
    u64 got = 0;
    for (;;) {
        u64 want = sizeof iobuf;
        if (want > cap - got) want = cap - got;
        if (!want) { puts_("\n!! truncated at "); putnum((i64)cap); puts_(" bytes\n"); break; }
        i64 r = sys_read((int)fd, iobuf, want);
        if (r < 0) { puts_("\n!! read failed "); putnum(r); puts_("\n"); break; }
        if (r == 0) break;
        put(iobuf, (u64)r); got += (u64)r;
    }
    sys_close((int)fd);
    puts_("\n== end "); putnum((i64)got); puts_(" bytes\n");
}
#if DUMP
struct dirent64_ { u64 ino; i64 off; unsigned short reclen; u8 type; char name[]; };
static void copy_dir(const char *path, u64 cap_each)
{
    static u8 dbuf[4096];
    static char names[48][64];
    int count = 0;
    puts_("== dir "); puts_(path); puts_("\n");
    i64 fd = sys_open(path, F_DIR, 0);
    if (fd < 0) { puts_("!! open failed "); putnum(fd); puts_("\n"); return; }
    for (;;) {
        i64 r = sys_getdents64((int)fd, dbuf, sizeof dbuf);
        if (r <= 0) break;
        for (i64 o = 0; o < r;) {
            struct dirent64_ *d = (struct dirent64_ *)(dbuf + o);
            if (d->reclen == 0) break;
            const char *n = d->name;
            int dot = n[0] == '.' && (n[1] == 0 || (n[1] == '.' && n[2] == 0));
            if (!dot && count < 48 && slen(n) < 64) { u64 k = 0; for (; n[k]; k++) names[count][k] = n[k]; names[count][k] = 0; count++; }
            o += d->reclen;
        }
    }
    sys_close((int)fd);
    puts_("entries "); putnum(count); puts_("\n");
    for (int i = 0; i < count; i++) {
        char full[256]; u64 k = 0;
        for (const char *a = path; *a && k < 190; a++) full[k++] = *a;
        full[k++] = '/';
        for (const char *b = names[i]; *b && k < 255; b++) full[k++] = *b;
        full[k] = 0;
        copy_file(full, cap_each);
    }
}
#endif

/* ------------------------------------------------------------------ /proc/self/maps and the kernel command line */
static char maps[MAPS_CAP];
static u64 maps_len;
static char cmdline[2048];
static u64 read_all(const char *path, char *dst, u64 cap)
{
    i64 fd = sys_open(path, F_RDONLY, 0);
    u64 got = 0;
    if (fd < 0) return 0;
    for (;;) {
        i64 r = sys_read((int)fd, dst + got, cap - 1 - got);
        if (r <= 0) break;
        got += (u64)r;
        if (got >= cap - 1) break;
    }
    sys_close((int)fd);
    dst[got] = 0;
    return got;
}
static u64 hexval(const char **p)
{
    u64 v = 0;
    for (;; (*p)++) {
        char c = **p; int d;
        if (c >= '0' && c <= '9') d = c - '0'; else if (c >= 'a' && c <= 'f') d = c - 'a' + 10; else break;
        v = v << 4 | (u64)d;
    }
    return v;
}
static int ends_with(const char *s, u64 n, const char *suffix)
{
    u64 m = slen(suffix);
    if (n < m) return 0;
    return same((const u8 *)s + n - m, (const u8 *)suffix, m);
}
static u64 mapped_at(const char *name, u64 off, char *path, u64 pathcap)
{
    const char *p = maps, *end = maps + maps_len;
    u64 found = 0;
    while (p < end) {
        const char *line = p, *q = p;
        while (p < end && *p != '\n') p++;
        u64 n = (u64)(p - line);
        if (p < end) p++;
        if (!ends_with(line, n, name)) continue;
        u64 lo = hexval(&q); if (*q != '-') continue; q++;
        u64 hi = hexval(&q); if (*q != ' ') continue; q++;
        char r = q[0];
        q += 5;
        u64 fo = hexval(&q);
        if (path && !path[0]) {
            const char *s = line + n;
            while (s > line && s[-1] != ' ') s--;
            u64 k = 0;
            for (; s < line + n && k + 1 < pathcap; s++) path[k++] = *s;
            path[k] = 0;
        }
        if (!found && r == 'r' && off >= fo && off < fo + (hi - lo)) found = lo + (off - fo);
    }
    return found;
}
__attribute__((unused)) static int cmdline_has(const char *needle)
{
    u64 m = slen(needle);
    for (u64 i = 0; cmdline[i]; i++) if (same((const u8 *)cmdline + i, (const u8 *)needle, m)) return 1;
    return 0;
}

/* ------------------------------------------------------------------ B: identity of the files */
#define AV_FILE "/system/av-cam.bin"
static int n_other;
static const char *alt_path(const char *name)
{
    if (name[0] == '/' && name[1] == 'a' && name[2] == 'v') return AV_FILE;
    return 0;
}
static void file_identity(void)
{
    puts_("== identity: files of this process\n");
    for (u64 i = 0; i < sizeof id_files / sizeof id_files[0]; i++) {
        char path[200]; path[0] = 0;
        u64 at = mapped_at(id_files[i].name, 0, path, sizeof path);
        puts_("file "); puts_(id_files[i].name);
        if (!path[0]) {
            const char *alt = alt_path(id_files[i].name);
            if (!alt) { puts_("  NOT MAPPED in this process\n"); n_other++; continue; }
            puts_("  not mapped; reading from "); puts_(alt); puts_("\n");
            i64 fd = sys_open(alt, F_RDONLY, 0);
            if (fd < 0) { puts_("!! open failed "); putnum(fd); puts_("\n"); n_other++; continue; }
            struct sha s; u8 dg[32]; u64 total = 0;
            sha_init(&s);
            for (;;) { i64 r = sys_read((int)fd, iobuf, sizeof iobuf); if (r <= 0) break; sha_add(&s, iobuf, (u64)r); total += (u64)r; }
            sys_close((int)fd);
            sha_end(&s, dg);
            int ok = same(dg, id_files[i].sha256, 32);
            puts_("  bytes "); putnum((i64)total); puts_(" sha256 "); puthex(dg, 32); puts_(ok ? "  SAME as the 1.02 firmware\n" : "  DIFFERS from the 1.02 firmware\n");
            if (!ok) n_other++;
            continue;
        }
        puts_(" path "); puts_(path); puts_(" mapped "); putaddr(at); puts_("\n");
        i64 fd = sys_open(path, F_RDONLY, 0);
        if (fd < 0) { puts_("!! open failed "); putnum(fd); puts_("\n"); n_other++; continue; }
        struct sha s; u8 dg[32]; u64 total = 0;
        sha_init(&s);
        for (;;) { i64 r = sys_read((int)fd, iobuf, sizeof iobuf); if (r <= 0) break; sha_add(&s, iobuf, (u64)r); total += (u64)r; }
        sys_close((int)fd);
        sha_end(&s, dg);
        int ok = same(dg, id_files[i].sha256, 32);
        puts_("  bytes "); putnum((i64)total); puts_(" sha256 "); puthex(dg, 32); puts_(ok ? "  SAME as the 1.02 firmware\n" : "  DIFFERS from the 1.02 firmware\n");
        if (!ok) n_other++;
    }
}

/* ------------------------------------------------------------------ coprocessor reads */
extern u64 cam_dmm_alloc(u32 size, u32 *handle) __asm__("_Z9dmm_allocjPj");
extern u64 cam_dmm_free(u32 handle) __asm__("_Z8dmm_freej");
extern u32 sen_dma_transfer(u32 dir, u64 src, u64 dst, u32 size);

static const u8 *cp_buf;
static u64 cp_phys;
static int cp_ok;
static int cp_page(u32 page)
{
    if (!cp_ok) return 0;
    if (page & 0xfff || page < CP_LO || page >= CP_HI) { puts_("!! address outside the allowed range\n"); return 0; }
    u32 r = sen_dma_transfer(0, page, cp_phys, CP_PAGE);
    if (r) { puts_("!! transfer failed "); putnum(r); puts_(" at "); putaddr(page); puts_("; no further coprocessor reads\n"); cp_ok = 0; return 0; }
    return 1;
}
static int cp_bytes(u32 addr, u8 *dst, u32 len)
{
    while (len) {
        u32 page = addr & ~0xfffU, o = addr & 0xfff, n = CP_PAGE - o;
        if (n > len) n = len;
        if (!cp_page(page)) return 0;
        for (u32 i = 0; i < n; i++) dst[i] = cp_buf[o + i];
        addr += n; dst += n; len -= n;
    }
    return 1;
}
static u8 big[3072];
static void cp_part(void)
{
    u32 handle = 0;
    puts_("== coprocessor memory, read-only\n");
    cp_phys = cam_dmm_alloc(CP_PAGE, &handle);
    if (!cp_phys) { puts_("!! buffer allocation failed; no coprocessor reads\n"); n_other++; return; }
    puts_("buffer physical "); putaddr(cp_phys); puts_(" handle "); putnum(handle); puts_("\n");
    if ((cp_phys & 0x3f) || cp_phys < RAM_LO || cp_phys + CP_PAGE > RAM_HI) { puts_("!! buffer address not usable; no coprocessor reads\n"); cam_dmm_free(handle); n_other++; return; }
    i64 fd = sys_open("/dev/mem", F_RDONLY_SYNC, 0);
    if (fd < 0) { puts_("!! /dev/mem open failed "); putnum(fd); puts_("\n"); cam_dmm_free(handle); n_other++; return; }
    u64 lead = cp_phys & 0xfff, maplen = (lead + CP_PAGE + 0xfff) & ~0xfffUL;
    i64 m = sys_mmap_ro((int)fd, maplen, cp_phys - lead);
    if (m == -1) { puts_("!! mmap of the buffer failed\n"); sys_close((int)fd); cam_dmm_free(handle); n_other++; return; }
    cp_buf = (const u8 *)m + lead;
    cp_ok = 1;

    puts_("== identity: coprocessor code pages\n");
    for (u64 i = 0; i < sizeof id_pages / sizeof id_pages[0] && cp_ok; i++) {
        puts_("page "); putaddr(id_pages[i].address);
        if (!cp_page(id_pages[i].address)) break;
        struct sha s; u8 dg[32];
        sha_init(&s); sha_add(&s, cp_buf, CP_PAGE); sha_end(&s, dg);
        int ok = same(dg, id_pages[i].sha256, 32);
        puts_(" sha256 "); puthex(dg, 32); puts_(ok ? "  SAME as the 1.02 firmware\n" : "  DIFFERS from the 1.02 firmware\n");
        if (!ok) n_other++;
    }

    puts_("== coprocessor sites\n");
    for (u64 i = 0; i < sizeof cp_sites / sizeof cp_sites[0] && cp_ok; i++) {
        const struct cp_site *c = &cp_sites[i];
        puts_("site "); puts_(c->name); puts_(" "); putaddr(c->address); puts_(" len "); putnum(c->length);
        if (c->length > sizeof big || !cp_bytes(c->address, big, c->length)) { puts_("  NOT READ\n"); n_other++; continue; }
        int st, tg;
        if (c->length <= 16) {
            st = same(big, c->stock, c->length); tg = c->target && same(big, c->target, c->length);
            puts_(" bytes "); puthex(big, c->length);
        } else {
            struct sha s; u8 dg[32];
            sha_init(&s); sha_add(&s, big, c->length); sha_end(&s, dg);
            st = same(dg, c->stock, 32); tg = c->target && same(dg, c->target, 32);
            puts_(" bytes sha256:"); puthex(dg, 8);
        }
        puts_(st ? "  STOCK\n" : tg ? "  TARGET\n" : c->soft ? "  OTHER (not counted: filled at run time)\n" : "  OTHER\n");
        if (!st && !tg) {
            if (!c->soft) n_other++;
            if (c->length > 16) { puts_("other "); puts_(c->name); puts_(" "); puthex(big, c->length); puts_("\n"); }
        }
    }
#if DUMP
    puts_("== coprocessor pages\n");
    for (u64 i = 0; i < sizeof dump_ranges / sizeof dump_ranges[0] && cp_ok; i++)
        for (u32 p = 0; p < dump_ranges[i].pages && cp_ok; p++) {
            u32 a = dump_ranges[i].address + p * CP_PAGE;
            if (!cp_page(a)) break;
            puts_("cppage "); puts_(dump_ranges[i].name); puts_(" "); putaddr(a); puts_(" "); puthex(cp_buf, CP_PAGE); puts_("\n");
        }
#endif
    sys_munmap((void *)m, maplen);
    sys_close((int)fd);
    cam_dmm_free(handle);
}

/* ------------------------------------------------------------------ D: main-processor sites */
static const u8 *mp_span(const char *tag, const u8 *p, const u8 *base, int in_libmpr)
{
    u64 off = (u64)p[0] | (u64)p[1] << 8 | (u64)p[2] << 16 | (u64)p[3] << 24;
    u32 len = p[4];
    u8 has = p[5], mask = 0;
    const u8 *stock = p + 6, *alt = stock + len, *v = 0;
    puts_(tag); putaddr(off);
    if (in_libmpr) {
        u64 at = mapped_at("/libmpr.so", off, 0, 0);
        if (at && mapped_at("/libmpr.so", off + len - 1, 0, 0)) { v = (const u8 *)at; puts_(" at "); putaddr(at); }
    } else v = base + off;
    for (u32 k = 0; k < MP_ALTS; k++) {
        if (!(has & (1u << k))) continue;
        if (v && same(v, alt, len)) mask |= (u8)(1u << k);
        alt += len;
    }
    if (!v) { puts_("  NOT MAPPED\n"); n_other++; return alt; }
    puts_(" bytes "); puthex(v, len);
    if (same(v, stock, len)) puts_("  STOCK\n");
    else if (mask) { puts_("  DESIGNS "); puthex(&mask, 1); puts_("\n"); }
    else { puts_("  OTHER\n"); n_other++; }
    return alt;
}
static i64 sys_lseek(int fd, i64 off, int whence) { return sc(NR_lseek, fd, off, whence, 0, 0, 0); }
#define SEEK_SET 0
static u8 av_buf[AV_HI - AV_LO + 256];
static void mp_part(void)
{
    puts_("== main-processor sites: libmpr.so in this process\n");
    const u8 *rec = lm_spans;
    for (u32 i = 0; i < LM_SPANS; i++) rec = mp_span("lm ", rec, 0, 1);
    puts_("== main-processor sites: av-cam.bin from " AV_FILE "\n");
    i64 fd = sys_open(AV_FILE, F_RDONLY, 0);
    if (fd < 0) { puts_("!! " AV_FILE " open failed "); putnum(fd); puts_("\n"); n_other++; return; }
    i64 sk = sys_lseek((int)fd, (i64)AV_LO, SEEK_SET);
    if (sk != (i64)AV_LO) { puts_("!! lseek failed "); putnum(sk); puts_("\n"); sys_close((int)fd); n_other++; return; }
    u64 want = AV_HI - AV_LO, got = 0;
    while (got < want) {
        u64 chunk = want - got; if (chunk > sizeof iobuf) chunk = sizeof iobuf;
        i64 r = sys_read((int)fd, av_buf + got, chunk);
        if (r <= 0) break;
        got += (u64)r;
    }
    sys_close((int)fd);
    if (got < want) { puts_("!! short read: wanted "); putnum((i64)want); puts_(" got "); putnum((i64)got); puts_("\n"); n_other++; return; }
    puts_("  read "); putnum((i64)got); puts_(" bytes from offset "); putaddr(AV_LO); puts_("\n");
    const u8 *av = av_buf - AV_LO;
    for (u64 i = 0; i < sizeof av_guards / sizeof av_guards[0]; i++) {
        struct sha s; u8 dg[32];
        sha_init(&s); sha_add(&s, av + av_guards[i].offset, av_guards[i].length); sha_end(&s, dg);
        int ok = same(dg, av_guards[i].sha256, 32);
        puts_("guard "); puts_(av_guards[i].name); puts_(" "); putaddr(av_guards[i].offset); puts_(" len "); putnum(av_guards[i].length); puts_(ok ? "  SAME\n" : "  DIFFERS\n");
        if (!ok) n_other++;
    }
    rec = av_spans;
    for (u32 i = 0; i < AV_SPANS; i++) rec = mp_span("av ", rec, av, 0);
}

/* ------------------------------------------------------------------ run */
static void run(void)
{
    i64 fd = sys_open(RESULT_PATH, F_NEW, 0600);
    if (fd < 0) return;
    out_fd = (int)fd;
    puts_("zve10iiread " ZVE10II_LABEL); puts_(DUMP ? " dump" : " check"); puts_(" for ILCE-ZVE10M2 1.02; read-only\n");
    static const char *const files[] = { "/proc/version", "/proc/cmdline", "/proc/iomem", "/proc/mounts", "/proc/modules", "/proc/meminfo", "/proc/self/status" };
    for (u64 i = 0; i < sizeof files / sizeof files[0]; i++) copy_file(files[i], FILE_CAP);
    maps_len = read_all("/proc/self/maps", maps, sizeof maps);
    read_all("/proc/cmdline", cmdline, sizeof cmdline);
    puts_("== file /proc/self/maps\n"); put(maps, maps_len); puts_("\n== end "); putnum((i64)maps_len); puts_(" bytes\n");
#if DUMP
    copy_dir("/sys/module/liro/parameters", 256);
    copy_dir("/log", 2048);
#endif
    file_identity();
    cp_part();
    mp_part();
    puts_("== summary\nplaces not as the 1.02 firmware or not read: "); putnum(n_other);
    puts_(n_other ? "\nVERDICT NOT READY\n" : "\nVERDICT READY (every identity check same, every site stock or a target of this kit)\n");
    puts_("== done\n");
    sys_close((int)fd);
    out_fd = -1;
}

__attribute__((constructor)) static void zve10iiread_ctor(void) { run(); }
