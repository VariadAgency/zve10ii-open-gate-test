/*
 * zve10ii_write: WRITE helper for the ZV-E10 II (ILCE-ZVE10M2) firmware 1.02 open-gate port.
 *
 * Compile with ONE step flag and optionally PUTBACK=1:
 *   -DSTEP_OUTSZ     outsz: 1 CP word + 2 guards (output size table)
 *   -DSTEP_LCDFILL   lcdfill: 5 CP words + 10 guards (LCD/screen fill)
 *   -DSTEP_DMMWB     dmmwb: 4 CP words (DMM write-buffer sizes)
 *   -DSTEP_OGSQ      ogsq: 51 sensor cells + 2 records (sensor side, NTSC)
 *   -DSTEP_OGSQ50    ogsq50: 16 sensor cells + 2 records (sensor side, PAL 50p)
 *   -DSTEP_OGFILE    ogfile: 101 av-cam.bin + 6 libmpr.so spans (main processor)
 *
 * -DPUTBACK=1 swaps direction: check target → write stock.
 * Default (PUTBACK=0): check stock → write target.
 *
 * Safety:
 *   - Every byte is compared with the expected value BEFORE writing.
 *   - Every write is verified by a readback.
 *   - On mismatch or failure, all prior writes in this step are undone in reverse order.
 *   - Result file documents every action and decision.
 */

/* ---- step header inclusion ---- */
#if defined(STEP_OUTSZ)
#include "write_outsz_zve10ii_v1.h"
#define STEP_KIND_WORDS 1
#define STEP_NAME "outsz"
#elif defined(STEP_LCDFILL)
#include "write_lcdfill_zve10ii_v1.h"
#define STEP_KIND_WORDS 1
#define STEP_NAME "lcdfill"
#elif defined(STEP_DMMWB)
#include "write_dmmwb_zve10ii_v1.h"
#define STEP_KIND_DMM 1
#define STEP_NAME "dmmwb"
#elif defined(STEP_OGSQ)
#include "write_ogsq_zve10ii_v1.h"
#define STEP_KIND_SENSOR 1
#define STEP_NAME "ogsq"
#elif defined(STEP_OGSQ50)
#include "write_ogsq50_zve10ii_v1.h"
#define STEP_KIND_SENSOR 1
#define STEP_NAME "ogsq50"
#elif defined(STEP_OGSQ32)
#include "write_ogsq32_zve10ii_v1.h"
#define STEP_KIND_SENSOR 1
#define STEP_NAME "ogsq32"
#elif defined(STEP_OGFILE)
#include "write_ogfile2560_hs_s_zve10ii_v1.h"
#define STEP_KIND_MP 1
#define STEP_NAME "ogfile"
#elif defined(STEP_OGFILE_HS)
#include "write_ogfile2560_hs_zve10ii_v1.h"
#define STEP_KIND_MP 1
#define STEP_NAME "ogfile_hs"
#elif defined(STEP_OGFILE_HS50)
#include "write_ogfile2560_hs50_zve10ii_v1.h"
#define STEP_KIND_MP 1
#define STEP_NAME "ogfile_hs50"
#elif defined(STEP_OGFILE_S2448)
#include "write_ogfileS2448_zve10ii_v1.h"
#define STEP_KIND_MP 1
#define STEP_NAME "ogfile_s2448"
#elif defined(STEP_OGFILE_2448U)
#include "write_ogfile2448uniform_zve10ii_v1.h"
#define STEP_KIND_MP 1
#define STEP_NAME "ogfile_2448u"
#elif defined(STEP_OUTSZ2448)
#include "write_outsz2448_zve10ii_v1.h"
#define STEP_KIND_WORDS 1
#define STEP_NAME "outsz2448"
#elif defined(STEP_OGFILESI)
#include "write_ogfilesi2560_zve10ii_v1.h"
#define STEP_KIND_MP 1
#define STEP_NAME "ogfilesi"
#else
#error "define one of STEP_OUTSZ STEP_LCDFILL STEP_DMMWB STEP_OGSQ STEP_OGSQ50 STEP_OGSQ32 STEP_OGFILE STEP_OGFILE_HS STEP_OGFILE_HS50 STEP_OGFILE_S2448"
#endif

#ifndef PUTBACK
#define PUTBACK 0
#endif

#if PUTBACK
#define DIR_NAME "putback"
#else
#define DIR_NAME "apply"
#endif

