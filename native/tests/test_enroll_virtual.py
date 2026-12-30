# SPDX-License-Identifier: GPL-2.0-only
"""Compile the actual pointer handler with fake GTK events and a temporary root."""

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "enroll"
FLAGS = ["-std=c11", "-Wall", "-Wextra", "-Werror"]
VIRTUAL = ["-DAKITA_FIRST_BOOT", "-DAKITA_QEMU_POINTER"]


def available(*packages):
    return shutil.which("cc") and shutil.which("pkg-config") and subprocess.run(
        ["pkg-config", "--exists", *packages], timeout=5
    ).returncode == 0


def flags(*packages):
    return shlex.split(subprocess.check_output(
        ["pkg-config", "--cflags", "--libs", *packages], text=True, timeout=5))


# Cover event delivery without a display. Real panel.c supplies the geometry.
GTK = r"""
#include <assert.h>
typedef int gboolean, GtkWidget;
typedef unsigned guint;
typedef long long gint64;
typedef void *gpointer;
typedef struct { int source, refs; } GdkDevice;
typedef void GdkEventSequence;
typedef struct { int type; double x,y; GdkEventSequence *sequence; } GdkEventTouch;
typedef struct {
    int type, emulated;
    GdkDevice *source;
    struct { int send_event; } any;
    struct { guint button, state; double x, y; } button;
    struct { guint state; double x, y; } motion;
} GdkEvent;
enum {
    FALSE, TRUE, GDK_BUTTON_PRESS, GDK_BUTTON_RELEASE, GDK_MOTION_NOTIFY,
    GDK_LEAVE_NOTIFY, GDK_GRAB_BROKEN, GDK_2BUTTON_PRESS, GDK_3BUTTON_PRESS,
    GDK_TOUCH_BEGIN, GDK_TOUCH_UPDATE, GDK_TOUCH_END, GDK_TOUCH_CANCEL,
    GDK_SOURCE_MOUSE, GDK_SOURCE_TOUCHSCREEN, GDK_KEY_PRESS,
    GDK_BUTTON_PRIMARY = 1, GDK_BUTTON1_MASK = 1, GDK_BUTTON2_MASK = 2,
    GDK_BUTTON3_MASK = 4, GDK_BUTTON4_MASK = 8, GDK_BUTTON5_MASK = 16,
    GDK_BUTTON_PRESS_MASK, GDK_BUTTON_RELEASE_MASK, GDK_POINTER_MOTION_MASK,
    GDK_LEAVE_NOTIFY_MASK, GDK_TOUCH_MASK, GTK_WINDOW_TOPLEVEL
};
static int init_calls, draws;
static gint64 clock_us;
#define gdk_event_get_source_device(e) ((e)->source)
#define gdk_event_get_pointer_emulated(e) ((e)->emulated)
#define gdk_device_get_source(d) ((d)->source)
#define g_object_ref(d) (++(d)->refs, (d))
#define g_clear_object(p) do { if (*(p)) { --(*(p))->refs; *(p) = NULL; } } while (0)
#define G_SOURCE_CONTINUE TRUE
#define G_USEC_PER_SEC 1000000
#define g_get_monotonic_time() clock_us
#define gtk_widget_get_allocated_width(w) ((void)(w), 360)
#define gtk_widget_get_allocated_height(w) ((void)(w), 760)
#define gtk_widget_queue_draw(w) ((void)(w), ++draws)
#define gtk_main_level() 0
#define gtk_main_quit() ((void)0)
#define gtk_main() ((void)0)
#define gtk_init_check(a,b) (++init_calls, FALSE)
#define gtk_window_new(type) NULL
#define gtk_drawing_area_new() NULL
#define gtk_window_set_title(w,t) ((void)0)
#define gtk_window_set_decorated(w,b) ((void)0)
#define gtk_window_fullscreen(w) ((void)0)
#define gtk_container_add(w,a) ((void)0)
#define gtk_widget_add_events(w,m) ((void)(m))
#define G_CALLBACK(f) (f)
#define g_signal_connect(w,name,f,data) ((void)(w),(void)(f),(void)(data))
#define g_timeout_add(ms,f,s) ((void)(f), 1U)
#define gtk_widget_show_all(w) ((void)0)
#define gtk_widget_destroy(w) ((void)0)
#define g_source_remove(t) ((void)(t))
"""

