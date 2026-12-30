# SPDX-License-Identifier: GPL-2.0-only
"""The explicit list of extra handset programs, shared by staging and the launcher."""

from pathlib import Path

HERE = Path(__file__).resolve().parent
LIB = "usr/local/lib/akita/compact/apps"
DESKTOP = "usr/share/applications"
APP = {
    # Visible name, alternative when the optional GNOME suite may also be present, category.
    "files": ("Files", "Pocket Files", "System;FileManager"),
    "notes": ("Notes", "Quick Notes", "Utility;TextEditor"),
    "calc": ("Calculator", "Quick Calc", "Utility;Calculator"),
    "gallery": ("Gallery", "Gallery", "Graphics;Viewer"),
    "sketch": ("Sketch", "Sketch", "Graphics;RasterGraphics"),
    "contacts": ("Contacts", "Address Book", "Office;ContactManagement"),
    "clock": ("Clock", "Timer", "Utility;Clock"),
    "settings": ("Settings", "Quick Settings", "Settings;DesktopSettings"),
    "terminal": ("Terminal", "Terminal", "System;TerminalEmulator"),
    "guide": ("Guide", "Guide", "Utility;Documentation"),
}
CORE = ("catalog.py", "launcher.py", "style.css", "storage.py")


def app_id(name):
    if name not in APP:
        raise ValueError("Unknown handset tool")
    return "org.manjaro.Mobile" + name.capitalize()


def desktop(name, *, pack=False):
    label, alternate, kind = APP[name]
    return f"""[Desktop Entry]
Type=Application
Name={alternate if pack else label}
GenericName=Manjaro Mobile {label}
Exec=/usr/bin/python3 -IB /{LIB}/launcher.py {name}
Icon=/{LIB}/{name}.svg
Terminal=false
StartupNotify=true
Categories={kind};
X-Purism-FormFactor=Workstation;Mobile;
""".encode("ascii")


def additions(*, pack=False):
    assets = {f"{LIB}/{p}": HERE / p for p in CORE}
    # The built-in illustration reuses the original desktop sample. It
    # needs no media payload, image file, data service or camera access.
    assets[f"{LIB}/landscape.py"] = HERE.parents[1] / "apps/samples/landscape.py"
    for name in APP:
        assets[f"{LIB}/{name}.py"] = HERE / f"{name}.py"
        assets[f"{LIB}/{name}.svg"] = HERE / "icons" / f"{name}.svg"
        assets[f"{DESKTOP}/{app_id(name)}.desktop"] = desktop(name, pack=pack)
    return {k: (source, 0o644) for k, source in assets.items()}


def preferences(*, wifi=False):
    launchers = [app_id(name) + ".desktop" for name in APP]
    favorites = [app_id(name) + ".desktop" for name in (("files", "guide") if wifi else ("files", "notes", "guide"))]
    return favorites, launchers