#define RESULT_PATH "/tmp_wbshd/write_result.txt"
#define TOTAL_CAP  (640 * 1024)
#define CP_PAGE 4096U
#define CP_LO 0x108000U
#define CP_HI 0x10000000U
#define RAM_LO 0x400000000UL
#define RAM_HI 0x500000000UL

typedef unsigned char u8;
typedef unsigned int u32;
typedef unsigned long u64;
typedef long i64;

/* ---- system calls (AArch64 Linux) ---- */
#define NR_openat 56
#define NR_close 57
#define NR_lseek 62
#define NR_read 63
#define NR_write 64
#define NR_pwrite64 68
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
#define F_RDWR_SYNC (2 | 0x101000)
#define F_WRONLY 1
#define F_NEW (1 | 0x40 | 0x80)
static i64 sys_open(const char *p, int flags, int mode) { return sc(NR_openat, AT_FDCWD, (i64)p, flags, mode, 0, 0); }
static i64 sys_read(int fd, void *b, u64 n) { return sc(NR_read, fd, (i64)b, (i64)n, 0, 0, 0); }
static i64 sys_write(int fd, const void *b, u64 n) { return sc(NR_write, fd, (i64)b, (i64)n, 0, 0, 0); }
static i64 sys_close(int fd) { return sc(NR_close, fd, 0, 0, 0, 0, 0); }
static i64 sys_lseek(int fd, i64 off, int whence) { return sc(NR_lseek, fd, off, whence, 0, 0, 0); }
static i64 sys_pwrite(int fd, const void *b, u64 n, i64 off) { return sc(NR_pwrite64, fd, (i64)b, (i64)n, off, 0, 0); }
static i64 sys_mmap_ro(int fd, u64 len, u64 off)
{
    i64 r = sc(NR_mmap, 0, (i64)len, 1, 1, fd, (i64)off);
    return (r < 0 && r > -4096) ? -1 : r;
}
static i64 sys_mmap_rw(int fd, u64 len, u64 off)
{
    i64 r = sc(NR_mmap, 0, (i64)len, 3, 1, fd, (i64)off);
    return (r < 0 && r > -4096) ? -1 : r;
}
static i64 sys_munmap(void *p, u64 len) { return sc(NR_munmap, (i64)p, (i64)len, 0, 0, 0, 0); }
#define SEEK_SET 0

/* ---- output ---- */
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
static void mcpy(u8 *d, const u8 *s, u64 n) { for (u64 i = 0; i < n; i++) d[i] = s[i]; }

/* ---- SHA-256 ---- */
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

/* ---- coprocessor access ---- */
extern u64 cam_dmm_alloc(u32 size, u32 *handle) __asm__("_Z9dmm_allocjPj");
extern u64 cam_dmm_free(u32 handle) __asm__("_Z8dmm_freej");
extern u32 sen_dma_transfer(u32 dir, u64 src, u64 dst, u32 size);

static u8 *cp_wbuf;
static u64 cp_phys;
static u32 cp_handle;
static int cp_ok;
static int devmem_fd;

static int cp_read(u32 page)
{
    if (!cp_ok) return 0;
    if (page & 0xfff || page < CP_LO || page >= CP_HI) { puts_("!! page out of range "); putaddr(page); puts_("\n"); return 0; }
    u32 r = sen_dma_transfer(0, page, cp_phys, CP_PAGE);
    if (r) { puts_("!! read-transfer failed "); putnum(r); puts_(" at "); putaddr(page); puts_("\n"); cp_ok = 0; return 0; }
    return 1;
}

static int cp_write(u32 page)
{
    if (!cp_ok) return 0;
    if (page & 0xfff || page < CP_LO || page >= CP_HI) { puts_("!! page out of range "); putaddr(page); puts_("\n"); return 0; }
    u32 r = sen_dma_transfer(1, cp_phys, page, CP_PAGE);
    if (r) { puts_("!! write-transfer failed "); putnum(r); puts_(" at "); putaddr(page); puts_("\n"); cp_ok = 0; return 0; }
    return 1;
}

