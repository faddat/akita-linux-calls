// SPDX-License-Identifier: GPL-2.0-only
#ifdef AKITA_QEMU_POINTER
#ifndef AKITA_FIRST_BOOT
#error "The QEMU pointer client requires AKITA_FIRST_BOOT"
#endif
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#endif
#include "panel.h"
#include "session.h"
#include <gtk/gtk.h>

#ifdef AKITA_QEMU_POINTER
/* The unprivileged child independently checks the image and kernel before
 * GTK starts. Only the supervisor can read the private /run/akita markers. */
static ssize_t read_guard(const char *path, char *buffer, size_t capacity, bool image)
{
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0)
        return -1;
    struct stat st;
    ssize_t result = -1;
    if (!fstat(fd, &st) && S_ISREG(st.st_mode) && !st.st_uid && !st.st_gid &&
        (!image || (st.st_mode & 07777) == 0444)) {
        size_t used = 0;
        while (used < capacity) {
            ssize_t count = read(fd, buffer + used, capacity - used);
            if (count < 0 && errno == EINTR)
                continue;
            if (count <= 0) {
                if (!count)
                    result = (ssize_t)used;
                break;
            }
            used += (size_t)count;
        }
    }
    return close(fd) ? -1 : result;
}

static bool virtual_image(void)
{
    char data[4096];
    static const char board[] = "linux,dummy-virt";
    if (read_guard("/etc/akita-compact-mode", data, sizeof(data), true) != 5 ||
        memcmp(data, "virt\n", 5) ||
        read_guard("/proc/device-tree/compatible", data, sizeof(data), false) !=
            (ssize_t)sizeof(board) || memcmp(data, board, sizeof(board)))
        return false;

    ssize_t n = read_guard("/proc/cmdline", data, sizeof(data), false);
    if (n <= 0 || memchr(data, 0, (size_t)n))
        return false;
    if (data[n-1] == '\n')
        --n;
    data[n] = 0;
    if (strpbrk(data, "\n\r\"'\\"))
        return false;
    bool lab = false, portrait = false;
    char *save = NULL;
    for (char *arg = strtok_r(data, " \t", &save); arg; arg = strtok_r(NULL, " \t", &save)) {
        if (!strcmp(arg, "--"))
            break;
        if (!strncmp(arg, "akita.lab=", 10) || !strcmp(arg, "akita.lab")) {
            if (lab || strcmp(arg, "akita.lab=virt"))
                return false;
            lab = true;
        }
        if (!strncmp(arg, "akita.panel=", 12) || !strcmp(arg, "akita.panel")) {
            if (portrait || strcmp(arg, "akita.panel=portrait"))
                return false;
            portrait = true;
        }
    }
    return lab && portrait;
}
#endif

struct screen {
    struct entry pin;
#ifdef AKITA_QEMU_POINTER
    GdkDevice *pointer;
#else
    GdkEventSequence *active;
    unsigned touches;
#endif
    unsigned action;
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
#ifdef AKITA_QEMU_POINTER
    g_clear_object(&screen->pointer);
#else
    screen->active = NULL;
#endif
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

static void activate(GtkWidget *area, struct screen *screen, gint64 now)
{
    unsigned action = screen->action;
    screen->action = NONE;
    if (action == NONE)
        return;
    enum result result = press(&screen->pin, action, screen->output);
    screen->deadline = now + 60 * G_USEC_PER_SEC;
    if (result == EDITING)
        gtk_widget_queue_draw(area);
    else
        finish(screen, result == SUBMITTED ? CONFIRMED :
                       (result == STOPPED ? CANCELLED : ERROR_EXIT));
}

#ifdef AKITA_QEMU_POINTER
static void abandon(struct screen *screen)
{
    screen->action = NONE;
    g_clear_object(&screen->pointer);
}

/* A virtio-tablet appears as an absolute mouse on the Wayland seat.
 * Handle the entire gesture on the area, including cancellation events. */
static gboolean pointer(GtkWidget *area, GdkEvent *event, gpointer data)
{
    struct screen *screen = data;
    switch (event->type) {
    case GDK_BUTTON_PRESS:
    case GDK_BUTTON_RELEASE:
    case GDK_2BUTTON_PRESS:
    case GDK_3BUTTON_PRESS:
    case GDK_MOTION_NOTIFY:
        break;
    case GDK_LEAVE_NOTIFY:
    case GDK_GRAB_BROKEN:
    case GDK_TOUCH_BEGIN:
    case GDK_TOUCH_UPDATE:
    case GDK_TOUCH_CANCEL:
    case GDK_TOUCH_END:
        abandon(screen);
        return TRUE;
    default:
        return FALSE;
    }
    if (screen->finished)
        return TRUE;
    gint64 now = g_get_monotonic_time();
    if (now >= screen->deadline) {
        finish(screen, CANCELLED);
        return TRUE;
    }
    GdkDevice *source = gdk_event_get_source_device(event);
    gboolean motion = event->type == GDK_MOTION_NOTIFY;
    guint state = motion ? event->motion.state : event->button.state;
    if (event->any.send_event || gdk_event_get_pointer_emulated(event) ||
        !source || gdk_device_get_source(source) != GDK_SOURCE_MOUSE ||
        (screen->pointer && source != screen->pointer) ||
        (state & (GDK_BUTTON2_MASK | GDK_BUTTON3_MASK | GDK_BUTTON4_MASK | GDK_BUTTON5_MASK)) ||
        (motion ? !(state & GDK_BUTTON1_MASK) : event->button.button != GDK_BUTTON_PRIMARY)) {
        abandon(screen);
        return TRUE;
    }
    /* GTK sends an extra notification after the second/third normal down.
     * Only the matching release may commit that click. */
    if (event->type == GDK_2BUTTON_PRESS || event->type == GDK_3BUTTON_PRESS)
        return TRUE;
    unsigned target = hit(gtk_widget_get_allocated_width(area), gtk_widget_get_allocated_height(area),
                          public_view(&screen->pin), motion ? event->motion.x : event->button.x,
                          motion ? event->motion.y : event->button.y);
    if (event->type == GDK_BUTTON_PRESS && !screen->pointer && target != NONE) {
        screen->pointer = g_object_ref(source);
        screen->action = target;
    } else if (!screen->pointer || target != screen->action || event->type == GDK_BUTTON_PRESS) {
        abandon(screen);
    } else if (event->type == GDK_BUTTON_RELEASE) {
        g_clear_object(&screen->pointer);
        activate(area, screen, now);
    }
    return TRUE;
}
#else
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
            activate(area, screen, now);
        }
    }
    return TRUE;
}
#endif

int touch_ui(int output)
{
#ifdef AKITA_QEMU_POINTER
    if (!virtual_image())
        return ERROR_EXIT;
#endif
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
    g_signal_connect(area, "draw", G_CALLBACK(paint), &screen);
#ifdef AKITA_QEMU_POINTER
    gtk_widget_add_events(area, GDK_BUTTON_PRESS_MASK | GDK_BUTTON_RELEASE_MASK |
                               GDK_POINTER_MOTION_MASK | GDK_LEAVE_NOTIFY_MASK | GDK_TOUCH_MASK);
    g_signal_connect(area, "event", G_CALLBACK(pointer), &screen);
#else
    gtk_widget_add_events(area, GDK_TOUCH_MASK);
    g_signal_connect(area, "touch-event", G_CALLBACK(touch), &screen);
#endif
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
