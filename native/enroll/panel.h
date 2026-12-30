// SPDX-License-Identifier: GPL-2.0-only
#ifndef AKITA_PANEL_H
#define AKITA_PANEL_H
#include "entry.h"
#include <cairo.h>

void draw_panel(cairo_t *cr, int w, int h, struct view v);
unsigned hit(int w, int h, struct view v, double x, double y);

#endif