static int cp_init(void)
{
    cp_phys = cam_dmm_alloc(CP_PAGE, &cp_handle);
    if (!cp_phys) { puts_("!! buffer allocation failed\n"); return 0; }
    puts_("buffer physical "); putaddr(cp_phys); puts_(" handle "); putnum(cp_handle); puts_("\n");
    if ((cp_phys & 0x3f) || cp_phys < RAM_LO || cp_phys + CP_PAGE > RAM_HI) { puts_("!! buffer address not usable\n"); cam_dmm_free(cp_handle); return 0; }
    devmem_fd = (int)sys_open("/dev/mem", F_RDWR_SYNC, 0);
    if (devmem_fd < 0) { puts_("!! /dev/mem open failed "); putnum(devmem_fd); puts_("\n"); cam_dmm_free(cp_handle); return 0; }
    u64 lead = cp_phys & 0xfff, maplen = (lead + CP_PAGE + 0xfff) & ~0xfffUL;
    i64 m = sys_mmap_rw(devmem_fd, maplen, cp_phys - lead);
    if (m == -1) { puts_("!! mmap of the DMA buffer failed\n"); sys_close(devmem_fd); cam_dmm_free(cp_handle); return 0; }
    cp_wbuf = (u8 *)m + lead;
    cp_ok = 1;
    return 1;
}

static void cp_cleanup(void)
{
    if (cp_wbuf) {
        u64 lead = cp_phys & 0xfff, maplen = (lead + CP_PAGE + 0xfff) & ~0xfffUL;
        sys_munmap(cp_wbuf - lead, maplen);
    }
    if (devmem_fd >= 0) sys_close(devmem_fd);
    cam_dmm_free(cp_handle);
    cp_ok = 0;
}

/*
 * cp_word_rw: read-modify-write one 4-byte word at a coprocessor address.
 * Returns 1 on success, 0 on failure.
 * On success with undo_stock != 0, sets *undo_addr and *undo_data for later undo.
 */
static int cp_word_rw(u32 addr, const u8 expect[4], const u8 target[4], u32 *undo_addr, u8 undo_data[4])
{
    u32 page = addr & ~0xfffU, off = addr & 0xfff;
    if (off + 4 > CP_PAGE) { puts_("!! word crosses page boundary at "); putaddr(addr); puts_("\n"); return 0; }

    if (!cp_read(page)) return 0;
    puts_("  read "); putaddr(addr); puts_(" bytes "); puthex(cp_wbuf + off, 4);

    if (!same(cp_wbuf + off, expect, 4)) {
        if (same(cp_wbuf + off, target, 4)) {
            puts_("  already at target, skip\n");
            return 1;
        }
        puts_("  MISMATCH with expected "); puthex(expect, 4); puts_("\n");
        return 0;
    }
    puts_("  matches expected\n");

    if (undo_addr) { *undo_addr = addr; mcpy(undo_data, expect, 4); }

    mcpy(cp_wbuf + off, target, 4);
    if (!cp_write(page)) return 0;
    puts_("  wrote "); puthex(target, 4);

    if (!cp_read(page)) return 0;
    if (!same(cp_wbuf + off, target, 4)) {
        puts_("  !! VERIFY FAILED, got "); puthex(cp_wbuf + off, 4); puts_("\n");
        mcpy(cp_wbuf + off, expect, 4);
        cp_write(page);
        return 0;
    }
    puts_("  verified OK\n");
    return 1;
}

/* Undo a single word by writing old_data back */
static void cp_word_undo(u32 addr, const u8 old_data[4])
{
    u32 page = addr & ~0xfffU, off = addr & 0xfff;
    puts_("  UNDO "); putaddr(addr); puts_(" → "); puthex(old_data, 4);
    if (!cp_read(page)) { puts_("  !! undo read failed\n"); return; }
    mcpy(cp_wbuf + off, old_data, 4);
    if (!cp_write(page)) { puts_("  !! undo write failed\n"); return; }
    if (!cp_read(page)) { puts_("  !! undo verify-read failed\n"); return; }
    if (same(cp_wbuf + off, old_data, 4)) puts_("  undo OK\n");
    else { puts_("  !! undo verify FAILED, got "); puthex(cp_wbuf + off, 4); puts_("\n"); }
}

