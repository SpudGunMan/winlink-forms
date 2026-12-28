#!/usr/bin/env python3
"""
Run from the plugin folder: python3 scripts/setup_plugin.py
The vendored copy is imported by run.py when the plugin runs.
"""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def requirements():
    """The importable names of this plugin's dependencies."""
    names = []
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name = line.split("=")[0].split("<")[0].split(">")[0].split("!")[0].strip()
        if name:
            names.append(name)
    return names


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=ROOT) as temporary:
        vendor = Path(temporary) / "vendor"
        # requirements.txt holds pure-Python packages, so a plain install
        # is enough; the vendored copy is validated by importing it.
        subprocess.run([sys.executable, "-m", "pip", "install",
                        "--target", str(vendor),
                        "-r", str(ROOT / "requirements.txt")], check=True)
        for name in requirements():
            subprocess.run([sys.executable, "-c",
                            "import sys; sys.path.insert(0, sys.argv[1]); import "
                            + name,
                            str(vendor)], check=True)
        destination = ROOT / "vendor"
        if destination.exists():
            shutil.rmtree(destination)
        shutil.move(str(vendor), destination)
    print("Ready: Ragtime > Settings > Plugins > Install plugin...")
    print(ROOT / "plugin.json")
