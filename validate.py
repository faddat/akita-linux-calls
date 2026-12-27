"""Validate the new card and check that validation catches a missing model."""

from difflib import unified_diff
from subprocess import run, PIPE, STDOUT
from tempfile import TemporaryDirectory
from build import HERE, OUT, ROOT

directory = "Documentation/devicetree/bindings/sound/"
filename = "google,gs201-aoc-sound.yaml"
original = (ROOT / directory / filename).read_text()
start = original.index("      - description:\n          The Pixel 8 Pro")
end = original.index("\npatternProperties:", start)
schema = (
    original[:start]
    + """      - description:
          Pixel 8 series cards use the zuma fallback. The Pixel 8 Pro
          has its own playback quirk. Akita uses the generic zuma data.
        items:
          - enum:
              - google,akita-aoc-sound
              - google,husky-aoc-sound
          - const: google,zuma-aoc-sound
"""
    + original[end:]
)
(OUT / "akita-binding.patch").write_text(
    "".join(
        unified_diff(
            original.splitlines(True),
            schema.splitlines(True),
            fromfile="a/" + directory + filename,
            tofile="b/" + directory + filename,
            n=1,
        )
    )
)
folder = OUT / "schemas" / "sound"
folder.mkdir(parents=True, exist_ok=True)
(folder / filename).write_text(schema)
(folder / "sound-card-common.yaml").write_bytes(
    (ROOT / directory / "sound-card-common.yaml").read_bytes()
)
(folder / "sound-dai.yaml").write_bytes(
    (ROOT / directory / "sound-dai.yaml").read_bytes()
)
tools = HERE / ".venv/bin"
run([tools / "dt-doc-validate", folder / filename], check=True)


def validate(dtb):
    return run(
        [tools / "dt-validate", "-s", folder.parent, "-l", "gs201-aoc-sound", dtb],
        stdout=PIPE,
        stderr=STDOUT,
        text=True,
    ).stdout


blob = OUT / "study.dtb"
error = validate(blob)
if error:
    raise SystemExit(error)
with TemporaryDirectory() as tmp:
    bad = HERE / tmp / "no-model.dtb"
    bad.write_bytes(blob.read_bytes())
    # dt-schema suppresses required properties on disabled nodes. Use
    # a throwaway schema fixture. Never change the study image.
    run(["fdtput", "-d", bad, "/sound-aoc", "status"], check=True)
    error = validate(bad)
    if error:
        raise SystemExit(error)
    run(["fdtput", "-d", bad, "/sound-aoc", "model"], check=True)
    if "'model' is a required property" not in validate(bad):
        raise SystemExit("Schema negative control did not reject missing model")
print(
    "Draft AoC sound-card schema accepted the candidate and rejected a missing model."
)
