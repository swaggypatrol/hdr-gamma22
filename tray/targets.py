"""Which applications are corrected, and how their processes are recognised.

Explicit rules reserve an executable name, even when disabled. The image path
must also start with a configured directory prefix. The name alone is never enough:
`claude.exe` is both the Claude desktop app (Electron) and the Claude Code command-line
tool, and only the former may be touched.

Targets come from targets.json next to this file; edit that file to add or disable apps.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

CONFIG = Path(__file__).resolve().parent / "targets.json"
_VERSION_DIR = re.compile(r"^\d+(\.\d+){2,}$")


@dataclass(frozen=True)
class Target:
    name: str            # label used in the log and the tray
    exe: str             # executable file name, lower case
    dirs: tuple          # lower-case path prefixes; the image path must start with one
    module: str          # module that contains Chromium, lower case; "" = the executable itself
    enabled: bool

    @property
    def embedded(self) -> bool:
        """Chromium is linked into the executable (Electron)."""
        return not self.module

    def owns(self, image_path: str) -> bool:
        image = image_path.lower()
        return (os.path.basename(image) == self.exe
                and any(image.startswith(prefix) for prefix in self.dirs))

    def label(self, module_path: Path) -> str:
        """Target name plus the version directory the module lives in, when there is one."""
        parent = module_path.parent.name
        return f"{self.name} {parent}" if _VERSION_DIR.match(parent) else self.name


def _prefix(raw: str) -> str:
    """Expand %VARS% and normalise. A trailing backslash or underscore is kept: it decides
    whether the prefix names a directory or the start of a versioned package folder."""
    expanded = os.path.expandvars(raw)
    if "%" in expanded:
        raise ValueError(f"unknown environment variable in {raw!r}")
    tail = "\\" if expanded.endswith(("\\", "/")) else ""
    return os.path.normpath(expanded).lower() + tail


def parse(entries: list) -> list[Target]:
    """Validate target entries.
    @throws ValueError for a malformed entry: a typo must not silently widen what is patched.
    """
    out = []
    for entry in entries:
        unknown = set(entry) - {"name", "exe", "dirs", "module", "enabled", "note"}
        if unknown:
            raise ValueError(f"unknown target field(s): {sorted(unknown)}")
        name, exe, dirs = entry["name"], entry["exe"], entry["dirs"]
        enabled = entry.get("enabled", True)
        if type(enabled) is not bool:
            raise ValueError(f"target {name}: enabled must be a JSON boolean (true or false)")
        if not name or not exe.lower().endswith(".exe") or "\\" in exe or "/" in exe:
            raise ValueError(f"bad target name/exe: {entry!r}")
        if not dirs or not all(isinstance(d, str) and d for d in dirs):
            raise ValueError(f"target {name}: dirs must be a non-empty list of path prefixes")
        prefixes = tuple(_prefix(d) for d in dirs)
        for prefix in prefixes:
            if not prefix.endswith(("\\", "_")) or len(prefix) < 12 or not os.path.isabs(prefix):
                raise ValueError(f"target {name}: prefix {prefix!r} must be an absolute path ending in \\ or _")
        out.append(Target(name=name, exe=exe.lower(), dirs=prefixes, module=entry.get("module", "").lower(),
                          enabled=enabled))
    if len({t.name for t in out}) != len(out):
        raise ValueError("duplicate target names")
    return out


def load_config(path: Path = CONFIG) -> tuple[list[Target], bool]:
    config = json.loads(path.read_text(encoding="utf-8"))
    # Old, hand-maintained configurations stay explicit-only.
    auto = config.get("auto_electron", False)
    if type(auto) is not bool:
        raise ValueError("auto_electron must be a JSON boolean")
    return parse(config["targets"]), auto


def load(path: Path = CONFIG) -> list[Target]:
    return load_config(path)[0]


def electron_app(image: Path) -> Target | None:
    """Identify a packaged Electron app. Chromium resources alone also match CEF and browsers."""
    root = image.parent
    resources = root / "resources"
    if not ((resources / "app.asar").is_file() or (resources / "app" / "package.json").is_file()):
        return None
    required = ("icudtl.dat", "resources.pak", "v8_context_snapshot.bin")
    if (root / "libcef.dll").exists() or not all((root / file).is_file() for file in required):
        return None
    module = "chrome.dll" if (root / "chrome.dll").is_file() else ""
    return Target(image.stem, image.name.lower(), (str(root).lower() + "\\",), module, True)


def match(targets: list[Target], image_path: str) -> Target | None:
    for target in targets:
        if target.enabled and target.owns(image_path):
            return target
    return None
