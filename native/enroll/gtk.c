// SPDX-License-Identifier: GPL-2.0-only
#include "panel.h"
#include "session.h"
#include <gtk/gtk.h>

struct screen {
    struct entry pin;
    GdkEventSequence *active;
    unsigned action, touches;
    gint64 deadline;
    int output, result;
    gboolean finished;
};

static void finish(struct screen *screen, int result)
{
    if (screen->finished)
        return;
    clear_entry(&screen->pin);
    screen->action = NONE;
    screen->active = NULL;
    screen->result = result;
    screen->finished = TRUE;
    if (gtk_main_level())
        gtk_main_quit();
}

static gboolean expired(gpointer data)
{
    struct screen *screen = data;
    if (g_get_monotonic_time() >= screen->deadline)
        finish(screen, CANCELLED);
    return G_SOURCE_CONTINUE;
}

static gboolean dismiss(GtkWidget *widget, GdkEvent *event, gpointer data)
{
    (void)widget;
    (void)event;
    finish(data, CANCELLED);
    return TRUE;
}

static gboolean paint(GtkWidget *area, cairo_t *cr, gpointer data)
{
    struct screen *screen = data;
    draw_panel(cr, gtk_widget_get_allocated_width(area), gtk_widget_get_allocated_height(area),
               public_view(&screen->pin));
    return TRUE;
}

/* A single physical touch must start and end on the same target. Ignore
 * emulated pointer clicks. There is no editable widget, paste or key input. */
static gboolean touch(GtkWidget *area, GdkEventTouch *event, gpointer data)
{
    struct screen *screen = data;
    if (screen->finished)
        return TRUE;
    gint64 now = g_get_monotonic_time();
    if (now >= screen->deadline) {
        finish(screen, CANCELLED);
        return TRUE;
    }
    unsigned target = hit(gtk_widget_get_allocated_width(area), gtk_widget_get_allocated_height(area),
                          public_view(&screen->pin), event->x, event->y);
    if (event->type == GDK_TOUCH_BEGIN) {
        screen->action = screen->touches++ ? NONE : target;
        screen->active = event->sequence;
    } else if (screen->touches) {
        gboolean ended = event->type == GDK_TOUCH_CANCEL || event->type == GDK_TOUCH_END;
        if (ended)
            screen->touches--;
        if (event->sequence != screen->active)
            return TRUE;
        if (target != screen->action || event->type == GDK_TOUCH_CANCEL)
            screen->action = NONE;
        if (ended) {
            screen->active = NULL;
            if (screen->action != NONE) {
                enum result result = press(&screen->pin, screen->action, screen->output);
                screen->action = NONE;
                screen->deadline = now + 60 * G_USEC_PER_SEC;
                if (result == EDITING)
                    gtk_widget_queue_draw(area);
                else
                    finish(screen, result == SUBMITTED ? CONFIRMED :
                                   (result == STOPPED ? CANCELLED : ERROR_EXIT));
            }
        }
    }
    return TRUE;
}

int touch_ui(int output)
{
    if (!gtk_init_check(NULL, NULL))
        return ERROR_EXIT;
    struct screen screen = {.output = output, .result = ERROR_EXIT, .action = NONE,
                            .deadline = g_get_monotonic_time() + 60 * G_USEC_PER_SEC};
    GtkWidget *window = gtk_window_new(GTK_WINDOW_TOPLEVEL);
    GtkWidget *area = gtk_drawing_area_new();
#ifdef AKITA_FIRST_BOOT
    gtk_window_set_title(GTK_WINDOW(window), "Akita PIN setup");
#else
    gtk_window_set_title(GTK_WINDOW(window), "Akita keypad preview");
#endif
    gtk_window_set_decorated(GTK_WINDOW(window), FALSE);
    gtk_window_fullscreen(GTK_WINDOW(window));
    gtk_container_add(GTK_CONTAINER(window), area);
    gtk_widget_add_events(area, GDK_TOUCH_MASK);
    g_signal_connect(area, "draw", G_CALLBACK(paint), &screen);
    g_signal_connect(area, "touch-event", G_CALLBACK(touch), &screen);
    g_signal_connect(window, "delete-event", G_CALLBACK(dismiss), &screen);
    g_signal_connect(window, "focus-out-event", G_CALLBACK(dismiss), &screen);
    guint timer = g_timeout_add(250, expired, &screen);
    gtk_widget_show_all(window);
    if (!screen.finished)
        gtk_main();
    g_source_remove(timer);
    clear_entry(&screen.pin);
    gtk_widget_destroy(window);
    return screen.result;
}
