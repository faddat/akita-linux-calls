# SPDX-License-Identifier: GPL-2.0-only
"""Compare selected microphone and call metadata in two local Android XML pairs."""

import argparse
import json
from pathlib import Path
import stat
from xml.etree import ElementTree as ET


SELECTOR = "BUILDIN MIC ID CAPTURE LIST"
SOFT_GAIN = "MIC Record Soft Gain (dB)"
SLOTS = ("0", "1", "2", "3")
CHANNELS = {"One": 1, "Two": 2, "Three": 3, "Four": 4, "Six": 6, "Eight": 8}
EDGES = {
    "primary_ep1": ("primary-capture-0", "EP1 TX Mixer INTERNAL_MIC_TX"),
    "voip": ("voip-capture-0", "VOIP TX Mixer INTERNAL_MIC_TX"),
    "voip_gsenet": ("voip-gsenet-capture-0", "VOIP TX Mixer INTERNAL_MIC_TX"),
    "call_uplink_ep4": ("voice-call-uplink-0", "EP4 TX Mixer INTERNAL_MIC_TX"),
}


def require(ok):
    if not ok:
        raise ValueError("Incomplete or ambiguous audio metadata")


def _xml(directory, filename, tag):
    file = directory / filename
    info = file.lstat()
    require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= 2**20)
    text = file.read_text(encoding="utf-8")
    require("<!DOCTYPE" not in text and "<!ENTITY" not in text)
    root = ET.fromstring(text)
    require(root.tag == tag)
    # Leave XInclude elements inert. This comparison reads only the two inputs.
    return root


def _descriptors(platform):
    descriptors = {}
    for mic in platform.findall("microphones/microphone"):
        device = mic.find("device")
        if mic.get("location") != "MAINBODY":
            continue
        require(
            device is not None
            and device.get("type") in ("IN_MICROPHONE", "IN_MICROPHONE_BACK")
        )
        key = int(mic.attrib["group"]), int(mic.attrib["indexInTheGroup"])
        require(key not in descriptors and all(0 <= n < 32 for n in key))
        address = device.get("address")
        require(address in ("bottom", "back", "front", "top"))
        descriptors[key] = address
    require(descriptors)
    return [
        {"group": g, "index": i, "address": address}
        for (g, i), address in sorted(descriptors.items())
    ]


def _controls(node, resolve=None):
    # Only direct controls define startup state. Inside a route, inline
    # referenced paths in XML order and honor subsequent overrides.
    values = {}
    assigned = set()
    for item in node:
        if item.tag == "path" and resolve is not None:
            values.update(resolve(item.attrib["name"]))
        if item.tag != "ctl":
            continue
        key = item.attrib["name"], item.get("id")
        if key[0] == SELECTOR:
            require(key[1] in SLOTS and key not in assigned)
            assigned.add(key)
        values[key] = item.attrib["value"]
    return values


def _resolver(mixer):
    paths, cache = {}, {}
    for path in mixer.findall("path"):
        name = path.attrib["name"]
        require(name not in paths)
        paths[name] = path

    def resolve(name, stack=()):
        require(name not in stack and len(stack) < 32)
        if name not in cache:
            cache[name] = _controls(
                paths[name], lambda child: resolve(child, (*stack, name))
            )
        return cache[name]

    return resolve


def _slots(values):
    # Require all four writes on the selected path. Do not fill missing
    # entries with mixer startup defaults or infer IDs from mic addresses.
    ids = [int(values[SELECTOR, index]) for index in SLOTS]
    require(all(-1 <= value < 32 for value in ids))
    return ids


def _profile(directory):
    require(stat.S_ISDIR(directory.lstat().st_mode))
    platform = _xml(
        directory, "audio_platform_configuration.xml", "audioPlatformConfiguration"
    )
    mixer = _xml(directory, "mixer_paths_aidl.xml", "mixer")
    initial = _controls(mixer)
    resolve = _resolver(mixer)
    result = {
        "platform_mics": _descriptors(platform),
        "startup_ids": _slots(initial),
        "tdm_0_rx_channels": CHANNELS[initial["TDM_0_RX Chan", None]],
        "tdm_0_tx_channels": CHANNELS[initial["TDM_0_TX Chan", None]],
    }
    for source in ("microphones", "back-microphones"):
        normal = resolve(source)
        voice = resolve(source + " (VOICE)")
        communication = resolve(source + " (VOICE_COMMUNICATION,VOICE)")
        result[source + ".normal_ids"] = _slots(normal)
        result[source + ".voice_ids"] = _slots(voice)
        result[source + ".communication_ids"] = _slots(communication)
        result[source + ".voice_soft_gain_differs_from_record"] = (
            normal[SOFT_GAIN, None] != voice[SOFT_GAIN, None]
        )
        for label, (sink, control) in EDGES.items():
            route = resolve(source + " -> " + sink)
            result[source + "." + label] = route.get((control, None)) == "1"
            if label == "voip_gsenet":
                result[source + ".gsenet_3mic_mode"] = (
                    route.get(("Incall Capture Stream3", None)) == "3MIC"
                )
    for output in ("speaker", "speaker-earpiece"):
        downlink = resolve("voice-call-downlink-0 -> " + output)
        result[output + ".call_downlink_ep5"] = (
            downlink.get(("TDM_0_RX Mixer EP5", None)) == "1"
        )
    return result


def compare(root):
    """Return only fixed labels, bounded channel metadata and route predicates."""
    try:
        husky, akita = (_profile(Path(root) / model) for model in ("husky", "akita"))
    except (ET.ParseError, LookupError, OSError, ValueError):
        raise ValueError("Missing, invalid or unsupported audio XML pair") from None
    shared, differences = {}, {}
    for field, value in husky.items():
        if value == akita[field]:
            shared[field] = value
        else:
            differences[field] = {"husky": value, "akita": akita[field]}
    return {"differences": differences, "shared": shared}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "root", type=Path, help="Private directory with husky and akita subdirectories"
    )
    args = parser.parse_args()
    try:
        report = compare(args.root)
    except ValueError as error:
        parser.exit(1, str(error) + "\n")
    print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
