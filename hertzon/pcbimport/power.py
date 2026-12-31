"""The power stage of a board with nets: what switches there, what feeds it, and the ports that its emission needs.

:func:`find` looks for half bridges: a net (the switching node) that one part joins to a supply and another part, or the same one, to
the return of this supply. A supply is a net with capacitors to ground. Every switch, every capacitor of the supply and every shunt in
the return gets a port between two of its pads, where the import can make one. The names of the parts tell what they are (Q1, U3, C5,
R12), as everywhere in circuit diagrams. The result is a proposal for the user to look at; what was left out is in the notes.

The first pad of a port is its plus: the pad at the supply for a high side, the pad at the switching node for a low side. Voltage and
current of a switch then count as in its data sheet, from drain to source.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from functools import cache

import shapely

from . import ports as P

HIGH, LOW, CAPACITOR, SHUNT = "High side", "Low side", "Capacitor", "Shunt"
NO_SWITCH = re.compile(r"(C|R|L|FB|F|J|P|X|CN|CON|TP|H|MH|Y|XTAL|SW|BT|K|RV|NTC|TH|RT|LED|G|LOGO|REF|FID)[0-9_]", re.I)
WIDE = 1e-3                 # m: a net without an inductor counts as a switching node only with copper wider than this ...
WIDE_AREA = 5e-6            # ... over this area (m2): the lines of signals are narrower
DISCRETE = 5                # nets of a transistor or a pair of them; parts with more are integrated circuits
NEAREST = 12                # capacitors of a supply that get a port, the nearest to the switches
PAIRS = 8                   # pairs of pads of a part that are tried


@dataclass
class Element:
    role: str
    part: str
    nets: tuple[str, str]
    node: str = ""                                        # switching node, for switches
    value: str = ""                                       # as written on the board
    pads: tuple[str, str] | None = None                   # the port, None when there is no place for one
    reason: str = ""
    group: str = ""                                       # short name of the switching node, for the sources of an emission
    leads: float = 0.0                                    # m between its two pins, when they go through the board


@dataclass
class Stage:
    ground: str
    nodes: dict[str, tuple[str, str]] = field(default_factory=dict)      # switching node: supply, return
    elements: list[Element] = field(default_factory=list)
    nets: list[str] = field(default_factory=list)                        # that carry the power
    apart: set[str] = field(default_factory=set)                         # nodes of small converters beside the power stage
    notes: list[str] = field(default_factory=list)

    @property
    def ports(self) -> list[tuple[str, str]]:
        return [e.pads for e in self.elements if e.pads]

    @property
    def driven(self) -> bool:
        """A switch has a port."""
        return any(e.pads and e.role in (HIGH, LOW) and e.node not in self.apart for e in self.elements)

    @property
    def signals(self) -> dict[tuple[str, str], dict]:
        """What the ports are connected to, as properties of signals."""
        return {e.pads: signal(e) for e in self.elements if e.pads and e.node not in self.apart}

    def text(self) -> str:
        """In one sentence."""
        def some(role: str, name: str) -> list[str]:
            n = sum(e.role == role and e.pads is not None for e in self.elements)
            return [f"{n} {name}{'s' * (n != 1)}"] if n else []
        main = [n for n in self.nodes if n not in self.apart]
        names = dict.fromkeys(e.group for e in self.elements if e.node in main)
        return ", ".join([f"{len(main)} half bridge{'s' * (len(main) != 1)} ({', '.join(names)})"] + some(CAPACITOR, "capacitor")
                         + some(SHUNT, "shunt")) if main else "No half bridge found"


def copper_area(pl) -> Counter:
    """The copper of every net on all layers (m2)."""
    out: Counter = Counter()
    for f in pl.copper_files().values():
        for n, g in (f.nets or {}).items():
            out[n] += g.area
    return out


def _wide(pl, net: str, pads: list[P.Pad]) -> bool:
    """The net has wide copper beside its pads."""
    pad = shapely.union_all([p.shape for p in pads if p.net == net]).buffer(0.2e-3)
    return any(f.nets[net].difference(pad).buffer(-WIDE / 2).area > WIDE_AREA for f in pl.copper_files().values() if net in (f.nets or {}))


def _main(pads: list[P.Pad]) -> list[str]:
    """The nets of a part, the ones with the largest pads first (a shunt with sense pads: those that carry the current)."""
    size: Counter = Counter()
    for p in pads:
        size[p.net] += p.shape.area
    return [n for n, _ in size.most_common()]


def _pairs(pads: list[P.Pad], a: str, b: str) -> list[tuple[str, str]]:
    """Pads of a part on the nets a and b that a port could join, the closest ones first."""
    got = [(p.shape.distance(q.shape), p.id, q.id) for p in pads for q in pads if p.net == a and q.net == b and set(p.layers) & set(q.layers)]
    return [q[1:] for q in sorted(got)[:PAIRS]]


def find(pl) -> Stage:
    """The power stage on the board of an import plan (its crop counts, its nets only when they are chosen already)."""
    pads = [p for p in pl.pads() if p.net]
    parts: dict[tuple[str, str], list[P.Pad]] = defaultdict(list)
    for p in pads:
        parts[p.part, p.footprint].append(p)
    parts = {k: v for k, v in parts.items() if len({p.net for p in v}) > 1}
    size = copper_area(pl)
    ground = pl.port_reference() or next((n for n, _ in size.most_common()), "")
    out = Stage(ground)
    nets = {k: _main(v) for k, v in parts.items()}

    def named(letters: str) -> list[tuple[str, str]]:
        return [k for k in parts if re.match(rf"({letters})[0-9_]", k[0], re.I)]
    caps = {k: frozenset(nets[k]) for k in named("C") if len(nets[k]) == 2}
    supplies = {n for c in caps.values() if ground in c for n in c} - {ground}
    returns = {n: k for k in named("R|RS|RSH|SH") for n in nets[k][:2] if ground in nets[k][:2] and n != ground}
    coils: dict[str, set[str]] = defaultdict(set)                      # net: the nets behind its inductors
    for k in named("L|T|TR"):
        for n in nets[k]:
            coils[n].update(set(nets[k]) - {n})
    switches = [k for k in parts if not NO_SWITCH.match(k[0]) and k not in caps]
    busy = Counter(p.net for p in pads)
    wide = cache(lambda n: _wide(pl, n, pads))

    def best(node: str, others) -> list[tuple[str, str]]:
        """The switches between the node and one of the other nets: transistors, else diodes, else integrated circuits."""
        rank = {}
        for k in switches:
            if node in nets[k] and any(n in others for n in nets[k]):
                n = len(nets[k])
                rank[k] = 1 if n == 2 else 0 if n <= DISCRETE else 2
        return [k for k in rank if rank[k] == min(rank.values())]

    def switching(node: str, high: list, low: list) -> bool:
        """The net between these parts is a switching node, and not one that is only watched or protected by them."""
        some = [min((len(nets[k]) for k in ks), default=0) for ks in (high, low)]
        if 0 in some or some == [2, 2]:
            return False
        if max(some) <= DISCRETE:                                       # two transistors, or one and a diode
            return node in coils or 2 not in some and wide(node)
        held = any(node in c and busy[next(iter(c - {node}))] > 4 for c in caps.values())
        return bool(coils[node] & supplies) and not held if node in coils else node in outputs

    def net_of(k, others, node: str) -> str:
        """The net of a part among the others that has most of its copper."""
        return max((n for n in nets[k] if n in others and n != node), key=lambda n: size[n])
    found: list[tuple[Element, tuple[str, str]]] = []
    nodes = {n: (best(n, supplies), best(n, {ground, *returns} - {n})) for n in sorted({n for k in switches for n in nets[k]} - supplies - {ground})}
    # the outputs of a driver without inductors: an integrated circuit with at least two of them
    drives = {k: [n for n, (high, low) in nodes.items() if k in high and k in low and n not in coils and wide(n)]
              for k in switches if len(nets[k]) > DISCRETE}
    outputs = {n for ns in drives.values() if len(ns) > 1 for n in ns}
    for node, (high, low) in nodes.items():
        if not switching(node, high, low):
            continue
        for role, ks, others in ((HIGH, high, supplies), (LOW, low, {ground, *returns})):
            for k in ks:
                n = net_of(k, others, node)
                name = next(q[0] for q in high + low if len(nets[q]) > 2) if node.startswith("Net-(") else node.rsplit("/", 1)[-1]
                found.append((Element(role, k[0], (n, node) if role == HIGH else (node, n), node, group=name), k))
        out.nodes[node] = tuple(next(n for e, _ in found if e.node == node and e.role == r for n in e.nets if n != node) for r in (HIGH, LOW))
    # the net between a low side and its shunt looks like a node of its own to a driver that is joined to it
    for node in {r for _, r in out.nodes.values()} & set(out.nodes):
        del out.nodes[node]
        found = [q for q in found if q[0].node != node]
    if not found:
        out.notes.append("No half bridge found: no net joins a switch at a supply (a net with capacitors to the ground "
                         f"{ground or 'of the board'}) to a switch at the ground")
        return out
    strong = {e.node for e, k in found if 2 < len(nets[k]) <= DISCRETE}
    out.apart = set(out.nodes) - strong if strong else set()
    for n in sorted({r for _, r in out.nodes.values()} - {ground}):
        k = returns[n]
        found.append((Element(SHUNT, k[0], (n, ground)), k))
    at = [p.shape for _, k in found for p in parts[k]]
    feed = {s for s, _ in out.nodes.values()}
    near = sorted((min(p.shape.distance(q) for p in parts[k] for q in at), k) for k, c in caps.items()
                  if len(c & feed) == 1 and c - feed <= {ground, *(r for _, r in out.nodes.values())})
    for _, k in near[:NEAREST]:
        s = next(iter(caps[k] & feed))
        found.append((Element(CAPACITOR, k[0], (s, next(iter(caps[k] - {s})))), k))
    if near[NEAREST:]:
        out.notes.append(f"Without a port: {', '.join(k[0] for _, k in near[NEAREST:])}, capacitors farther from the switches")
    out.nets = sorted({n for e, _ in found for n in e.nets} | {ground}, key=lambda n: -size[n])
    # where a port is possible: the widest place of all pairs of pads
    tries = {i: _pairs(parts[k], *e.nets) for i, (e, k) in enumerate(found)}
    placed = {(r.pad.id, r.to.id): r for r in P.place(replace(pl, ports=[q for v in tries.values() for q in v],
                                                              nets=pl.nets if pl.nets is not None else out.nets))}
    for i, (e, k) in enumerate(found):
        e.value = next((p.value for p in parts[k] if p.value), "")
        got = [placed[q] for q in tries[i]]
        good = [r for r in got if not r.reason]
        if good:
            on = [p.centre for p in parts[k] if p.net in e.nets]
            mid = [sum(c) / len(on) for c in zip(*on)]              # of equal ones the one in the middle of the part
            r = max(good, key=lambda r: (round(r.width, 5), -math.dist(mid, [sum(c) / 2 for c in zip(*r.line)])))
            e.pads = r.pad.id, r.to.id
            e.leads = math.dist(r.pad.centre, r.to.centre) if r.pad.drilled and r.to.drilled else 0.0
        else:
            e.reason = got[0].reason if got else "its pads are on different sides"
        out.elements.append(e)
    if out.apart:
        out.notes.append(f"{', '.join(dict.fromkeys(e.part for e in out.elements if e.node in out.apart))}: a converter of its own beside the "
                         "half bridges. Its ports get no signal, because it switches at another frequency: look at it in a run of its own")
    coil = sorted(k[0] for k in named("L|T|TR") if any(n in out.nodes for n in nets[k]))
    if coil:
        out.notes.append(f"Without a port: {', '.join(coil)} at the switching nodes, an inductor is nearly open at the frequencies of the emission")
    if not out.driven:
        out.notes.append("No switch has a port, so nothing drives the board. Choose two pads of a switch yourself and make a port between them")
    return out


# ------------------------------------------------------------------------------------------------
# signals
# ------------------------------------------------------------------------------------------------
_PREFIX = {"p": "p", "n": "n", "u": "u", "µ": "u", "μ": "u", "m": "m"}


def farads(text: str) -> str:
    """The capacitance in the value of a part (10uF/50V, 4u7, 100n X7R), '' when it is not clear."""
    m = re.match(r"\s*(\d+)([pnuµμ])(\d+)", text) or re.match(r"\s*(\d*[.,]?\d+)\s*([pnuµμ])", text.replace("U", "u").replace("N", "n").replace("P", "p"))
    if not m:
        return ""
    whole = f"{m[1]}.{m[3]}" if m.lastindex == 3 else m[1].replace(",", ".")
    return f"{float(whole):g}{_PREFIX[m[2]]}F"


def ohms(text: str) -> str:
    """The resistance in the value of a shunt (0R005, R001, 5mOhm, 0.002), '' when it is not clear."""
    m = re.match(r"\s*(\d*)R(\d+)", text, re.I)
    if m:
        return f"{float((m[1] or '0') + '.' + m[2]):g}Ohm"
    m = re.match(r"\s*(\d*[.,]?\d+)\s*(m?)\s*(?:R|Ω|Ohm|$|[\s/,;])", text, re.I)
    return f"{float(m[1].replace(',', '.')):g}{m[2] and 'm'}Ohm" if m and m[2] != "M" else ""


def signal(e: Element) -> dict:
    """What the port of an element is connected to, as properties of a signal. The levels and edges of a switch are left empty: only
    the user knows them, and an empty one is asked for."""
    if e.role in (HIGH, LOW):
        return {"Drive": "Current" if e.role == HIGH else "Voltage", "Low": "0A" if e.role == HIGH else "0V", "High": "", "RiseTime": "",
                "FallTime": "", "Group": e.group}
    leads = f"{max(round(e.leads * 1e3), 1)}nH" if e.leads else ""                  # about 1 nH for each mm between the pins
    if e.role == SHUNT:
        return {"Drive": "Passive", "R": ohms(e.value) or "1mOhm", "L": leads or "0.5nH"}
    return {"Drive": "Passive", "R": "20mOhm" if leads else "5mOhm", "L": leads or "0.8nH", "C": farads(e.value)}


def finish(des, stage: Stage, rep, alone: bool) -> None:
    """After the import of a board (its report is rep): its ports get the signals of the power stage, a port that has one keeps it. A
    design with nothing else in it (alone) is solved as a board."""
    from ..model import schema
    from ..model import signals as SG
    if alone and des.settings.get("SolutionType", "Modal") == "Modal":
        des.settings["SolutionType"] = schema.PLANAR_TYPES[0]
        rep.lines.append(f"Solution type: {schema.PLANAR_TYPES[0]}, for boards with many ports.")
    for e in stage.elements:
        if e.role in (HIGH, LOW) and not e.pads and e.node not in stage.apart:
            rep.warnings.append(f"{e.role} {e.part} has no port ({e.reason}): what it switches is missing in the emission.")
    if not schema.has_signals(des):
        return
    s = SG.get(des) or {"active": False, "Frequency": "", "ports": {}, "data": {}}
    new = {q["name"]: (stage.signals[q["pad"], q["to_pad"]]) for q in rep.ports if (q["pad"], q.get("to_pad")) in stage.signals
           and q["name"] not in s["ports"]}
    if not new:
        return
    s["ports"].update({n: {**schema.defaults(schema.SIGNAL), **p} for n, p in new.items()})
    SG.set_(des, s)
    driven = [n for n, p in new.items() if p["Drive"] in SG.DRIVEN]
    if driven:
        rep.lines.append(f"Signals: {', '.join(driven)} {'are switches' if len(driven) > 1 else 'is a switch'}. Enter voltages, currents and edges and "
                         "the switching frequency in Edit Sources > Signals.")
    if len(driven) < len(new):
        leads = any(e.leads for e in stage.elements if e.role in (CAPACITOR, SHUNT))
        rep.lines.append("Capacitors and shunts have their values from the board, with usual ones where it has none: capacitors 5 mOhm and 0.8 nH in "
                         "series, shunts 1 mOhm and 0.5 nH" + ("; with leads 20 mOhm and 1 nH for each mm between the pins." if leads else "."))
