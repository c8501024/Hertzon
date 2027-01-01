# Where Hertzon's EMerge changes go

Hertzon still changes parts of [EMerge](https://github.com/FennisRobert/EMerge) at run time
(see [EMERGE_INTEGRATION.md](EMERGE_INTEGRATION.md) for what each change does and what it is worth in
speed). Long term, none of this should stay as a run-time patch in Hertzon. This page decides for each
item where it goes instead, and why.

## The rules

The EMerge maintainer set the rules in the
[`CLAUDE.md` of EMerge's `hertzon` branch](https://github.com/FennisRobert/EMerge/blob/hertzon/CLAUDE.md).
In short:

| Rule | Content |
|---|---|
| R1 | A bug fix in EMerge itself (wrong results, crashes, broken API) is **always a PR to `main`**, one fix per PR, with a test. |
| R2 | A change that only matters for the Hertzon GUI stays on `hertzon`, never a PR to `main`. |
| R3 | Code written by an AI is marked `# [Written by Claude]` (Python) or `// [Written by Claude]` (Rust). |
| R4 | New technical features in EMerge's core (elements, solvers, assembly, EM formulations) stay on `hertzon`. A PR to `main` is discouraged: the maintainer wants to write this code himself. |
| R5 | Code already marked as AI written (AURA refinement, adaptive frequency sweep) may be improved freely, also on `main`. |
| R6 | On `hertzon`, add new code next to the existing code instead of editing it ("add, don't rewrite"), so `main` keeps merging into `hertzon` without conflicts. |

Hertzon adds two rules of its own:

| Rule | Content |
|---|---|
| H1 | Every change to EMerge is agreed with the Hertzon maintainer first. EMerge changes are made in EMerge (on `hertzon` or as a PR to `main`), not as new run-time patches in Hertzon. |
| H2 | Use of the public EMerge API that only the GUI needs stays in Hertzon. It is no patch and needs no change in EMerge. |

`main` is protected: changes reach it only as pull requests that the maintainer merges. Fix branches for
these pull requests start from `main`, never from `hertzon`.

## Decisions

### Bugs: pull request to `main` (R1)

| Item | Hertzon code today | Why `main` | Status |
|---|---|---|---|
| Parallel sweep threads share one solver (`AutomaticRoutine` singleton) | – | Crashes in MKL; affects every user of parallel sweeps | Fixed on `main` (`e80e840`); Hertzon's workaround removed |
| Factorizations of sweep worker threads are never released | – | Memory leak in every threaded sweep: scipy's SuperLU frees a factorization only in the thread that created it, and EMerge drops the worker routines in the main thread (+350 MB per batch of 4 frequencies on a 15k unknown matrix) | Fixed on `main` (#72, `821607b`); Hertzon's workaround removed |
| Thin conductor DoF numbering differs between assembly and post-processing | – | Fields and surface currents at every thin conductor | Fixed by the maintainer on `main` (`77beeb6`): both sides of the sheet are now solved separately. Hertzon's patch removed |
| Port mode solve ends the whole solve on `ArpackNoConvergence` | `emerge_patches._robust_eigs` | – | No PR: since 3.0.0b5 the port mode solvers factorize the shift once, use an oversampled Krylov space and skip a failing shift. Three waveport runs without Hertzon's retry and all benchmark runs: no failure. Dropped from Hertzon |
| Error estimate without division by the tet volume: only the charge counts, filters of narrow lines end too high in frequency | – | Wrong choice of the tetrahedra to refine for every user of the adaptive refinement | Repaired by the maintainer in 3.1.0 (FERRET-1). Hertzon's estimate (energy of the missing functions, the larger of the electric and the magnetic part first) is on `hertzon` and a pull request to `main` (FennisRobert/EMerge#123), see [MESHER.md](MESHER.md#error-estimate). An earlier note here (November 2026) called the missing division harmless, which was wrong |
| Curved elements: a thin conductor or a thin metal wall of a few curved tetrahedra falls back to the flat polygon, because the validity check also counts the tetrahedra that the assembly leaves out | – | Phase and impedance of round thin walls, such as a balun sleeve | On `hertzon` and a pull request to `main` (FennisRobert/EMerge#124); Hertzon's `emerge_patches.apply_curved_conductors` removed |
| A wave port keeps the mode of a higher frequency at the lowest frequencies of a wide sweep | – | Wrong S-parameters below about a tenth of the highest frequency on microstrip ([#949](https://github.com/c8501024/Hertzon/issues/949)) | On `hertzon` and a pull request to `main` (FennisRobert/EMerge#122) |
| gmsh fails on trimmed B-spline faces of CAD files | `emerge_patches.apply_mesh_fallback` | Meshing crash for imported CAD, not GUI specific | To do, low priority |
| PARDISO solves A^T x = b: the interface hands the CSC arrays to PARDISO as CSR arrays | `periodic.pardiso_transposes` picks SuperLU for periodic cells while it is wrong | Wrong results for every non-symmetric system, i.e. every periodic model with a dielectric at oblique incidence (a lossless slab at 30 degrees keeps only 69 % of the power); symmetric matrices are not affected | On `hertzon` (FennisRobert/EMerge#89, iparm(12) = 2 for CSC input, with test); not yet on `main`. With it `pardiso_transposes` is false and periodic cells use PARDISO again |
| Far field with symmetry planes: radiated power scaled by `factor**2` although only the simulated part is integrated | – | Wrong radiated power (and directivity 3 dB too high per plane) for every user of `syms` | Fixed on `main` (#75, `0a607f2`), checked with a dipole as full and half model. Hertzon mirrors its stored surface fields itself with the same scaling (`farfield_post.mirrored`) |
| A repeated modal analysis at the same frequency adds its modes to the ones already stored (`ModalPort.try_add_mode`); `run_sweep` analyses the mean frequency and then every frequency, so a port with several modes mixes the modes of two analyses | `bridge.fresh_port_modes` clears the modes of ports with several modes before every solve (public `clear_modes()`, no patch) and solves them once per solve | Wrong S-parameters (not lossless on a lossless model) of every port with several modes | On `hertzon` (FennisRobert/EMerge#84, a new analysis at the same frequency replaces the modes); PR to `main` FennisRobert/EMerge#82. `fresh_port_modes` stays: it keeps one modal analysis per solve |
| Degenerate port modes (equal propagation constant, e.g. two conductors in a homogeneous dielectric) are not orthogonal: the eigen solver returns two almost equal modes (cross power 0.93 of the mode power) | – | A port with several conductors cannot represent all its TEM fields: wrong S-parameters | On `hertzon` (FennisRobert/EMerge#84 and #86, the modes of one eigenvalue get a real basis and are made orthogonal in the power product); PR to `main` FennisRobert/EMerge#83. Two wires in a box: \|S^H S − I\| of the modal S from 0.54 to 1e-6, of the terminal S from up to 0.16 to 1e-6 (`tests/test_terminal.py::test_two_wires_lossless`) |

### Speed features in the solver core: `hertzon` branch (R4, R6)

These are new technical capability in EMerge's core, so they go to `hertzon` as new code next to the
existing code, switched on by a setting, and marked as AI written (R3).

| Item | Hertzon code today | Gain (EMERGE_INTEGRATION.md) | Status |
|---|---|---|---|
| PARDISO complex symmetric LDL^T (mtype 6) | `fast_assembly._pardiso_solve` | 7–34 % per model | Waits for the maintainer's solver plans (SPARTA) |
| Parallel removal of PEC rows/columns | – | 5–10 % | On `hertzon` (FennisRobert/EMerge#78); Hertzon's copy removed |
| PARDISO per worker thread in parallel sweeps (EMerge uses SuperLU there) | `mt_pardiso` | parallel sweeps 5× faster, no out-of-memory | Waits for the maintainer's solver plans (SPARTA) |
| Far field for many excitations (phases once) as a new Rust kernel | – | 3.7–4.6× on 11 ports | On `hertzon` (FennisRobert/EMerge#76); Hertzon calls `emr.sc_multi` |
| Curved (isoparametric) elements | `curvilinear.py` keeps only the map for the plots | accuracy on curved surfaces | On `hertzon` (FennisRobert/EMerge#77, #91) until 3.0.10; since 3.1.0 on `main` (`Settings.higher_order_elements`), which both branches use now |

The maintainer may later take any of them into `main` in his own way.

### EM formulation in the core: `hertzon` branch (R4, R6)

| Item | Hertzon code today | Why | Status |
|---|---|---|---|
| Wave port with several modes of different propagation constant (coupled microstrip lines: even and odd mode): the port condition uses the propagation constant of the first mode for all modes, so the others are not absorbed exactly | – | Needed for terminal wave ports on differential lines | `MultiModeWavePort` on `hertzon` (FennisRobert/EMerge#85, agreed with the Hertzon maintainer, 26 October 2026): the dense wave port condition of `WavePortIH` with one projection term per mode, each with its own propagation constant, and S-parameters from the same projection. Coupled microstrip: odd mode reflection −38 dB instead of −23 dB, S unitary to 1e-11. Since EMerge 3.0.0 on `main` as `WavePort(number_of_modes=N)` (with mode tracking over the sweep); Hertzon uses that since EMerge 3.0.5 |
| A wave port absorbs its modes only. All other light that reaches it, such as what a bend or a splitter radiates, is reflected | – | Optical components: with one mode per port the loss of a splitter was wrong by up to a quarter and a ring sent light back | `WavePort(absorb_rest=True)` on `hertzon` (FennisRobert/EMerge#126, agreed with the Hertzon maintainer, 1 January 2027): the field without the modes of the port meets a first order absorbing condition. Off by default; Hertzon sets it at the ports of optical waveguides only |

### AI-written EMerge code: free to improve (R5)

| Item | Decision |
|---|---|
| Hertzon's reduced-basis interpolating sweep (`hybrid_sweep`, 30–48 % of the run time) | First compare with EMerge's adaptive sweep (`adaptive_sweep.py`, AI written). If Hertzon's approach is better, improve `adaptive_sweep.py` (PR to `main` allowed) and switch Hertzon to it; otherwise Hertzon drops its own sweep. |
| Hertzon's refinement methods (local Delaunay, bisection, Mmg, remesh) | Stay in Hertzon for now. Compare with AURA (AI written); improvements to AURA that are clearly better and more stable may go to `main`. |

### GUI only: `hertzon` branch (R2) or Hertzon itself (H2)

| Item | Decision |
|---|---|
| Per-frequency "solved" callback for progress bars (wraps `SimJob.submit_solution`) | Small hook on `hertzon` |
| Solve hook for the reduced-basis sweep (wraps `SolveRoutine.solve`) | Disappears with the sweep decision above |
| Private API used by Hertzon (`Mesher._set_size_on_edge`, `Simulation._reset_mesh`, `MATHLIB`, `Assembler.assemble_*`) | Ask for stable names; until then Hertzon keeps using them |
| Plane wave angle convention (`definition="EA"`), initial mesh size (`set_global_max_size`) | Public API, stays in Hertzon |
| Hard process exit on Windows after the results are saved | Process handling, stays in Hertzon |
| Lazy fields, stored boundary fields for far fields after the solve, far field quantities (realized gain, efficiency, port superposition), face matching | Built on public results, stays in Hertzon |
| `MWField.interpolate(mapping=...)` instead of replacing `interpolate_index` | Done: Hertzon uses EMerge's API |

### Not EMerge: emsutil

`EHFieldFF` in [emsutil](https://github.com/FennisRobert/emsutil) (axial ratio sign, `gain`/`dir` with a
`kind` that cannot be passed, RCS without θ/φ split) are small bugs there, so pull requests to emsutil.

### Removed from Hertzon

Fixed in EMerge 3.0.0b5 or dead on EMerge 3, nothing to send: thin conductor split after a re-mesh
(`_thin_conductor_new_mesh`), the ARPACK retry (`_robust_eigs`), the welcome prompt workaround in `setup.ps1`, and the replacements for
EMerge 2.8.9 (`fast_error.py`, vectorised `_pre_update`, 2.8.9 assembly, `AMRPoints` patch).

## How Hertzon depends on EMerge

Hertzon installs EMerge from a pinned commit, normally the head of EMerge's `hertzon` branch, instead of a
PyPI release:

1. `packaging/emerge-commit` holds the commit.
2. When it changes, `.github/workflows/emerge-wheels.yml` builds the wheels (Windows x64, Linux x86_64,
   abi3, version `<EMerge version>.post<commit time>`) and publishes them as the pre-release
   `emerge-<short sha>` of the Hertzon repository, with a link to the EMerge source commit (GPL).
3. The `emerge` entries of `pyproject.toml` point at these wheels; on other platforms pip builds the same
   commit from source (needs Rust).

Updating EMerge is therefore one Hertzon pull request: new commit, wheel URLs, benchmark
(`examples/benchmark/tools/emerge_bench.py`) against the previous commit, results in
[EMERGE_INTEGRATION.md](EMERGE_INTEGRATION.md).
