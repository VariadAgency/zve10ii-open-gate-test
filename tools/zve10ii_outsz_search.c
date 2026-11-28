/*
 * zve10ii_outsz_search: scan for the movie size table entry 3840x2160.
 * Searches for the 4-byte pattern 0x08700F00 (LE u16 pair: 3840, 2160)
 * in a range around the design table base 0x015fedd8.
 * Also searches for the 2-byte width 0x0F00 (3840) independently.
 */

#define RESULT_PATH "/tmp_wbshd/write_result.txt"
#define TOTAL_CAP  (64 * 1024)
#define CP_PAGE 4096U
#define CP_LO 0x108000U
#define CP_HI 0x10000000U
#define RAM_LO 0x400000000UL
#define RAM_HI 0x500000000UL

typedef unsigned char u8;
typedef unsigned int u32;
typedef unsigned long u64;
typedef long i64;

#define NR_openat 56
#define NR_close 57
#define NR_write 64
#define NR_mmap 222
#define NR_munmap 215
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
#define F_RDONLY_SYNC (0 | 0x101000)
#define F_NEW (1 | 0x40 | 0x80)
static i64 sys_open(const char *p, int f, int m) { return sc(NR_openat, AT_FDCWD, (i64)p, f, m, 0, 0); }
static i64 sys_write(int fd, const void *b, u64 n) { return sc(NR_write, fd, (i64)b, (i64)n, 0, 0, 0); }
static i64 sys_close(int fd) { return sc(NR_close, fd, 0, 0, 0, 0, 0); }
static i64 sys_mmap_ro(int fd, u64 len, u64 off) {
    i64 r = sc(NR_mmap, 0, (i64)len, 1, 1, fd, (i64)off);
    return (r < 0 && r > -4096) ? -1 : r;
}
static i64 sys_munmap(void *p, u64 len) { return sc(NR_munmap, (i64)p, (i64)len, 0, 0, 0, 0); }

static int out_fd = -1;
static u64 out_total;
static u64 slen(const char *s) { u64 n = 0; while (s[n]) n++; return n; }
static void put(const void *b, u64 n) {
    if (out_fd < 0 || out_total >= TOTAL_CAP) return;
    if (n > TOTAL_CAP - out_total) n = TOTAL_CAP - out_total;
    const u8 *p = b;
    while (n) { i64 w = sys_write(out_fd, p, n); if (w <= 0) { out_fd = -1; return; } p += w; n -= (u64)w; out_total += (u64)w; }
}
static void puts_(const char *s) { put(s, slen(s)); }
static void puthex8(const u8 *b, u64 n) {
    static const char d[] = "0123456789abcdef";
    char t[2]; for (u64 i = 0; i < n; i++) { t[0] = d[b[i]>>4]; t[1] = d[b[i]&15]; put(t, 2); }
}
static void putaddr(u64 v) {
    u8 a[8]; for (int i = 0; i < 8; i++) a[i] = (u8)(v >> (8*(7-i)));
    int k = 0; while (k < 7 && !a[k]) k++;
    puts_("0x"); puthex8(a+k, (u64)(8-k));
}
static void putnum(i64 v) {
    char t[24]; int i = 23; int neg = v<0; u64 u = neg ? (u64)(-v) : (u64)v;
    t[i] = 0; do { t[--i] = (char)('0' + u%10); u /= 10; } while (u);
    if (neg) t[--i] = '-'; puts_(t+i);
}

extern u64 cam_dmm_alloc(u32 size, u32 *handle) __asm__("_Z9dmm_allocjPj");
extern u64 cam_dmm_free(u32 handle) __asm__("_Z8dmm_freej");
extern u32 sen_dma_transfer(u32 dir, u64 src, u64 dst, u32 size);

static u8 *cp_buf;
static u64 cp_phys;

/* 3840x2160 as u16 LE pair: 0x00, 0x0F, 0x70, 0x08 → u32 = 0x08700F00 */
#define SIZE_4K 0x08700F00U

