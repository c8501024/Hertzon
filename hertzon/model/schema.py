"""Property schemas.

Every editable item (geometry command, boundary, excitation, mesh operation,
setup, sweep ...) is a ``kind`` plus a dict of string properties. The schemas
below drive the property grids and dialogs, so adding a property here makes it
editable everywhere.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Prop:
    name: str
    type: str                 # length point vector angle freq expr impedance int float bool choice material text points objects color
                              # (impedance: an expression that may be complex, such as 12-150j ohm)
    default: str = ""
    label: str = ""
    choices: tuple[str, ...] = ()
    tab: str = "General"
    help: str = ""
    visible_if: tuple[str, str] | None = None   # (prop, value) or (prop, "!value")
    enabled_if: tuple[str, str] | None = None   # greyed out (bool shown unchecked) unless prop == value
    shown: dict[str, str] | None = field(default=None, compare=False)   # choices that the lists show with another text
    empty: str = field(default="", compare=False)                       # what an empty value means, where it may be empty

    @property
    def title(self) -> str:
        return self.label or self.name


AXES = ("X", "Y", "Z")
# matrix solvers of a setup; the SPARTA ones need the optional sparta-solver package (solver/sparta_setup.py),
# PARDISO an x86-64 processor (Intel MKL), Apple Accelerate a Mac; solver/solver_choice.py says which can run here
SOLVERS = ("Auto", "PARDISO", "SPARTA (GPU)", "SPARTA (CPU)", "PARDISO + SPARTA sweep (CPU)",
           "PARDISO + SPARTA sweep (GPU)", "Apple Accelerate", "MUMPS", "UMFPACK", "SuperLU")


def P(name, type_, default="", label="", choices=(), tab="General", help="", visible_if=None, enabled_if=None, shown=None, empty=""):
    return Prop(name, type_, str(default), label, tuple(choices), tab, help, visible_if, enabled_if, shown, empty)


# Rotate / Sweep Around Axis: the axis and the centre are given in this coordinate system
AXIS_CS = P("CoordinateSystem", "choice", "Global", label="Coordinate system", choices=("Global",),
            help="Axis and Center are given in this coordinate system")


# --------------------------------------------------------------------------------------------
# Geometry commands
# --------------------------------------------------------------------------------------------
GEOMETRY: dict[str, list[Prop]] = {
    "CreateBox": [P("Position", "point", "0,0,0"), P("XSize", "length", "1"), P("YSize", "length", "1"),
                  P("ZSize", "length", "1")],
    "CreateCylinder": [P("CenterPosition", "point", "0,0,0"), P("Axis", "choice", "Z", choices=AXES),
                       P("Radius", "length", "1"), P("Height", "length", "1"),
                       P("NumberOfSegments", "int", "0", help="0 = true surface")],
    "CreateSphere": [P("CenterPosition", "point", "0,0,0"), P("Radius", "length", "1"),
                     P("NumberOfVertices", "int", "0", label="Number of vertices",
                       help="0 = true surface; N >= 4: faceted polyhedron with N evenly spread corners and "
                            "no poles (4 = tetrahedron, 6 = octahedron, 12 = icosahedron)")],
    "CreateCone": [P("CenterPosition", "point", "0,0,0"), P("Axis", "choice", "Z", choices=AXES),
                   P("LowerRadius", "length", "1"), P("UpperRadius", "length", "0"), P("Height", "length", "1"),
                   P("NumberOfSegments", "int", "0", help="0 = true surface; n >= 3: faceted with n flat sides")],
    "CreateTorus": [P("CenterPosition", "point", "0,0,0"), P("Axis", "choice", "Z", choices=AXES),
                    P("MajorRadius", "length", "2"), P("MinorRadius", "length", "0.5")],
    "CreateRegularPolyhedron": [P("CenterPosition", "point", "0,0,0"), P("StartPosition", "point", "1,0,0"),
                                P("Height", "length", "1"), P("NumberOfSides", "int", "6"),
                                P("Axis", "choice", "Z", choices=AXES)],
    "CreateRectangle": [P("Position", "point", "0,0,0"), P("Axis", "choice", "Z", choices=AXES,
                                                             help="Normal of the sheet"),
                        # only the two sizes in the sheet plane are shown (XSize/YSize for a Z normal)
                        P("XSize", "length", "1", visible_if=("Axis", "!X")),
                        P("YSize", "length", "1", visible_if=("Axis", "!Y")),
                        P("ZSize", "length", "1", visible_if=("Axis", "!Z"))],
    "CreateCircle": [P("CenterPosition", "point", "0,0,0"), P("Axis", "choice", "Z", choices=AXES),
                     P("Radius", "length", "1"), P("NumberOfSegments", "int", "0")],
    "CreateEllipse": [P("CenterPosition", "point", "0,0,0"), P("Axis", "choice", "Z", choices=AXES),
                      P("MajorRadius", "length", "2"), P("Ratio", "expr", "0.5")],
    "CreateRegularPolygon": [P("CenterPosition", "point", "0,0,0"), P("StartPosition", "point", "1,0,0"),
                             P("NumberOfSides", "int", "6"), P("Axis", "choice", "Z", choices=AXES)],
    "CreatePolyline": [P("Points", "points", "0,0,0;1,0,0"),
                       P("SegmentTypes", "text", "", label="Segment types",
                         help="Comma separated: Line, Arc (3 point arc), Spline:n, AngularArc:angle:plane "
                              "(center point arc); empty = all lines"),
                       P("Closed", "bool", "False"),
                       P("Covered", "bool", "False", help="Closed and covered polylines become sheets"),
                       P("Holes", "text", "", visible_if=("Covered", "True"),
                         help="Holes in the covered sheet: closed loops of points joined by straight lines, "
                              "loops separated by '|' (the PCB import writes them)"),
                       P("HoleSegmentTypes", "text", "", visible_if=("Covered", "True"), label="Hole segment types",
                         help="Segment types of each hole, separated by '|', as for the outline; a hole with arcs "
                              "ends on its first point; empty = all lines")],
    "CreateHelix": [P("CenterPosition", "point", "0,0,0"), P("Axis", "choice", "Z", choices=AXES),
                    P("Radius", "length", "1"), P("Pitch", "length", "0.5"), P("Turns", "expr", "3"),
                    P("RightHanded", "bool", "True", label="Right handed"),
                    P("WireRadius", "length", "0", label="Wire radius (0 = line)"),
                    P("NumberOfSegmentsPerTurn", "int", "0", label="Segments per turn",
                      help="0 = true (smooth) helix, N >= 3 = polyline with N straight segments per turn")],
    "CreateSpiral": [P("CenterPosition", "point", "0,0,0"), P("Axis", "choice", "Z", choices=AXES),
                     P("InnerRadius", "length", "0.5"), P("Pitch", "length", "0.5", label="Radial pitch per turn"),
                     P("Turns", "expr", "3"), P("RightHanded", "bool", "True", label="Right handed"),
                     P("Width", "length", "0", label="Trace width (0 = line)")],
    "CreateEquationCurve": [
        P("CoordinateSystem", "choice", "Cartesian", choices=("Cartesian", "Cylindrical", "Y = f(X)"),
          label="Coordinates", help="Cartesian: X(t), Y(t), Z(t). Cylindrical: r(t), phi(t), z(t) "
                                     "(phi in radians or with deg). Y = f(X): the parameter is X, give Y and Z"),
        P("XtFunction", "text", "10*cos(t)", label="X(t) | r(t)",
          help="First coordinate as an expression of the parameter _t (or t); design variables and units are "
               "allowed (a plain number is in model units). Not used for Y = f(X)"),
        P("YtFunction", "text", "10*sin(t)", label="Y(t) | phi(t) | Y(t=X)",
          help="Second coordinate as an expression of _t"),
        P("ZtFunction", "text", "t", label="Z(t) | z(t)", help="Third coordinate as an expression of t"),
        P("tStart", "expr", "0", label="_t start"), P("tEnd", "expr", "4*pi", label="_t end"),
        P("NumOfPointsOnCurve", "int", "60", label="Number of points",
          help="Points at equal steps of t from start to end; the curve passes through all of them"),
        P("CurveType", "choice", "Spline", choices=("Spline", "Polyline"), label="Curve type",
          help="Spline: one smooth curve through the points. Polyline: straight lines between them"),
        P("Closed", "bool", "False", help="Join the end to the start (a curve whose end meets its start is "
                                          "closed on its own)"),
        P("Covered", "bool", "False", visible_if=("Closed", "True"),
          help="A closed, flat curve becomes a sheet")],
    "CreateBondwire": [P("Type", "choice", "JEDEC 4-Point", choices=("JEDEC 4-Point", "JEDEC 5-Point")),
                       P("StartPosition", "point", "0,0,0"), P("EndPosition", "point", "2,0,0"),
                       P("H1", "length", "0.2", label="Height above start (h1)"),
                       P("H2", "length", "0", label="Height above end (h2)"),
                       P("Diameter", "length", "0.025")],
    "CreateRegion": [P("PaddingType", "choice", "Percentage Offset", choices=("Percentage Offset", "Absolute Offset")),
                     P("+X", "expr", "20"), P("-X", "expr", "20"), P("+Y", "expr", "20"),
                     P("-Y", "expr", "20"), P("+Z", "expr", "20"), P("-Z", "expr", "20")],
    "Import": [P("File", "text", ""), P("Body", "int", "0")],
    # operations on an existing object
    "Move": [P("Vector", "vector", "0,0,0")],
    "Rotate": [P("Axis", "choice", "Z", choices=AXES), P("Angle", "angle", "90deg"),
               P("Center", "point", "0,0,0"), AXIS_CS],
    "Mirror": [P("Base", "point", "0,0,0"), P("Normal", "vector", "1,0,0")],
    "Scale": [P("Factor", "expr", "1"), P("Center", "point", "0,0,0")],
    "ThickenSheet": [P("Thickness", "length", "1"), P("BothSides", "bool", "False"),
                     P("ReverseDirection", "bool", "False", label="Reverse direction",
                       visible_if=("BothSides", "False"))],
    "SweepAlongVector": [P("Vector", "vector", "0,0,1")],
    "SweepAroundAxis": [P("Axis", "choice", "Z", choices=AXES), P("Angle", "angle", "360deg"),
                        P("Center", "point", "0,0,0"), AXIS_CS],
    "Cover": [],
    "Unite": [P("Tools", "objects", ""), P("KeepOriginals", "bool", "False")],
    "Subtract": [P("Tools", "objects", ""), P("KeepOriginals", "bool", "False")],
    "Intersect": [P("Tools", "objects", ""), P("KeepOriginals", "bool", "False")],
    "Split": [P("Plane", "choice", "XY", choices=("XY", "YZ", "XZ", "Custom")),
              P("Base", "point", "0,0,0", visible_if=("Plane", "Custom")),
              P("Normal", "vector", "0,0,1", visible_if=("Plane", "Custom")),
              P("Keep", "choice", "Positive", choices=("Positive", "Negative")),
              P("CoordinateSystem", "choice", "Global", label="Coordinate system", choices=("Global",),
                help="The plane, Base and Normal are given in this coordinate system")],
    "SweepAlongPath": [P("Tools", "objects", "", label="Path"),
                       P("Trihedron", "choice", "DiscreteTrihedron",
                         choices=("DiscreteTrihedron", "CorrectedFrenet", "Fixed", "Frenet"))],
    "Connect": [P("Tools", "objects", ""), P("Ruled", "bool", "False")],
    "Imprint": [P("Tools", "objects", "")],
    "Chamfer": [P("Distance", "length", "0.1"), P("Edges", "text", "", help="Edge indices, comma separated"),
                P("Vertices", "text", "", help="Vertex indices of a sheet, comma separated: a chamfer at each")],
    "UncoverFaces": [P("Faces", "text", "", help="Face indices, comma separated")],
    "KeepFaces": [P("Faces", "text", "", help="Face indices, comma separated")],
    "KeepEdges": [P("Edges", "text", "", help="Edge indices, comma separated")],
    "SweepFacesAlongNormal": [P("Faces", "text", ""), P("Distance", "length", "1")],
    "KeepBody": [P("Body", "int", "0")],
    "Section": [P("Base", "point", "0,0,0"), P("Normal", "vector", "0,0,1")],
    "Fillet": [P("Radius", "length", "0.1"), P("Edges", "text", "", help="Edge indices, comma separated"),
               P("Vertices", "text", "", help="Vertex indices of a sheet, comma separated: a fillet at each")],
}

CREATE_COMMANDS = [k for k in GEOMETRY if k.startswith("Create") or k == "Import"]
SHEET_COMMANDS = {"CreateRectangle", "CreateCircle", "CreateEllipse", "CreateRegularPolygon"}

OBJECT_ATTRIBUTES: list[Prop] = [
    P("Name", "text"), P("Material", "material", "vacuum"), P("SolveInside", "bool", "True", enabled_if=("Model", "True"),
                                                    help="Non Model objects are not solved. Conductors (PEC, or conductivity above 1e4 S/m) are "
                                                         "always solved by their surface, so this is off and locked for them"),
    P("Model", "bool", "True"), P("Color", "color", "#8f8f8f"), P("Transparency", "float", "0"),
    P("DisplayWireframe", "bool", "False"), P("Orientation", "choice", "Global", choices=("Global",)),
]

# --------------------------------------------------------------------------------------------
# Boundaries
# --------------------------------------------------------------------------------------------
BOUNDARIES: dict[str, list[Prop]] = {
    "Perfect E": [P("InfGroundPlane", "bool", "False", label="Infinite ground plane")],
    "Perfect H": [],
    "Finite Conductivity": [
        P("UseMaterial", "bool", "True"), P("Material", "material", "copper", visible_if=("UseMaterial", "True")),
        P("Conductivity", "expr", "58000000", label="Conductivity (S/m)", visible_if=("UseMaterial", "False")),
        P("Permeability", "expr", "1", visible_if=("UseMaterial", "False")),
        P("RoughnessModel", "choice", "Hammerstad-Jensen", label="Roughness model", choices=("Hammerstad-Jensen", "Huray")),
        P("Roughness", "length", "0um", label="Surface roughness (RMS)", visible_if=("RoughnessModel", "!Huray")),
        P("NoduleRadius", "length", "0.5um", label="Nodule radius", visible_if=("RoughnessModel", "Huray")),
        P("SurfaceRatio", "expr", "2.9", label="Hall-Huray surface ratio", visible_if=("RoughnessModel", "Huray")),
        P("UseThickness", "bool", "False", label="Use thickness"),
        P("Thickness", "length", "35um", visible_if=("UseThickness", "True")),
        P("TwoSided", "bool", "True", label="Two-sided (sheet inside the model)"),
    ],
    "Impedance": [P("Resistance", "expr", "50", label="Resistance (ohm/sq)"),
                  P("Reactance", "expr", "0", label="Reactance (ohm/sq)")],
    "Lumped RLC": [P("Model", "choice", "Parallel RLC", choices=("Parallel RLC", "Series RLC", "Touchstone"),
                     help="Parallel RLC: R, L and C in parallel. Series RLC: R, L and C in series (a chip "
                          "component with its ESR and ESL). Touchstone: the measured impedance of a component "
                          "from a .s1p/.s2p file"),
                   P("UseResistance", "bool", "True", visible_if=("Model", "!Touchstone")),
                   P("Resistance", "expr", "50ohm", visible_if=("Model", "!Touchstone")),
                   P("UseInductance", "bool", "False", visible_if=("Model", "!Touchstone")),
                   P("Inductance", "expr", "1nH", visible_if=("Model", "!Touchstone")),
                   P("UseCapacitance", "bool", "False", visible_if=("Model", "!Touchstone")),
                   P("Capacitance", "expr", "1pF", visible_if=("Model", "!Touchstone")),
                   P("TouchstoneFile", "text", "", label="Touchstone file", visible_if=("Model", "Touchstone"),
                     help="Path of the .s1p/.s2p file (absolute or relative to the project file)"),
                   P("TouchstoneMount", "choice", "Series", choices=("Series", "Shunt"), label="2-port measured as",
                     visible_if=("Model", "Touchstone"),
                     help="How the component sat in the 2-port test fixture: in series between the ports (usual "
                          "for chip inductors and capacitors) or as a shunt to ground. Ignored for .s1p files"),
                   P("Component", "text", "", help="Package or part number of a component inserted from the "
                                                    "Lumped Elements tab (information only)"),
                   P("IntegrationLine", "points", "", help="Start;End point of the current flow line, from one conductor to the other. Set "
                     "automatically between the two conductors touching the sheet; right click the boundary to "
                     "draw it in the 3D view or to place it automatically again. Given in the coordinates of the sheet as created: "
                     "the line moves, rotates and mirrors with its object")],
    "Radiation": [P("Order", "choice", "First order", choices=("First order", "Second order")),
                  P("FarFieldReference", "bool", "True", label="Include for near/far field calculation")],
    "PML": [P("Thickness", "length", "", help="Empty = lambda/4 at lowest frequency"),
            P("Layers", "int", "5", label="Mesh layers"), P("Exponent", "expr", "2"),
            P("MaxAttenuation", "expr", "8", label="Max. attenuation coefficient")],
    "Symmetry": [P("Type", "choice", "Perfect E", choices=("Perfect E", "Perfect H")),
                 P("ImpedanceMultiplier", "expr", "1")],
    "Primary": [P("UVector", "points", "", label="U vector (origin;point)")],
    "Secondary": [P("Primary", "text", ""), P("UVector", "points", ""),
                  P("PhaseMode", "choice", "Scan Angles", label="Phase delay",
                    choices=("Scan Angles", "Input Phase Delay")),
                  P("ScanTheta", "angle", "0deg", label="Scan angle theta", visible_if=("PhaseMode", "Scan Angles")),
                  P("ScanPhi", "angle", "0deg", label="Scan angle phi", visible_if=("PhaseMode", "Scan Angles")),
                  P("PhaseDelay", "angle", "0deg", visible_if=("PhaseMode", "Input Phase Delay"))],
    "Layered Impedance": [],
}
UNSUPPORTED_BOUNDARIES = {"Layered Impedance": "EMerge has no layered impedance boundary yet."}
BOUNDARY_COLORS = {
    "Perfect E": "#d4a017", "Perfect H": "#2a9df4", "Finite Conductivity": "#e07b39", "Impedance": "#9b59b6",
    "Lumped RLC": "#16a085", "Radiation": "#27ae60", "PML": "#2c3e50", "Symmetry": "#7f8c8d",
    "Primary": "#c0392b", "Secondary": "#8e44ad", "Layered Impedance": "#95a5a6",
}

# --------------------------------------------------------------------------------------------
# Excitations
# --------------------------------------------------------------------------------------------
EXCITATIONS: dict[str, list[Prop]] = {
    "Wave Port": [P("PortNumber", "int", "1"), P("NumberOfModes", "int", "1"),
                  P("ModeType", "choice", "Auto", choices=("Auto", "TEM", "TE", "TM")),
                  P("ImpedanceDefinition", "choice", "Zpv", choices=("Zpv", "Zpi", "Zvi", "Zwave"),
                    help="Characteristic impedance Zo of the port: Zpv (power and voltage along the Integration Line), "
                         "Zpi (power and current), Zvi (voltage and current), or Zwave, the wave impedance E_t/H_t of "
                         "the mode (needs no line; eta0/sqrt(1-(fc/f)^2) for TE10)"),
                  P("IntegrationLine", "points", "",
                    help="Start;End of the voltage line of mode 1, from the signal conductor to its ground: sets "
                         "the line impedance (Zpv, Zvi) and the sign of the mode. Empty: between the two conductors "
                         "on the port face; with more than two, from the narrowest to the largest one. The Modes "
                         "tab of the port dialog sets a line per mode (New Line... draws it in the 3D view). Not "
                         "used in a terminal solution"),
                  P("Renormalize", "bool", "False", tab="Post Processing"),
                  P("RenormImpedance", "impedance", "50ohm", tab="Post Processing", visible_if=("Renormalize", "True"),
                    help="Reference impedance of the S-parameters, may be complex (12-150j ohm): power waves, so a "
                         "load of the conjugate impedance is matched (S11 = 0)"),
                  P("Deembed", "bool", "False", tab="Post Processing"),
                  P("DeembedDistance", "length", "0", tab="Post Processing", visible_if=("Deembed", "True")),
                  P("ReferenceConductor", "text", "", label="Reference conductor", tab="Terminals",
                    help="Terminal solution: the conductor on the port face that is the reference (ground) of "
                         "the terminals, as an object or boundary name. Empty: the largest conductor. Every "
                         "other conductor touching the port face is one terminal; the terminals refer to the "
                         "renormalization impedance when Renormalize is on, else to 50 ohm")],
    "Lumped Port": [P("PortNumber", "int", "1"),
                    P("Impedance", "impedance", "50ohm", label="Full port impedance",
                      help="Reference impedance of the port, may be complex (12-150j ohm, e.g. a chip): the S-parameters "
                           "are power waves, so S11 = 0 when the structure is the conjugate impedance. The resistive "
                           "sheet of the solver uses the real part"),
                    P("IntegrationLine", "points", "", help="Start;End of the voltage line, from one conductor to the other. Set "
                     "automatically between the two conductors touching the sheet (empty = auto); right click the "
                     "port to draw it in the 3D view or to place it automatically again. Given in the coordinates of the sheet as "
                     "created: the line moves, rotates and mirrors with its object"),
                    P("PortParasitics", "choice", "None", label="De-embed port parasitics",
                      choices=("None", "Port simulation", "Manual"), tab="Post Processing",
                      help="Removes the parasitics of the port sheet from the S-parameters, so the reference plane "
                           "moves from the sheet to the conductors: a shunt capacitance across the port and a "
                           "series inductance of the current along its height. Port simulation: Hertzon solves "
                           "two short pieces of the line the port feeds (the model's cross-section just behind "
                           "the port) with the port at both ends and fits L and C (a port at the end of a line, "
                           "e.g. at the board edge); Manual: the values below. The mesh and the solution of the "
                           "design are unchanged"),
                    P("PortInductance", "expr", "0nH", label="Series inductance", tab="Post Processing",
                      visible_if=("PortParasitics", "Manual"),
                      help="Series inductance removed from the port (e.g. 0.4nH)"),
                    P("PortCapacitance", "expr", "0pF", label="Shunt capacitance", tab="Post Processing",
                      visible_if=("PortParasitics", "Manual"),
                      help="Shunt capacitance across the port removed from the port (e.g. 0.05pF)"),
                    P("DeembedDistance", "length", "0mm", label="De-embed distance", tab="Post Processing",
                      visible_if=("PortParasitics", "Port simulation"),
                      help="Moves the reference plane this far along the line the port feeds, with the line's "
                           "impedance and propagation constant from the port simulation (like the de-embedding "
                           "of a wave port): positive removes that length of line from the S-parameters, "
                           "negative adds it. 0: the plane stays at the port")],
    "Floquet Port": [P("PortNumber", "int", "1"),
                     P("NumberOfModes", "int", "2", help="1 = TE00, 2 = TE00 and TM00, more = also the grating modes, TE and TM "
                       "per order: TE10 and TM10, for the order -1 TEm10 and TMm10"),
                     P("Permittivity", "expr", "", label="Medium permittivity")],
    "Incident Plane Wave": [P("VectorInput", "choice", "Cartesian", label="Vector input format",
                              choices=("Cartesian", "Spherical")),
                            P("E0Vector", "text", "1,0,0", label="Eo vector (X,Y,Z)",
                              help="Polarization; normalized to a unit vector, scale with E0",
                              visible_if=("VectorInput", "Cartesian")),
                            P("KVector", "text", "0,0,1", label="k direction (X,Y,Z)",
                              visible_if=("VectorInput", "Cartesian")),
                            P("Theta", "angle", "0deg", label="IWavTheta", visible_if=("VectorInput", "Spherical")),
                            P("Phi", "angle", "0deg", label="IWavPhi", visible_if=("VectorInput", "Spherical")),
                            P("Polarization", "angle", "0deg", label="Polarization angle",
                              visible_if=("VectorInput", "Spherical")),
                            P("ZeroPhasePosition", "point", "0,0,0", label="Zero phase position"),
                            P("EMagnitude", "expr", "1", label="E0 (V/m)")],
}
FACE_EXCITATIONS = {"Wave Port", "Lumped Port", "Floquet Port"}
EXCITATION_COLORS = {"Wave Port": "#e74c3c", "Lumped Port": "#e67e22", "Floquet Port": "#c0392b",
                     "Incident Plane Wave": "#f1c40f", "Voltage": "#e74c3c", "Charge": "#8e44ad",
                     "Current": "#d35400", "Coil": "#d18b4a", "Permanent Magnet": "#c94ad1"}

# --------------------------------------------------------------------------------------------
# Electrostatic designs (SolutionType "Electrostatic"): their own boundaries and excitations instead of the
# high-frequency ones. The field is the potential V of div(eps grad V) = -rho, with eps = e0 * er of the
# materials; a conductor is an equipotential body.
# --------------------------------------------------------------------------------------------
STATIC_BOUNDARIES: dict[str, list[Prop]] = {
    "Ground": [],
}
STATIC_EXCITATIONS: dict[str, list[Prop]] = {
    "Voltage": [P("Voltage", "expr", "1V",
                  help="Potential of the selected conductors (objects) or faces. Each Voltage excitation is one "
                       "terminal of the capacitance matrix")],
    "Charge": [P("Charge", "expr", "1pC",
                 help="Total charge. On a conductor (object): the conductor floats and carries this charge. On a "
                      "dielectric object: spread evenly over its volume. On faces: spread evenly over their area")],
}
# DC conduction: the potential V of div(sigma grad V) = 0 in the conducting materials; PEC bodies are electrodes
# (equipotential), insulators carry no current.
DC_EXCITATIONS: dict[str, list[Prop]] = {
    "Voltage": [P("Voltage", "expr", "1V",
                  help="Potential of the selected electrodes (objects) or faces. Each Voltage excitation is one "
                       "terminal of the conductance and resistance matrices")],
    "Current": [P("Current", "expr", "1A",
                  help="Total current into the model. On faces: it enters evenly over their area. On an object: it "
                       "is injected evenly into its volume; a PEC object with a current is a floating electrode")],
}
# every low-frequency excitation kind (the lookups by kind)
ALL_STATIC_EXCITATIONS: dict[str, list[Prop]] = {**DC_EXCITATIONS, **STATIC_EXCITATIONS}
STATIC_BOUNDARY_COLORS = {"Ground": "#2c3e50"}
# Magnetostatics (SolutionType "Magnetostatic"): the vector potential A of curl(nu curl A) = J + curl(nu Br), with
# nu = 1 / (mu0 mur) of the materials (iron: the permeability of its material). The outer faces of the model are
# flux parallel (n x A = 0) unless a Magnetic Symmetry boundary is assigned there.
MS_BOUNDARIES: dict[str, list[Prop]] = {
    "Magnetic Symmetry": [],
    "Magnetic Insulation": [],
}
MS_EXCITATIONS: dict[str, list[Prop]] = {
    "Coil": [P("Current", "expr", "1A", label="Current per turn",
               help="DC current of one turn. Each Coil is one terminal of the inductance matrix"),
             P("Turns", "int", "1", label="Number of turns",
               help="The coil object is a homogenised winding: the current through its cross section is turns times "
                    "the current per turn"),
             P("AxisOrigin", "point", "0,0,0", label="Axis origin",
               help="Coil assigned to an object: a closed winding, the current flows around this axis (right hand "
                    "rule). Coil assigned to two faces of one object: the current enters at the first face and "
                    "leaves at the second (terminals on the outer boundary of the model, as for leads), the axis "
                    "is not used"),
             P("AxisDirection", "vector", "0,0,1", label="Axis direction")],
    "Permanent Magnet": [P("Remanence", "expr", "1.2", label="Remanence Br (T)",
                           help="Remanent flux density of the magnet. The recoil permeability is the permeability "
                                "of the object's material (about 1.05 for NdFeB)"),
                         P("Direction", "vector", "0,0,1", label="Magnetization direction")],
}
MS_BOUNDARY_COLORS = {"Magnetic Symmetry": "#7f8c8d", "Magnetic Insulation": "#2c3e50"}


def is_static(design) -> bool:
    """A design of the low-frequency (static) solution types: electrostatic, DC conduction or magnetostatic."""
    return getattr(design, "kind", "3d") == "3d" and \
        str(getattr(design, "settings", {}).get("SolutionType", "Modal")) in STATIC_TYPES


def is_planar(design) -> bool:
    """A planar design: the 3D model read as a layered board and solved with the 2.5D method of moments."""
    return getattr(design, "kind", "3d") == "3d" and \
        str(getattr(design, "settings", {}).get("SolutionType", "Modal")) in PLANAR_TYPES


def is_dc(design) -> bool:
    """A DC conduction design (resistance, current density)."""
    return is_static(design) and design.settings.get("SolutionType") == "DC Conduction"


def is_magnetostatic(design) -> bool:
    """A magnetostatic design (inductance matrix, B and H field)."""
    return is_static(design) and design.settings.get("SolutionType") == "Magnetostatic"


# what the planar solver reads; the rest is offered greyed out with the reason (planar_reason)
PLANAR_BOUNDARIES = ("Perfect E", "Finite Conductivity")
PLANAR_EXCITATIONS = ("Lumped Port", "Wave Port")


PLANAR_OPEN = "Not needed for Planar MoM: the space above the board is open"
PLANAR_OWN_MESH = "Not used by Planar MoM: the solver meshes the metal itself (setup option Mesh: Fast or Accurate)"


def planar_reason(design, family: str, kind: str = "") -> str:
    """Why a boundary, excitation or mesh operation (family "boundary", "excitation", "mesh") has no use in a
    planar design; "" when it can be assigned, and in every design of another solution type."""
    if not is_planar(design):
        return ""
    if family == "mesh":
        return PLANAR_OWN_MESH
    if family == "boundary" and kind in ("Radiation", "PML"):
        return PLANAR_OPEN
    if family == "boundary" and kind not in PLANAR_BOUNDARIES:
        return "Not supported by Planar MoM: metal is Perfect E or Finite Conductivity"
    if family == "excitation" and kind not in PLANAR_EXCITATIONS:
        return "Not supported by Planar MoM: use a Lumped Port or a Wave Port"
    return ""


def planar_saves_volume(design) -> bool:
    """A planar design with a setup that computes E and H in and above the board (setup option E and H fields)."""
    return is_planar(design) and any(s.props.get("SaveFields", "False") == "True" for s in design.setups)


def boundary_table(design) -> dict[str, list[Prop]]:
    """The boundaries a design can assign: the low-frequency ones or the high-frequency ones."""
    if is_magnetostatic(design):
        return MS_BOUNDARIES
    return STATIC_BOUNDARIES if is_static(design) else BOUNDARIES


def excitation_table(design) -> dict[str, list[Prop]]:
    """The excitations a design can assign: DC conduction, electrostatic or high-frequency ones."""
    if is_dc(design):
        return DC_EXCITATIONS
    if is_magnetostatic(design):
        return MS_EXCITATIONS
    return STATIC_EXCITATIONS if is_static(design) else EXCITATIONS


def assignment_props(family: str, kind: str) -> list[Prop]:
    """The properties of a boundary ("boundary"), excitation ("excitation") or mesh operation ("mesh" or
    "meshop") of any solution type."""
    if family == "boundary":
        return BOUNDARIES.get(kind) if kind in BOUNDARIES else {**STATIC_BOUNDARIES, **MS_BOUNDARIES}[kind]
    if family == "excitation":
        return EXCITATIONS.get(kind) if kind in EXCITATIONS else {**ALL_STATIC_EXCITATIONS, **MS_EXCITATIONS}[kind]
    return MESH_OPS[kind]

# --------------------------------------------------------------------------------------------
# Mesh operations
# --------------------------------------------------------------------------------------------
MESH_OPS: dict[str, list[Prop]] = {
    "Length Based On Selection": [P("MaxLength", "length", "1", label="Maximum length of elements"),
                                  P("RestrictElements", "bool", "False", label="Restrict the number of elements"),
                                  P("MaxElements", "int", "1000", label="Maximum number of elements",
                                    visible_if=("RestrictElements", "True"))],
    "Length Based Inside Selection": [P("MaxLength", "length", "1", label="Maximum length of elements"),
                                  P("RestrictElements", "bool", "False", label="Restrict the number of elements"),
                                  P("MaxElements", "int", "1000", label="Maximum number of elements",
                                    visible_if=("RestrictElements", "True"))],
    "Length Based On Edges": [P("MaxLength", "length", "0.5", label="Maximum length of elements"),
                                  P("RestrictElements", "bool", "False", label="Restrict the number of elements"),
                                  P("MaxElements", "int", "1000", label="Maximum number of elements",
                                    visible_if=("RestrictElements", "True"))],
    "Skin Depth Based": [P("SkinDepth", "length", "2um"), P("Layers", "int", "2"),
                         P("SurfaceTriangleLength", "length", "1")],
}

# --------------------------------------------------------------------------------------------
# Analysis
# --------------------------------------------------------------------------------------------
SETUP: list[Prop] = [
    P("Enabled", "bool", "True"),
    P("SolutionFrequencyMode", "choice", "Single", label="Solution frequency",
      choices=("Single", "Multi-Frequencies", "Broadband")),
    P("Frequency", "freq", "5GHz", visible_if=("SolutionFrequencyMode", "Single")),
    P("MultiFrequencies", "text", "1GHz,2GHz", label="Frequencies (optional own Max Delta S: 2.45GHz:0.01)",
      visible_if=("SolutionFrequencyMode", "Multi-Frequencies")),
    P("LowFrequency", "freq", "1GHz", visible_if=("SolutionFrequencyMode", "Broadband")),
    P("HighFrequency", "freq", "10GHz", visible_if=("SolutionFrequencyMode", "Broadband")),
    P("BroadbandFrequencies", "int", "3", label="Adaptive frequencies in the band",
      visible_if=("SolutionFrequencyMode", "Broadband"),
      help="Number of adaptive frequencies, evenly spaced from Low to High Frequency (at least 2). Every pass "
           "solves all of them; the adaptive passes converge on the mean Delta S of these frequencies"),
    P("PortsOnly", "bool", "False", label="Solve ports only",
      help="Solve only the port modes of the wave ports: port impedance Zo, propagation constant Gamma and "
           "the port fields at the solution frequency and the sweep frequencies, without the 3D solution "
           "(no S-parameters). For checking ports quickly"),
    P("MaximumPasses", "int", "15", label="Maximum number of passes"),
    P("MaximumDeltaS", "float", "0.02", label="Maximum Delta S"),
    P("DeltaSQuantity", "choice", "Complex S", label="Delta S of", choices=("Complex S", "Magnitude |S|"),
      help="Complex S: the change of the complex S-parameters between passes (magnitude and phase). "
           "Magnitude |S|: only the change of their magnitudes. Port modes are compared in the same sign and "
           "order either way (matched by their fields from pass to pass)"),
    P("MaximumDeltaEnergy", "float", "0.001", label="Maximum Delta Energy",
      help="Incident wave designs (no ports): relative change of the scattered energy between passes (default 0.001)"),
    P("UseMatrixConvergence", "bool", "False", label="Use matrix convergence"),
    P("MaxDeltaMag", "float", "0.02", label="Max delta |S|", visible_if=("UseMatrixConvergence", "True")),
    P("MaxDeltaPhase", "float", "2", label="Max delta phase S (deg)", visible_if=("UseMatrixConvergence", "True")),
    P("UsePowerBalance", "bool", "False", label="Use power balance convergence",
      help="Antennas: a pass also has to conserve power, |Prad + Ploss - Pacc| / Pin below Max power balance, "
           "and the radiation efficiency may change by at most Max delta efficiency between passes. Prad is "
           "integrated on the far field surface, Ploss in lossy materials and on finite conductivity, "
           "impedance and lumped RLC boundaries. Costs a far field surface integral per pass"),
    P("MaxPowerBalance", "float", "0.01", label="Max power balance", visible_if=("UsePowerBalance", "True")),
    P("MaxDeltaEfficiency", "float", "0.01", label="Max delta efficiency", visible_if=("UsePowerBalance", "True")),
    # Options
    P("LambdaRefinement", "bool", "True", label="Do lambda refinement", tab="Options",
      help="On: the initial mesh has no element longer than Lambda target x wavelength in "
           "the material. Off: the initial mesh only follows the geometry, the adaptive passes refine it."),
    P("LambdaTarget", "float", "0.3333", label="Lambda target", tab="Options",
      enabled_if=("LambdaRefinement", "True"),
      help="Maximum element length of the initial mesh as a fraction of the wavelength (0.02 to 1). The "
           "default follows the basis order: 0.1 for Zero Order, 0.3333 for First Order, 0.6667 "
           "for Second Order; changing the order in this dialog changes a default value with it."),
    P("UseFreeSpaceLambda", "bool", "False", label="Use free space lambda", tab="Options"),
    P("PercentRefinement", "float", "30", label="Maximum refinement per pass (%)", tab="Options"),
    P("MaximumRefinement", "int", "1000000", label="Maximum number of tetrahedra", tab="Options"),
    P("MinimumPasses", "int", "2", label="Minimum number of passes", tab="Options",
      help="At least 2: the first pass has nothing to compare with"),
    P("MinimumConvergedPasses", "int", "1", label="Minimum converged passes", tab="Options"),
    P("BasisOrder", "choice", "First Order", label="Order of basis functions", tab="Options",
      choices=("Zero Order", "First Order", "Second Order"),
      help="Zero Order: 6 edge functions per tetrahedron (fast, needs a fine mesh). "
           "First Order: 20 functions, quadratic mixed order (default). Second Order: higher order for "
           "strong field gradients; Hertzon uses the complete quadratic space (30 functions). "
           "'Mixed Order' (order chosen per element) is not available in the EMerge solver."),
    P("CurvedElements", "bool", "True", label="Curved elements on curved surfaces", tab="Options"),
    P("ConvergePortZo", "bool", "True", label="Converge wave port Zo", tab="Options",
      help="On: the characteristic impedance (Zo) of TEM wave ports and the terminal voltages of a terminal "
           "solution are converged on a refined 2D mesh of the port face. Off: they are taken from the coarse port "
           "face of the 3D mesh (as in earlier versions). The S-parameters normalized to the port mode are the same."),
    P("PortZoTolerance", "float", "0.3", label="Wave port Zo tolerance (%)", tab="Options",
      enabled_if=("ConvergePortZo", "True"),
      help="Accuracy of the characteristic impedance (Zo) of wave ports. Zo is converged on a refined 2D mesh of "
           "the port face until it changes less than this between two refinement steps (0.05 to 5 %). The "
           "converged port face is kept with the results and reused by later runs of the same port."),
    P("Solver", "choice", "Auto", label="Matrix solver", tab="Options", choices=SOLVERS),
    # Advanced
    P("ErrorInclusion", "float", "50", label="Error field inclusion (%)", tab="Advanced"),
    P("RefinementRatio", "float", "0.6", label="Element size ratio of refined elements", tab="Advanced"),
    P("GrowthRate", "float", "1.6", label="Mesh growth rate", tab="Advanced"),
    P("EnforceRefinementPercent", "bool", "True", label="Enforce refinement percentage", tab="Advanced"),
    P("RefinementMethod", "choice", "hzAURA (EMerge)", label="Mesh refinement", tab="Advanced", choices=("hzAURA (EMerge)", "Local (Delaunay)", "Remesh (slow)", "Remesh (stable, experimental)")),
    P("SaveFields", "bool", "True", label="Save fields at solution frequency", tab="Advanced"),
    P("Threads", "int", "0", label="Solver cores (0 = Tools > Options)", tab="Advanced"),
]

# Analysis of a circuit design. Hertzon solves the schematic (lines, lumped parts, 3D blocks) itself; with
# transistors the bias point and the small-signal device admittances come from ngspice, the harmonic balance from
# circuitRF (see hertzon/solver/nonlinear.py).
CIRCUIT_ANALYSES = ("S-Parameters", "Harmonic Balance", "Mixer")
_MIX = ("CircuitAnalysis", "Mixer")
CIRCUIT_SETUP: list[Prop] = [
    P("CircuitAnalysis", "choice", "S-Parameters", label="Analysis", choices=CIRCUIT_ANALYSES,
      help="S-Parameters: Hertzon's linear circuit solver; with nonlinear devices the bias point and the "
           "small-signal device admittances come from ngspice. Harmonic Balance: large-signal single tone, solved "
           "by circuitRF on Hertzon's linear network. Mixer: two-tone harmonic balance (LO and RF) by circuitRF, "
           "conversion loss and isolation over an RF sweep"),
    P("Tone", "freq", "1GHz", label="Fundamental", visible_if=("CircuitAnalysis", "Harmonic Balance")),
    P("Harmonics", "int", "5", label="Harmonics", visible_if=("CircuitAnalysis", "Harmonic Balance")),
    P("DrivePort", "text", "Port1", label="Drive port", visible_if=("CircuitAnalysis", "Harmonic Balance"),
      help="The port that drives the circuit with its available power; the other ports terminate in Z0"),
    P("Power", "text", "-30", label="Available power (dBm)", visible_if=("CircuitAnalysis", "Harmonic Balance"),
      help="One value, a list (-30, -20, -10) or start:step:stop (-30:2:10)"),
    # two-tone harmonic balance of a mixer: an LO and a small RF signal, the IF read at its port
    P("LOPort", "text", "LO", label="LO port", visible_if=_MIX,
      help="The port of the local oscillator, a source of the LO power"),
    P("LOPower", "text", "7", label="LO power (dBm)", visible_if=_MIX,
      help="Available LO power: one value, a list (3, 7, 10) or start:step:stop"),
    P("RFPort", "text", "RF", label="RF port", visible_if=_MIX),
    P("RFPower", "text", "-20", label="RF power (dBm)", visible_if=_MIX,
      help="Available power of the RF signal, small enough that the mixer is linear in it"),
    P("IFPort", "text", "IF", label="IF port", visible_if=_MIX),
    P("RFStart", "freq", "2GHz", label="RF start", visible_if=_MIX),
    P("RFStop", "freq", "4GHz", label="RF stop", visible_if=_MIX),
    P("RFPoints", "int", "21", label="RF points", visible_if=_MIX),
    P("IFFreq", "freq", "200MHz", label="IF frequency", visible_if=_MIX,
      help="The LO follows the RF so that the IF stays at this frequency"),
    P("LOSide", "choice", "Low", label="LO side", choices=("Low", "High"), visible_if=_MIX,
      help="Low: LO = RF - IF; High: LO = RF + IF"),
    P("MixOrder", "int", "13", label="Mixing order", visible_if=_MIX,
      help="Products k1 LO + k2 RF with |k1| + |k2| up to this order are kept. A diode mixer needs about 13: the "
           "IF depends on the high harmonics of the LO (order 7 was 1 dB off an ngspice transient analysis)"),
]


SWEEP: list[Prop] = [
    P("Enabled", "bool", "True"),
    P("SweepType", "choice", "Interpolating", choices=("Discrete", "Interpolating", "Fast")),
    P("Distribution", "choice", "Linear Step", choices=("Linear Step", "Linear Count", "Log Scale", "Single Points")),
    P("Start", "freq", "1GHz", visible_if=("Distribution", "!Single Points")),
    P("Stop", "freq", "10GHz", visible_if=("Distribution", "!Single Points")),
    P("Step", "freq", "0.1GHz", visible_if=("Distribution", "Linear Step")),
    P("Count", "int", "101", visible_if=("Distribution", "Linear Count")),
    P("SamplesPerDecade", "int", "20", visible_if=("Distribution", "Log Scale")),
    P("Points", "text", "1GHz;2GHz", visible_if=("Distribution", "Single Points"),
      help="Frequencies separated by ';' (',' is accepted as well)"),
    P("SaveFields", "bool", "False", label="Save fields (all frequencies)", visible_if=("SweepType", "!Interpolating"),
      help="Store the fields at every sweep frequency: field plots, far fields, gain patterns and antenna "
           "parameters over frequency (needs disk space). Discrete and Fast sweeps"),
    P("SaveFarFields", "bool", "False", label="Save far fields (all frequencies)",
      visible_if=("SweepType", "!Interpolating"),
      help="Store only what far fields need at every sweep frequency (the fields on the radiation boundary and "
           "the losses): radiation patterns, gain and antenna parameters over frequency, without the disk space "
           "of the volume fields. Included in 'Save fields (all frequencies)'. Discrete and Fast sweeps"),
    P("ErrorTolerance", "float", "0.5", label="Error tolerance (%)", visible_if=("SweepType", "!Discrete")),
    P("MaxSolutions", "int", "250", label="Max solutions", visible_if=("SweepType", "!Discrete")),
    P("Parallel", "bool", "False", label="Solve frequencies in parallel"),
]

# the planar solver has one kind of sweep (one factorised matrix and a reduced basis for a band) and computes fields at the
# solution frequency only, and so far fields unless the board is as drawn
_PLANAR_SWEEP_UNUSED = ("SweepType", "SaveFields", "SaveFarFields", "ErrorTolerance", "MaxSolutions", "Parallel")
_PLANAR_FAR_FIELDS = P("SaveFarFields", "bool", "False", label="Save far fields (all frequencies)",
                       help="Radiation patterns, gain and efficiency over frequency. Needs Board 'As drawn' in the "
                            "solution setup; an infinite board has far fields at the solution frequency only")
_PLANAR_RESONANCES = P("Resonances", "bool", "False", label="More frequencies at narrow resonances",
                       help="Between the frequencies of the sweep the S-parameters and the radiated power are looked at twenty times closer, and "
                            "frequencies are added where a straight look from one to the next would miss a resonance. Costs next to no time. Needs "
                            "Board 'As drawn' in the solution setup")


def sweep_props(design) -> list[Prop]:
    """The properties of a frequency sweep the solver of the design uses."""
    if is_planar(design):
        return [p for p in SWEEP if p.name not in _PLANAR_SWEEP_UNUSED] + [_PLANAR_FAR_FIELDS, _PLANAR_RESONANCES]
    return SWEEP


OPTIMIZERS = ("Conjugate Gradient", "Latin Hypercube + Nelder-Mead", "Derivative Trust Region", "Space Mapping")
COST_FUNCTIONS = ("Error Area", "Worst Case")
GOAL_CONDITIONS = ("<=", ">=", "=", "Ripple <=")

# Optimization > Parametric ('Add/Edit Sweep' types and the Options tab)
PARAMETRIC_SWEEP_TYPES = ("Single value", "Linear step", "Linear count", "Decade count", "Octave count",
                          "Exponential count")
CALC_FUNCTIONS = ("Value", "Max", "Min", "Mean", "Peak to Peak", "Frequency of Max", "Frequency of Min")
PARAMETRIC: list[Prop] = [
    P("SaveFields", "bool", "False", label="Save fields and mesh",
      help="Keep fields and mesh of every variation (field overlays, far fields). Off: only S-parameters, "
           "convergence and the calculations are kept"),
    P("ParallelVariations", "int", "1", label="Parallel variations",
      help="Variations solved at the same time; the cores are shared between them"),
]

# Optimization > Tolerance: what a tolerance is (for a library of manufacturing processes later), and its options
TOLERANCE_KINDS = ("", "Trace width", "Gap", "Height", "Er", "Component value", "Other")
TOLERANCE: list[Prop] = [
    P("Method", "choice", "Limits", choices=("Limits", "Monte Carlo"),
      help="Limits: the design at the limits of the tolerances, alone and combined (worst case). Monte Carlo: random values "
           "between the limits, for many tolerances at once"),
    P("Samples", "int", "200", visible_if=("Method", "Monte Carlo"),
      help="Random designs analyzed besides the nominal one (20 to 2000). More samples keep the first ones"),
    P("Distribution", "choice", "Normal", choices=("Normal", "Uniform"), visible_if=("Method", "Monte Carlo"),
      help="Your assumption: a manufacturer guarantees limits, not what happens between them. Both are centred between the "
           "limits and have no values outside them. Uniform: every value between the limits is equally likely"),
    P("LimitSigmas", "float", "3", label="Limits at (standard deviations)", visible_if=("Method", "Monte Carlo"),
      enabled_if=("Distribution", "Normal"),
      help="Normal distribution: how many standard deviations the limits are from the middle. 3: the standard deviation is a "
           "third of a tolerance of +-. Values beyond the limits are not used"),
    P("Seed", "int", "1", visible_if=("Method", "Monte Carlo"),
      help="Start of the random numbers: the same seed gives the same samples again, another one gives others"),
    P("MiddleValues", "bool", "False", label="Also the middle values", visible_if=("Method", "Limits"),
      help="Combine the nominal values with the limits too, and analyze every tolerance alone also halfway to its "
           "limits: finds more of what happens between the limits, with many more analyses"),
]

# Optimization > Optimization. Conjugate gradient defaults: the settings of the hairpin filter runs
# (filterbench configs hairpin_3_conjugateGradient_3 / Hairpin_5_conjugateGradient)
OPTIMIZATION: list[Prop] = [
    P("Optimizer", "choice", "Conjugate Gradient", choices=OPTIMIZERS,
      help="Conjugate Gradient: projected nonlinear conjugate gradient (Polak-Ribiere+) on the variables scaled "
           "to 0..1 between their Min and Max, with a finite-difference gradient and a backtracking line "
           "search. Latin Hypercube + Nelder-Mead: solves a Latin hypercube sample of the variable ranges (and "
           "the start design), then runs Nelder-Mead chains from the best distinct sample points side by side; "
           "finds good designs far from the start values and does not need a gradient (several resonances, "
           "antennas, rough cost). Derivative Trust Region: every round solves the design once, computes its "
           "derivative tuning model (as Compute Derivatives) and minimizes the goals on the model within a part "
           "of the tuning range; the step is checked with a solve. Few solves for designs near the goal (at most 6 "
           "variables, the topology must not change). A Planar MoM design has no tuning model: its model comes from "
           "a few solves around the design (two per variable, in parallel). Space Mapping: a circuit design with the same variables is "
           "the fast coarse model; it is optimized on the goals, and every round solves the 3D design once, fits "
           "the circuit to the solved S-parameters and moves the 3D variables so that the fitted circuit values "
           "reach the circuit optimum. A few solves when the circuit has the right shape of response"),
    P("CostFunction", "choice", "Error Area", label="Cost function", choices=COST_FUNCTIONS,
      help="Error Area: area of the goal violations over frequency (dB GHz), weighted and summed. "
           "Worst Case: weighted mean of the squared largest violation of every goal"),
    P("Variations", "text", "", label="Variations per evaluation",
      visible_if=("Optimizer", "!Derivative Trust Region"),
      help="Solve every candidate design several times with other values of some variables and sum the cost of "
           "the goals over all of them, e.g. 'scan_theta=0deg; scan_theta=45deg; scan_theta=45deg, scan_phi=90deg' "
           "for a phased array element that must match at broadside and when scanned. Variations are separated "
           "by semicolons, the variables of one variation by commas. Empty: the design as it is. Conjugate "
           "Gradient and Latin Hypercube + Nelder-Mead on a 3D design"),
    P("MaxEvaluations", "int", "3000", label="Maximum evaluations",
      help="Upper limit of solved designs; the optimizer usually stops earlier (tolerance or no improvement)"),
    P("ParallelEvaluations", "int", "6", label="Parallel evaluations",
      visible_if=("Optimizer", "!Derivative Trust Region"),
      help="Designs solved at the same time (the gradient samples, the sample designs and the points of the "
           "Nelder-Mead chains are independent); the cores are shared"),
    P("DifferenceStep", "float", "0.05", label="Difference step", tab="Conjugate Gradient",
      visible_if=("Optimizer", "Conjugate Gradient"),
      help="Finite-difference step of the gradient, as a fraction of each variable's range"),
    P("InitialStep", "float", "0.1", label="Initial step", tab="Conjugate Gradient",
      visible_if=("Optimizer", "Conjugate Gradient"),
      help="First line-search step along the search direction, as a fraction of the variable ranges"),
    P("GradientTolerance", "float", "0.0001", label="Gradient tolerance", tab="Conjugate Gradient",
      visible_if=("Optimizer", "Conjugate Gradient"),
      help="Stop when the largest projected gradient component falls below this value"),
    P("MaxLineTrials", "int", "16", label="Line search trials", tab="Conjugate Gradient",
      visible_if=("Optimizer", "Conjugate Gradient"),
      help="Step halvings without improvement before the optimizer stops"),
    P("Samples", "int", "24", label="Sample designs", tab="Nelder-Mead",
      visible_if=("Optimizer", "Latin Hypercube + Nelder-Mead"),
      help="Designs of the Latin hypercube sample (one in every slice of every variable range), solved before "
           "the chains start; the start design is solved as well"),
    P("Chains", "int", "4", label="Chains", tab="Nelder-Mead",
      visible_if=("Optimizer", "Latin Hypercube + Nelder-Mead"),
      help="Nelder-Mead chains, started from the best distinct designs of the sample and run side by side"),
    P("ChainEvaluations", "int", "40", label="Evaluations per chain", tab="Nelder-Mead",
      visible_if=("Optimizer", "Latin Hypercube + Nelder-Mead"),
      help="Solved designs per chain before it stops (Maximum evaluations limits the whole run)"),
    P("SimplexStep", "float", "0.08", label="Initial simplex step", tab="Nelder-Mead",
      visible_if=("Optimizer", "Latin Hypercube + Nelder-Mead"),
      help="Size of the first simplex around a start point, as a fraction of each variable's range"),
    P("SimplexTolerance", "float", "0.005", label="Simplex tolerance", tab="Nelder-Mead",
      visible_if=("Optimizer", "Latin Hypercube + Nelder-Mead"),
      help="A chain stops when its simplex is smaller than this, as a fraction of each variable's range"),
    P("Seed", "int", "1", label="Random seed", tab="Nelder-Mead",
      visible_if=("Optimizer", "Latin Hypercube + Nelder-Mead"),
      help="Seed of the sample: the same seed gives the same sample designs"),
    P("TrustRadius", "float", "0.6", label="Initial trust region", tab="Derivative Trust Region",
      visible_if=("Optimizer", "Derivative Trust Region"),
      help="Largest step of the first round, as a fraction of each variable's tuning range (1: the whole range "
           "in which no tetrahedron shrinks below 30 % of its volume; the sliders mark the part beyond 0.6). "
           "The region grows when the solves confirm the model and shrinks when they do not"),
    P("MaxRounds", "int", "10", label="Maximum rounds", tab="Derivative Trust Region",
      visible_if=("Optimizer", "Derivative Trust Region"),
      help="Rounds of model optimum and check; each costs one solve, plus a tuning model when the step is taken"),
    P("CoarseModel", "text", "", label="Circuit design (coarse model)", tab="Space Mapping",
      visible_if=("Optimizer", "Space Mapping"),
      help="Name of a circuit design of this project with the same variables as this design (the filter "
           "assistants make one); it is the fast model the goals are optimized on"),
    P("MappingRounds", "int", "6", label="Maximum rounds", tab="Space Mapping",
      visible_if=("Optimizer", "Space Mapping"),
      help="Rounds of 3D solve, circuit fit and step; each costs one 3D solve"),
    P("MappingTolerance", "float", "0.01", label="Mapping tolerance", tab="Space Mapping",
      visible_if=("Optimizer", "Space Mapping"),
      help="Stop when the fitted circuit values are this close to the circuit optimum (fraction of each "
           "variable's range)"),
    P("PlanarStage", "text", "", label="Planar MoM design (first stage)",
      help="Multi-fidelity with the method of moments: the name of a Planar MoM copy of this 3D design (the same "
           "variables, setup and sweep). The goals are optimized on it first (Derivative Trust Region, a planar "
           "solve takes seconds), and this optimization starts from its optimum, so that the 3D solves only "
           "correct what the planar model leaves out (finite board and ground). Empty: no first stage. The "
           "Design Wizard sets it for the solver choice 'MoM then FEM'"),
    # circuit designs only (the optimization dialog shows them for a circuit, see circuit_optimization_props)
    P("MultiFidelity", "bool", "False", label="Multi-fidelity: correct with the 3D layout", tab="Multi-Fidelity",
      help="The circuit is the fast model of its 3D layout ('Create 3D Layout', the same variables): the goals are "
           "optimized on the circuit, then every round solves the layout once in 3D, fits the circuit to the 3D "
           "S-parameters and moves the variables so that the fitted circuit reaches its optimum (space mapping). "
           "Typically 3 to 6 3D solves. The evaluations of the results are the 3D solves; Apply to Design sets "
           "the values in the circuit and in the layout"),
    P("FineModel", "text", "", label="3D layout design", tab="Multi-Fidelity",
      visible_if=("MultiFidelity", "True"),
      help="The 3D design solved in every round; empty: the layout created from this circuit"),
    P("FineSolution", "text", "", label="3D setup : sweep", tab="Multi-Fidelity",
      visible_if=("MultiFidelity", "True"),
      help="Setup and sweep of the layout the goals are evaluated on, for example 'Setup1 : Sweep'; empty: the "
           "first sweep of the layout"),
    P("TuningPoints", "int", "51", label="Tuning points", tab="Derivative Trust Region",
      visible_if=("Optimizer", "Derivative Trust Region"),
      help="Frequencies of the tuning model of a fast sweep or one not analyzed yet (as in the tuning panel); "
           "a discrete sweep uses its own frequencies, an interpolating one the frequencies it solved"),
]

CIRCUIT_ONLY = ("MultiFidelity", "FineModel", "FineSolution")


def optimization_props(circuit: bool) -> list[Prop]:
    """The optimizer settings of a 3D design or of a circuit: a circuit has no tuning model and is not the fine
    model of a space mapping, but can be the coarse model of its own 3D layout (multi-fidelity, with the rounds
    and the tolerance of the space mapping)."""
    import dataclasses
    if not circuit:
        return [p for p in OPTIMIZATION if p.name not in CIRCUIT_ONLY]
    out = []
    for p in OPTIMIZATION:
        if p.name in ("CoarseModel", "TrustRadius", "MaxRounds", "TuningPoints", "PlanarStage"):
            continue
        if p.name == "Optimizer":
            p = dataclasses.replace(p, choices=OPTIMIZERS[:2], enabled_if=("MultiFidelity", "False"))
        elif p.name in ("MappingRounds", "MappingTolerance"):
            p = dataclasses.replace(p, tab="Multi-Fidelity", visible_if=("MultiFidelity", "True"))
        elif p.name == "ParallelEvaluations":
            continue
        out.append(p)
    return out


COORDINATE_SYSTEM: list[Prop] = [
    P("Mode", "choice", "Axis/Position", choices=("Axis/Position", "Euler Angle ZXZ", "Euler Angle ZYZ")),
    P("Origin", "point", "0,0,0", help="Origin in the reference coordinate system"),
    P("XAxis", "point", "1,0,0", label="X Axis", visible_if=("Mode", "Axis/Position"),
      help="Direction of the local X axis (vector from the origin)"),
    P("YPoint", "point", "0,1,0", label="Y Point", visible_if=("Mode", "Axis/Position"),
      help="Vector from the origin to a point in the local XY plane"),
    P("Phi", "angle", "0deg", visible_if=("Mode", "!Axis/Position")),
    P("Theta", "angle", "0deg", visible_if=("Mode", "!Axis/Position")),
    P("Psi", "angle", "0deg", visible_if=("Mode", "!Axis/Position")),
]

INFINITE_SPHERE: list[Prop] = [
    P("CoordinateSystem", "choice", "Global", label="Coordinate system", choices=("Global",),
      help="theta/phi are measured in this coordinate system"),
    P("PhiStart", "angle", "0deg"), P("PhiStop", "angle", "360deg"), P("PhiStep", "angle", "10deg"),
    P("ThetaStart", "angle", "0deg"), P("ThetaStop", "angle", "180deg"), P("ThetaStep", "angle", "10deg"),
]

# What a port is connected to in operation (Edit Sources > Signals, model/signals.py)
SIGNAL: list[Prop] = [
    P("Drive", "choice", "Open", label="Connected to", choices=("Open", "Voltage", "Current", "Source", "Passive"),
      help="Voltage or Current: the waveform is the voltage over the part at the port, or the current through it, whatever is around "
           "it (the measured or simulated waveform of a switch). Both count from plus to minus, such as from drain to source: plus is "
           "where the integration line of the port ends. Source: a voltage source with R, L and C in series. Passive: only R, L and C in "
           "series, such as a capacitor. Open: nothing"),
    P("Waveform", "choice", "Trapezoid", choices=("Trapezoid", "Data")),
    P("Low", "float", "0V", visible_if=("Waveform", "Trapezoid")), P("High", "float", "48V", visible_if=("Waveform", "Trapezoid")),
    P("DutyCycle", "float", "50", label="Duty cycle (%)", visible_if=("Waveform", "Trapezoid"),
      help="Time between the middles of the rising and the falling edge, in percent of the period"),
    P("RiseTime", "float", "10ns", label="Rise time (0 to 100 %)", visible_if=("Waveform", "Trapezoid")),
    P("FallTime", "float", "10ns", label="Fall time (0 to 100 %)", visible_if=("Waveform", "Trapezoid")),
    P("CornerTime", "float", "", label="Corner time", visible_if=("Waveform", "Trapezoid"), empty="sharp",
      help="How long the bends at both ends of an edge take. Above 1 / (pi x corner time), 318 MHz for 1 ns, the spectrum falls by 60 instead of "
           "40 dB per decade. Empty: sharp corners, the upper bound. Trapezoid from Waveform enters what the waveform shows"),
    P("RingAmplitude", "float", "", label="Ringing (% of the step)", visible_if=("Waveform", "Trapezoid"), empty="not known",
      help="A decaying oscillation after both edges. 0: none, as a measurement shows. Empty: not known, and the emission reports show in light red "
           "what it can add"),
    P("RingFrequency", "freq", "150MHz", label="Ringing frequency", visible_if=("Waveform", "Trapezoid")),
    P("RingDecay", "float", "20ns", label="Ringing decay time", visible_if=("Waveform", "Trapezoid"),
      help="Time in which the ringing falls to 37 %"),
    P("Spectrum", "choice", "Envelope", choices=("Envelope", "Exact"),
      help="Envelope: the upper bound of the spectrum. The one of straight edges has gaps at 1, 2, 3 ... / rise time, and no real edge is "
           "exactly as long and as straight as the one entered here, so the emission must not rely on a gap. The same holds for the harmonics "
           "that the duty cycle suppresses: the plots show the upper edge. A loaded waveform counts as it is, and where the noise of the "
           "oscilloscope hides its harmonics, with the spectrum of its edges alone. Exact: every harmonic as it is, with all gaps and all noise"),
    P("Column", "text", "", label="Waveform column", visible_if=("Waveform", "Data"),
      help="Column of a loaded waveform file, 'file : column'"),
    P("Bandwidth", "freq", "", visible_if=("Waveform", "Data"), empty="not known",
      help="Of the oscilloscope together with its probe. They show 3 dB too little there, which is added again, and next to nothing above, where the "
           "upper bound of the edges and of the ringing counts. Empty for a circuit simulation"),
    P("Start", "float", "", label="Rising edge at", visible_if=("Waveform", "Trapezoid"), empty="0ns",
      help="Where the rising edge begins in the period, before the delay. Trapezoid from Waveform enters where it is in the file"),
    P("Delay", "float", "0ns", help="Shifts the waveform to later times"),
    P("Group", "text", "", label="Belongs to",
      help="Ports with the same name here count as one source, such as the switches of one half bridge. The emission reports show how "
           "much each source radiates. Empty: the port alone"),
    P("R", "float", "", help="Resistance in series; empty: none", empty="none"),
    P("L", "float", "", help="Inductance in series; empty: none", empty="none"),
    P("C", "float", "", help="Capacitance in series; empty: none (a short circuit at this place)", empty="none"),
]


def has_signals(design) -> bool:
    """The ports can carry signals: a driven full-wave solution, not one of terminals, modes of a cavity or static fields."""
    return design.kind == "3d" and design.settings.get("SolutionType", "Modal") in ("Modal", "Planar MoM")


LIMITS = ("EN 55032 Class A", "EN 55032 Class B", "EN 55011 Group 1 Class A", "EN 55011 Group 1 Class B", "EN IEC 61000-6-4",
          "EN IEC 61000-6-3", "FCC Part 15 Class A", "FCC Part 15 Class B", "Custom", "None")
# where the equipment is used that a limit line is for: every list and report shows it in parentheses
LIMIT_USE = {"EN 55032 Class A": "commercial, industrial", "EN 55032 Class B": "residential", "EN 55011 Group 1 Class A": "industrial",
             "EN 55011 Group 1 Class B": "residential", "EN IEC 61000-6-4": "industrial", "EN IEC 61000-6-3": "residential",
             "FCC Part 15 Class A": "commercial, industrial", "FCC Part 15 Class B": "residential"}


def limit_name(limit: str) -> str:
    """A limit line with its use: 'EN IEC 61000-6-4 (industrial)'."""
    return f"{limit} ({LIMIT_USE[limit]})" if limit in LIMIT_USE else limit


def find_limit(text: str) -> str:
    """The limit line that a text means: 'EN 61000-6-4', 'CISPR 32 class B', 'fcc a', 'EN 55011 industrial'. ValueError with what
    there is to choose when it is not one of them."""
    import re
    low = str(text).strip().lower()
    for k in LIMITS:
        if low == k.lower() or low == limit_name(k).lower():
            return k
    if low in ("", "no", "no limit", "no limit line"):
        return "None"
    known = "; ".join(limit_name(k) for k in LIMIT_USE)
    if re.search(r"group\s*2|cispr\s*(25|14|15)\b|\b(55025|55014|55015)\b", low):
        raise ValueError(f"'{text}' is not included. There is {known}. Any other line: Custom with the points of your copy of the standard")
    words = set(re.findall(r"[a-z]+|\d+", low))
    family = [k for k in LIMIT_USE if (
        words & {"55032", "32"} and "55032" in k or words & {"55011", "11"} and "55011" in k or "fcc" in words and "FCC" in k
        or "61000" in words and k[-1] in "34" and (not re.search(r"6\W*[34]\b", low) or re.search(rf"6\W*{k[-1]}\b", low)))]
    found = family or list(LIMIT_USE)
    a, b = bool(words & {"a", "industrial", "industry", "commercial"}), bool(words & {"b", "residential", "home"})
    if a != b:
        found = [k for k in found if ("residential" in LIMIT_USE[k]) == b]
        if not found:
            raise ValueError(f"'{text}' contradicts itself: {' and '.join(limit_name(k) for k in family)}")
    if len(found) == 1 and family:
        return found[0]
    raise ValueError(f"Which limit line is '{text}'? " + "; ".join(limit_name(k) for k in found)
                     + ". The standard follows from the product, the class from where it is used")


EMISSION: list[Prop] = [
    P("Distance", "length", "10m", help="Antenna to the middle of the board, along the floor"),
    P("Site", "choice", "Ground plane", choices=("Ground plane", "Free space"),
      help="Ground plane: a test site with a metal floor up to 1 GHz, its reflection included; the antenna is moved up and down "
           "and takes the largest value. Above 1 GHz the floor has absorbers: no reflection. Free space: a fully anechoic room, with no "
           "floor; the European standards have lower limits for it, which are used then"),
    P("TableHeight", "length", "0.8m", label="Height of the board", visible_if=("Site", "Ground plane")),
    P("ScanStart", "length", "1m", label="Antenna height from", visible_if=("Site", "Ground plane")),
    P("ScanStop", "length", "4m", label="Antenna height to", visible_if=("Site", "Ground plane")),
    P("AngleStep", "angle", "", label="Turntable step",
      help="Empty: the board turns in fine steps, so no angle is missed. 90deg: only four angles count, 360deg: only one, as in "
           "a measurement at fixed angles; compare with EmissionAllAngles, which has every direction"),
    P("AngleStart", "angle", "0deg", label="First turntable angle",
      help="With a turntable step: the first angle. At 0deg the side chosen under 'Facing the antenna' points to the antenna"),
    P("HeightStep", "length", "", label="Antenna height step", visible_if=("Site", "Ground plane"),
      help="Empty: steps of 0.1 m. A step such as 1m: only these heights count"),
    P("Up", "choice", "+Z", label="Axis pointing up", choices=("+Z", "-Z", "+X", "-X", "+Y", "-Y"),
      help="Orientation of the board on the table: the model axis that points up"),
    P("Front", "choice", "+X", label="Facing the antenna", choices=("+X", "-X", "+Y", "-Y", "+Z", "-Z"),
      help="The side of the board that faces the antenna while the turntable is at 0 deg. The angles of all reports count from there. A side "
           "that points up or down gives way to +X, or to +Y where X does"),
    P("Limit", "choice", "EN 55032 Class B", label="Limit line", choices=LIMITS, shown={k: limit_name(k) for k in LIMIT_USE},
      help="In parentheses: where the equipment is used. EN 55032: multimedia equipment. EN 55011: industrial, scientific and medical "
           "equipment, Class A up to 20 kVA. EN IEC 61000-6-4 and -6-3: equipment without its own standard. FCC Part 15: digital "
           "devices in the USA. Class A is for commercial and industrial, Class B for residential use. Custom: the points in Limit points"),
    P("LimitPoints", "text", "", label="Limit points", visible_if=("Limit", "Custom"),
      help="Frequency in MHz and field in dBuV/m at this distance, for example '30 40; 230 40; 230 47; 1000 47'"),
    P("RingingAllowance", "float", "10", label="Allowance for ringing (dB)",
      help="Most switches ring after an edge. While the ringing of a signal is empty, the reports show in light red how much it can add around "
           "its frequency, which can be any up to about 500 MHz. 10 dB are usual, 20 dB possible when little damps it. They count from edges with "
           "sharp corners, whatever corner time is entered. 0: show nothing"),
]

SOLUTION_TYPES = ("Modal", "Terminal", "Eigenmode", "Planar MoM", "Electrostatic")
STATIC_TYPES = ("Electrostatic", "DC Conduction", "Magnetostatic")
# Planar layered boards solved with the 2.5D method of moments (hertzon-mom, hertzon/solver/planar.py)
PLANAR_TYPES = ("Planar MoM",)
# Solution types that are new and not yet validated as broadly as the full-wave ones: wherever a solution type is
# chosen, the GUI marks them with an orange exclamation mark and "Experimental".
EXPERIMENTAL_TYPES = STATIC_TYPES + PLANAR_TYPES
# Design types of a project (Design.kind) and the solution types the start page lists for each. A type
# whose flag is False is shown greyed out as "not implemented yet" and cannot be chosen.
DESIGN_KINDS = {"3d": ("3D FEM", True), "circuit": ("Circuit", True)}
HIGH_FREQUENCY_TYPES = (("Modal", "Wave and lumped ports, S-parameters by mode", True),
                        ("Terminal", "Terminal voltages and currents, differential pairs", True),
                        ("Eigenmode", "Resonant frequencies and Q of cavities", True),
                        ("Planar MoM", "Layered boards (filters, couplers, patches) with the 2.5D method of moments: "
                                       "S-parameters in seconds", True))
LOW_FREQUENCY_TYPES = (("Electrostatic", "Capacitance matrix, potential, E and D field, charges", True),
                       ("DC Conduction", "Resistance and conductance matrix, current density, voltage drop, losses", True),
                       ("Magnetostatic", "Inductance matrix, coils and permanent magnets, B and H field", True),
                       ("Eddy Current", "Skin and proximity losses, coil Q", False))
CIRCUIT_ANALYSES = (("Linear Network", "S-parameters over frequency; 3D designs as linked blocks", True),
                    ("Transient", "Time signals, eye diagram, TDR", False),
                    ("Harmonic Balance", "Amplifiers and mixers with nonlinear models", False))
AUTO_OPEN_MODES = ("Off", "Auto Open", "Auto Open - Filter")

DESIGN_SETTINGS: list[Prop] = [
    P("SolutionType", "choice", "Modal", label="Solution type", choices=SOLUTION_TYPES),
    P("AutoOpen", "choice", "Off", label="Auto open region", choices=AUTO_OPEN_MODES),
    P("AutoOpenBoundary", "choice", "Auto", label="Open boundary", choices=("Auto", "Radiation", "PML"),
      visible_if=("AutoOpen", "!Off")),
    P("AutoOpenPadding", "length", "", label="Padding (empty = automatic)", visible_if=("AutoOpen", "!Off")),
    P("FilterAirMargin", "length", "12mm", label="Filter air margin", visible_if=("AutoOpen", "Auto Open - Filter")),
    P("MaterialOverride", "bool", "True", label="Material override"),
]


def frequency_entries(text: str) -> list[tuple[str, str]]:
    """The entries of a list of frequencies (MultiFrequencies), separated by ',' or ';' ("2.45GHz;6.1GHz"). An entry
    may carry its own Max Delta S after ':' ("2.45GHz:0.01"); without one the second item is ""."""
    out = []
    for x in str(text or "").replace(";", ",").split(","):
        x = x.strip()
        if not x:
            continue
        f, _, ds = x.partition(":")
        out.append((f.strip(), ds.strip()))
    return out


def frequency_list(text: str) -> list[str]:
    """The frequencies of a list of frequencies (MultiFrequencies), without their own Max Delta S."""
    return [f for f, _ in frequency_entries(text)]


def material_override(design) -> bool:
    """design setting "Material override": a metal overrides a dielectric where solids overlap."""
    return str(design.settings.get("MaterialOverride", "True")) == "True"

# Setup of an electrostatic design: adaptive passes on the energy of the solution (hertzon/solver/static.py)
STATIC_SETUP: list[Prop] = [
    P("Enabled", "bool", "True"),
    P("MaximumPasses", "int", "10", label="Maximum number of passes"),
    P("PercentError", "float", "1", label="Percent error (%)",
      help="The passes stop when the stored energy (DC conduction: the power) and every capacitance "
           "(conductance) change less than this between two passes"),
    P("SolveMatrix", "bool", "True", label="Terminal matrix",
      help="Solve once per Voltage excitation (1 V on it, 0 V on the others) for the capacitance matrix (DC "
           "conduction: the conductance and resistance matrices) and converge it too. Off: only the field of the "
           "excitations as set"),
    P("PercentRefinement", "float", "30", label="Maximum refinement per pass (%)", tab="Options"),
    P("MaximumRefinement", "int", "1000000", label="Maximum number of tetrahedra", tab="Options"),
    P("MinimumPasses", "int", "2", label="Minimum number of passes", tab="Options"),
    P("MinimumConvergedPasses", "int", "1", label="Minimum converged passes", tab="Options"),
    P("Solver", "choice", "Auto", label="Matrix solver", tab="Options", choices=SOLVERS),
    P("RefinementMethod", "choice", "hzAURA (EMerge)", label="Mesh refinement", tab="Advanced",
      choices=("hzAURA (EMerge)", "Remesh (stable, experimental)")),
    P("GrowthRate", "float", "1.6", label="Mesh growth rate", tab="Advanced",
      visible_if=("RefinementMethod", "Remesh (stable, experimental)")),
    P("SaveFields", "bool", "True", label="Save fields", tab="Advanced"),
    P("Threads", "int", "0", label="Solver cores (0 = Tools > Options)", tab="Advanced"),
]

# Setup of a magnetostatic design (hertzon/solver/magnetostatic.py): one solve per pass gives the field of every coil
# and of the magnets, so there is no matrix switch
MS_SETUP: list[Prop] = [p if p.name != "PercentError" else
                        P("PercentError", "float", "1", label="Percent error (%)",
                          help="The passes stop when the magnetic energy and every inductance change less than this "
                               "between two passes")
                        for p in STATIC_SETUP if p.name != "SolveMatrix"]


def static_setup(design) -> list[Prop]:
    """The setup properties of a low-frequency design."""
    return MS_SETUP if is_magnetostatic(design) else STATIC_SETUP


def setup_props(design, setup) -> list[Prop]:
    """The properties of a setup: magnetostatic, electrostatic, planar, eigenmode or driven."""
    if is_planar(design):
        return PLANAR_SETUP
    if is_magnetostatic(design):
        return MS_SETUP
    if is_static(design):
        return STATIC_SETUP
    return EIGEN_SETUP if setup.eigen else SETUP


# Setup of a planar design (hertzon/solver/planar.py): one solve at the solution frequency, the sweeps with the
# reduced-basis sweep of the method of moments. There are no adaptive passes: the mesh follows the metal edges.
PLANAR_SETUP: list[Prop] = [
    P("Enabled", "bool", "True"),
    P("Frequency", "freq", "5GHz", label="Solution frequency",
      help="The single solution (LastAdaptive). The mesh is sized for the highest frequency of the setup and its "
           "sweeps"),
    P("Board", "choice", "As drawn", label="Board", choices=("As drawn", "Infinite"),
      help="As drawn: the board ends at its outline and the ground is as large as it is drawn, with any shape or none. "
           "One or more dielectric layers with the same outline, Lumped Ports. Infinite: the layers and the ground plane go "
           "on without an edge; for large arrays, Wave Ports and the E and H fields"),
    P("MeshLevel", "choice", "Fast", label="Mesh", choices=("Fast", "Accurate", "Coarse"),
      help="Fast: cells of about a third of the narrowest line. Accurate: finer cells along narrow gaps between "
           "lines (coupled lines, filters), about twice the unknowns. Coarse: for the emission of boards with all the copper of "
           "a real layout, with Board 'As drawn' only. Gaps and notches of the copper narrower than 0.5 mm are closed; not for "
           "antennas, filters and matching"),
    P("ViaSpacing", "length", "", label="Thin out vias closer than", visible_if=("Board", "As drawn"),
      help="Large boards with hundreds of vias need much memory (about 230 unknowns per via on four layers). With a distance, of "
           "vias closer to each other than this that connect the same two copper areas only one is solved; the log says how many. "
           "Empty: every via as drawn"),
    P("SaveFields", "bool", "False", label="E and H fields",
      help="Also compute E and H in and above the board at the solution frequency for Plot Fields (Mag_E, "
           "Vector_H ...), with Board 'Infinite' only. Takes extra time and memory for every port; the surface current is "
           "always saved"),
    P("Threads", "int", "0", label="Solver cores (0 = Tools > Options)", tab="Advanced"),
]


EIGEN_SETUP: list[Prop] = [
    P("MinimumFrequency", "freq", "2GHz"), P("NumberOfModes", "int", "3"),
    P("MaximumPasses", "int", "6"), P("MaximumDeltaFreq", "float", "2", label="Maximum delta frequency (%)"),
    P("MinimumConvergedPasses", "int", "1", tab="Options"), P("LambdaTarget", "float", "0.3333", tab="Options"),
]


# default lambda target per basis order (Options tab of the setup)
LAMBDA_TARGETS = {"Zero Order": "0.1", "First Order": "0.3333", "Second Order": "0.6667"}


def defaults(props: list[Prop]) -> dict[str, str]:
    return {p.name: p.default for p in props}


RECT_SIZES = {"Z": ("XSize", "YSize"), "X": ("YSize", "ZSize"), "Y": ("ZSize", "XSize")}   # (first, second) in-plane


# renamed choice values: old -> current (projects, scripts and AI clients may still send the old ones)
# "Zone (experimental)" (Mmg zone re-mesh) was dropped and fell back to the slow full re-mesh. It comes
# first so that the reverse map (solution keys) gives "Local (Delaunay, experimental)" for Local.
RENAMED_VALUES = {"RefinementMethod": {"Zone (experimental)": "Local (Delaunay)",
                                       "Local (Delaunay, experimental)": "Local (Delaunay)", "Remesh": "Remesh (slow)",
                                       "AURA (EMerge, experimental)": "hzAURA (EMerge)",
                                       # last, so that the reverse map gives "AURA (EMerge)" for hzAURA
                                       "AURA (EMerge)": "hzAURA (EMerge)"}}


def upgrade_values(props: dict) -> dict:
    for k, ren in RENAMED_VALUES.items():
        if props.get(k) in ren:
            props[k] = ren[props[k]]
    return props


def upgrade_props(kind: str, props: dict) -> dict:
    """Older property names to the current ones, in place (projects, scripts and AI clients may still use
    them). CreateRectangle: Width/Height (along the first/second in-plane direction) -> XSize/YSize/ZSize."""
    if kind == "CreateRectangle" and ("Width" in props or "Height" in props):
        a, b = RECT_SIZES.get(str(props.get("Axis", "Z")), RECT_SIZES["Z"])
        if "Width" in props:
            props[a] = props.pop("Width")
        if "Height" in props:
            props[b] = props.pop("Height")
    return props


def is_visible(prop: Prop, values: dict[str, str]) -> bool:
    if not prop.visible_if:
        return True
    key, want = prop.visible_if
    have = str(values.get(key, ""))
    if want.startswith("!"):
        return have != want[1:]
    return have == want


def huray(props: dict, ev) -> tuple[float, float] | None:
    """(nodule radius in m, surface ratio) of a Finite Conductivity boundary with the Huray roughness, else None."""
    if props.get("RoughnessModel", "Hammerstad-Jensen") != "Huray":
        return None
    radius, ratio = str(props.get("NoduleRadius", "0.5um")), str(props.get("SurfaceRatio", "2.9"))
    if not radius.strip() or not ratio.strip():          # emptied: no silent default
        raise ValueError("the Huray roughness needs a nodule radius and a surface ratio")
    radius, ratio = ev.length(radius), ev.value(ratio)
    if not radius > 0:
        raise ValueError("the nodule radius of the Huray roughness must be positive")
    if not ratio >= 0:
        raise ValueError("the surface ratio of the Huray roughness must not be negative")
    return radius, ratio


def is_rough(props: dict, ev) -> bool:
    """A Finite Conductivity boundary with a surface roughness, of either model."""
    rough = huray(props, ev)
    return rough[1] > 0 if rough else ev.length(props.get("Roughness") or "0") > 0


def roughness_props(props: dict, ev) -> dict[str, str]:
    """The surface roughness of a Finite Conductivity boundary, a Substrate or a Coaxial Line (they have the same
    properties) as the properties of another one, in numbers: the model and its values."""
    rough = huray(props, ev)
    if rough:
        return {"RoughnessModel": "Huray", "NoduleRadius": f"{rough[0] * 1e6:g}um", "SurfaceRatio": f"{rough[1]:g}"}
    return {"RoughnessModel": "Hammerstad-Jensen", "Roughness": f"{ev.length(props.get('Roughness') or '0') * 1e6:g}um"}


def sweep_saves_far_fields(props: dict) -> bool:
    """A sweep that stores its far field data at every frequency (SaveFields includes SaveFarFields);
    an interpolating sweep has S-parameters only."""
    if props.get("SweepType", "Interpolating") == "Interpolating":
        return False
    return any(str(props.get(k, "False")).lower() in ("true", "1", "yes") for k in ("SaveFields", "SaveFarFields"))
