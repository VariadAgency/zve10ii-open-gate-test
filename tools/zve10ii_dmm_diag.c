/*
 * zve10ii_dmm_diag v2: fast READ-ONLY diagnostic for DMM addresses.
 * Only reads the essential pointers and a small area around them.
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
static i64 sys_open(const char *p, int flags, int mode) { return sc(NR_openat, AT_FDCWD, (i64)p, flags, mode, 0, 0); }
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

static const u8 *cp_buf;
static u64 cp_phys;
static int cp_ok;
static u32 last_pg;

static int cp_page(u32 page) {
    if (!cp_ok || (page & 0xfff) || page < CP_LO || page >= CP_HI) return 0;
    if (page == last_pg) return 1;
    u32 r = sen_dma_transfer(0, page, cp_phys, CP_PAGE);
    if (r) { cp_ok = 0; return 0; }
    last_pg = page;
    return 1;
}

static int cp_read4(u32 addr, u32 *out) {
    u32 page = addr & ~0xfffU, off = addr & 0xfff;
    if (off + 4 > CP_PAGE) return 0;
    if (!cp_page(page)) return 0;
    *out = (u32)cp_buf[off] | ((u32)cp_buf[off+1]<<8) | ((u32)cp_buf[off+2]<<16) | ((u32)cp_buf[off+3]<<24);
    return 1;
}

#define ADDR_G_WS     0x01638724U
#define ADDR_G_UNITS  0x01638278U
#define DESIGN_UNIT_BASE 0x02148f1cU
#define TARGET_KEY    0x057fU
#define STOCK_SIZE    20189696U

static void run(void)
{
    i64 fd = sys_open(RESULT_PATH, F_NEW, 0600);
    if (fd < 0) return;
    out_fd = (int)fd;

    puts_("dmm_diag v2 ZVE10M2 1.02\n");

    u32 handle = 0;
    cp_phys = cam_dmm_alloc(CP_PAGE, &handle);
    if (!cp_phys) { puts_("!! alloc fail\n"); goto done; }
    puts_("buf "); putaddr(cp_phys); puts_("\n");
    if ((cp_phys & 0x3f) || cp_phys < RAM_LO || cp_phys + CP_PAGE > RAM_HI) {
        puts_("!! bad buf\n"); cam_dmm_free(handle); goto done;
    }

    i64 mfd = sys_open("/dev/mem", F_RDONLY_SYNC, 0);
    if (mfd < 0) { puts_("!! /dev/mem\n"); cam_dmm_free(handle); goto done; }
    u64 lead = cp_phys & 0xfff, maplen = (lead + CP_PAGE + 0xfff) & ~0xfffUL;
    i64 m = sys_mmap_ro((int)mfd, maplen, cp_phys - lead);
    if (m == -1) { puts_("!! mmap\n"); sys_close((int)mfd); cam_dmm_free(handle); goto done; }
    cp_buf = (const u8 *)m + lead;
    cp_ok = 1;
    last_pg = 0;

    /* 1) G_WS and G_UNITS pointers */
    u32 g_ws = 0, g_units = 0;
    puts_("\n== Pointers\n");
    if (cp_read4(ADDR_G_WS, &g_ws)) { puts_("G_WS "); putaddr(ADDR_G_WS); puts_(" = "); putaddr(g_ws); puts_("\n"); }
    else puts_("!! G_WS fail\n");
    if (cp_read4(ADDR_G_UNITS, &g_units)) { puts_("G_UNITS "); putaddr(ADDR_G_UNITS); puts_(" = "); putaddr(g_units); puts_("\n"); }
    else puts_("!! G_UNITS fail\n");

    /* 2) Header at G_UNITS */
    if (g_units >= CP_LO && g_units < CP_HI) {
        puts_("\n== G_UNITS header (20 words)\n");
        last_pg = 0;
        for (int i = 0; i < 20; i++) {
            u32 v = 0, a = g_units + (u32)(i * 4);
            if (cp_read4(a, &v)) { puts_("  +"); putnum(i*4); puts_(": "); putaddr(v); puts_("\n"); }
        }
    }

    /* 3) Scan from G_UNITS for key 0x57f — 2048 recs max, page-cached */
    if (g_units >= CP_LO && g_units < CP_HI) {
        puts_("\n== Scan key 0x57f (2048 recs)\n");
        int found = 0;
        for (u32 idx = 0; idx < 2048 && cp_ok; idx++) {
            u32 key = 0, addr = g_units + idx * 20;
            if (!cp_read4(addr, &key)) break;
            if (key == TARGET_KEY || key == 0x0634 || key == 0x0635) {
                u32 f1=0,f2=0,size=0,f4=0;
                cp_read4(addr+4, &f1);
                cp_read4(addr+8, &f2);
                cp_read4(addr+12, &size);
                cp_read4(addr+16, &f4);
                puts_("  idx="); putnum((i64)idx);
                puts_(" key="); putaddr(key);
                puts_(" @"); putaddr(addr);
                puts_(" size="); putnum((i64)size);
                puts_(" ("); putaddr(size); puts_(")");
                if (key == TARGET_KEY && size == STOCK_SIZE) puts_(" STOCK");
                puts_("\n");
                if (key == TARGET_KEY) found++;
            }
        }
        puts_("found "); putnum(found); puts_(" key-0x57f\n");
    }

    /* 4) Design site addresses */
    puts_("\n== Design sites\n");
    static const u32 da[] = { 0x0214d424U, 0x0214d438U, 0x0214d44cU, 0x0214d4ecU };
    for (int i = 0; i < 4; i++) {
        u32 v = 0;
        last_pg = 0;
        if (cp_read4(da[i], &v)) { puts_("  "); putaddr(da[i]); puts_(" = "); putaddr(v); puts_(" ("); putnum((i64)v); puts_(")\n"); }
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