static void run(void)
{
    i64 fd = sys_open(RESULT_PATH, F_NEW, 0600);
    if (fd < 0) return;
    out_fd = (int)fd;
    puts_("outsz_search ZVE10M2 1.02\n");

    u32 handle = 0;
    cp_phys = cam_dmm_alloc(CP_PAGE, &handle);
    if (!cp_phys || (cp_phys & 0x3f) || cp_phys < RAM_LO || cp_phys + CP_PAGE > RAM_HI) {
        puts_("!! alloc\n"); goto done;
    }

    i64 mfd = sys_open("/dev/mem", F_RDONLY_SYNC, 0);
    if (mfd < 0) { puts_("!! /dev/mem\n"); cam_dmm_free(handle); goto done; }
    u64 lead = cp_phys & 0xfff, maplen = (lead + CP_PAGE + 0xfff) & ~0xfffUL;
    i64 m = sys_mmap_ro((int)mfd, maplen, cp_phys - lead);
    if (m == -1) { puts_("!! mmap\n"); sys_close((int)mfd); cam_dmm_free(handle); goto done; }
    cp_buf = (u8 *)m + lead;

    /* Scan: ±256 KB around 0x015fee70 (design write site) */
    u32 center = 0x015fee70U;
    u32 scan_lo = (center - 0x40000U) & ~0xfffU;
    u32 scan_hi = ((center + 0x40000U) + 0xfffU) & ~0xfffU;
    if (scan_lo < CP_LO) scan_lo = CP_LO;
    if (scan_hi > CP_HI) scan_hi = CP_HI;

    puts_("scan "); putaddr(scan_lo); puts_(".."); putaddr(scan_hi); puts_(" for 3840x2160\n\n");

    int hits = 0;
    for (u32 page = scan_lo; page < scan_hi && hits < 32; page += CP_PAGE) {
        u32 r = sen_dma_transfer(0, page, cp_phys, CP_PAGE);
        if (r) continue;

        for (u32 off = 0; off + 4 <= CP_PAGE; off += 4) {
            u32 val = (u32)cp_buf[off] | ((u32)cp_buf[off+1]<<8) | ((u32)cp_buf[off+2]<<16) | ((u32)cp_buf[off+3]<<24);
            if (val == SIZE_4K) {
                u32 addr = page + off;
                puts_("HIT "); putaddr(addr);
                /* context: 4 u32s before and 6 after */
                for (int d = -4; d <= 6; d++) {
                    int pos = (int)off + d * 4;
                    if (pos >= 0 && pos + 4 <= (int)CP_PAGE) {
                        u32 cv = (u32)cp_buf[pos] | ((u32)cp_buf[pos+1]<<8) | ((u32)cp_buf[pos+2]<<16) | ((u32)cp_buf[pos+3]<<24);
                        if (d == 0) puts_(" ["); else puts_(" ");
                        putaddr(cv);
                        if (d == 0) puts_("]");
                    }
                }
                puts_("\n");
                hits++;
            }
        }
    }
    puts_("total: "); putnum(hits); puts_(" hits\n");

    /* Also dump the design area: 0x015fee38 to 0x015feeb8 (128 bytes) */
    puts_("\n== Design table region (0x015fee38..0x015feeb8)\n");
    u32 dump_base = 0x015fee38U;
    u32 dump_page = dump_base & ~0xfffU;
    u32 r2 = sen_dma_transfer(0, dump_page, cp_phys, CP_PAGE);
    if (!r2) {
        for (u32 a = dump_base; a < 0x015feeb8U; a += 4) {
            u32 off = a - dump_page;
            u32 v = (u32)cp_buf[off] | ((u32)cp_buf[off+1]<<8) | ((u32)cp_buf[off+2]<<16) | ((u32)cp_buf[off+3]<<24);
            puts_("  "); putaddr(a); puts_(" = "); putaddr(v); puts_("\n");
        }
    }

    sys_munmap((void *)m, maplen);
    sys_close((int)mfd);
    cam_dmm_free(handle);

    puts_("\nRESULT OK\n");
done:
    puts_("done\n");
    sys_close((int)fd);
    out_fd = -1;
}

__attribute__((constructor)) static void ctor(void) { run(); }
