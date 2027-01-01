"""Makes examples/BuckConverter.kicad_pcb: a synchronous buck converter from 48 V to 12 V on two layers, to try the import of a power
board and its radiated emission (docs/TUTORIAL.md, section 20). Drawn for this example, not a tested design.

Run it with the Python of KiCad 7 or later: python3 examples/make_buck_board.py [file.kicad_pcb]"""
import sys
from pathlib import Path

import pcbnew as K

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("BuckConverter.kicad_pcb")
WIDTH, HEIGHT = 52, 36                              # mm; x to the right, y down, from the upper left corner of the board
STACKUP = """(stackup
  (layer "F.SilkS" (type "Top Silk Screen"))
  (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))
  (layer "F.Cu" (type "copper") (thickness 0.07))
  (layer "dielectric 1" (type "core") (thickness 1.44) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
  (layer "B.Cu" (type "copper") (thickness 0.07))
  (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))
  (layer "B.SilkS" (type "Bottom Silk Screen")))
"""
board = K.BOARD()
nets = {}


def at(x, y):
    return K.VECTOR2I(K.FromMM(100 + x), K.FromMM(100 + y))


def net(name):
    if name not in nets:
        nets[name] = K.NETINFO_ITEM(board, name)
        board.Add(nets[name])
    return nets[name]


def part(ref, value, x, y, pads, turn=0):
    """pads: (number, x, y, width, height, net[, drill])."""
    f = K.FOOTPRINT(board)
    f.SetReference(ref)
    f.SetValue(value)
    f.Value().SetVisible(False)
    f.Reference().SetTextSize(K.VECTOR2I(K.FromMM(1), K.FromMM(1)))
    f.Reference().SetLayer(K.F_Fab)
    f.SetPosition(at(x, y))
    for number, px, py, w, h, name, *drill in pads:
        p = K.PAD(f)
        p.SetNumber(str(number))
        p.SetSize(K.VECTOR2I(K.FromMM(w), K.FromMM(h)))
        if drill:
            p.SetShape(K.PAD_SHAPE_CIRCLE)
            p.SetAttribute(K.PAD_ATTRIB_PTH)
            p.SetDrillSize(K.VECTOR2I(K.FromMM(drill[0]), K.FromMM(drill[0])))
            p.SetLayerSet(p.PTHMask())
        else:
            p.SetShape(K.PAD_SHAPE_RECT)
            p.SetAttribute(K.PAD_ATTRIB_SMD)
            p.SetLayerSet(p.SMDMask())
        p.SetPos0(K.VECTOR2I(K.FromMM(px), K.FromMM(py)))
        p.SetPosition(at(x + px, y + py))
        p.SetNet(net(name))
        f.Add(p)
    board.Add(f)
    if turn:
        f.SetOrientationDegrees(turn)


def two(ref, value, x, y, a, b, size, turn=0):
    """A part with two pads: size = (distance of the middles, width, height)."""
    d, w, h = size
    part(ref, value, x, y, [(1, -d / 2, 0, w, h, a), (2, d / 2, 0, w, h, b)], turn)


def transistor(ref, x, y, drain, source, gate):
    part(ref, "100 V", x, y, [(k + 1, 2.6, -1.905 + 1.27 * k, 1.2, 0.8, source) for k in range(3)]
         + [(4, 2.6, 1.905, 1.2, 0.8, gate), (5, -1.3, 0, 3.6, 4.4, drain)])


def zone(name, layer, points, priority):
    z = K.ZONE(board)
    z.SetLayer(layer)
    z.SetNet(net(name))
    z.SetAssignedPriority(priority)
    z.SetLocalClearance(K.FromMM(0.3))
    z.SetMinThickness(K.FromMM(0.25))
    z.SetPadConnection(K.ZONE_CONNECTION_FULL)
    z.SetIslandRemovalMode(K.ISLAND_REMOVAL_MODE_ALWAYS)
    line = z.Outline()
    line.NewOutline()
    for x, y in points:
        q = at(x, y)
        line.Append(q.x, q.y)
    board.Add(z)


