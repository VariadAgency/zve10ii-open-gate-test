/*
 * zve10ii_maps_diag: dump /proc/self/maps to find libmpr.so mappings.
 * Also search for the target file offsets 0x1fd690 and 0x2a7f86.
 */

#define RESULT_PATH "/tmp_wbshd/write_result.txt"
#define TOTAL_CAP  (64 * 1024)

typedef unsigned char u8;
typedef unsigned int u32;
typedef unsigned long u64;
typedef long i64;

#define NR_openat 56
#define NR_close 57
#define NR_read 63
#define NR_write 64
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
#define F_NEW (1 | 0x40 | 0x80)
static i64 sys_open(const char *p, int f, int m) { return sc(NR_openat, AT_FDCWD, (i64)p, f, m, 0, 0); }
static i64 sys_read(int fd, void *b, u64 n) { return sc(NR_read, fd, (i64)b, (i64)n, 0, 0, 0); }
static i64 sys_write(int fd, const void *b, u64 n) { return sc(NR_write, fd, (i64)b, (i64)n, 0, 0, 0); }
static i64 sys_close(int fd) { return sc(NR_close, fd, 0, 0, 0, 0, 0); }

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
static void putnum(i64 v) {
    char t[24]; int i = 23; int neg = v<0; u64 u = neg ? (u64)(-v) : (u64)v;
    t[i] = 0; do { t[--i] = (char)('0' + u%10); u /= 10; } while (u);
    if (neg) t[--i] = '-'; puts_(t+i);
}

static char maps[384 * 1024];

static int contains(const char *hay, u64 hlen, const char *needle)
{
    u64 nlen = slen(needle);
    if (hlen < nlen) return 0;
    for (u64 i = 0; i <= hlen - nlen; i++) {
        u64 j;
        for (j = 0; j < nlen; j++) if (hay[i+j] != needle[j]) break;
        if (j == nlen) return 1;
    }
    return 0;
}

static void run(void)
{
    i64 fd = sys_open(RESULT_PATH, F_NEW, 0600);
    if (fd < 0) return;
    out_fd = (int)fd;
    puts_("maps_diag ZVE10M2 1.02\n\n");

    /* read /proc/self/maps */
    i64 mfd = sys_open("/proc/self/maps", F_RDONLY, 0);
    if (mfd < 0) { puts_("!! /proc/self/maps open failed\n"); goto done; }
    u64 got = 0;
    while (got < sizeof(maps)) {
        i64 r = sys_read((int)mfd, maps + got, sizeof(maps) - got);
        if (r <= 0) break;
        got += (u64)r;
    }
    sys_close((int)mfd);
    puts_("maps: "); putnum((i64)got); puts_(" bytes\n\n");

    /* dump all lines containing "mpr" or "libmpr" or ".so" */
    puts_("== lines with 'mpr' or '.so':\n");
    u64 i = 0;
    int count = 0;
    while (i < got) {
        u64 ls = i;
        while (i < got && maps[i] != '\n') i++;
        u64 le = i; if (i < got) i++;
        u64 ll = le - ls;
        if (contains(maps + ls, ll, "mpr") || contains(maps + ls, ll, ".so")) {
            put(maps + ls, ll);
            puts_("\n");
            count++;
        }
    }
    puts_("matched "); putnum(count); puts_(" lines\n\n");

    /* dump first 50 lines of maps for context */
    puts_("== first 80 lines of /proc/self/maps:\n");
    i = 0;
    int n = 0;
    while (i < got && n < 80) {
        u64 ls = i;
        while (i < got && maps[i] != '\n') i++;
        u64 le = i; if (i < got) i++;
        put(maps + ls, le - ls);
        puts_("\n");
        n++;
    }

    puts_("\nRESULT OK\n");
done:
    puts_("done\n");
    sys_close((int)fd);
    out_fd = -1;
}

__attribute__((constructor)) static void ctor(void) { run(); }