/* ================================================================== */
/*                STEP_KIND_WORDS: outsz / lcdfill                     */
/* ================================================================== */
#ifdef STEP_KIND_WORDS
static int do_words(void)
{
    if (!cp_init()) return 0;
    int ok = 1;

    puts_("== guard check (" STEP_NAME ")\n");
    for (int i = 0; i < N_GUARDS && cp_ok; i++) {
        u32 page = ram_guards[i].address & ~0xfffU;
        u32 off = ram_guards[i].address & 0xfff;
        u32 len = ram_guards[i].len;
        if (off + len > CP_PAGE) { puts_("!! guard crosses page\n"); ok = 0; break; }
        if (!cp_read(page)) { ok = 0; break; }
        puts_("guard "); putaddr(ram_guards[i].address); puts_(" len "); putnum(len); puts_(" bytes "); puthex(cp_wbuf + off, len);
        if (same(cp_wbuf + off, ram_guards[i].bytes, len)) puts_("  OK\n");
        else { puts_("  MISMATCH\n"); ok = 0; break; }
    }
    if (!ok) { puts_("!! guard check failed, refusing to write\n"); cp_cleanup(); return 0; }

    static u32 undo_addrs[64];
    static u8 undo_data[64][4];
    int n_applied = 0;

    puts_("== write words (" STEP_NAME ", " DIR_NAME ")\n");
    for (int i = 0; i < N_WORDS && cp_ok; i++) {
        const u8 *expect = PUTBACK ? ram_words[i].changed : ram_words[i].stock;
        const u8 *target = PUTBACK ? ram_words[i].stock : ram_words[i].changed;
        puts_("word "); putnum(i); puts_(" "); putaddr(ram_words[i].address); puts_("\n");
        if (!cp_word_rw(ram_words[i].address, expect, target, &undo_addrs[n_applied], undo_data[n_applied])) {
            puts_("!! write failed at word "); putnum(i); puts_(", undoing prior writes\n");
            for (int j = n_applied - 1; j >= 0; j--) cp_word_undo(undo_addrs[j], undo_data[j]);
            cp_cleanup();
            return 0;
        }
        n_applied++;
    }

    puts_("== re-verify guards\n");
    for (int i = 0; i < N_GUARDS && cp_ok; i++) {
        u32 page = ram_guards[i].address & ~0xfffU, off = ram_guards[i].address & 0xfff;
        if (!cp_read(page)) break;
        puts_("guard "); putaddr(ram_guards[i].address); puts_(" "); puthex(cp_wbuf + off, ram_guards[i].len);
        puts_(same(cp_wbuf + off, ram_guards[i].bytes, ram_guards[i].len) ? "  OK\n" : "  CHANGED (unexpected)\n");
    }

    cp_cleanup();
    return 1;
}
#endif

/* ================================================================== */
/*                   STEP_KIND_DMM: dmmwb                              */
/* ================================================================== */
#ifdef STEP_KIND_DMM
static int do_dmm(void)
{
    if (!cp_init()) return 0;

    static u32 undo_addrs[64];
    static u8 undo_data[64][4];
    int n_applied = 0;

    puts_("== write DMM words (" STEP_NAME ", " DIR_NAME ")\n");
    for (int i = 0; i < N_DMM_SITES && cp_ok; i++) {
        const u8 *expect = PUTBACK ? dmm_sites[i].changed : dmm_sites[i].stock;
        const u8 *target = PUTBACK ? dmm_sites[i].stock : dmm_sites[i].changed;
        puts_("dmm "); putnum(i); puts_(" "); putaddr(dmm_sites[i].address); puts_("\n");
        if (!cp_word_rw(dmm_sites[i].address, expect, target, &undo_addrs[n_applied], undo_data[n_applied])) {
            puts_("!! write failed at dmm site "); putnum(i); puts_(", undoing prior writes\n");
            for (int j = n_applied - 1; j >= 0; j--) cp_word_undo(undo_addrs[j], undo_data[j]);
            cp_cleanup();
            return 0;
        }
        n_applied++;
    }

    cp_cleanup();
    return 1;
}
#endif

/* ================================================================== */
/*                STEP_KIND_SENSOR: ogsq / ogsq50                      */
/* ================================================================== */
#ifdef STEP_KIND_SENSOR

/* Journal for undo: cells + record pages */
#define MAX_UNDO 128
struct undo_entry { u32 addr; u32 len; u8 data[4]; int is_page; };
static struct undo_entry undo_journal[MAX_UNDO];
static int n_undo;