def box(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def track(name, layer, width, *points):
    for a, b in zip(points, points[1:]):
        t = K.PCB_TRACK(board)
        t.SetStart(at(*a))
        t.SetEnd(at(*b))
        t.SetWidth(K.FromMM(width))
        t.SetLayer(layer)
        t.SetNet(net(name))
        board.Add(t)


def via(name, x, y):
    v = K.PCB_VIA(board)
    v.SetPosition(at(x, y))
    v.SetWidth(K.FromMM(0.8))
    v.SetDrill(K.FromMM(0.4))
    v.SetNet(net(name))
    board.Add(v)


BIG, SMALL = (3.1, 1.25, 2.7), (1.6, 0.9, 0.95)     # packages 1210 and 0603
transistor("Q1", 17, 15, "VIN", "SW", "GATE_H")
transistor("Q2", 26, 15, "SW", "ISNS", "GATE_L")
two("R1", "2mOhm", 32.5, 14, "ISNS", "GND", (3.0, 1.2, 1.8))
two("C1", "10uF/100V", 20.5, 3.6, "VIN", "GND", BIG)
two("C2", "10uF/100V", 20.5, 7, "VIN", "GND", BIG)
two("C3", "100nF/100V", 20.5, 9.6, "VIN", "GND", SMALL)
part("L1", "15uH", 27, 27.5, [(1, -4.5, 0, 3, 5, "SW"), (2, 4.5, 0, 3, 5, "VOUT")])
two("C5", "22uF/25V", 39, 20.6, "GND", "VOUT", BIG, -90)
two("C6", "22uF/25V", 43, 20.6, "GND", "VOUT", BIG, -90)
part("U1", "Gate driver", 10, 26, [(k + 1, -2.7, -1.905 + 1.27 * k, 1.5, 0.6, n) for k, n in enumerate(("VDD", "HI", "LI", "GND"))]
     + [(8 - k, 2.7, -1.905 + 1.27 * k, 1.5, 0.6, n) for k, n in enumerate(("GH", "SW", "BOOT", "GL"))])
two("C4", "100nF", 16, 26.2, "SW", "BOOT", SMALL, -90)
two("C7", "1uF", 5, 21.5, "VDD", "GND", SMALL, 180)
two("R2", "4R7", 18, 20.6, "GH", "GATE_H", SMALL)
two("R3", "4R7", 28.6, 20.3, "GL", "GATE_L", SMALL, 90)
for ref, x, y, name in (("J1", 5, 8, "VIN"), ("J2", 5, 32.5, "GND"), ("J3", 47.5, 27.5, "VOUT"), ("J4", 47.5, 6, "GND")):
    part(ref, name, x, y, [(1, 0, 0, 3.2, 3.2, name, 1.6)])
part("J5", "PWM", 2, 25.365, [(k + 1, 0, 1.27 * (k - 1), 1.4, 0.7, n) for k, n in enumerate(("VDD", "HI", "LI"))])

zone("VIN", K.F_Cu, [(1.5, 1.5), (19.8, 1.5), (19.8, 10.4), (17.9, 10.4), (17.9, 17.6), (1.5, 17.6)], 2)
zone("SW", K.F_Cu, [(18.5, 12.4), (26.9, 12.4), (26.9, 17.6), (24.4, 19.2), (24.4, 30.2), (20.8, 30.2), (20.8, 17.8), (18.5, 17.8)], 3)
zone("ISNS", K.F_Cu, box(27.5, 12.4, 31.8, 16.1), 3)
zone("VOUT", K.F_Cu, [(29.7, 24.8), (37.8, 24.8), (37.8, 20.9), (49.8, 20.9), (49.8, 30.4), (29.7, 30.4)], 2)
for layer in (K.F_Cu, K.B_Cu):
    zone("GND", layer, box(0.5, 0.5, WIDTH - 0.5, HEIGHT - 0.5), 1)

track("GH", K.F_Cu, 0.4, (12.7, 24.095), (13.7, 24.095), (17.2, 20.6))
track("GATE_H", K.F_Cu, 0.4, (18.8, 20.6), (19.6, 19.8), (19.6, 16.905))
track("SW", K.F_Cu, 0.4, (12.7, 25.365), (21.5, 25.365))
track("BOOT", K.F_Cu, 0.4, (12.7, 26.635), (15.635, 26.635), (16, 27))
track("GL", K.F_Cu, 0.4, (12.7, 27.905), (13.9, 27.905), (17.2, 31.2), (25.8, 31.2), (27, 30), (27, 22.7), (28.6, 21.1))
track("GATE_L", K.F_Cu, 0.4, (28.6, 19.5), (28.6, 16.905))
track("VDD", K.F_Cu, 0.3, (2, 24.095), (7.3, 24.095))
track("VDD", K.F_Cu, 0.3, (5.8, 24.095), (5.8, 21.5))
track("HI", K.F_Cu, 0.3, (2, 25.365), (7.3, 25.365))
track("LI", K.F_Cu, 0.3, (2, 26.635), (7.3, 26.635))
for x, y in ((23.8, 2.6), (23.8, 4.6), (23.8, 7), (23.8, 9.4), (35.5, 13.2), (35.5, 14.8), (34, 16.2), (39, 17.3), (43, 17.3), (7.3, 29.4), (2, 19.4),
             (2, 34), (15, 34), (28, 34), (49, 34), (49, 17), (36, 3), (42, 10)):
    via("GND", x, y)

line = K.PCB_SHAPE(board)
line.SetShape(K.SHAPE_T_RECT)
line.SetStart(at(0, 0))
line.SetEnd(at(WIDTH, HEIGHT))
line.SetWidth(K.FromMM(0.05))
line.SetLayer(K.Edge_Cuts)
board.Add(line)

K.SaveBoard(str(OUT), board, True)
text = OUT.read_text(encoding="utf-8")
assert text.count("(setup\n") == 1
OUT.write_text(text.replace("(setup\n", "(setup\n" + STACKUP), encoding="utf-8")
board = K.LoadBoard(str(OUT))                       # the filler of the zones needs a board that was read from a file
board.BuildConnectivity()
K.ZONE_FILLER(board).Fill(board.Zones())
K.SaveBoard(str(OUT), board, True)
print(f"{OUT}: {len(board.GetFootprints())} parts, {len(board.Zones())} zones, KiCad {K.Version()}")
