"""Find custom maps and derive readable names from file names."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from .system import CLOUD_ONLY

EXTENSIONS = {".w3x", ".w3m"}
# OneDrive placeholders: opening one would download it.
_CLOUD_ONLY = CLOUD_ONLY


@dataclass(frozen=True)
class MapFile:
    path: Path
    size: int
    cloud_only: bool

    @property
    def title(self) -> str:
        return self.path.stem


def scan(folder: Path) -> list[MapFile]:
    found = []
    for root, _dirs, files in os.walk(folder):
        for name in files:
            path = Path(root, name)
            if path.suffix.lower() not in EXTENSIONS:
                continue
            try:
                info = path.stat()
            except OSError:
                continue
            attributes = getattr(info, "st_file_attributes", 0)
            found.append(MapFile(path, info.st_size, bool(attributes & _CLOUD_ONLY)))
    return sorted(found, key=lambda m: m.title.casefold())


def version(title: str) -> tuple[tuple[int, ...], str]:
    """'Direct Strike 6.5.13f' -> ((6, 5, 13), 'f'), comparable. Without a version: ((), '')."""
    text = re.sub(r"\.w3[xm]$", "", title, flags=re.I).replace("_", " ")
    found = (re.findall(r"(?<![\d.])(\d+(?:[.,]\d+)+)([a-z]?)", text, re.I)
             or re.findall(r"(?<![a-z])v(\d+)([a-z]?)\b", text, re.I))
    if not found:
        return (), ""
    numbers, letter = found[-1]
    parts = [int(n) for n in re.split("[.,]", numbers)]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts), letter.casefold()


def newest(title: str, others: list[str]) -> str | None:
    """The highest newer version of the same map among `others`."""
    mine, group = version(title), rating_group(title)
    # A jump of several main versions is more likely a joke name or another map.
    newer = [o for o in others if mine[0] and version(o) > mine
             and version(o)[0][0] <= mine[0][0] + 1 and rating_group(o) == group]
    return max(newer, key=version, default=None)


def rating_group(title: str) -> str:
    """Name shared by all versions of a map: 'Legion_TD_11.3a_TeamOZE' -> 'legion td teamoze'.

    Only a guess. The profile lets the host type another group.
    """
    text = re.sub(r"\.w3[xm]$", "", title, flags=re.I)
    text = re.sub(r"~\d+$", "", text)
    text = re.sub(r"\s*\(\d+\)$", "", text)
    text = re.sub(r"^[\s.]*\(\d+\)", "", text)
    text = re.sub(r"[_\s]+", " ", text)
    text = re.sub(r"v\d+(?:\.\d+)+[a-z]{0,2}\b", " ", text, flags=re.I)  # also "Mapv1.69"
    text = re.sub(r"(?<![a-z])v(?:er(?:sion)?)?\.?\s*\d+(?:[.,]\d+)*[a-z]?\b", " ", text, flags=re.I)
    text = re.sub(r"\b\d+(?:[.,]\d+)+[a-z]?\d*\b", " ", text, flags=re.I)
    text = re.sub(r"\b(?:beta|final|protected|opt|fixed)\b", " ", text, flags=re.I)
    text = re.sub(r"[-\s]+", " ", text).strip(" .-")
    return text.casefold() or title.casefold()
