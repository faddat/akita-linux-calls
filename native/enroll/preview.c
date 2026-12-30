// SPDX-License-Identifier: GPL-2.0-only
/* Headless layout check. Fixed dot counts only, no secret or input path. */
#include "panel.h"
#include <assert.h>

int main(void)
{
    const struct view screens[] = {
        {INTRO, 0, false}, {CHOOSE, 0, true}, {REPEAT, 10, false}
    };
    cairo_surface_t *surface = cairo_image_surface_create(CAIRO_FORMAT_RGB24, 1080, 800);
    cairo_t *cr = cairo_create(surface);
    for (int i = 0; i < 3; i++) {
        cairo_save(cr);
        cairo_translate(cr, i * 360, 0);
        cairo_rectangle(cr, 0, 0, 360, 800);
        cairo_clip(cr);
        draw_panel(cr, 360, 800, screens[i]);
        cairo_restore(cr);
    }
    assert(cairo_status(cr) == CAIRO_STATUS_SUCCESS);
#ifdef AKITA_FIRST_BOOT
    const char *output = "client-preview.png";
#else
    const char *output = "preview.png";
#endif
    assert(cairo_surface_write_to_png(surface, output) == CAIRO_STATUS_SUCCESS);
    cairo_destroy(cr);
    cairo_surface_destroy(surface);
    assert(hit(360, 800, screens[0], 80, 300) == NONE);
    assert(hit(360, 800, screens[0], 180, 648) == NEXT);
    assert(hit(360, 800, screens[1], 180, 648) == NONE);
    assert(hit(360, 800, screens[2], 180, 648) == NEXT);
    assert(hit(360, 800, screens[2], 180, 725) == CANCEL);
    assert(hit(360, 800, screens[2], 180, 552) == 0);
    assert(hit(1080, 2400, screens[1], 210, 918) == 1);
    assert(hit(360, 800, screens[1], 125, 300) == NONE);
    assert(hit(320, 480, screens[1], 180, 200) == NONE);
    return 0;
}