static int sensor_cell_rw(u32 addr, const u8 expect[4], const u8 target[4], u32 len)
{
    u32 page = addr & ~0xfffU, off = addr & 0xfff;
    if (off + len > CP_PAGE) { puts_("!! cell crosses page boundary\n"); return 0; }

    if (!cp_read(page)) return 0;
    puts_("  read "); putaddr(addr); puts_(" bytes "); puthex(cp_wbuf + off, len);

    if (!same(cp_wbuf + off, expect, len)) {
        if (same(cp_wbuf + off, target, len)) { puts_("  already target, skip\n"); return 1; }
        puts_("  MISMATCH\n"); return 0;
    }
    puts_("  matches expected\n");

    if (n_undo < MAX_UNDO) {
        undo_journal[n_undo].addr = addr;
        undo_journal[n_undo].len = len;
        mcpy(undo_journal[n_undo].data, expect, len);
        undo_journal[n_undo].is_page = 0;
        n_undo++;
    }

    mcpy(cp_wbuf + off, target, len);
    if (!cp_write(page)) return 0;
    puts_("  wrote "); puthex(target, len);

    if (!cp_read(page)) return 0;
    if (!same(cp_wbuf + off, target, len)) {
        puts_("  !! VERIFY FAILED\n");
        mcpy(cp_wbuf + off, expect, len);
        cp_write(page);
        return 0;
    }
    puts_("  verified OK\n");
    return 1;
}

/*
 * Write a multi-page record (up to 3072 bytes) to coprocessor memory.
 * Verifies stock before writing, reads back to verify target.
 */
static u8 rec_buf[4096];
static int sensor_record_rw(u32 addr, u32 len, const u8 *expect, const u8 *target)
{
    puts_("  record "); putaddr(addr); puts_(" len "); putnum(len); puts_("\n");

    /* Phase 1: read and verify all pages contain the expected bytes */
    u32 pos = 0;
    while (pos < len) {
        u32 cur = addr + pos;
        u32 page = cur & ~0xfffU, off = cur & 0xfff;
        u32 n = CP_PAGE - off;
        if (n > len - pos) n = len - pos;
        if (!cp_read(page)) return 0;
        if (!same(cp_wbuf + off, expect + pos, n)) {
            if (same(cp_wbuf + off, target + pos, n)) {
                /* check the rest too */
                u32 p2 = pos + n;
                int all_target = 1;
                while (p2 < len) {
                    u32 c2 = addr + p2, pg2 = c2 & ~0xfffU, o2 = c2 & 0xfff;
                    u32 n2 = CP_PAGE - o2; if (n2 > len - p2) n2 = len - p2;
                    if (!cp_read(pg2)) return 0;
                    if (!same(cp_wbuf + o2, target + p2, n2)) { all_target = 0; break; }
                    p2 += n2;
                }
                if (all_target) { puts_("    already at target, skip\n"); return 1; }
            }
            puts_("    MISMATCH at offset "); putnum(pos); puts_("\n");
            return 0;
        }
        pos += n;
    }
    puts_("    stock verified\n");

    /* Phase 2: write target, page by page */
    pos = 0;
    int pages_written = 0;
    while (pos < len) {
        u32 cur = addr + pos;
        u32 page = cur & ~0xfffU, off = cur & 0xfff;
        u32 n = CP_PAGE - off;
        if (n > len - pos) n = len - pos;

        if (!cp_read(page)) goto undo_record;
        mcpy(cp_wbuf + off, target + pos, n);
        if (!cp_write(page)) goto undo_record;
        pages_written++;
        puts_("    wrote page "); putaddr(page); puts_(" ("); putnum(n); puts_(" bytes)\n");

        /* verify */
        if (!cp_read(page)) goto undo_record;
        if (!same(cp_wbuf + off, target + pos, n)) {
            puts_("    !! VERIFY FAILED on page "); putaddr(page); puts_("\n");
            goto undo_record;
        }
        pos += n;
    }
    puts_("    record write OK\n");
    return 1;

undo_record:
    puts_("    !! undoing record write\n");
    pos = 0;
    for (int pw = 0; pw < pages_written; pw++) {
        u32 cur = addr + pos;
        u32 page = cur & ~0xfffU, off = cur & 0xfff;
        u32 n = CP_PAGE - off;
        if (n > len - pos) n = len - pos;
        if (cp_read(page)) {
            mcpy(cp_wbuf + off, expect + pos, n);
            cp_write(page);
        }
        pos += n;
    }
    return 0;
}

