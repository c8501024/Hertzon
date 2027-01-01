# Third-party software

Hertzon itself is licensed under the GNU GPL v2 or later (see `LICENSE`). It uses the packages below.
None of them is shipped inside the Hertzon installers: `setup.ps1` (Windows) and `install.sh` (Linux)
download them from the Python Package Index (PyPI) into Hertzon's own Python environment (`.venv`)
on the user's computer. Each package keeps its own licence, which `pip show --verbose <name>` prints.

Versions are those of a current installation; `pyproject.toml` lists the requirements.

## Used directly by Hertzon

| Package | Version | Licence | Used for |
|---|---|---|---|
| [EMerge](https://github.com/FennisRobert/EMerge) | 3.0.6 + `hertzon` branch at [`5d7e561`](https://github.com/FennisRobert/EMerge/commit/5d7e561943ee84fbb4841e80d1d4e841aeadfbcf) | GPL-2.0-or-later | FEM solver (its compiled core `emr` is part of the package); installed from wheels built from that commit (release `emerge-5d7e561` of this repository) |
| [PySide6](https://pyside.org) (with shiboken6, PySide6 Essentials/Addons) | 6.12.0 | LGPL-3.0 / GPL-2.0 / GPL-3.0 | Qt user interface |
| [PyVista](https://github.com/pyvista/pyvista) | 0.49.1 | MIT | 3D display |
| [pyvistaqt](https://github.com/pyvista/pyvistaqt) | 0.13.1 | MIT | 3D view inside the Qt window |
| [VTK](https://vtk.org) | 9.7.1 | BSD-3-Clause | 3D rendering (through PyVista) |
| [gmsh](https://gmsh.info) | 4.15.2 | GPL-2.0-or-later | Geometry (OpenCASCADE) and meshing (through EMerge) |
| [Matplotlib](https://matplotlib.org) | 3.11.2 | Matplotlib licence (PSF-based) | Reports and plots |
| [NumPy](https://numpy.org) | 2.2.6 | BSD-3-Clause | Numerics |
| [SciPy](https://scipy.org) | 1.18.1 | BSD-3-Clause | Numerics, sparse solvers |
| [Numba](https://numba.pydata.org) (with llvmlite) | 0.68.0 | BSD-2-Clause (llvmlite: BSD-2-Clause and Apache-2.0 with LLVM exception) | Hertzon's compiled kernels (curved elements, refinement size field) |
| [pymmg](https://www.mmgtools.org/) | 1.0.0 | MIT wrapper, Mmg library LGPL-3.0-or-later | "Mmg" adaptive refinement |
| [fast-simplification](https://github.com/pyvista/fast-simplification) | 0.2.0 | MIT | STL simplification on import |
| [Shapely](https://github.com/shapely/shapely) (with GEOS, LGPL-2.1) | 2.2.0 | BSD-3-Clause | 2D polygons of the PCB import (Gerber apertures, lines, regions, polarity) |
| [kicad-prism-geometry](https://github.com/krishna-swaroop/KiCAD-Prism/tree/dev/native/src/rs/kicad-prism-geometry) | 0.1.0 | Apache-2.0, MIT, BSD-3-Clause, CC0-1.0 and FreeType License (its wheel holds the texts) | Reads KiCad boards in the PCB import; part of KiCad Prism by Krishna Swaroop, includes code of [kicad_monkey](https://github.com/wavenumber-eng/kicad_monkey) by Wavenumber LLC (MIT); installed from the wheels of its GitHub release |
| [gdstk](https://github.com/heitzmann/gdstk) | 1.0.3 | BSL-1.0 | Reads and writes the layouts of photonic chips (GDSII, OASIS) |
| [hfsynpy](https://github.com/GenerativeAntennaDesign/hfsynpy) | 0.1.3 | GPL-2.0-or-later | Microstrip synthesis in the filter and antenna design tools; a Python translation of KiCad source code |
| [pytest](https://pytest.org) (tests only) | | MIT | Test suite |
| [SPARTA](https://github.com/FennisRobert/SPARTA) (optional, `sparta-solver`) | 0.3.9 | AGPL-3.0 | GPU/CPU sparse direct solver; installed only on request: the installers ask (opt-in), Tools > Options > Install SPARTA |

## Pulled in by the packages above

| Package | Version | Licence | Needed by |
|---|---|---|---|
| emsutil | 1.1.4 | GPL-2.0-or-later (material database `lib.py`: CC0) | EMerge; its material database is offered as the "EMerge Library" in Hertzon's material dialog |
| joblib | 1.6.0 | BSD-3-Clause | EMerge |
| loguru | 0.7.3 | MIT | EMerge |
| msgpack | 1.2.3 | Apache-2.0 | EMerge |
| msgpack-numpy | 0.4.8 | BSD | EMerge |
| psutil | 7.2.2 | BSD-3-Clause | EMerge |
| cloudpickle | 3.1.2 | BSD-3-Clause | joblib |
| mkl, tbb, tcmlib, intel-openmp, intel-cmplr-lib-ur, umf | 2026.2.0 | Intel Simplified Software License (free to use and redistribute, not open source) | EMerge (PARDISO solver) |
| meshio | 5.3.5 | MIT | pymmg |
| rich, markdown-it-py, mdurl, Pygments | | MIT / BSD-2-Clause | meshio |
| contourpy, cycler, kiwisolver, fonttools, pillow, pyparsing, python-dateutil, six, packaging | | BSD / MIT / MIT-CMU / Apache-2.0 | Matplotlib |
| pooch, scooby, cyclopts, attrs, docstring_parser, rich-rst, pyvista-validation, typing_extensions | | BSD-3-Clause / MIT / Apache-2.0 / PSF-2.0 | PyVista |
| QtPy | 2.4.3 | MIT | pyvistaqt |
| requests, urllib3, idna, charset-normalizer, certifi, platformdirs | | Apache-2.0 / MIT / BSD-3-Clause / MPL-2.0 | pooch |

## External programs for nonlinear circuits (optional, not installed by the setup)

Circuits with transistors or diodes hand part of the work to separate programs the user installs. Hertzon runs
them as their own processes and exchanges files with them (a netlist, a Touchstone file, their output); nothing
of them is linked into Hertzon or shipped with it. See [CIRCUIT.md](CIRCUIT.md#nonlinear-devices).

| Program | Licence | Used for |
|---|---|---|
| [ngspice](https://ngspice.sourceforge.io) 43 or later | BSD-3-Clause | Bias point and small-signal admittance of the devices (SPICE libraries of process design kits, model cards, compiled Verilog-A models) |
| [circuitRF](https://github.com/potatobeanradio/circuitRF) | MIT | Harmonic balance |
| [OpenVAF-Reloaded](https://github.com/OpenVAF/OpenVAF-Reloaded) (`openvaf-r`) | GPL-3.0 | Compiles Verilog-A models (`.va`) to OSDI (`.osdi`) for both engines |

`tests/data/hz_bjt.va` is a minimal transistor model written for Hertzon's tests (GPL-2.0-or-later like Hertzon).

## Code included in this repository

| File | Origin | Licence |
|---|---|---|
| `hertzon/mesher/src/predicates.c` | Robust geometric predicates by Jonathan Richard Shewchuk | Public domain |
| `hertzon/gui/formula/mathlive.min.js`, `hertzon/gui/formula/fonts/` | [MathLive](https://github.com/arnog/mathlive) 0.109.2 by Arno Gourdol (with the KaTeX fonts it ships), the formula editor of the Fields Calculator; licence text in `hertzon/gui/formula/LICENSE-mathlive.txt` | MIT (fonts: SIL OFL 1.1) |

## Example board by another author

| File | Origin | Licence |
|---|---|---|
| `examples/MotorController.kicad_pcb`, `examples/MotorController_Emission.hzn`, `docs/tutorial/emc_motor_*.png` | the board [BLDC Driver 4.6](https://github.com/vedderb/bldc-hardware) by Benjamin Vedder, saved in the format of KiCad 9, imported into Hertzon and shown in the tutorial | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/); changes: [MotorController_LICENSE.txt](../examples/MotorController_LICENSE.txt) |

The author has no part in the example and does not endorse it.

## Notes

* Hertzon is GPL-2.0-or-later, which matches EMerge, gmsh and hfsynpy. Anyone who passes Hertzon on
  must pass on its source code as well; the GitHub repository is that source.
* kicad-prism-geometry is under Apache-2.0 and the FreeType License among others, which go with the GPL v3 but not
  with v2. Hertzon together with it is therefore passed on under the GPL v3, which "or later" allows.
* Local AI: [Ollama](https://github.com/ollama/ollama) (MIT, with the licences of its parts in its package) and the
  models Qwen4, Muse Glimmer 1.5 and Qwen3.5 (Apache 2.0) and Mistral 5 Nano (Mistral 5
  Ecosystem Open-Weight License, a modified MIT licence) are not part of Hertzon. They are downloaded from their
  publishers only when the user clicks Set up local AI, and run as their own process.
* SPARTA (AGPL-3.0) is not a dependency of Hertzon, and Hertzon works without it. Its release wheel is
  downloaded from GitHub only when the user asks for it: the installers offer it as an option (the Windows
  setup as an unchecked component, `install.sh` on Linux with "no" and on macOS with "yes" preselected, as it
  is the only GPU solver there), and Tools > Options > Install SPARTA adds it any time.
* Intel MKL and its companions are not open source. They are installed by pip as a dependency of
  EMerge and are not part of the Hertzon installers.