FIXTURE = r"""
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

/* Redirect only the expected absolute names to files below the test cwd.
 * Model file ownership without requiring privilege. */
static int local_open(const char *path, int flags)
{
    if (strcmp(path, "/etc/akita-compact-mode") &&
        strcmp(path, "/proc/device-tree/compatible") && strcmp(path, "/proc/cmdline"))
        return -1;
    return open(path+1, flags);
}
static int local_stat(int fd, struct stat *st)
{
    if (fstat(fd, st))
        return -1;
    st->st_uid = getenv("BAD_OWNER") ? 1000 : 0;
    st->st_gid = getenv("BAD_GROUP") ? 1000 : 0;
    return 0;
}
#define open local_open
#define fstat local_stat
#include "gtk.c"

static GdkDevice mouse = {GDK_SOURCE_MOUSE, 0}, other = {GDK_SOURCE_MOUSE, 0};
static GdkDevice touch_source = {GDK_SOURCE_TOUCHSCREEN, 0};
static GdkEvent at(int kind, int x, int y)
{
    return (GdkEvent){.type=kind, .source=&mouse, .button={1,0,x,y},
                      .motion={GDK_BUTTON1_MASK,x,y}};
}
static void emit(struct screen *s, GdkEvent e)
{
    assert(pointer(NULL, &e, s));
}
static void gestures(void)
{
    struct screen s = {.deadline=100, .action=NONE, .output=-1};
    GdkEvent down = at(GDK_BUTTON_PRESS, 70, 285);
    GdkEvent up = at(GDK_BUTTON_RELEASE, 70, 285);
    GdkEvent key = at(GDK_KEY_PRESS, 70, 285);
    assert(!pointer(NULL, &key, &s));
    emit(&s, at(GDK_BUTTON_PRESS, 180, 628));
    assert(!draws && s.pin.phase == INTRO);
    emit(&s, at(GDK_BUTTON_RELEASE, 180, 628));
    assert(draws == 1 && s.pin.phase == CHOOSE && s.deadline == 60000000);
    clock_us = 50;
    emit(&s, up);
    emit(&s, at(GDK_BUTTON_PRESS, 0, 0));
    emit(&s, up);
    GdkEvent bad[] = {
        at(GDK_LEAVE_NOTIFY, 70, 285), at(GDK_GRAB_BROKEN, 70, 285),
        at(GDK_TOUCH_BEGIN, 70, 285), at(GDK_TOUCH_END, 70, 285),
        at(GDK_MOTION_NOTIFY, 180, 285), at(GDK_BUTTON_RELEASE, 180, 285),
        down, up, up, up, up, up, up, up, at(GDK_MOTION_NOTIFY, 70, 285)
    };
    bad[7].button.button = 3;
    bad[8].source = &other;
    bad[9].source = NULL;
    bad[10].source = &touch_source;
    bad[11].any.send_event = 1;
    bad[12].emulated = 1;
    bad[13].button.state = GDK_BUTTON2_MASK;
    bad[14].motion.state = 0;
    for (size_t i = 0; i < sizeof(bad)/sizeof(bad[0]); ++i) {
        emit(&s, down);
        emit(&s, bad[i]);
        emit(&s, at(GDK_MOTION_NOTIFY, 70, 285));
        emit(&s, up);
        assert(!s.pin.used && !s.pointer && !mouse.refs && s.deadline == 60000000);
    }
    GdkEvent simulated = down;
    simulated.emulated = 1;
    emit(&s, simulated);
    emit(&s, up);
    assert(!s.pin.used);
    for (unsigned i = 0; i < 3; ++i) {
        emit(&s, down);
        if (i)
            emit(&s, at(i == 1 ? GDK_2BUTTON_PRESS : GDK_3BUTTON_PRESS, 70, 285));
        emit(&s, at(GDK_MOTION_NOTIFY, 72, 280));
        assert(s.pin.used == i && mouse.refs == 1);
        emit(&s, up);
        assert(s.pin.used == i+1 && !mouse.refs && s.deadline == 60000050);
    }
    emit(&s, down);
    clock_us = s.deadline;
    emit(&s, up);
    assert(s.finished && s.result == CANCELLED && !s.pin.used && !mouse.refs);
    s = (struct screen){.deadline=clock_us+100, .action=NONE, .pin.phase=CHOOSE};
    emit(&s, down);
    emit(&s, up);
    emit(&s, down);
    dismiss(NULL, NULL, &s);
    emit(&s, up);
    assert(s.finished && s.result == CANCELLED && !s.pin.used && !mouse.refs);
    s = (struct screen){.deadline=clock_us+100, .action=NONE, .pin.phase=CHOOSE};
    emit(&s, down);
    clock_us = s.deadline;
    expired(&s);
    assert(s.finished && s.result == CANCELLED && !mouse.refs);
}
int main(void)
{
    if (getenv("GESTURES")) {
        gestures();
        return 0;
    }
    assert(touch_ui(-1) == ERROR_EXIT);
    return init_calls == 1 ? 0 : 1;
}
"""


