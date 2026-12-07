/* Headless ClownMDEmu driver: ROM + step file -> PNG snapshots and RAM peeks.
 * No window, no audio. Step syntax matches tests/mame/harness.lua:
 *   wait N | press BUTTON [N] | snap NAME | peek8/16/32 ADDR | dumpram FILE | exit
 * Added for tools/clownmdemu_m1.py (the original steps behave as before):
 *   poke8/16/32 ADDR VAL | hold BUTTON | release BUTTON | releaseall | waitram8/16 ADDR VAL TIMEOUT (TIMEOUT line, exit 3)
 *   | trywait8/16 ADDR VAL TIMEOUT (prints TRYWAIT-TIMEOUT, goes on) | readram ADDR LEN (hex string) | autowin 0|1
 *   | walk DIR X Y [T] [EXTRA]  (hold DIR until the hero is on X,Y = $FFE800/2, then EXTRA more frames; prints walk OK|TIMEOUT x y)
 * autowin 1: while a battle is on (overworld flag $FFE472 = 0 and the unit tables $FFE630/$FFE635 filled) the enemy unit types
 * $FFE635-9 are set to 0xFF every frame: the forced win of tools/completion/runner.lua, without a debugger.
 * STEPFILE "-" reads steps from stdin (interactive: every step answers with its output lines and then "ok", flushed).
 * Usage: clownmdemu-harness ROM STEPFILE [OUTDIR]   (snapshots go to OUTDIR/snap/) */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <strings.h>
#include <sys/stat.h>

#include "clownmdemu.h"

#define MAXW 320
#define MAXH 240

static ClownMDEmu emu;
static uint16_t palette[3 * 64];           /* RGB444 as 0x0BGR */
static uint8_t fb[MAXH][MAXW][3];
static int screen_w = 320, screen_h = 224;
static unsigned held;                      /* bitmask of ClownMDEmu_Button */
static long frame;
static cc_s16l audio_scratch[1 << 17];

static void colour_updated(void *u, cc_u16f i, cc_u16f c) { (void)u; palette[i % 192] = (uint16_t)c; }

static void scanline(void *u, cc_u16f y, const cc_u8l *px, cc_u16f l, cc_u16f r, cc_u16f w, cc_u16f h)
{
  cc_u16f x;
  (void)u;
  screen_w = w; screen_h = h;
  if (y >= MAXH) return;
  for (x = l; x < r && x < MAXW; x++) {
    uint16_t c = palette[px[x] % 192];
    fb[y][x][0] = (c & 0xF) * 17;
    fb[y][x][1] = ((c >> 4) & 0xF) * 17;
    fb[y][x][2] = ((c >> 8) & 0xF) * 17;
  }
}

static cc_bool input(void *u, cc_u8f player, ClownMDEmu_Button b)
{
  (void)u;
  return player == 0 && ((held >> b) & 1);
}

#define AUDIO(name) static void name(void *u, ClownMDEmu *e, size_t n, void (*gen)(ClownMDEmu *, cc_s16l *, size_t)) \
  { (void)u; while (n) { size_t k = n > 4096 ? 4096 : n; gen(e, audio_scratch, k); n -= k; } }
AUDIO(fm_audio) AUDIO(psg_audio) AUDIO(pcm_audio) AUDIO(cdda_audio)

static void cd_seeked(void *u, cc_u32f s) { (void)u; (void)s; }
static void cd_sector_read(void *u, cc_u16l *b) { (void)u; (void)b; }
static cc_bool cd_track_seeked(void *u, cc_u16f t, ClownMDEmu_CDDAMode m) { (void)u; (void)t; (void)m; return 0; }
static size_t cd_audio_read(void *u, cc_s16l *b, size_t n) { (void)u; (void)b; (void)n; return 0; }
static cc_bool sf_open(void *u, const char *f) { (void)u; (void)f; return 0; }
static cc_s16f sf_read(void *u) { (void)u; return -1; }
static void sf_write(void *u, cc_u8f b) { (void)u; (void)b; }
static void sf_close(void *u) { (void)u; }
static cc_bool sf_remove(void *u, const char *f) { (void)u; (void)f; return 0; }
static cc_bool sf_size(void *u, const char *f, size_t *s) { (void)u; (void)f; (void)s; return 0; }