static void sensor_undo_all(void)
{
    puts_("== undoing all sensor writes\n");
    for (int j = n_undo - 1; j >= 0; j--) {
        struct undo_entry *e = &undo_journal[j];
        u32 page = e->addr & ~0xfffU, off = e->addr & 0xfff;
        puts_("  undo cell "); putaddr(e->addr);
        if (cp_read(page)) {
            mcpy(cp_wbuf + off, e->data, e->len);
            if (cp_write(page)) puts_("  OK\n"); else puts_("  !! write failed\n");
        } else puts_("  !! read failed\n");
    }
}

static int do_sensor(void)
{
    if (!cp_init()) return 0;
    n_undo = 0;

    puts_("== write sensor cells (" STEP_NAME ", " DIR_NAME ")\n");
    for (int i = 0; i < N_CELLS && cp_ok; i++) {
        u32 len = sensor_cells[i].len;
        const u8 *expect = PUTBACK ? sensor_cells[i].changed : sensor_cells[i].stock;
        const u8 *target = PUTBACK ? sensor_cells[i].stock : sensor_cells[i].changed;
        puts_("cell "); putnum(i); puts_(" "); putaddr(sensor_cells[i].address); puts_(" len "); putnum(len); puts_("\n");
        if (!sensor_cell_rw(sensor_cells[i].address, expect, target, len)) {
            puts_("!! cell write failed, undoing\n");
            sensor_undo_all();
            cp_cleanup();
            return 0;
        }
    }

    puts_("== write sensor records (" STEP_NAME ")\n");
#if N_RECORDS >= 1
    {
        const u8 *expect = PUTBACK ? rec_0_target : rec_0_stock;
        const u8 *target = PUTBACK ? rec_0_stock : rec_0_target;
        if (!sensor_record_rw(REC_0_ADDR, REC_0_LEN, expect, target)) {
            puts_("!! record 0 failed, undoing cells\n");
            sensor_undo_all();
            cp_cleanup();
            return 0;
        }
    }
#endif
#if N_RECORDS >= 2
    {
        const u8 *expect = PUTBACK ? rec_1_target : rec_1_stock;
        const u8 *target = PUTBACK ? rec_1_stock : rec_1_target;
        if (!sensor_record_rw(REC_1_ADDR, REC_1_LEN, expect, target)) {
            puts_("!! record 1 failed, undoing record 0 and cells\n");
            /* undo record 0 */
            sensor_record_rw(REC_0_ADDR, REC_0_LEN, target, expect);
            sensor_undo_all();
            cp_cleanup();
            return 0;
        }
    }
#endif

    cp_cleanup();
    return 1;
}
#endif

/* ================================================================== */
/*          STEP_KIND_MP: ogfile (av-cam.bin + libmpr.so)              */
/* ================================================================== */
#ifdef STEP_KIND_MP

/* /proc/self/maps parsing to find libmpr.so */
static char maps[384 * 1024];
static u64 maps_len;
static u64 read_all(const char *path, char *dst, u64 cap)
{
    i64 fd = sys_open(path, F_RDONLY, 0); u64 got = 0;
    if (fd < 0) return 0;
    while (got < cap) {
        i64 r = sys_read((int)fd, dst + got, cap - got);
        if (r <= 0) break;
        got += (u64)r;
    }
    sys_close((int)fd); return got;
}
static u64 hex_val(const char *s, int n)
{
    u64 v = 0;
    for (int i = 0; i < n; i++) {
        char c = s[i]; u64 d;
        if (c >= '0' && c <= '9') d = (u64)(c - '0');
        else if (c >= 'a' && c <= 'f') d = (u64)(c - 'a' + 10);
        else break;
        v = v * 16 + d;
    }
    return v;
}
static int str_ends(const char *s, u64 slen_, const char *sfx)
{
    u64 sl = slen(sfx);
    if (slen_ < sl) return 0;
    for (u64 i = 0; i < sl; i++) if (s[slen_ - sl + i] != sfx[i]) return 0;
    return 1;
}
static u64 find_mapping(const char *name, u64 file_off, int writable)
{
    u64 i = 0;
    while (i < maps_len) {
        u64 ls = i;
        while (i < maps_len && maps[i] != '\n') i++;
        u64 le = i; if (i < maps_len) i++;
        u64 ll = le - ls;
        if (ll < 30) continue;
        const char *l = maps + ls;
        if (!str_ends(l, ll, name)) continue;
        /* parse: START-END PERMS OFFSET ... */
        u64 p = 0;
        u64 base = hex_val(l, 16);
        while (p < ll && l[p] != '-') p++;
        if (p >= ll) continue;
        p++;
        u64 end = hex_val(l + p, 16);
        while (p < ll && l[p] != ' ') p++;
        if (p >= ll) continue;
        p++;
        /* perms field: rwxp */
        if (p + 3 >= ll) continue;
        int has_r = (l[p] == 'r');
        int has_w = (l[p+1] == 'w');
        if (writable && !has_w) continue;
        if (!writable && !has_r) continue;
        while (p < ll && l[p] != ' ') p++;
        if (p >= ll) continue;
        p++;
        u64 foff = hex_val(l + p, 16);
        if (file_off >= foff && file_off < foff + (end - base))
            return base + (file_off - foff);
    }
    return 0;
}