@unittest.skipUnless(available("pangocairo"), "Needs C compiler and PangoCairo")
class VirtualEnrollment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.build = Path(tmp.name)
        (cls.build / "gtk").mkdir()
        (cls.build / "gtk/gtk.h").write_text(GTK)
        (cls.build / "fixture.c").write_text(FIXTURE)
        cls.binary = cls.build / "fixture"
        cls.compile = ["cc", *FLAGS, "-I", cls.build, "-I", SOURCE]
        subprocess.run([*cls.compile, *VIRTUAL, cls.build / "fixture.c", SOURCE / "panel.c",
                        SOURCE / "entry.c", "-o", cls.binary, *flags("pangocairo"), "-lm"],
                       check=True, timeout=30)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.mode = self.root / "etc/akita-compact-mode"
        self.mode.parent.mkdir()
        self.board = self.root / "proc/device-tree/compatible"
        self.board.parent.mkdir(parents=True)
        self.cmd = self.root / "proc/cmdline"
        self.mode.write_bytes(b"virt\n")
        self.mode.chmod(0o444)
        self.board.write_bytes(b"linux,dummy-virt\0")
        self.cmd.write_bytes(b"rdinit=/init akita.lab=virt panic=0 akita.panel=portrait\n")

    def fixture(self, accepted, **env):
        result = subprocess.run([self.binary], cwd=self.root, env=env, capture_output=True,
                                stdin=subprocess.DEVNULL, timeout=5)
        self.assertEqual(result.returncode, 0 if accepted else 1, result.stderr)
        self.assertFalse(result.stdout or result.stderr)

    def test_wrong_image_or_permissions(self):
        self.fixture(True)
        self.fixture(False, BAD_OWNER="1")
        self.fixture(False, BAD_GROUP="1")
        self.mode.chmod(0o644)
        self.fixture(False)
        for content in (b"akita\n", b"virt", b"virt\n\n", b"virt\n\0extra"):
            self.mode.unlink()
            self.mode.write_bytes(content)
            self.mode.chmod(0o444)
            self.fixture(False)
        self.mode.unlink()
        self.fixture(False)
        target = self.root / "elsewhere"
        target.write_bytes(b"virt\n")
        target.chmod(0o444)
        self.mode.symlink_to(target)
        self.fixture(False)
        self.mode.unlink()
        os.mkfifo(self.mode, 0o444)
        self.fixture(False)

    def test_exact_board_and_flags(self):
        for line in (b"akita.lab=virt", b"akita.panel=portrait",
                     b"xakita.lab=virt akita.panel=portrait",
                     b"akita.lab=virt akita.panel=portraitx",
                     b"akita.lab=virt akita.panel=portrait akita.lab=virt",
                     b"akita.panel=other akita.lab=virt akita.panel=portrait",
                     b"akita.lab=virt -- akita.panel=portrait",
                     b'param="x akita.lab=virt akita.panel=portrait z"',
                     b"akita.lab=virt akita.panel=portrait\0bad",
                     b"akita.lab=virt akita.panel=portrait " + b"x"*4096):
            self.cmd.write_bytes(line)
            self.fixture(False)
        self.cmd.write_bytes(b"akita.panel=portrait\takita.lab=virt\n")
        self.fixture(True)
        for board in (b"linux,dummy-virt", b"linux,dummy-virt\0google,zuma-akita\0",
                      b"google,zuma-akita\0", b"linux,dummy-virt\0\0"):
            self.board.write_bytes(board)
            self.fixture(False)

    def test_clicks_drag_focus_and_timeout(self):
        self.fixture(True, GESTURES="1")

    def test_only_first_boot_virtual_build_has_guard_and_pointer(self):
        includes = shlex.split(subprocess.check_output(
            ["pkg-config", "--cflags", "pangocairo"], text=True))
        for options in ([], ["-DAKITA_FIRST_BOOT"]):
            target = self.build / "ordinary.o"
            subprocess.run([*self.compile, *options, *includes, "-c", SOURCE / "gtk.c", "-o", target],
                           check=True, timeout=15)
            self.assertNotIn(b"/etc/akita-compact-mode", target.read_bytes())
            ordinary = subprocess.check_output(
                [*self.compile, *options, *includes, "-E", SOURCE / "gtk.c"], timeout=15)
            self.assertIn(b"static gboolean touch(", ordinary)
            self.assertNotIn(b"static gboolean pointer(", ordinary)
        refused = subprocess.run([*self.compile, *includes, "-DAKITA_QEMU_POINTER", "-E", SOURCE / "gtk.c"],
                                 capture_output=True, timeout=15)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn(b"requires AKITA_FIRST_BOOT", refused.stderr)

    @unittest.skipUnless(available("gtk+-3.0") and shutil.which("make"), "Need GTK3 and make")
    def test_real_gtk_build_without_starting(self):
        target = self.build / "virtual"
        subprocess.run(["make", "-s", f"BUILD={target}", "virtual-client"],
                       cwd=SOURCE, check=True, timeout=45)
        executable = (target / "enroll-client-virt").read_bytes()
        self.assertIn(b"/etc/akita-compact-mode", executable)
        self.assertNotIn(b"touch-event", executable)
        self.assertFalse((target / "akita-enroll-client").exists())


if __name__ == "__main__":
    unittest.main()
