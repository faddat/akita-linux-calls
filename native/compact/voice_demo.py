#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""Silent synthetic calls. Installed only on the dedicated virtual pair."""
import os
from pathlib import Path
import resource
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app  # noqa: E402
import preview_pair  # noqa: E402
from voice_fixture import Synthetic  # noqa: E402
from voice_lab import supported  # noqa: E402


class Silent(Synthetic):
    consent = "Both phones send test frames. No microphone or speakers."

    def __init__(self):
        super().__init__(lambda _marker: None)


class Demo(app.MobileChat):
    def setup(self):
        self.audio_name = "Silent preview"
        view = app.column()
        self.body.pack_start(view, True, True, 0)
        self.setup_profile(view, False)

    def start(self, address=None, *, relay=False):
        # The test image should not offer a public relay, loopback or any
        # other network, even if the profile changed while the UI was open.
        try:
            preview_pair.check_link(address)
        except (OSError, ValueError):
            self.banner("Open the isolated preview on both virtual phones.")
            return
        if not relay:
            super().start(address)

    def render_voice(self):
        audio = self.voice.audio
        received = audio and audio.remote == "LINUX" and not self.voice.silent
        status = "Test frames received" if received else "Silent preview"
        if self.audio_name != status:
            self.audio_name = status
            self.voice_view = None
        super().render_voice()


def main():
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if sys.argv[1:] != ["--voice"]:
        raise SystemExit("Use the Call Preview launcher.")
    options = app.arguments()
    if preview_pair.FULL_DESKTOP:
        # The desktop retains its usual text client. Keep separate helper
        # binaries and temporary identities even when both are running.
        options.helper = str(Path(__file__).resolve().with_name("mm-chat"))
        os.environ["XDG_STATE_HOME"] = "/run/user/1000"
    try:
        addresses = app.chat.local_addresses()
        if len(addresses) != 1:
            raise ValueError
        preview_pair.check_link(addresses[0][0])
    except (OSError, ValueError):
        raise SystemExit("Use the isolated two-phone preview.") from None
    if not supported(options.helper):
        raise SystemExit("Build the preview with voice support.")
    return Demo(options, audio_factory=Silent, audio_name="Silent preview").run([sys.argv[0]])


if __name__ == "__main__":
    raise SystemExit(main())
