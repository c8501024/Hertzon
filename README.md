# Hertzon

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.23525537.svg)](https://doi.org/10.5281/zenodo.23525537)
[![Release](https://img.shields.io/github/v/release/c8501024/Hertzon)](https://github.com/c8501024/Hertzon/releases/latest)
[![Release build](https://github.com/c8501024/Hertzon/actions/workflows/release.yml/badge.svg)](https://github.com/c8501024/Hertzon/actions/workflows/release.yml)
[![Downloads](https://img.shields.io/github/downloads/c8501024/Hertzon/total)](https://github.com/c8501024/Hertzon/releases)
[![License: GPL v2+](https://img.shields.io/badge/license-GPL--2.0--or--later-blue)](LICENSE)
[![Python 3.13](https://img.shields.io/badge/python-3.13-blue)](https://www.python.org/)
[![Platforms](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey)](https://github.com/c8501024/Hertzon/releases/latest)
[![Solver: EMerge](https://img.shields.io/badge/solver-EMerge-orange)](https://github.com/FennisRobert/EMerge)
[![Planar solver: own MoM](https://img.shields.io/badge/planar%20solver-own%20MoM-2f78c4)](docs/PLANAR_MOM.md)
[![Multi-fidelity](https://img.shields.io/badge/multi--fidelity-circuit%20%7C%20MoM%20%7C%203D%20FEM-e8952a)](#multi-fidelity-one-design-three-levels)

![Hertzon](hertzon/gui/splash.jpg)

🎬 **[Watch the tour (about two minutes)](https://c8501024.github.io/Hertzon/#tour)**: what Hertzon does today and what comes next.

> ⚠️ **Hertzon is under active development. It can still contain bugs, which are being fixed step by step.
> Please verify important results independently and report problems as GitHub issues.**

🌐 **Website:** [c8501024.github.io/Hertzon](https://c8501024.github.io/Hertzon/)

📊 **Hertzon Bench:** [hertzon-bench.pages.dev](https://hertzon-bench.pages.dev): compare solver speed across
computers, and submit your own result from Hertzon (Tools > Solver Benchmark), see [docs/BENCHMARKS.md](docs/BENCHMARKS.md).

**Hertzon Electromagnetic AI Design Suite:** an open-source suite for co-design by engineers and AI agents. It is
**multi-fidelity** by design, with three solvers in one program: a **circuit simulator**, Hertzon's **own planar
method-of-moments (MoM) solver** and an adaptive **3D full-wave FEM** solver (frequency domain). It is made for **antennas,
microwave filters, waveguides, PCB structures and radar cross section**, with **3D modelling** in a modern interface, the **workflow
of the established design tools** and **high accuracy** from adaptive meshing and curved elements: draw or
import the model, assign boundaries and excitations, add an analysis setup with **adaptive meshing**, add
frequency sweeps, analyze, then look at S-parameters, fields
and radiation patterns. Circuit designs with lumped parts and transmission lines turn into 3D layouts
and back.

## Multi-fidelity: one design, three levels

![The same filter as a circuit, with Planar MoM and with 3D FEM](docs/screenshots/multi_fidelity.png)

*A 5 GHz edge-coupled filter with the same variables on all three levels, on four CPU cores.*

| Level | Solver | Time for this filter | Use it to |
|---|---|---|---|
| 1. Circuit | Analytic line and junction models | 0.3 s | explore and optimize freely, hundreds of designs |
| 2. Planar MoM (experimental) | Hertzon's own 2.5D method of moments, [hertzon-mom](https://github.com/c8501024/hertzon-mom) | 4 s | see all coupling between the traces, currents and patterns, tune with sliders |
| 3. 3D FEM | Adaptive finite elements with the [EMerge](https://github.com/FennisRobert/EMerge) core | 6 min 16 s | confirm the whole structure: board edges, connectors, housings, any 3D shape |

The levels work together:

* **Circuit, then 3D FEM:** the optimizer works on the circuit and corrects it with its 3D layout (space mapping),
  typically with three to six 3D solves ([how it works](docs/CIRCUIT.md#multi-fidelity-optimize-a-circuit-and-correct-it-with-its-3d-layout)).
* **MoM, then 3D FEM:** for patch antennas and patch-array elements the Design Wizard optimizes with MoM first and
  continues in 3D from that optimum ([Planar MoM](docs/PLANAR_MOM.md)).
* **Any layered board:** copy the 3D design and set its solution type to *Planar MoM*: a sweep takes seconds
  ([tutorial](docs/TUTORIAL.md#18-a-patch-array-with-planar-mom): a 1×4 patch array in 4 s instead of 2 min 26 s).
* **Boards as they are drawn (new in 0.5):** the MoM also takes the real edge of a board, with one or more layers, and a ground of
  any shape.
  An inverted-F antenna 1 mm from the edge takes one second instead of 29 s with 3D FEM, with the same resonance
  within 0.3 % and the same efficiency within about 1 point ([tutorial](docs/TUTORIAL.md#19-an-antenna-at-the-board-edge-with-planar-mom)).
  The filter above is solved this way, too: its band is within 0.2 % of 3D FEM ([comparison](docs/PLANAR_MOM.md#compared-with-3d-fem)).

## The idea

> 💡 **The idea: fast design of demanding structures.** Hertzon is built so that **optimization**,
> **multi-fidelity** and **AI** are part of every step, not add-ons. A design starts fast in a circuit, the
> Design Wizard or the planar MoM solver, is optimized there and is checked and corrected with a few full-wave 3D solves. Optimizers,
> parametric sweeps and derivative tuning work on every model. The aim is state-of-the-art methods and beyond:
> next comes the topology optimization from the author's research.
>
> 🤝 **Co-design with AI.** Every method (modelling, adaptive solving, sweeps, optimizers, derivative tuning,
> circuits, PCB import) is also a tool that an AI agent calls through **MCP** ([what is MCP?](docs/MCP.md)), and
> open **skills** give it the design know-how of experts ([Claude plugin](claude-plugin/README.md)). The AI picks and combines the methods; the engineer sets the goal, sees every step in the open window and decides.
> The AI path is built to be efficient: the tools do the heavy work in one call (design assistants, optimizers and
> tuning inside Hertzon, multi-fidelity), so the AI states goals instead of steering every run and needs few steps
> and tokens.
>
> 🧠 **Experts wanted for the skills.** The design know-how the AI uses lives in open skill files. If you are deep
> in a field (array synthesis, filters, EMC, ...), please [contribute to the skills](docs/CONTRIBUTING_SKILLS.md):
> your knowledge becomes available to everyone, and contributors are co-authors when the skills are published.

> 🆕 **New in 0.5:** Hertzon's own [planar MoM solver](docs/PLANAR_MOM.md) solves small boards and antennas at the board edge as
> they are drawn, a whole sweep in about a second, with four copper layers in four. Conductor losses at the edges of traces are
> corrected in the 3D FEM, boards come in as ODB++ jobs, and an AI assistant works right inside the window (**View > AI Chat**,
> experimental), if you like with an open model on your own computer and without an account, or through the MCP server with the
> [Claude plugin](claude-plugin/README.md). See [AI assistants (MCP)](#ai-assistants-mcp) and the [changelog](CHANGELOG.md).

Hertzon is by **Dominik Mair**. Its FEM solver core, EMerge, is by **Robert Fennis**; the planar MoM
solver is Hertzon's own.

> 📘 **New to Hertzon? Start with the [step-by-step tutorial](docs/TUTORIAL.md):** a waveguide with wave
> ports, a coaxial cable, a half-wave dipole and the RCS of a sphere, each from the empty window to the
> result, your own result quantities with equations, a stub filter as a **circuit** with its 3D layout, a
> board imported from **Gerber files**, a **2.4 GHz LNA** from the schematic to the placed board, a broadband
> **diode mixer** with harmonic balance, **subdesigns connected** on one board with matched phase, and a
> **circuit recognized from a 3D design**, plus how to let an AI assistant (Claude Code, Codex, VS Code) build
> and run simulations for you through Hertzon's **MCP server**.

> **Solver core: EMerge.** The finite-element solver core of Hertzon is [EMerge](https://github.com/FennisRobert/EMerge),
> the open-source FEM solver by **Robert Fennis**: the Nédélec formulation, element matrices, ports, boundary
> conditions, the solver interface and the AURA mesh refinement are his work, and so is the SPARTA direct
> solver that Hertzon offers as an option. Thanks to Robert for making EMerge available under the GPL.
>
> Around this core, Hertzon brings its own parts: the graphical workflow, the planar MoM solver, a circuit simulator with
> schematics that turn into 3D layouts and back, PCB import from KiCad boards, ODB++ jobs or Gerber and Excellon files with the stackup,
> the adaptive pass loop with its convergence criteria, a second local refinement method (hzmesh, local
> Delaunay), fast and interpolating sweeps with parallel sweep points, far-field and RCS post-processing
> (also of half and quarter models with symmetry planes), optimizers, parametric sweeps, derivative tuning
> with mesh morphing, solving on remote and cloud machines, and the MCP server.
>
> Some solver features were developed in Hertzon and contributed to EMerge: the curved (isoparametric)
> elements on curved surfaces, hzAURA (AURA with cavity re-meshing, so refined curved surfaces stay exact),
> multi-mode wave ports, the far field of all ports in one pass and the parallel removal of PEC unknowns (in
> EMerge's `hertzon` branch; since 3.1.0 EMerge has curved elements of its own in `main`), as well as the error
> estimate of the adaptive passes, the concave-wedge flip for AURA and fixes to port modes, curved thin
> conductors, far fields with symmetry planes and the PARDISO interface (in EMerge `main`).
>
> **Harmonic balance: circuitRF.** In circuit designs with transistors and diodes, the harmonic balance
> (gain compression over the drive power, two-tone mixer analysis) is computed by
> [circuitRF](https://github.com/potatobeanradio/circuitRF), the open-source RF circuit simulator by
> **Damon Holmes** (MIT licence). Hertzon writes its own linear network as one N-port, together with the
> devices, as a circuitRF netlist and runs circuitRF's command line; the bias point and the small-signal
> admittances come from ngspice. Both are optional and installed separately. Thanks to Damon for circuitRF.
>
> **KiCad boards: KiCad Prism.** The import of KiCad boards (`.kicad_pcb`) was contributed by **Krishna Swaroop**.
> The board file is read by the package `kicad-prism-geometry` from Krishna's open-source project
> [KiCad Prism](https://github.com/krishna-swaroop/KiCAD-Prism) (Apache 2.0, with parts under other open licences,
> among them [kicad_monkey](https://github.com/wavenumber-eng/kicad_monkey) by Wavenumber LLC, MIT licence). It gives
> Hertzon the copper as exact shapes with their nets, the holes, the board outline and the stackup. Thanks to Krishna
> for the import and the package.
>
> The microstrip synthesis in the design tools, [hfsynpy](https://github.com/GenerativeAntennaDesign/hfsynpy), is a
> Python translation of code from [KiCad](https://www.kicad.org) (GPL). Hertzon and KiCad Prism are independent
> projects, not affiliated with or endorsed by the KiCad project.

Hertzon is a desktop application (Qt + VTK) built for responsiveness with large models:
geometry is tessellated incrementally per object, the solver runs in its own process, and
results are streamed back into the GUI while it keeps working.

> Hertzon is an independent open-source project. It is not affiliated with any vendor of commercial
> simulation software.

## Install

Download the installers from the [Releases page](https://github.com/c8501024/Hertzon/releases/latest).

**Windows installer:** run **`Hertzon-Setup-<version>.exe`**. It installs Hertzon for your user
(no administrator rights) into `%LOCALAPPDATA%\Programs\Hertzon`, adds it to the start menu, the
desktop and Settings > Apps (uninstall there), opens `.hzn` projects with Hertzon and sets up the
Python environment (about 1 GB download) before it finishes.

**Updates:** when a new version is out, Hertzon shows its release notes in a small dialog after the start
(at most once every 7 days) with **Install**, **Skip this version** and **Later**; **Help > Check for
Updates...** checks at any time. Install downloads the installer, checks it and keeps your settings and the
Python environment. The check can be switched off in Tools > Options > General, or with
`HERTZON_NO_UPDATE_CHECK=1`.

**Linux:** unpack `Hertzon-<version>-linux.tar.gz` and run `./install.sh`. It installs for your user
into `~/.local/share/hertzon`, adds Hertzon to the application menu, the command `hertzon` and the
`.hzn` file type. It checks the system libraries the window needs (Qt's X11 platform plugin, OpenGL) and
offers to install missing ones with your package manager (apt, dnf, pacman or zypper). No Python is needed
beforehand. Run `install.sh` of a newer package to update, `~/.local/share/hertzon/uninstall.sh` to remove it.

**Python and package versions:** all three installers set up their own Python 3.13 with
[uv](https://github.com/astral-sh/uv), which they bring along, and install exactly the package versions of
`uv.lock`, the ones Hertzon was tested with. A Python installed on the computer is not used, and a new release
of some package cannot change an installation. An update only downloads the packages whose version changed.
Installations up to 0.4.13 used a Python of the computer: the first update after that sets up the Python
environment once again (about 1 GB download, a few minutes); SPARTA is installed again if it was there.

**macOS (Apple Silicon):** 📖 **[Step-by-step guide for the Mac](docs/INSTALL_MACOS.md)**, no experience with Terminal
needed. In short:

1. Download `Hertzon-<version>-macos-arm64.tar.gz` and double-click it in Finder.
2. Open Terminal, type `bash` and a space, drag `install.sh` from the unpacked folder into the window and press Return.
3. Open Hertzon from the Applications folder.

No Python is needed beforehand. It installs for your user into `~/Library/Application Support/Hertzon`, creates
`Hertzon.app` in `/Applications` (without administrator rights it asks for the password or uses `~/Applications`) and the
command `hertzon` in `~/.local/bin`, and opens `.hzn` projects with Hertzon. The app is made by the script on your Mac, so
Gatekeeper does not block it. The guide also covers updates, removal and common problems. On an Intel Mac use the manual
route below.

**SPARTA (optional):** all three installers offer [SPARTA](https://github.com/FennisRobert/SPARTA), the GPU/CPU
sparse direct solver of EMerge's author. It is a separate program under the AGPL-3.0, so it is installed only when
you say so: the Windows setup lists it as an unchecked component, `install.sh` asks once (on macOS with "yes"
preselected, as it is the only solver there that runs on the GPU). `HERTZON_SPARTA=1` or `0` answers without
asking. An update keeps your choice, and **Tools > Options > Install SPARTA** adds it at any time, without a restart.

**Without internet (offline packages):** for a computer that cannot reach the internet, each release also has
`Hertzon-<version>-windows-offline.zip`, `Hertzon-<version>-linux-offline.tar.gz` and
`Hertzon-<version>-macos-arm64-offline.tar.gz` (about 1 GB each). They hold the normal installer plus Python 3.13,
every package of `uv.lock` and SPARTA, so nothing is downloaded. Download it on another computer, copy it over
(USB stick, network drive), unpack it and run `Hertzon-Setup-<version>.exe` in the unpacked folder (keep the folder
`offline` next to it) or `./install.sh`. It installs to the same place as the normal installer, updates an existing
installation the same way and is removed by the normal uninstaller. On Linux the system libraries of the window
(Qt, OpenGL) still come from your package manager. `offline/THIRD_PARTY_LICENSES.txt` lists the licence and source
of every package; SPARTA's source code is included.

All three are built with `packaging/build_installer.sh` (needs NSIS and mingw-w64 for the Windows installer);
GitHub Actions builds them and publishes a release for every version (`.github/workflows/release.yml`). Hertzon's own
Windows binaries in the installer, `Hertzon.exe` and `hzmesh.dll`, are compiled from source in the same run
(`packaging/build_windows_binaries.sh`). The offline packages
come from `packaging/build_offline.sh` (`.github/workflows/offline.yml`).

**Check a download (optional):** from 0.4.29 on, GitHub attests that each package was built from
this repository by its release workflow. With the [GitHub CLI](https://cli.github.com),
`gh attestation verify <file> -R c8501024/Hertzon` checks the file you downloaded. [SECURITY.md](SECURITY.md) also says
how to report a security problem.

**Windows, without installing:** unzip and double-click **`Hertzon.exe`**. On the first start it installs
everything it needs next to it (its own Python 3.13 in `.python` and
EMerge, Qt and VTK in `.venv`, about 1 GB; uv, which sets them up, is downloaded first) and compiles the solver with a small test solve, then opens
Hertzon. Later starts open Hertzon directly, and the first simulation runs at full speed.
You can drag a `.hzn` file onto `Hertzon.exe` to open it. To reinstall, delete `.venv`.

**Manually (any OS),** Python 3.10 or newer:

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .\setup.ps1 then .\run.ps1
pip install -e .                                        # installs emerge, PySide6, pyvista, pyvistaqt ...
python -m hertzon examples/WaveguidePost.hzn             # or just: hertzon
```

EMerge comes from a pinned commit (see docs/EMERGE_CHANGES.md): prebuilt wheels for Windows x64, Linux
x86_64 and macOS on Apple Silicon (arm64); on other platforms pip builds it from source, which needs a Rust
compiler.

**macOS, manually:** the package above is the easy way on Apple Silicon; the manual route works there too
with Python 3.13 (e.g. from python.org or Homebrew), and the mesher library `libhzmesh.dylib` is included. On an
Intel Mac, pip builds EMerge from source, so install Rust first (`curl https://sh.rustup.rs -sSf | sh`). NumPy
on macOS uses Apple's Accelerate, so EMerge picks its Accelerate solver; reports from Mac users are welcome.

EMerge 3 ships its solver kernels compiled; the first solve only compiles Hertzon's own numba kernels
(matrix handling, the size field of the re-mesh refinement), which takes about a minute once; later
solves start immediately. On Linux without a desktop, run under `xvfb-run`.

## The workflow

1. **File > New** opens the start page: choose **3D FEM** or **Circuit**, the solution type (Modal, Terminal
   or Eigenmode; Simulation > Solution Type changes it later), the units and the project name, or open a
   recent project, an example or a template. **Project > Insert Design** shows the same choice, so a project
   holds 3D and circuit designs side by side. A 3D design uses **Auto Open** (radiation or PML chosen
   automatically) or **Auto Open - Filter** (air box with fixed margin and a radiation boundary, for filters
   and other closed-ish circuits).
   A **Circuit** design opens a schematic editor instead (see [Circuits](#circuits) below).
2. **Draw** boxes, cylinders, spheres, cones, tori, polyhedra, rectangles, circles, ellipses,
   polygons, polylines and arcs (3 point, center point), region. Click on the grid (snaps to grid and vertices) or type coordinates
   in the status bar; every parameter accepts expressions with **variables** and units (**Constants &
   Functions...** in Design Properties lists every constant, function, unit and variable a value may use). Relative, face and
   object coordinate systems set the working plane; grid and axes stay at its origin.
   **Modeler > Boolean** unite / subtract / intersect / split, arrange, duplicate, thicken, sweep, import STEP;
   **Fillet** and **Chamfer** on the edges of solids or the corner vertices of sheets.
   A left drag in the 3D view selects everything inside the rectangle; **Edit > Group** (Ctrl+G) makes
   objects move, rotate and mirror as one unit, and integration lines follow their objects.
3. Select faces (**F**) or objects (**O**) and assign **Boundaries** (Perfect E/H, Finite
   Conductivity, Impedance, Lumped RLC, Radiation, PML, Symmetry) and **Excitations** (Wave Port,
   Lumped Port, Incident Plane Wave). With Symmetry boundaries a half or quarter model is enough for the
   far field, which includes the mirror images; the impedance multiplier of the boundary (2 for Perfect E, 0.5 for
   Perfect H) refers a port cut by the plane to the full structure. Primary / Secondary (periodic) boundaries make
   the model a unit cell of an infinite array, with the scan angle on the Secondary boundaries; Floquet
   ports above and below the cell excite and absorb the plane waves TE00 and TM00 and the grating modes.
   The **Lumped Elements** tab inserts chip resistors, inductors and capacitors (0201 to 1206 and RF
   series of Coilcraft and Murata) with a click on the board: pads, element sheet and Lumped RLC boundary
   with an ideal value, typical ESL/ESR or a Touchstone file of the vendor ([docs/LUMPED_ELEMENTS.md](docs/LUMPED_ELEMENTS.md)).
   The **Connectors** tab puts an SMA, 2.92 mm or 2.4 mm edge-launch connector of the library (131 parts) with
   its launch footprint at a lumped port at the board edge, simulated as ideal port, as a cascaded transition
   model or in full 3D, switched at any time ([docs/CONNECTORS.md](docs/CONNECTORS.md)).
4. **Analysis > Add Solution Setup**: solution frequency (single / multi / broadband), maximum
   passes, maximum Delta S, matrix convergence, minimum (converged) passes, percent refinement,
   maximum refinement, lambda refinement, solver choice, mesh refinement method (hzAURA, EMerge's AURA
   with exact curved surfaces, by default; local Delaunay or re-mesh). **Add Frequency Sweep**: discrete, interpolating or fast,
   linear step / count / log / single points.
5. **Validation Check** (also checks overlapping solids exactly: partial overlaps of different
   materials are errors, except a metal in a dielectric with the design setting *Material override*; one
   click resolves them), then **Analyze All** (F5). The progress window shows each adaptive pass;
   **Solution Data** shows the convergence table and plot, matrix data and mesh statistics, also of every
   solved parametric variation and optimization evaluation (*Design Variation*).
6. **Results**: rectangular plots, Smith chart, data table, radiation pattern, 3D polar plot;
   **Fields**: magnitude, complex magnitude and vector plots of E, H and surface current on faces,
   objects, cut planes or drawn planes, with phase animation and **Export GIF** of the animation as
   shown. Export Touchstone, CSV, images.
   **Calculator** (Fields Calculator): your own quantities as equations, from the S-parameters
   (`RL = -dB(S(1,1))`) or the fields (`P_in = flux(Port1, re(S))`, losses, energies, Q), typed in a
   typeset formula editor, shown in reports, **Fields reports** and field plots
   ([tutorial](docs/TUTORIAL.md#8-your-own-quantities-with-equations)).
   **Optimization** (conjugate gradient on report goals, a Latin hypercube sample followed by parallel
   Nelder-Mead chains for a global search, or the **Derivative Trust Region**, which minimizes
   the goals on the derivative tuning model and checks each step with a solve) and **Parametric** sweeps of
   design variables. **Apply to Design** on an evaluation shows its solution without solving again.
   **Derivative tuning**: sliders for design variables, and S-parameters, patterns and antenna parameters
   follow live in the reports from one solve ([how it works](docs/TUNING.md),
   [tutorial](docs/TUTORIAL.md#10-tune-a-patch-antenna-with-sliders)).

## Circuits

A **Circuit** design is a schematic of a network next to the 3D designs, with its own ribbon and a part
library with search ([docs/CIRCUIT.md](docs/CIRCUIT.md), [tutorial](docs/TUTORIAL.md#11-a-stub-filter-as-a-circuit-and-its-3d-layout)):

* **Parts**: power ports, ground, net labels; R, L, C, series and parallel RLC, attenuator, DC block and feed;
  microstrip lines and stubs, coupled microstrip, coplanar line, stripline, coaxial line, **Via to Ground**
  (vias with their mutual inductance) and ideal lines on a substrate part; Touchstone files.
* **Junctions**: tee, cross, corner, mitered bend, step and gap of microstrip lines, found **automatically**
  where lines meet; a **line calculator** gives W and L from Z0 and electrical length
  ([formulas, sources and accuracy](docs/LINE_FORMULAS.md)).
* **Full-wave line model**: microstrip and coplanar lines from a mode solve of their cross-section instead of
  the closed-form formulas, cached per cross-section.
* **Transmission Line Calculator** (Tools menu, for all designs): Z0, loss and first higher mode of microstrip, coupled lines,
  stripline, coplanar lines, coax, waveguide and SIW. **Calculate** uses formulas, **Simulate with FEM** solves the
  cross-section, also with a solder mask ([sources and accuracy](docs/LINE_FORMULAS.md)).
* **3D designs as blocks**: drag a solved 3D design from the Project Manager (or a `.hzn` file) into the
  schematic; its S-parameters are used in the circuit.
* **3D layout**: *Create 3D Layout* turns the schematic into a 3D design (substrate, traces, junctions, vias,
  lumped parts, ports and the 3D blocks with their geometry), every dimension a design variable;
  *Update 3D Layout* and *Update Schematic* keep the two in step in both directions.
* **Circuit from 3D**: *Create Circuit* recognizes a schematic (lines, stubs, coupled lines, junctions, steps,
  gaps, vias, rings, lumped parts) from a planar microstrip 3D design, its dimensions linked to the 3D variables;
  copper without a circuit model becomes a 3D design block. *Calibrate to 3D* fits correction factors to the
  solved 3D design, *Sync with 3D* takes the differences between the two in the direction you choose.
* **Transistors and diodes**: SPICE libraries of process design kits (e.g. IHP SG13G2), model cards and Verilog-A
  models in the same schematic. Hertzon solves the schematic and its linear network; the bias point and the
  small-signal device admittances come from [ngspice](https://ngspice.sourceforge.io), the harmonic balance from
  [circuitRF](https://github.com/potatobeanradio/circuitRF) (both optional, installed separately;
  [details](docs/CIRCUIT.md#nonlinear-devices)).
* **Copy and paste** (Ctrl+C / Ctrl+V) across circuit designs; the reports, Smith chart, Touchstone export and
  Solution Data work as in a 3D design.

See [docs/FEATURE_MATRIX.md](docs/FEATURE_MATRIX.md) for an overview of what is implemented and
what is still missing.

See [docs/TUNING.md](docs/TUNING.md) for derivative tuning: the workflow, the method (morphed mesh, matrix
derivatives, reduced model), its accuracy and limits.

See [docs/MESHER.md](docs/MESHER.md) for how the adaptive mesh refinement works: hzAURA (EMerge's AURA, the
default), Hertzon's local Delaunay mesher hzmesh, curved elements and benchmark results.

See [docs/BENCHMARKS.md](docs/BENCHMARKS.md) for solve times on a 32-core workstation: a patch antenna
with 319k unknowns, 8 adaptive passes and a 101-point sweep over a 3:1 band in 81 s (370 s on one core).
The projects and the raw results of every run are in
[examples/benchmark/scaling](examples/benchmark/scaling). Results of the Hertzon Bench suite from many computers
are compared on [hertzon-bench.pages.dev](https://hertzon-bench.pages.dev).

See [docs/ROADMAP.md](docs/ROADMAP.md) for what is in work and what comes next: a 3D method of moments for large metal
structures, shielding, topology optimization, openEMS (FDTD) and eddy currents.

## Examples

In Hertzon, **File > Open Example** opens any of them as an untitled copy, so the shipped files stay unchanged.
All of them use the current defaults: **hzAURA** mesh refinement and curved elements. Most open with their
reports and field plots ready: after **Analyze All** (F5) double-click a report, or right-click a field plot
> **Animate** and **Export GIF...**.

| File | What it shows |
|---|---|
| `examples/WaveguidePost.hzn` | WR-90 waveguide with an inductive PEC post, wave ports, interpolating sweep 8-12 GHz, Mag E on a cut plane halfway up the guide ([tutorial](docs/TUTORIAL.md#1-waveguide-with-wave-ports)); equations for the return loss, the power through both ports and the power flow along the guide ([tutorial](docs/TUTORIAL.md#8-your-own-quantities-with-equations)) |
| `examples/Microstrip.hzn` | 50 Ω microstrip on FR4, lumped ports, thin-conductor trace, **Auto Open - Filter**, sweep 1-6 GHz; second design with a **2.2 pF 0603 DC-block capacitor** (Lumped RLC from the Lumped Elements tab, inserted as a group) ([tutorial](docs/TUTORIAL.md#7-a-chip-capacitor-on-a-microstrip-line)) |
| `examples/PatchAntenna.hzn` | 2.45 GHz inset-fed patch on FR4, **Auto Open** (radiation boundary), far field, gain pattern and 3D gain, surface current on the patch and Mag E on a cut plane through the feed |
| `examples/HairpinFilter.hzn` | Third-order hairpin band-pass filter at 2.45 GHz on RO4350B, copper losses, sweep 2-2.9 GHz, an optimization and the surface current on the hairpins |
| `examples/GPS_L1_RHCP.hzn` | 1.575 GHz GPS L1 ceramic patch (εr 20) with probe feed and stub on a feed board, circular polarization (RHCP) far field |
| `examples/RotmanLens_24GHz.hzn` | 24 GHz Rotman lens beamformer on RO4350B in three designs: the lens with beam, array and dummy ports, the single array patch, and lens plus patch array with beam far fields |
| `examples/PlaneWave.hzn` | Incident plane wave on a PEC sphere in a radiation box drawn by hand, and the same plane wave in an empty box |
| `examples/NATO-Sphere.hzn` | RCS of a PEC sphere (radius 250 mm) at 1 GHz, plane wave, **Auto Open** with one wavelength of air, curved second-order elements, Mag E on a drawn plane |
| `examples/DroneRCS.hzn` | RCS of an imported drone STL model (`Delta_Composites_Demo_3_Layers/`) at 1 GHz, plane wave, 3D RCS pattern |
| `examples/Coax.hzn` | 20 mm, 50 Ω PTFE coax with TEM wave ports, sweep 1-10 GHz, Vector E across and Mag E along the line on cut planes ([tutorial](docs/TUTORIAL.md#2-coaxial-cable-with-wave-ports)) |
| `examples/Dipole.hzn` | Half-wave dipole for 1 GHz with a lumped port, **Auto Open**, gain, impedance and antenna parameters; second design: the **half model with a Symmetry boundary** (Perfect H), whose far field includes the mirror image ([tutorial](docs/TUTORIAL.md#3-half-wave-dipole)) |
| `examples/DifferentialPair.hzn` | 100 Ω edge-coupled microstrip pair on RO4350B with the **terminal solution**: one wave port per end with a terminal per trace (even and odd mode each absorbed with its own propagation constant), **differential pairs** and the mixed-mode S-parameters `S(Diff1,Diff1)`, `S(Comm1,Diff1)`, sweep 1-12 GHz ([tutorial](docs/TUTORIAL.md#9-a-differential-pair-with-the-terminal-solution)) |
| `examples/GroundedCPW.hzn` | 50 Ω **grounded coplanar waveguide** on RO4350B with a **wave port** at each end: the top grounds reach the perfectly conducting side walls, so each port face sees the trace and one ground, and a drawn **Integration Line** (trace to ground plane) sets the line impedance; S-parameters, Zo and Gamma 1-20 GHz |
| `examples/TDR_Launch.hzn` | **TDR report**: impedance over the round-trip time from S-parameters; a parallel-plate line with known impedances (75.3 / 50.2 / 75.3 Ω) and a **coax-to-microstrip launch** whose ground opening is tuned with a parametric sweep ([tutorial](docs/TUTORIAL.md#23-tdr-of-a-coax-to-microstrip-launch)) |
| `examples/FSS_UnitCell.hzn` | Frequency selective surface: a cross dipole on RO3003 as the **periodic unit cell** of an infinite array (Primary / Secondary boundaries, scan angle `scan_theta`), **Floquet ports** below and above with TE00 and TM00, transmission and reflection 6-18 GHz |
| `examples/GerberTestBoard.hzn` | Two-layer board with copper shapes, cut-outs, a via (grouped with its pad) and holes: the test case of **File > Export > Gerber** ([docs](docs/GERBER_EXPORT.md)) |
| `examples/StubFilter.hzn` | **Circuit design**: a 2.45 GHz band-stop filter of two open microstrip stubs on RO4350B with automatic tee junctions, analyzed in a moment, and its **3D layout** created from the schematic (every dimension a variable), solved full-wave and tuned ([tutorial](docs/TUTORIAL.md#11-a-stub-filter-as-a-circuit-and-its-3d-layout), [docs](docs/CIRCUIT.md)) |
| `examples/Mixer_DBM.hzn` | **Circuit design with nonlinear devices**: a broadband double-balanced diode mixer (about 1.25-4 GHz, IF 100 MHz) on a 1.6 mm 4-layer RO4350B board. Two broadside Marchand baluns in stripline as a 3D design (solved full-wave), the HSMS-2829 ring quad with the manufacturer's SPICE card, bypass capacitors, coplanar IF lines and an IF choke; the **Mixer** analysis (two-tone harmonic balance by circuitRF) gives conversion loss and LO-RF, LO-IF and RF-IF isolation over the band and the LO power. Built by `python examples/make_mixer.py`; `examples/mixer/check_ngspice.py` checks the harmonic balance against an ngspice transient ([tutorial](docs/TUTORIAL.md#14-a-broadband-diode-mixer-with-harmonic-balance), [docs](docs/CIRCUIT.md#nonlinear-devices)) |
| `examples/LNA_2G4.hzn` | **Circuit design with a transistor**: a 2.4 GHz amplifier that can be built (onsemi NSVF4009SG4 on RO4350B, 0402 parts, 5 V), 13 dB gain, S11 and S22 below −14 dB, unconditionally stable; bias point and S-parameters with **ngspice**, gain compression with **circuitRF** (harmonic balance), and the same board with the measured transistor data ([tutorial](docs/TUTORIAL.md#13-a-24-ghz-lna-from-the-schematic-to-the-board), [docs](docs/CIRCUIT.md#example-a-24-ghz-lna-that-can-be-built)). Needs ngspice, circuitRF and OpenVAF-Reloaded |
| `examples/VNA_TestSet_2G4.hzn` | **Subdesigns connected on the board**: the reflectometer test set of a two-port network analyzer at 2.45 GHz, built from Design Wizard blocks (a Wilkinson divider and two 15 dB coupled-line couplers, each a 3D design with its circuit model) and 50 ohm loads on vias. **Connect** laid all lines with 50 ohm and circular bends, **Match Phase** gave the lines to the receivers R, A and B the same phase with meanders; the circuit simulation includes the routes. Built by `python examples/make_vna_testset.py` ([tutorial](docs/TUTORIAL.md#15-connect-subdesigns-into-one-large-schematic), [docs](docs/CIRCUIT.md#connecting-subdesigns-automatically)) |
| `examples/PatchArray4x4_10G.hzn` | **Array as elements plus feed network**: sixteen probe-fed patches at 10 GHz with one lumped port each (coupling included, no feed lines), uniform and Taylor 1:4 corporate feeds of the Design Wizard as circuits in front of the array's EM block, and **Edit Sources > From Circuit** for the pattern and gain of the fed array without a new 3D solve; the Taylor feed lowers the side lobes from 13 to 23-25 dB. Built by `python examples/make_patch_array.py` ([tutorial](docs/TUTORIAL.md#17-a-44-patch-array-elements-and-feed-network-apart)) |
| `examples/PlanarPatchArray_10G.hzn` | **Planar MoM** (2.5D method of moments, experimental): a 1×4 patch array with its feed network at 10 GHz; S11 over 201 frequencies, surface current, pattern and gain in about 4 s, tuning with sliders, and the same model as a second design for 3D FEM. Built by `python examples/make_planar_array.py` ([tutorial](docs/TUTORIAL.md#18-a-patch-array-with-planar-mom), [docs](docs/PLANAR_MOM.md)) |
| `examples/PlanarInvertedF_2G4.hzn` | **Planar MoM on a board as drawn** (experimental): a printed inverted-F antenna for 2.45 GHz, 1 mm from the edge of a 30 × 45 mm board; S11, surface current, pattern, gain and efficiency over 201 frequencies in about one second, and the same model as a second design for 3D FEM. Built by `python examples/make_planar_ifa.py` ([tutorial](docs/TUTORIAL.md#19-an-antenna-at-the-board-edge-with-planar-mom), [docs](docs/PLANAR_MOM.md#boards-as-drawn)) |
| `examples/Photonics_StripWaveguide.hzn`, `Photonics_RibWaveguide.hzn`, `Photonics_NitrideWaveguide.hzn` | **Integrated optics, waveguides** at 1550 nm: a silicon strip (500 × 220 nm) in SiO2 with its effective and group index from 1500 to 1600 nm, a rib on a slab of 90 nm with the index over the width, and silicon nitride with both polarizations, also at 1310 nm. The cross-sections are solved in seconds with **Solve Ports Only**. Built by `python examples/make_photonics.py` ([docs](docs/PHOTONICS.md)) |
| `examples/Photonics_Bend90.hzn`, `Photonics_DirectionalCoupler.hzn`, `Photonics_RingResonator.hzn` | **Integrated optics, components in 3D**: a silicon bend with a radius of 2 µm and its loss (also over the radius), a directional coupler with four ports that gives half of the power to each output, and a ring resonator between two waveguides. Half models with open walls, compared with FDTD in the [docs](docs/PHOTONICS.md#accuracy). Built by the same script |
| `examples/Photonics_GratingMirror.hzn` | **Integrated optics, periodic structure**: a grating of silicon bars in air that reflects more than 99 % of the light polarized across them from 1370 to 1660 nm. One cell with Floquet ports, the angle of incidence is a variable. Built by the same script |
| `examples/Photonics_Interferometer.hzn`, `Photonics_LargeRing.hzn` | **Integrated optics, circuits**: an interferometer with a heater between grating couplers, made of circuit parts and solved in a second, and a ring with a radius of 10 µm whose coupling region is solved in 3D while waveguides of the circuit close the ring. Built by the same script ([docs](docs/PHOTONICS.md#circuits-of-components)) |
| `examples/PhotonicChip.gds` | **Integrated optics, chip layout** to try **File > Import GDS** with: a small chip with a 1x2 splitter, a directional coupler, a crossing, a ring and a heater, each also as a cell ([docs](docs/PHOTONICS.md#chip-layouts)) |
| `examples/HalfBridge_Emission.hzn` | **Radiated emission of a power board** (experimental): a 48 V, 20 A half bridge on a two-layer board, switching signals at its ports, the field at 10 m and 3 m from 30 MHz to 1 GHz against EN 55032 Class B, the current at a peak; Planar MoM in 10 s, and the same model as a second design for 3D FEM. Built by `python examples/make_half_bridge.py` ([tutorial](docs/TUTORIAL.md#20-radiated-emission-of-a-half-bridge), [docs](docs/EMISSION.md)) |
| `examples/ThreeHalfBridges_Emission.hzn` | **Which half bridge radiates how much** (experimental): three half bridges on one board, one with slower edges; the share of each over frequency and angle, polar cuts with the limit, four measured angles against all angles, the magnetic field 5 mm above the board; Planar MoM in 25 s with 4.3 GB. Built by `python examples/make_three_half_bridges.py` ([docs](docs/EMISSION.md#where-the-emission-comes-from)) |
| `examples/BuckConverter.kicad_pcb` | **A KiCad board to import** (experimental): a 48 V to 12 V buck converter on two layers. **Find Power Stage** makes the ports at its switches, capacitors and shunt, **EMC Test...** the setup and the reports; from the file to the result in about a minute. Built by `python examples/make_buck_board.py` with the Python of KiCad ([tutorial](docs/TUTORIAL.md#207-from-a-board-file)) |
| `examples/BuckConverter_Emission.hzn` | **The EMC test of this converter, ready to analyze** (experimental): 3 m, EN 55032 Class B, in 6 s. `examples/BuckConverter_Waveforms.csv` is a simulated oscilloscope file for **Load Waveforms...** or for an AI assistant, which asks, analyzes and proposes changes ([tutorial](docs/TUTORIAL.md#22-the-emc-check-with-an-ai-assistant)). Built by `python examples/make_board_emission.py` |
| `examples/MotorController_Emission.hzn` | **The EMC test of a real motor controller** (experimental): three half bridges on a board with four layers, imported from `examples/MotorController.kicad_pcb`; which half bridge radiates, what an unknown ringing can add and what slower edges gain; Planar MoM in 5 minutes with 12 GB of memory ([tutorial](docs/TUTORIAL.md#21-emc-check-of-a-motor-controller)). The board is *BLDC Driver 4.6* by Benjamin Vedder, CC BY-SA 4.0 ([licence](examples/MotorController_LICENSE.txt)) |
| `examples/SphereRCS.hzn` | RCS of a 100 mm PEC sphere at 1 GHz, plane wave, **Auto Open**, bistatic and monostatic RCS reports, checked against the Mie series ([tutorial](docs/TUTORIAL.md#4-radar-cross-section-of-a-sphere)) |
| `examples/Showcase_AllFeatures.hzn` | Test project that uses nearly every feature in eight designs: patch array (all report types, reports against a design variable, field overlays, Fields Calculator, output variables with S, Y, Z and VSWR, conjugate-gradient and Derivative Trust Region optimizations with goals on antenna parameters, parametric sweeps, setups with every matrix solver family, all sweep types, all mesh operations, coordinate systems), half-model iris filter (Symmetry, de-embedding, renormalization, ports-only setup), eigenmode cavity, a geometry zoo with every create command and operation under a plane wave (RCS), a terminal coax monopole with PML, a periodic unit cell (Floquet port, scan angles), a terminal differential pair (two terminals per wave port, reference conductor, mixed-mode S-parameters) and an over-moded waveguide (two-mode wave ports with TE10 and TE01, mode conversion). Built by `python examples/make_showcase.py` |

`examples/benchmark/` holds the validation and timing cases (patch antenna, waveguide post against a reference,
sphere RCS against the Mie series, scaling from small to large models) with their scripts; the timings are in
[docs/BENCHMARKS.md](docs/BENCHMARKS.md), the mesher comparison in
[examples/benchmark/mesher](examples/benchmark/mesher/README.md).
`python examples/make_examples.py` builds the first versions of five of them (waveguide, microstrip, patch,
hairpin, differential pair) from code; the shipped files were finished in Hertzon.

## PCB import and manufacturing data (KiCad, ODB++, Gerber)

**File > Import PCB...** reads a KiCad board (`.kicad_pcb`, KiCad 7 to 10) directly, with its nets, an
ODB++ job (`.tgz`, `.zip` or its folder), also with nets, or the
manufacturing files of a board (Gerber X2 and RS-274X, Excellon drill
files, the `.gbrjob` job file, zip archives or folders; the usual KiCad, Altium and Eagle file names are
recognised) and builds the simulation model: the stackup with its `stk_` variables, the substrate in the board
shape, the copper of every layer, the vias and holes. Only what is simulated is loaded, and the import report
names everything left out. See [docs/PCB_IMPORT.md](docs/PCB_IMPORT.md) and the
[tutorial](docs/TUTORIAL.md#12-import-a-board-from-gerber-files).

**File > Export > Gerber...** writes Gerber X2 files per copper layer, the board outline and Excellon drill
files (plated / non-plated) from the real CAD geometry: choose the board plane (any coordinate system),
origin and units, check the suggested layer assignment in the preview and export. Arcs stay exact,
overlapping copper is merged, cut-outs and islands keep their polarity, and simulation helpers (air
region, ports, radiation boundaries) are left out. See [docs/GERBER_EXPORT.md](docs/GERBER_EXPORT.md).

## Scripting

* **File > Export > EMerge Python Script** writes a stand-alone script that rebuilds the same EMerge
  model (geometry, materials, boundaries, ports, initial mesh) and runs the setup, or stops after
  meshing with `--prepare-only` so you can continue in plain EMerge.
* Solve without the GUI: `hertzon-cli solve Project.hzn --design DesignName --set w=1.2mm --freq 1GHz:5GHz:401
  -o out.s2p` writes the S-parameters as Touchstone; `hertzon-cli describe Project.hzn` lists ports, variables
  and setups as JSON. Exit codes, progress lines and the JSON are in [docs/CLI.md](docs/CLI.md).
* Solve on another computer (experimental): a computer in your network runs `hertzon-serve` (or Tools >
  Options > Remote > Share this computer) and the laptop pairs with it in Tools > Options > Remote; or
  Hertzon creates a cloud server for the session in Tools > Options > Cloud (Hetzner Cloud; Amazon Web
  Services, Google Cloud and Microsoft Azure are marked *untested*) and deletes it again. **Solve on** in the
  status bar switches between this computer, the remote one and the cloud. See [docs/REMOTE.md](docs/REMOTE.md).
* Project files (`.hzn`) are plain JSON; results go to `<project>.hznresults/<design>/<setup>/`
  (`sparams_*.npz`, Touchstone `*.sNp`, `fields_*.npz`, `farfield_*.npz`, `convergence.json`); their layout,
  units and status values are in [docs/RESULT_FILES.md](docs/RESULT_FILES.md). The project file itself is described in
  [docs/FILE_FORMAT.md](docs/FILE_FORMAT.md).

## AI assistants (MCP)

What MCP is and how Hertzon uses it for co-design: [docs/MCP.md](docs/MCP.md). The [tutorial](docs/TUTORIAL.md#5-let-an-ai-assistant-build-and-run-it-mcp) shows the setup and example prompts.

Hertzon ships an MCP server, so Claude Code, Codex, VS Code (Copilot agent mode) or Antigravity can build and run
simulations: "build a 2.45 GHz patch on FR4 with a lumped port, solve it and give me S11 and the gain".

1. **Tools > AI Assistants (MCP)...**: press *Register* next to your assistant (Claude Code gets an
   entry in `~/.claude.json`, the Claude desktop app in `claude_desktop_config.json`, Codex in
   `~/.codex/config.toml`, VS Code in its user `mcp.json`, Antigravity in `~/.gemini/config/mcp_config.json`).
   Without the GUI: `python -m hertzon.mcp --install claude` (or `desktop`, `codex`, `vscode`, `antigravity`, `all`);
   `python -m hertzon.mcp --config` prints the settings for other clients.
2. Optional: **Also let them work in this open window** (pressing *Register* in the window switches it on). Switching it on also registers Hertzon with every installed
   Claude Code, Claude desktop app, Codex and Antigravity that does not list it yet. Changes then appear in the open window at once
   (Ctrl+Z undoes them) and analyses run in its solve queue. Without it the assistant opens a Hertzon window of its own.
   With the environment variable `HERTZON_MCP_MODE=file` it works on the `.hzn` files in the background, without a window.
3. Start a new session of the assistant and ask for a simulation.

### AI Chat in the window, also with a model on your own computer

**View > AI Chat** (experimental, off until you switch it on) puts the assistant into the Hertzon window: Claude Code, Gemini
CLI, Antigravity or Codex with your own account, or **Local AI**, an open language model that runs on your computer without an
account and, once set up, without internet. **Set up local AI…** chooses a model that fits the memory, downloads it and tests it.
It takes 16 GB of memory for simple tasks, better 32 GB or more, and a Mac with Apple Silicon or a graphics card for quick
answers. Details: [docs/AI_CHAT.md](docs/AI_CHAT.md).

### Claude plugin

For Claude Code there is also a Hertzon plugin. The MCP server gives the assistant the tools; the plugin adds
how to use them: a design workflow from the specification to a verified design and a report, multi-fidelity for
circuits (circuit first, full wave to check and correct), know-how for antennas, a checklist for reading results, the commands `/hertzon:design` and `/hertzon:verify`, and a pane
beside the chat that shows every result Hertzon draws for the assistant (reports, field plots, the 3D view,
convergence) as it looks in Hertzon.
It is installed together with the MCP server: **Register** next to Claude Code (step 1 above) also installs the
plugin from your Hertzon folder, so it always matches your version of Hertzon and is updated with it (this needs
the `claude` command; *Remove* takes both away again). Without the `claude` command, install it in Claude Code:

```
/plugin install hertzon --marketplace c8501024/hertzon
```

Details: [claude-plugin/README.md](claude-plugin/README.md).

If you publish work done with Hertzon and an AI assistant, please also cite the paper on AI agents in antenna
design, see [Citing Hertzon](#citing-hertzon).

> 🧪 **Experimental.** The plugin and its skills are still experimental: how well a design turns out depends on
> the assistant, its model and the task, and an assistant can still miss a goal or stop early. Research into
> better results is ongoing, and the skills change with it.

> ⚠️ **Keep an eye on cloud servers.** With the MCP server and the plugin, an assistant can set up and run large
> projects on its own and use the computing resources efficiently, for example several variants side by side. When
> a cloud account (Hetzner or another provider) is set up in Hertzon, it can also start analyses on cloud servers.
> The skills tell it to estimate the cost first and to start servers only when you agree, but it may start them
> anyway, so always watch the servers, their cost and their running time (status bar, *Check Account*,
> [docs/REMOTE.md](docs/REMOTE.md)).

The server offers tools to create projects, set variables and design settings, draw and import
geometry, list faces (index, centre, normal), assign boundaries, ports and mesh operations, define
setups, sweeps and far-field spheres, validate, run, follow the adaptive passes, read S-parameters,
gain or RCS, and render a picture of the model. It also reaches the newer features: every structure of the
Design Wizard, all three optimizers with *Apply to Design*, derivative tuning, circuit designs
(schematic, analysis, 3D layout and back, 3D designs from other projects), exports (Touchstone, STEP, Gerber,
EMerge script), PCB import and the stackup, the board of a circuit (Auto Place, Connect, Match Phase), where
analyses run (`cloud`), post-processing on the saved fields (`evaluate_fields`, `get_power_budget`, port modes),
pictures drawn by Hertzon (`show_result`), field animations and their GIFs (`animate_field_plot`), issue reports for the developers (`report_issue`), the line calculator (`line_calc`) and the examples. The full list is in the
[tutorial](docs/TUTORIAL.md#53-what-the-assistant-can-do).

## Design principles

Hertzon's design principles are in [docs/PRINCIPLES.md](docs/PRINCIPLES.md). The first one: **every export
is WYSIWYG**. Images, animations, plots, reports and data are saved exactly as Hertzon shows them: same
size, speed, colours, scales and view.

## Layout

The Python package keeps its short name `hertzon`, and projects keep the `.hzn` extension.

```
hertzon/model    data model, expressions with units, materials, property schema, validation
hertzon/kernel   OpenCASCADE (gmsh) geometry builder and display tessellation
hertzon/solver   EMerge bridge: auto open, boundary mapping, adaptive passes, sweeps, far field
hertzon/gui      main window, 3D modeler, project tree, property grids, reports, field overlays
hertzon/mcp      MCP server for AI assistants, live link to the window, client registration
```

## Changes

What changed in each release: [CHANGELOG.md](CHANGELOG.md).

## Tests

```bash
pip install -e ".[test]" && python -m pytest tests
```

Run the install again whenever `packaging/emerge-commit` changes: the tests stop with a message when the
installed EMerge is not the pinned commit. The tests run on every pull request and push to `dev` and `main`
(`.github/workflows/tests.yml`). How to report problems, ask questions and contribute:
[CONTRIBUTING.md](CONTRIBUTING.md).

## Branches and releases

- Work goes to the `dev` branch (pull requests target `dev`). Every push to `dev` builds test installers
  for Windows, Linux and macOS, checks the Windows and the macOS installation and keeps them as an artifact of the run
  (Actions tab > Dev build > the run > Artifacts) for 30 days. They are not published as a release.
- For a release, raise the version on `dev` (`pyproject.toml`, `hertzon/__init__.py`,
  `hertzon/mcp/__main__.py`, `CITATION.cff`) and name the section in `CHANGELOG.md`, then merge `dev`
  into `main` with a merge commit. A new version on `main` builds the installers and publishes the
  release `v<version>`; merges without a new version publish nothing.

## Contributors

Hertzon is open to contributions of every kind. Thanks to everyone who helps make it better, whether by
reporting a bug, suggesting a feature, testing a new platform such as macOS, sending an example project or
writing code. Bug reports and feature requests go to the
[issues](https://github.com/c8501024/hertzon/issues), questions and ideas to the
[discussions](https://github.com/c8501024/hertzon/discussions); [CONTRIBUTING.md](CONTRIBUTING.md) explains
how to send a pull request. For code changes, please open an issue first so we can agree on the approach;
small fixes such as typos can go straight to a pull request. The list follows the [all-contributors](https://allcontributors.org) convention; the
[emoji key](https://allcontributors.org/docs/en/emoji-key) explains the badges.

<!-- ALL-CONTRIBUTORS-LIST:START - Do not remove or modify this section -->
<!-- prettier-ignore-start -->
<!-- markdownlint-disable -->
<table>
  <tbody>
    <tr>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/c8501024"><img src="https://avatars.githubusercontent.com/u/29594166?v=4?s=80" width="80px;" alt="Dominik Mair"/><br /><sub><b>Dominik Mair</b></sub></a><br /><a href="https://github.com/c8501024/hertzon/commits?author=c8501024" title="Code">💻</a> <a href="#maintenance-c8501024" title="Maintenance">🚧</a> <a href="https://github.com/c8501024/hertzon/commits?author=c8501024" title="Documentation">📖</a> <a href="#example-c8501024" title="Examples">💡</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/krishna-swaroop"><img src="https://avatars.githubusercontent.com/u/38141608?v=4?s=80" width="80px;" alt="Krishna Swaroop"/><br /><sub><b>Krishna Swaroop</b></sub></a><br /><a href="https://github.com/c8501024/hertzon/commits?author=krishna-swaroop" title="Code">💻</a> <a href="https://github.com/c8501024/hertzon/commits?author=krishna-swaroop" title="Tests">⚠️</a> <a href="https://github.com/c8501024/hertzon/commits?author=krishna-swaroop" title="Documentation">📖</a> <a href="https://github.com/c8501024/hertzon/issues?q=author%3Akrishna-swaroop" title="Bug reports">🐛</a> <a href="#ideas-krishna-swaroop" title="Ideas, Planning, & Feedback">🤔</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/FeruzTopalov"><img src="https://avatars.githubusercontent.com/u/32893186?v=4?s=80" width="80px;" alt="FeruzTopalov"/><br /><sub><b>FeruzTopalov</b></sub></a><br /><a href="https://github.com/c8501024/hertzon/issues?q=author%3AFeruzTopalov" title="Bug reports">🐛</a> <a href="#ideas-FeruzTopalov" title="Ideas, Planning, & Feedback">🤔</a> <a href="#userTesting-FeruzTopalov" title="User Testing">📓</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/christoph2307"><img src="https://avatars.githubusercontent.com/u/67144345?v=4?s=80" width="80px;" alt="christoph2307"/><br /><sub><b>christoph2307</b></sub></a><br /><a href="https://github.com/c8501024/hertzon/issues?q=author%3Achristoph2307" title="Bug reports">🐛</a> <a href="#ideas-christoph2307" title="Ideas, Planning, & Feedback">🤔</a> <a href="#userTesting-christoph2307" title="User Testing">📓</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/Diupth"><img src="https://avatars.githubusercontent.com/u/221640370?v=4?s=80" width="80px;" alt="Diupth"/><br /><sub><b>Diupth</b></sub></a><br /><a href="https://github.com/c8501024/hertzon/issues?q=author%3ADiupth" title="Bug reports">🐛</a> <a href="#ideas-Diupth" title="Ideas, Planning, & Feedback">🤔</a> <a href="#userTesting-Diupth" title="User Testing">📓</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/simon46fsg"><img src="https://avatars.githubusercontent.com/u/112723632?v=4?s=80" width="80px;" alt="simon46fsg"/><br /><sub><b>simon46fsg</b></sub></a><br /><a href="https://github.com/c8501024/hertzon/issues?q=author%3Asimon46fsg" title="Bug reports">🐛</a> <a href="#ideas-simon46fsg" title="Ideas, Planning, & Feedback">🤔</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/potatobeanradio"><img src="https://avatars.githubusercontent.com/u/95653156?v=4?s=80" width="80px;" alt="potatobeanradio"/><br /><sub><b>potatobeanradio</b></sub></a><br /><a href="https://github.com/c8501024/hertzon/issues?q=author%3Apotatobeanradio" title="Bug reports">🐛</a> <a href="#ideas-potatobeanradio" title="Ideas, Planning, & Feedback">🤔</a> <a href="#userTesting-potatobeanradio" title="User Testing">📓</a></td>
    </tr>
    <tr>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/guyandrebo"><img src="https://avatars.githubusercontent.com/u/362711567?v=4?s=80" width="80px;" alt="guyandrebo"/><br /><sub><b>guyandrebo</b></sub></a><br /><a href="https://github.com/c8501024/hertzon/issues?q=author%3Aguyandrebo" title="Bug reports">🐛</a> <a href="#userTesting-guyandrebo" title="User Testing">📓</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/kipman725"><img src="https://avatars.githubusercontent.com/u/1213873?v=4?s=80" width="80px;" alt="kipman725"/><br /><sub><b>kipman725</b></sub></a><br /><a href="https://github.com/c8501024/hertzon/issues?q=author%3Akipman725" title="Bug reports">🐛</a> <a href="#userTesting-kipman725" title="User Testing">📓</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/FranzForstmayr"><img src="https://avatars.githubusercontent.com/u/9936788?v=4?s=80" width="80px;" alt="FranzForstmayr"/><br /><sub><b>FranzForstmayr</b></sub></a><br /><a href="#ideas-FranzForstmayr" title="Ideas, Planning, & Feedback">🤔</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/anw-lab"><img src="https://avatars.githubusercontent.com/u/116881529?v=4?s=80" width="80px;" alt="anw-lab"/><br /><sub><b>anw-lab</b></sub></a><br /><a href="#ideas-anw-lab" title="Ideas, Planning, & Feedback">🤔</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/ljarvela"><img src="https://avatars.githubusercontent.com/u/168073883?v=4?s=80" width="80px;" alt="ljarvela"/><br /><sub><b>ljarvela</b></sub></a><br /><a href="https://github.com/c8501024/hertzon/issues?q=author%3Aljarvela" title="Bug reports">🐛</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/gveng"><img src="https://avatars.githubusercontent.com/u/4115635?v=4?s=80" width="80px;" alt="gveng"/><br /><sub><b>gveng</b></sub></a><br /><a href="https://github.com/c8501024/hertzon/issues?q=author%3Agveng" title="Bug reports">🐛</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/kapil-iitk"><img src="https://avatars.githubusercontent.com/u/18379648?v=4?s=80" width="80px;" alt="kapil-iitk"/><br /><sub><b>kapil-iitk</b></sub></a><br /><a href="#ideas-kapil-iitk" title="Ideas, Planning, & Feedback">🤔</a></td>
    </tr>
    <tr>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/alexanha98"><img src="https://avatars.githubusercontent.com/u/141921655?v=4?s=80" width="80px;" alt="alexanha98"/><br /><sub><b>alexanha98</b></sub></a><br /><a href="https://github.com/c8501024/hertzon/issues?q=author%3Aalexanha98" title="Bug reports">🐛</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/VolkerMuehlhaus"><img src="https://avatars.githubusercontent.com/u/47922981?v=4?s=80" width="80px;" alt="VolkerMuehlhaus"/><br /><sub><b>VolkerMuehlhaus</b></sub></a><br /><a href="https://github.com/c8501024/hertzon/issues?q=author%3AVolkerMuehlhaus" title="Bug reports">🐛</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/WoutersDries"><img src="https://avatars.githubusercontent.com/u/187533895?v=4?s=80" width="80px;" alt="WoutersDries"/><br /><sub><b>WoutersDries</b></sub></a><br /><a href="#ideas-WoutersDries" title="Ideas, Planning, & Feedback">🤔</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/utjiachenli2001"><img src="https://avatars.githubusercontent.com/u/188951489?v=4?s=80" width="80px;" alt="Jiachen Li"/><br /><sub><b>Jiachen Li</b></sub></a><br /><a href="#content-utjiachenli2001" title="Content">🖋</a> <a href="#ideas-utjiachenli2001" title="Ideas, Planning, & Feedback">🤔</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/mikecat119"><img src="https://avatars.githubusercontent.com/u/42307894?v=4?s=80" width="80px;" alt="mikecat119"/><br /><sub><b>mikecat119</b></sub></a><br /><a href="https://github.com/c8501024/hertzon/commits?author=mikecat119" title="Code">💻</a> <a href="https://github.com/c8501024/hertzon/commits?author=mikecat119" title="Tests">⚠️</a> <a href="https://github.com/c8501024/hertzon/commits?author=mikecat119" title="Documentation">📖</a> <a href="https://github.com/c8501024/hertzon/issues?q=author%3Amikecat119" title="Bug reports">🐛</a> <a href="#ideas-mikecat119" title="Ideas, Planning, & Feedback">🤔</a> <a href="#userTesting-mikecat119" title="User Testing">📓</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/alekseygerasimov-spec"><img src="https://avatars.githubusercontent.com/u/374039604?v=4?s=80" width="80px;" alt="alekseygerasimov-spec"/><br /><sub><b>alekseygerasimov-spec</b></sub></a><br /><a href="https://github.com/c8501024/hertzon/issues?q=author%3Aalekseygerasimov-spec" title="Bug reports">🐛</a></td>
    </tr>
  </tbody>
</table>

<!-- markdownlint-restore -->
<!-- prettier-ignore-end -->

<!-- ALL-CONTRIBUTORS-LIST:END -->

To add someone, comment on an issue or pull request, for example
`@all-contributors please add @username for bug` (or `ideas`, `code`, `doc`, ...).

## Citing Hertzon

If you use Hertzon in a publication, please cite it. GitHub shows a ready-made reference under
**Cite this repository** on the repository page (from `CITATION.cff`), as APA or BibTeX. Every release
is archived on Zenodo. To cite Hertzon as a whole, use the concept DOI
[10.5281/zenodo.23525537](https://doi.org/10.5281/zenodo.23525537) (the badge at the top), which covers all
versions and resolves to the latest; each release also has a DOI of its own on that page. Please also cite
[EMerge](https://github.com/FennisRobert/EMerge) by Robert Fennis, the FEM solver core of
Hertzon: DOI [10.5281/zenodo.17025518](https://doi.org/10.5281/zenodo.17025518).

**Using Hertzon with AI agents.** If you use Hertzon together with an AI agent or assistant (through the MCP
server, the Claude plugin or a script an agent writes), please also cite the paper on this way of working:

D. Mair and D. Baumgarten, "Antenna Design at a Turning Point: Giving general-purpose AI agents the freedom to
choose their tools," arXiv:2611.37276, 2026. [arxiv.org/abs/2611.37276](https://arxiv.org/abs/2611.37276)

```bibtex
@misc{mair2026turningpoint,
  author        = {Mair, Dominik and Baumgarten, Daniel},
  title         = {Antenna Design at a Turning Point: Giving General-Purpose {AI} Agents the Freedom to Choose Their Tools},
  year          = {2026},
  eprint        = {2611.37276},
  archivePrefix = {arXiv},
  url           = {https://arxiv.org/abs/2611.37276}
}
```

These are requests, not conditions of the license: the GPL lets you use Hertzon without citing anything.

## License

GPL-2.0-or-later, the same as EMerge, which Hertzon links against.
All Python packages Hertzon uses and their licences are listed in [docs/THIRD_PARTY.md](docs/THIRD_PARTY.md). When
Hertzon connects to other computers and what it sends is listed in the [privacy policy](docs/PRIVACY_POLICY.md).

## No warranty

Hertzon is provided "as is", without any warranty and without liability for damages, as set out in
sections 11 and 12 of the GPL. Simulation results can be wrong. Check them yourself (measurements,
analytical estimates or a second tool) before you rely on them for a design, a product or a decision.

## Star History

<a href="https://www.star-history.com/?repos=c8501024%2Fhertzon&type=date&legend=top-left">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/chart?repos=c8501024/hertzon&type=date&theme=dark&legend=top-left" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/chart?repos=c8501024/hertzon&type=date&legend=top-left" />
   <img alt="Star History Chart" src="https://api.star-history.com/chart?repos=c8501024/hertzon&type=date&legend=top-left" />
 </picture>
</a>
