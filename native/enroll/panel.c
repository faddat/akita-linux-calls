// SPDX-License-Identifier: GPL-2.0-only
/* The same logical rectangles drive painting and touch hit testing. */
#include "panel.h"
#include <math.h>
#include <pango/pangocairo.h>

enum { WIDTH = 360, HEIGHT = 760 };
enum { BG = 0x101922, KEY = 0x20313f, FG = 0xf2f7fa, SECOND = 0xadc3d2,
       TEAL = 0x80ebce, MUTED = 0x57707e, ERROR = 0xffad91 };
#ifdef AKITA_FIRST_BOOT
static const char brand[] = "AKITA   /   SETUP";
static const char begin[] = "Choose a PIN";
static const char guidance[] = "Use 8–12 digits.";
static const char confirm[] = "Set temporary PIN";
#else
static const char brand[] = "AKITA   /   DEMO";
static const char begin[] = "Try the keypad";
static const char guidance[] = "Use 8–12 made-up digits.";
static const char confirm[] = "Confirm and discard";
#endif
static const double circle = 6.28318530718;

struct rect { int x, y, width, height; };
static const struct rect next = {22, 598, 316, 60}, exit_button = {22, 676, 316, 58};
static const unsigned keys[] = {1, 2, 3, 4, 5, 6, 7, 8, 9, RESET, 0, ERASE};

static struct rect cell(unsigned i)
{
    return (struct rect){22 + 108 * (int)(i % 3), 250 + 82 * (int)(i / 3), 100, 72};
}

static bool inside(struct rect r, double x, double y)
{
    return x >= r.x && x < r.x + r.width && y >= r.y && y < r.y + r.height;
}

static double scale(int w, int h)
{
    return fmin((double)w / WIDTH, (double)h / HEIGHT);
}

unsigned hit(int w, int h, struct view v, double x, double y)
{
    if (w < 320 || h < 660)
        return NONE;
    double s = scale(w, h);
    x = (x - w / 2.0) / s + WIDTH / 2;
    y = (y - h / 2.0) / s + HEIGHT / 2;
    if (inside(exit_button, x, y))
        return CANCEL;
    if (inside(next, x, y) && (v.phase == INTRO || v.used >= MIN_DIGITS))
        return NEXT;
    if (v.phase != INTRO)
        for (unsigned i = 0; i < 12; i++)
            if (inside(cell(i), x, y))
                return keys[i];
    return NONE;
}

static void ink(cairo_t *cr, unsigned rgb)
{
    cairo_set_source_rgb(cr, (rgb >> 16) / 255., (rgb >> 8 & 255) / 255., (rgb & 255) / 255.);
}

static void rounded(cairo_t *cr, struct rect b, double r, unsigned color)
{
    double x = b.x, y = b.y, right = x + b.width, bottom = y + b.height;
    cairo_new_sub_path(cr);
    cairo_arc(cr, right-r, y+r, r, -circle/4, 0);
    cairo_arc(cr, right-r, bottom-r, r, 0, circle/4);
    cairo_arc(cr, x+r, bottom-r, r, circle/4, circle/2);
    cairo_arc(cr, x+r, y+r, r, circle/2, circle*3/4);
    ink(cr, color);
    cairo_fill(cr);
}

static void text(cairo_t *cr, double x, double y, const char *label, int px, bool bold, unsigned color)
{
    PangoLayout *layout = pango_cairo_create_layout(cr);
    PangoFontDescription *font = pango_font_description_from_string(bold ? "Sans Bold" : "Sans");
    pango_font_description_set_absolute_size(font, px * PANGO_SCALE);
    pango_layout_set_font_description(layout, font);
    pango_layout_set_text(layout, label, -1);
    pango_layout_set_alignment(layout, PANGO_ALIGN_CENTER);
    int width, height;
    pango_layout_get_pixel_size(layout, &width, &height);
    ink(cr, color);
    cairo_move_to(cr, x - width / 2., y - height / 2.);
    pango_cairo_show_layout(cr, layout);
    pango_font_description_free(font);
    g_object_unref(layout);
}