/* ---- minimal PNG writer (stored deflate blocks) ---- */
static uint32_t crc_table[256];
static void crc_init(void)
{
  uint32_t n, k, c;
  for (n = 0; n < 256; n++) { c = n; for (k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320u ^ (c >> 1) : c >> 1; crc_table[n] = c; }
}
static uint32_t crc_upd(uint32_t c, const uint8_t *b, size_t n)
{
  while (n--) c = crc_table[(c ^ *b++) & 255] ^ (c >> 8);
  return c;
}
static void put32(uint8_t *p, uint32_t v) { p[0] = v >> 24; p[1] = v >> 16; p[2] = v >> 8; p[3] = v; }
static void chunk(FILE *f, const char *type, const uint8_t *d, uint32_t n)
{
  uint8_t h[8], t[4];
  uint32_t c;
  put32(h, n); memcpy(h + 4, type, 4);
  fwrite(h, 1, 8, f); if (n) fwrite(d, 1, n, f);
  c = crc_upd(0xFFFFFFFFu, (const uint8_t *)type, 4);
  if (n) c = crc_upd(c, d, n);
  put32(t, ~c); fwrite(t, 1, 4, f);
}
static int write_png(const char *path, int w, int h)
{
  size_t rawn = (size_t)h * (1 + (size_t)w * 3), pos = 0, outn, o = 0;
  uint8_t *raw = malloc(rawn), *z;
  uint32_t a = 1, b = 0;
  uint8_t ihdr[13];
  FILE *f;
  int y;
  size_t i;
  for (y = 0; y < h; y++) { raw[pos++] = 0; memcpy(raw + pos, fb[y], (size_t)w * 3); pos += (size_t)w * 3; }
  outn = 2 + rawn + (rawn / 65535 + 1) * 5 + 4;
  z = malloc(outn);
  z[o++] = 0x78; z[o++] = 0x01;
  for (i = 0; i < rawn || i == 0; ) {
    size_t n = rawn - i > 65535 ? 65535 : rawn - i;
    z[o++] = (i + n >= rawn); z[o++] = n; z[o++] = n >> 8; z[o++] = ~n; z[o++] = (~n) >> 8;
    memcpy(z + o, raw + i, n); o += n; i += n;
    if (i >= rawn) break;
  }
  for (i = 0; i < rawn; i++) { a = (a + raw[i]) % 65521; b = (b + a) % 65521; }
  put32(z + o, (b << 16) | a); o += 4;
  f = fopen(path, "wb");
  if (!f) { free(raw); free(z); return -1; }
  fwrite("\x89PNG\r\n\x1a\n", 1, 8, f);
  put32(ihdr, w); put32(ihdr + 4, h); ihdr[8] = 8; ihdr[9] = 2; ihdr[10] = ihdr[11] = ihdr[12] = 0;
  chunk(f, "IHDR", ihdr, 13); chunk(f, "IDAT", z, o); chunk(f, "IEND", NULL, 0);
  fclose(f); free(raw); free(z);
  return 0;
}

/* ---- memory peeks: 68000 work RAM at FF0000-FFFFFF; state.m68k.ram is host-order words ---- */
static unsigned ram8(unsigned a) { unsigned w = emu.state.m68k.ram[(a & 0xFFFF) >> 1]; return (a & 1) ? w & 0xFF : w >> 8; }

static int button_by_name(const char *s)
{
  static const char *names[] = {"Up", "Down", "Left", "Right", "A", "B", "C", "X", "Y", "Z", "Start", "Mode"};
  int i;
  for (i = 0; i < 12; i++) if (!strcasecmp(s, names[i])) return i;
  return -1;
}

static int autowin;

static void ram_write8(unsigned a, unsigned v)
{
  unsigned short *w = &emu.state.m68k.ram[(a & 0xFFFF) >> 1];
  *w = (a & 1) ? (*w & 0xFF00) | (v & 0xFF) : (*w & 0x00FF) | ((v & 0xFF) << 8);
}

static void do_autowin(void)
{
  unsigned k;
  if (ram8(0xFFE472) != 0 || ram8(0xFFE630) == 0xFF || ram8(0xFFE635) == 0xFF) return;
  for (k = 0; k < 5; k++) ram_write8(0xFFE635 + k, 0xFF);
}

static void run_frames(long n)
{
  while (n-- > 0) { ClownMDEmu_Iterate(&emu); frame++; if (autowin) do_autowin(); }
}

int main(int argc, char **argv)
{
  ClownMDEmu_InitialConfiguration cfg;
  ClownMDEmu_Callbacks cb;
  const char *outdir = argc > 3 ? argv[3] : "build/clownmdemu";
  char path[1024], line[512];
  int interactive;
  uint8_t *rom; uint16_t *words;
  long len, i;
  FILE *f;

  if (argc < 3) { fprintf(stderr, "usage: %s ROM STEPFILE [OUTDIR]\n", argv[0]); return 2; }
  f = fopen(argv[1], "rb");
  if (!f) { perror(argv[1]); return 1; }
  fseek(f, 0, SEEK_END); len = ftell(f); fseek(f, 0, SEEK_SET);
  rom = malloc(len + 2); memset(rom, 0, len + 2);
  if (fread(rom, 1, len, f) != (size_t)len) { perror("read"); return 1; }
  fclose(f);
  words = malloc((len / 2 + 1) * sizeof *words);
  for (i = 0; i < len / 2 + 1; i++) words[i] = (uint16_t)(rom[2 * i] << 8 | rom[2 * i + 1]);

  crc_init();
  ClownMDEmu_Constant_Initialise();
  memset(&cfg, 0, sizeof cfg); memset(&cb, 0, sizeof cb);
  cfg.general.region = CLOWNMDEMU_REGION_OVERSEAS;
  cfg.general.tv_standard = CLOWNMDEMU_TV_STANDARD_NTSC;
  cb.colour_updated = colour_updated; cb.scanline_rendered = scanline; cb.input_requested = input;
  cb.fm_audio_to_be_generated = fm_audio; cb.psg_audio_to_be_generated = psg_audio;
  cb.pcm_audio_to_be_generated = pcm_audio; cb.cdda_audio_to_be_generated = cdda_audio;
  cb.cd_seeked = cd_seeked; cb.cd_sector_read = cd_sector_read; cb.cd_track_seeked = cd_track_seeked; cb.cd_audio_read = cd_audio_read;
  cb.save_file_opened_for_reading = sf_open; cb.save_file_read = sf_read; cb.save_file_opened_for_writing = sf_open;
  cb.save_file_written = sf_write; cb.save_file_closed = sf_close; cb.save_file_removed = sf_remove; cb.save_file_size_obtained = sf_size;
  ClownMDEmu_Initialise(&emu, &cfg, &cb);
  ClownMDEmu_SetCartridge(&emu, words, (cc_u32f)(len / 2));
  ClownMDEmu_HardReset(&emu, cc_true, cc_false);

  snprintf(path, sizeof path, "%s/snap", outdir);
  { char cmd[1100]; snprintf(cmd, sizeof cmd, "mkdir -p '%s'", path); if (system(cmd)) return 1; }

  interactive = !strcmp(argv[2], "-");
  f = interactive ? stdin : fopen(argv[2], "r");
  if (!f) { perror(argv[2]); return 1; }
  if (interactive) setvbuf(stdout, NULL, _IOLBF, 0);
  while (fgets(line, sizeof line, f)) {
    char *op, *a1, *a2, *a3, *a4, *a5, *hash = strchr(line, '#');
    if (hash) *hash = 0;
    op = strtok(line, " \t\r\n"); if (!op) continue;
    a1 = strtok(NULL, " \t\r\n"); a2 = strtok(NULL, " \t\r\n");
    a3 = strtok(NULL, " \t\r\n"); a4 = strtok(NULL, " \t\r\n"); a5 = strtok(NULL, " \t\r\n");
    if (!strcmp(op, "wait") && a1) run_frames(atol(a1));
    else if (!strcmp(op, "press") && a1) {
      int b = button_by_name(a1);
      if (b < 0) { fprintf(stderr, "warn: no button %s\n", a1); if (interactive) { printf("ok\n"); fflush(stdout); } continue; }
      held |= 1u << b; run_frames(a2 ? atol(a2) : 4); held &= ~(1u << b); run_frames(2);
    } else if (!strcmp(op, "snap") && a1) {
      snprintf(path, sizeof path, "%s/snap/%s.png", outdir, a1);
      write_png(path, screen_w, screen_h);
      printf("snap\t%s\tframe\t%ld\t%dx%d\n", a1, frame, screen_w, screen_h);
    } else if ((!strcmp(op, "peek8") || !strcmp(op, "peek16") || !strcmp(op, "peek32")) && a1) {
      unsigned long ad = strtoul(a1, NULL, 16), v = 0; int nb = op[4] == '8' ? 1 : op[4] == '1' ? 2 : 4, k;
      for (k = 0; k < nb; k++) v = v << 8 | ram8((unsigned)(ad + k));
      printf("%s\t%s\t%lX\t%lu\n", op, a1, v, v);
    } else if (!strcmp(op, "dumpram") && a1) {
      FILE *o; unsigned a;
      snprintf(path, sizeof path, "%s/%s", outdir, a1);
      o = fopen(path, "wb");
      if (o) { for (a = 0; a < 0x10000; a++) fputc(ram8(a), o); fclose(o); }
      printf("dumpram\t%s\tframe\t%ld\n", a1, frame);
    } else if ((!strcmp(op, "poke8") || !strcmp(op, "poke16") || !strcmp(op, "poke32")) && a1 && a2) {
      unsigned long ad = strtoul(a1, NULL, 16), v = strtoul(a2, NULL, 16); int nb = op[4] == '8' ? 1 : op[4] == '1' ? 2 : 4, k;
      for (k = 0; k < nb; k++) ram_write8((unsigned)(ad + k), (unsigned)(v >> (8 * (nb - 1 - k))));
    } else if (!strcmp(op, "hold") && a1) {
      int b = button_by_name(a1);
      if (b < 0) fprintf(stderr, "warn: no button %s\n", a1); else held |= 1u << b;
    } else if (!strcmp(op, "release") && a1) {
      int b = button_by_name(a1);
      if (b < 0) fprintf(stderr, "warn: no button %s\n", a1); else held &= ~(1u << b);
    } else if (!strcmp(op, "releaseall")) held = 0;
    else if ((!strcmp(op, "waitram8") || !strcmp(op, "trywait8") || !strcmp(op, "waitram16")) && a1 && a2 && a3) {
      unsigned long ad = strtoul(a1, NULL, 16), want = strtoul(a2, NULL, 16), t = strtoul(a3, NULL, 10), got = 0;
      int wide = op[strlen(op) - 1] == '6';
      for (;;) {
        got = wide ? (ram8((unsigned)ad) << 8 | ram8((unsigned)ad + 1)) : ram8((unsigned)ad);
        if (got == want || t == 0) break;
        run_frames(1); t--;
      }
      if (got != want) {
        printf("%s\t%s\twanted %s got %lX frame %ld\n", op[0] == 't' ? "TRYWAIT-TIMEOUT" : "TIMEOUT", a1, a2, got, frame);
        if (op[0] != 't') { fflush(stdout); return 3; }
      }
    } else if (!strcmp(op, "readram") && a1 && a2) {
      unsigned long ad = strtoul(a1, NULL, 16), n = strtoul(a2, NULL, 10), k;
      printf("readram\t%s\t", a1);
      for (k = 0; k < n; k++) printf("%02X", ram8((unsigned)(ad + k)));
      printf("\n");
    } else if (!strcmp(op, "autowin") && a1) autowin = atoi(a1);
    else if (!strcmp(op, "walk") && a1 && a2 && a3) {
      int b = button_by_name(a1), ok = 0; long t = a4 ? atol(a4) : 240, extra = a5 ? atol(a5) : 8, fr, arrived = -1;
      unsigned tx = (unsigned)atoi(a2), ty = (unsigned)atoi(a3);
      if (b < 0) { fprintf(stderr, "warn: no button %s\n", a1); if (interactive) { printf("ok\n"); fflush(stdout); } continue; }
      held |= 1u << b;
      for (fr = 1; fr <= t; fr++) {
        run_frames(1);
        if (arrived < 0 && ram8(0xFFE800) == tx && ram8(0xFFE802) == ty) arrived = fr;
        if (arrived >= 0 && fr >= arrived + extra) { ok = 1; break; }
      }
      held &= ~(1u << b); run_frames(2);
      printf("walk\t%s\t%u\t%u\tframe\t%ld\n", ok ? "OK" : "TIMEOUT", ram8(0xFFE800), ram8(0xFFE802), frame);
    }
    else if (!strcmp(op, "exit")) break;
    else fprintf(stderr, "warn: unknown or malformed step: %s\n", op);
    if (interactive) { printf("ok\n"); fflush(stdout); }
  }
  fclose(f);
  return 0;
}
