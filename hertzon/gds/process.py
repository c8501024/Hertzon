"""What the layers of a technology are: which ones guide light and between which heights, and what the others are for.

The open processes built in here are those many published layouts are drawn for. A user adds own ones (File > Import GDS, Save Process);
the program keeps them in its settings as the text of :func:`dump`.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field

from .layout import parse

SILICON, SILICA, NITRIDE = "silicon_optical", "silica_optical", "silicon_nitride_optical"


@dataclass
class Layer:
    """The shapes of SOURCE (:func:`.layout.parse`) become bodies of a material between two heights."""
    source: str
    name: str
    material: str = ""
    bottom: str = "0nm"
    thickness: str = "220nm"
    use: bool = True
    note: str = ""              # what the layer is for, when it is none of the process


@dataclass(frozen=True)
class Process:
    layers: tuple[Layer, ...]
    others: dict[str, str] = field(default_factory=dict)        # what the layers without light are for
    below: str = SILICA         # the material under the guides, and the one around and above them
    around: str = SILICA

    def known(self) -> set[str]:
        return {f"{a}/{b}" for y in self.layers for _, a, b in parse(y.source)} | set(self.others)


BUILT_IN = {
    "gdsfactory": Process(
        (Layer("1/0 - 2/6 - 3/6", "Core", SILICON), Layer("2/6 & 1/0 + 2/0", "Slab150", SILICON, "0nm", "150nm"),
         Layer("3/6 & 1/0 + 3/0", "Slab90", SILICON, "0nm", "90nm"), Layer("34/0", "Nitride", NITRIDE, "320nm", "350nm")),
        {"1/10": "pins", "1/11": "pins", "1/12": "pins", "5/0": "germanium", "20/0": "doping", "21/0": "doping", "22/0": "doping",
         "23/0": "doping", "24/0": "doping", "25/0": "doping", "40/0": "contacts", "41/0": "metal", "43/0": "vias", "44/0": "vias",
         "45/0": "metal", "47/0": "heater", "49/0": "metal", "64/0": "floor plan", "66/0": "text", "68/0": "outline of the component",
         "111/0": "outline of the cladding"}),
    "SiEPIC EBeam": Process(
        (Layer("1/0", "Core", SILICON), Layer("2/0", "Slab90", SILICON, "0nm", "90nm"),
         Layer("4/0", "Nitride", NITRIDE, "0nm", "400nm")),
        {"1/10": "pins", "1/11": "pins", "6/0": "oxide opening", "10/0": "text", "11/0": "heater", "12/0": "metal", "13/0": "pads",
         "68/0": "outline of the component", "81/0": "fibre", "99/0": "floor plan", "998/0": "notes", "999/0": "errors"}),
    "CORNERSTONE 220 nm silicon": Process(
        (Layer("3/0 - 6/0", "Core", SILICON), Layer("3/0 & 6/0", "Grating", SILICON, "0nm", "150nm"),
         Layer("5/0", "Slab", SILICON, "0nm", "100nm")),
        {"4/0": "trenches beside the guides", "39/0": "heater", "41/0": "pads", "99/0": "floor plan", "100/0": "text", "101/0": "text",
         "1000/0": "errors"}),
    "CORNERSTONE 300 nm nitride": Process(
        (Layer("203/0 - 204/0", "Nitride", NITRIDE, "0nm", "300nm"),),
        {"39/0": "heater", "41/0": "pads", "99/0": "floor plan", "100/0": "text", "101/0": "text", "1000/0": "errors"}),
}
OWN: dict[str, Process] = {}            # those of the user


def processes() -> dict[str, Process]:
    return {**BUILT_IN, **OWN}


def match(layers) -> str:
    """The process that knows most of the layers of a file. Its first layer, that of the guides, counts three times."""
    def points(q: Process) -> int:
        main = {f"{a}/{b}" for sign, a, b in parse(q.layers[0].source) if sign == "+"} if q.layers else set()
        return len(q.known() & set(layers)) + 2 * bool(main & set(layers))
    return max(processes(), key=lambda k: points(processes()[k]))


def dump(own: dict[str, Process]) -> str:
    return json.dumps({k: asdict(q) for k, q in own.items()})


def read(text: str) -> dict[str, Process]:
    """The processes in a text of :func:`dump`; what cannot be read is left out."""
    out = {}
    try:
        for name, q in json.loads(text or "{}").items():
            q = Process(tuple(Layer(**y) for y in q["layers"]), dict(q["others"]), q["below"], q["around"])
            q.known()
            out[name] = q
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    return out