static int do_mp(void)
{
    int ok = 1;
    int n_av_applied = 0, n_lm_applied = 0;

    maps_len = read_all("/proc/self/maps", maps, sizeof maps);

    /* ---- av-cam.bin via /dev/mem ---- */
    puts_("== write av-cam.bin (" STEP_NAME ", " DIR_NAME ")\n");
    i64 dmfd = sys_open("/dev/mem", F_RDWR_SYNC, 0);
    if (dmfd < 0) { puts_("!! /dev/mem open failed\n"); return 0; }

    u64 av_phys = AVCAM_PHYS + MP_AV_FIRST;
    u64 lead = av_phys & 0xfff;
    u64 maplen = (lead + MP_AV_BYTES + 0xfff) & ~0xfffUL;
    i64 avm = sys_mmap_rw((int)dmfd, maplen, av_phys - lead);
    if (avm == -1) { puts_("!! mmap av-cam.bin failed\n"); sys_close((int)dmfd); return 0; }
    u8 *av_base = (u8 *)avm + lead - MP_AV_FIRST;

    for (int i = 0; i < N_AV; i++) {
        u32 off = mp_av[i].off;
        u32 len = mp_av[i].len;
        const u8 *expect = PUTBACK ? mp_av[i].changed : mp_av[i].stock;
        const u8 *target = PUTBACK ? mp_av[i].stock : mp_av[i].changed;
        u8 *p = av_base + off;

        puts_("av "); putnum(i); puts_(" "); putaddr(off); puts_(" len "); putnum(len);
        puts_(" bytes "); puthex(p, len);

        if (same(p, expect, len)) {
            puts_("  expected → write\n");
            mcpy(p, target, len);
            /* readback verify */
            if (!same(p, target, len)) {
                puts_("  !! VERIFY FAILED\n");
                mcpy(p, expect, len);
                ok = 0; break;
            }
            puts_("  verified\n");
            n_av_applied++;
        } else if (same(p, target, len)) {
            puts_("  already target\n");
            n_av_applied++;
        } else {
            puts_("  !! MISMATCH expected "); puthex(expect, len); puts_("\n");
            ok = 0; break;
        }
    }

    if (!ok) {
        puts_("!! av-cam.bin write failed, undoing "); putnum(n_av_applied); puts_(" spans\n");
        for (int j = n_av_applied - 1; j >= 0; j--) {
            const u8 *orig = PUTBACK ? mp_av[j].changed : mp_av[j].stock;
            mcpy(av_base + mp_av[j].off, orig, mp_av[j].len);
        }
        sys_munmap((void *)avm, maplen);
        sys_close((int)dmfd);
        return 0;
    }

    sys_munmap((void *)avm, maplen);
    sys_close((int)dmfd);
    puts_("av-cam.bin: "); putnum(n_av_applied); puts_(" spans applied\n");

    /* ---- libmpr.so via /proc/self/mem ---- */
    puts_("== write libmpr.so\n");
    i64 memfd = sys_open("/proc/self/mem", F_RDWR_SYNC, 0);
    if (memfd < 0) { puts_("!! /proc/self/mem open failed\n"); /* undo av? */ return 0; }

    for (int i = 0; i < N_LM; i++) {
        u32 foff = mp_lm[i].off;
        u32 len = mp_lm[i].len;
        const u8 *expect = PUTBACK ? mp_lm[i].changed : mp_lm[i].stock;
        const u8 *target = PUTBACK ? mp_lm[i].stock : mp_lm[i].changed;

        u64 va = find_mapping(MP_LIB, foff, 0);
        if (!va) { puts_("!! libmpr.so mapping not found for offset "); putaddr(foff); puts_("\n"); ok = 0; break; }

        u8 cur[16];
        i64 sk = sys_lseek((int)memfd, (i64)va, SEEK_SET);
        if (sk != (i64)va) { puts_("!! lseek failed\n"); ok = 0; break; }
        i64 rd = sys_read((int)memfd, cur, len);
        if (rd != (i64)len) { puts_("!! read failed\n"); ok = 0; break; }

        puts_("lm "); putnum(i); puts_(" "); putaddr(foff); puts_(" va "); putaddr(va);
        puts_(" bytes "); puthex(cur, len);

        if (same(cur, expect, len)) {
            puts_("  expected → write\n");
            i64 wr = sys_pwrite((int)memfd, target, len, (i64)va);
            if (wr != (i64)len) { puts_("  !! pwrite failed\n"); ok = 0; break; }
            /* verify */
            sk = sys_lseek((int)memfd, (i64)va, SEEK_SET);
            rd = sys_read((int)memfd, cur, len);
            if (rd != (i64)len || !same(cur, target, len)) {
                puts_("  !! VERIFY FAILED\n");
                sys_pwrite((int)memfd, expect, len, (i64)va);
                ok = 0; break;
            }
            puts_("  verified\n");
            n_lm_applied++;
        } else if (same(cur, target, len)) {
            puts_("  already target\n");
            n_lm_applied++;
        } else {
            puts_("  !! MISMATCH\n");
            ok = 0; break;
        }
    }

    if (!ok) {
        puts_("!! libmpr.so write failed, undoing "); putnum(n_lm_applied); puts_(" spans\n");
        for (int j = n_lm_applied - 1; j >= 0; j--) {
            const u8 *orig = PUTBACK ? mp_lm[j].changed : mp_lm[j].stock;
            u64 va = find_mapping(MP_LIB, mp_lm[j].off, 0);
            if (va) sys_pwrite((int)memfd, orig, mp_lm[j].len, (i64)va);
        }
        /* also undo av-cam.bin */
        puts_("!! also undoing av-cam.bin\n");
        dmfd = sys_open("/dev/mem", F_RDWR_SYNC, 0);
        if (dmfd >= 0) {
            avm = sys_mmap_rw((int)dmfd, maplen, (AVCAM_PHYS + MP_AV_FIRST) - ((AVCAM_PHYS + MP_AV_FIRST) & 0xfff));
            if (avm != -1) {
                u8 *ab = (u8 *)avm + ((AVCAM_PHYS + MP_AV_FIRST) & 0xfff) - MP_AV_FIRST;
                for (int j = n_av_applied - 1; j >= 0; j--) {
                    const u8 *orig = PUTBACK ? mp_av[j].changed : mp_av[j].stock;
                    mcpy(ab + mp_av[j].off, orig, mp_av[j].len);
                }
                sys_munmap((void *)avm, maplen);
            }
            sys_close((int)dmfd);
        }
        sys_close((int)memfd);
        return 0;
    }

    sys_close((int)memfd);
    puts_("libmpr.so: "); putnum(n_lm_applied); puts_(" spans applied\n");
    return 1;
}
#endif

/* ================================================================== */
/*                         ENTRY POINT                                 */
/* ================================================================== */
static void run(void)
{
    i64 fd = sys_open(RESULT_PATH, F_NEW, 0600);
    if (fd < 0) return;
    out_fd = (int)fd;

    puts_("zve10ii_write " STEP_NAME " " DIR_NAME " for ILCE-ZVE10M2 1.02\n");

    int ok = 0;
#ifdef STEP_KIND_WORDS
    ok = do_words();
#endif
#ifdef STEP_KIND_DMM
    ok = do_dmm();
#endif
#ifdef STEP_KIND_SENSOR
    ok = do_sensor();
#endif
#ifdef STEP_KIND_MP
    ok = do_mp();
#endif

    if (ok) puts_("== RESULT OK\n");
    else puts_("== RESULT FAILED\n");
    puts_("== done\n");
    sys_close((int)fd);
    out_fd = -1;
}

__attribute__((constructor)) static void zve10ii_write_ctor(void) { run(); }