static void ring(cairo_t *cr, double x, double y, double r, unsigned color, bool fill)
{
    ink(cr, color);
    cairo_new_sub_path(cr);
    cairo_arc(cr, x, y, r, 0, circle);
    if (fill)
        cairo_fill(cr);
    else
        cairo_stroke(cr);
}

static void welcome(cairo_t *cr)
{
    ring(cr, 180, 192, 91, KEY, false);
    ring(cr, 180, 192, 73, KEY, true);
    ink(cr, TEAL);
    cairo_set_line_width(cr, 6);
    cairo_arc(cr, 180, 178, 20, circle/2, circle);
    cairo_stroke(cr);
    rounded(cr, (struct rect){147, 176, 66, 51}, 11, TEAL);
    ring(cr, 180, 197, 6, BG, true);
    rounded(cr, (struct rect){177, 197, 6, 16}, 3, BG);
    text(cr, 180, 352, "A PIN for this boot", 27, true, FG);
#ifdef AKITA_FIRST_BOOT
    text(cr, 180, 413, "This PIN unlocks the Linux screen.\nIt expires when you restart.", 16, false, SECOND);
    text(cr, 180, 488, "Choose 8–12 digits. Don’t reuse\nyour Android PIN or another code.", 15, false, FG);
    text(cr, 180, 554, "Cancel to leave Linux locked.", 15, false, FG);
#else
    text(cr, 180, 413, "Try the keypad with 8–12 made-up\ndigits. Never reuse a real PIN.", 16, false, SECOND);
    text(cr, 180, 511, "This preview discards your entry.\nYour screen lock stays unchanged.", 15, false, FG);
#endif
}

static void keypad(cairo_t *cr, struct view v)
{
    text(cr, 180, 102, v.phase == CHOOSE ? "Choose a PIN" : "Repeat your PIN", 28, true, FG);
    text(cr, 180, 145, v.phase == CHOOSE ? guidance : "Enter the same digits again.",
         15, false, SECOND);
    cairo_set_line_width(cr, 1.5);
    for (unsigned i = 0; i < MAX_DIGITS; i++)
        ring(cr, 59 + i * 22, 188, 6, i < v.used ? TEAL : MUTED, i < v.used);
    if (v.mismatch)
        text(cr, 180, 222, "PINs differ. Start again.", 15, true, ERROR);
    for (unsigned i = 0; i < 12; i++) {
        struct rect b = cell(i);
        unsigned button = keys[i];
        if (button < 10) {
            const char glyph[] = {(char)('0' + button), 0};
            rounded(cr, b, 20, KEY);
            text(cr, b.x + 50, b.y + 36, glyph, 27, false, FG);
        } else {
            text(cr, b.x + 50, b.y + 36, button == ERASE ? "Delete" : "Start over", 14, true, SECOND);
        }
    }
}

void draw_panel(cairo_t *cr, int w, int h, struct view v)
{
    ink(cr, BG);
    cairo_paint(cr);
    if (w < 320 || h < 660) {
        text(cr, w / 2., h / 2., "Portrait display required", 14, false, SECOND);
        return;
    }
    cairo_save(cr);
    double s = scale(w, h);
    cairo_translate(cr, (w - s * WIDTH) / 2., (h - s * HEIGHT) / 2.);
    cairo_scale(cr, s, s);
    text(cr, 77, 38, brand, 12, true, TEAL);
    if (v.phase == INTRO) {
        welcome(cr);
    } else {
        text(cr, 295, 38, v.phase == CHOOSE ? "STEP 1 OF 2" : "STEP 2 OF 2", 12, true, SECOND);
        keypad(cr, v);
    }
    bool enabled = v.phase == INTRO || v.used >= MIN_DIGITS;
    rounded(cr, next, 22, enabled ? TEAL : KEY);
    text(cr, 180, 628, v.phase == INTRO ? begin :
         (v.phase == CHOOSE ? "Continue" : confirm), 17, true, enabled ? BG : SECOND);
    text(cr, 180, 705, "Cancel", 17, true, FG);
    cairo_restore(cr);
}
