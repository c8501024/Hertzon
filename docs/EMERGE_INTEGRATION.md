# Hertzon on EMerge: what is replaced, why, and what it costs to drop it

Hertzon runs its solves with [EMerge](https://github.com/FennisRobert/EMerge). Over time it added
run-time replacements for parts of EMerge, mostly for speed. This page lists every one of them with
a measurement against EMerge's own code, so that each can either move into EMerge or be dropped from
Hertzon. It is written for the EMerge maintainer and for Hertzon developers.

Changes to EMerge are agreed first and made in EMerge (bug fixes as pull requests to `main`, everything else
on its `hertzon` branch), not as new run-time patches in Hertzon. [EMERGE_CHANGES.md](EMERGE_CHANGES.md)
decides where each item goes.

Measured on 23 October 2026 with EMerge 3.0.0a25 and 3.0.0b5 (PyPI), Hertzon `dev` at `13647d2` plus
the commits on this branch.

## How it was measured

- `examples/benchmark/tools/emerge_bench.py run OUTDIR [CASE ...] [--env NAME=VALUE]` solves each case in a
  fresh process with timers around the expensive phases and stores the result folder.
  `emerge_bench.py compare A B` prints the times side by side and the largest relative difference of
  the S-parameters (last adaptive pass and sweeps) and the far fields.
- Every case runs a fixed number of adaptive passes (4), so two runs solve the same meshes; the tetrahedra
  per pass are compared too. Before a series, Hertzon's warm-up compiles all numba kernels.
- `HERTZON_EMERGE_NATIVE=mt_pardiso,mesh_fallback`,
  `HERTZON_HYBRID_SWEEP=0` switch single
  replacements off, so EMerge's own code runs instead.
- `examples/benchmark/tools/farfield_kernels.py HUYGENS_NPZ` compares the far field kernels on stored
  boundary fields.
- Computer: Linux container, 4 cores, 15 GB memory. Absolute times are not representative of a workstation;
  the ratios are. Repeated runs of the same configuration differ by about ±3–8 %.

| Case | Model | Elements | Ports | Sweep |
|---|---|---|---|---|
| microstrip | `scaling/small_microstrip.hzn`, thin conductor trace | 1st order, 4k → 12k tets | 2 lumped | interpolating, 101 points |
| hairpin | `scaling/medium_hairpin.hzn` | 2nd order, 6k → 15k tets | 2 lumped | interpolating, 101 points |
| patch | `scaling/large_patch.hzn`, far field sphere | 2nd order, 5k → 12k tets | 1 lumped | interpolating, 101 points |
| waveport | `waveguide_post/post_pec_stable.hzn` | 2nd order, 1k → 2.4k tets | 2 wave ports | interpolating 5–12 GHz (201), discrete 9 points |
| rotman | `RotmanLens_24GHz.hzn`, design RotmanArray, far field sphere | 1st order, 21k → 49k tets | 11 lumped | none (see open issues) |

## Step 1: EMerge 3.0.0a25 → 3.0.0b5

Same Hertzon code, then with the b5 changes (pin, setup without the welcome prompt workaround,
`_thin_conductor_new_mesh` removed because b5 splits the thin conductor DoFs for every new basis).

| Case | a25 total | b5 total | S-parameters, far field |
|---|---|---|---|
| microstrip | 22.1 s | 22.8 s | bit-identical |
| hairpin | 78.4 s | 77.8 s | bit-identical |
| patch | 63.0 s | 61.5 s | bit-identical |
| waveport | 21.2 s | see below | adaptive and discrete: identical to 1e-14 |
| rotman | 64.6 s | 64.7 s | bit-identical |

No phase got slower. The waveport interpolating sweep takes either about 18 s or about 150 s, on a25 as
on b5 (2 of 4 a25 runs hit the 250 solution limit). That is a Hertzon issue, see open issues.

## Step 2: `MWField.interpolate(mapping=...)`

Hertzon evaluates fields at points whose tetrahedron is already known (corners and edge midpoints of every
tetrahedron, the far field surface). It used to replace `basis.interpolate_index` for the call; EMerge 3
takes the mapping directly. Same times, bit-identical results. Done.

## Step 3: EMerge from a pinned commit of its `hertzon` branch (`2811e9a`)

Hertzon now installs EMerge from wheels built from a fixed commit (`packaging/emerge-commit`,
`.github/workflows/emerge-wheels.yml`), so EMerge fixes reach Hertzon without a release on PyPI. `2811e9a`
is 3.0.0b5 plus the worker thread fixes (`e80e840`, `821607b`), the two-sided thin conductor split
(`77beeb6`) and the curve sampling of mesh size fields (`7b2d581`). All five cases against b5:

| Case | b5 | `2811e9a` | Results |
|---|---|---|---|
| microstrip | 37.6 s | 25.0 s | same meshes; S11 within 0.12 dB, S21 within 0.01 dB (thin conductor trace) |
| hairpin | 79.2 s | 60.1 s | meshes differ from pass 2; S21 0.27 dB lower on average, S11 up to 2.6 dB at −13 dB |
| patch | 60.2 s | 64.6 s | bit-identical, far field too |
| waveport | 157.6 s | 155.0 s | adaptive and discrete identical to 1e-14 (interpolating sweep: see open issues) |
| rotman | 66.5 s | 63.5 s | bit-identical, far fields too |

The differences come from the thin conductor split: the hairpin's traces are two-sided thin conductors,
which are now solved with separate fields on both sides (more conductor loss; the EMerge test checks the
loss of a stripline against Wheeler's incremental inductance rule). No case got slower beyond the noise
(the microstrip b5 run was the first after the warm-up and slower than usual).

## Step 4: Hertzon's speed features in EMerge (`e03a085`)

Three of Hertzon's replacements are now EMerge code on its `hertzon` branch, and Hertzon uses them:
the far field of all ports in one pass (FennisRobert/EMerge#76, Rust kernel `emr.sc_multi`), curved
elements (#77, `Settings.mw_curved_elements`, set from the setup option "Curved elements") and the parallel
removal of the PEC rows and columns (#78). Hertzon's own versions are removed (about 1200 lines, among them
`ned2_kernels.py`, the numba copy of EMerge 2.8.9's basis functions). All five cases, `2811e9a` with
Hertzon's versions against `e03a085` with EMerge's:

| Case | `2811e9a` | `e03a085` | Results |
|---|---|---|---|
| microstrip | 32.0 s | 24.2 s | same meshes, S-parameters identical |
| hairpin | 71.2 s | 61.1 s | same meshes, S-parameters identical |
| patch | 73.1 s | 67.4 s | same meshes, S-parameters identical, far field within 5e-10 |
| waveport | 25.5 s | 24.3 s | same meshes (curved post), adaptive and discrete within 2e-14 |
| rotman | 69.0 s | 68.4 s | same meshes, S-parameters identical, far fields within 4e-10 |

No case got slower; the differences are within the run-to-run noise, except that the first waveport run
on `2811e9a` took 104 s: Hertzon's numba kernels for the curved elements were compiled first (80 s, cached
on disk afterwards, normally during the warm-up after the installation). EMerge's kernel is compiled Rust,
so this compilation is gone. The interpolating sweep of the waveport is not reproducible from run to run
(see open issues), on both commits.

## Replacements that stay for now (candidates for EMerge's `hertzon` branch)

Each row: the replacement switched off, i.e. EMerge's own code, relative to Hertzon with all replacements
on (EMerge 3.0.0b5).

| Replacement | microstrip | hairpin | patch | rotman | Results |
|---|---|---|---|---|---|
| Reduced basis in the interpolating sweep off | +30 % | +48 % | +30 % | – | same within tolerance |
| `mt_pardiso` off, sweep frequencies in parallel | +442 % | out of memory | out of memory | – | – |
| Thin conductor DoF numbering off | ±0 | ±0 | ±0 | ±0 | S identical |
| Conductor sheets in the error estimate off | ±0 | ±0 | ±0 | ±0 | same meshes |

### PARDISO: complex symmetric LDL^T (now in EMerge)

Since EMerge 3.0.0 (FennisRobert/EMerge#87) EMerge's PARDISO interface factorizes a complex symmetric matrix
as LDL^T itself (mtype 6 on the upper triangle, LU otherwise). Hertzon's own replacement is removed with the
update to EMerge 3.0.5: passing the upper triangle to the new interface would make it detect a
non-symmetric matrix. `fast_assembly._pardiso_solve` now only records the factorization memory.

### PARDISO in parallel sweeps (`mt_pardiso`)

With parallel sweeps, EMerge's worker threads use SuperLU. On the microstrip the sweep took 120 s instead of
14 s; hairpin and patch (15k and 12k second order tetrahedra) ran out of 15 GB memory. Hertzon gives every
worker thread its own PARDISO instance with `mkl_set_num_threads_local`. Two EMerge bugs are fixed on the
way:

1. `AutomaticRoutine` is a singleton (`__new__`), so `SolveRoutine.duplicate()` returns the same object and
   the worker threads share one solver (and can factorize in one PARDISO handle at the same time). Fixed in
   EMerge `e80e840`.
2. The worker routines were dropped in the main thread after each batch. scipy's SuperLU frees a
   factorization only in the thread that created it, and PARDISO only on `reset()`, so every batch left its
   factorizations allocated. Fixed in EMerge `821607b` (FennisRobert/EMerge#72): each worker resets its
   routine on its own thread. Hertzon's own release only worked before EMerge moved the threaded solve into
   `_dispatch_jobs` (3.0.0b5); it is removed with the move to `2811e9a`, together with the singleton
   workaround and the pipelined assembly, which did not apply to b5 either.

**Proposal:** PARDISO per worker thread on EMerge's `hertzon` branch.

### Frequency sweeps from one factorization (`fast_sweep`)

EMerge factorizes the matrix of every frequency of a sweep. The fast and the interpolating sweep of Hertzon start with
the factorization and the solution that the last adaptive pass leaves. EMerge assembles every frequency exactly, and
it is solved in the space of the field solutions so far (a small system of equations). The residual of the full
system tells how good that is. Where it is too large, the space gets what one back substitution with the
factorization at hand gives for the residual, or the frequency is factorized in place of the last one, whichever is
cheaper. Most models need no further factorization for the whole band, a very wide band or many ports some. The space
may take as much memory as the adaptive passes needed and 15 % more. At that limit only the solutions of the sweep
stay in it.

The interpolating sweep takes S between the frequencies it solved from the same small system of equations, which
contains the resonances. Nine solved frequencies are enough for most models. The rational function that was fitted to
S before needed 13 to 65 and could miss a narrow resonance between them. Every gap between the solved frequencies is
checked where the field is largest, so at a resonance if there is one. The curve passes through every solved point. The
rational fit is still used where dispersive materials fill more than about half of the mesh (an optical waveguide in
glass), on the GPU and for frequencies solved in parallel.

### Error estimate of the adaptive passes

Until EMerge 3.0.10 the estimate evaluated the field with basis functions that were not divided by the tet volume (since
commit `487714c`, 21 August 2026). The current terms were negligible, so only the charge counted, and the jumps over many
faces added the two sides instead of subtracting them. In November 2026 this was noted here as a detail without effect,
because dividing by the volume alone made the meshes of four models worse. That was wrong: narrow lines were refined too
little, a hairpin filter ended 35 MHz too high and a low-pass 44 MHz. EMerge 3.1.0 repaired it with a new residual indicator
(FERRET-1). Hertzon uses an estimate of its own that is part of EMerge, [described in MESHER.md](MESHER.md#error-estimate):
it is as good as FERRET-1 or better on all benchmark models and needs about a third of the tetrahedra for edge-coupled and
hairpin filters. All excitations are evaluated in one call, in parallel over the tetrahedra.

### Robustness only (no effect unless something fails)

- `apply_mesh_fallback`: when gmsh fails on trimmed B-spline faces of CAD files, mesh again without
  curvature based sizing.
- `apply_port_field_lookup`: a sample of a port integral outside the tetrahedra next to the port is looked up in
  the whole mesh instead of counting as zero field. **Proposal:** the same fallback in `interpolate_Ef`.

## Removed

- `fast_assembly.submatrix` (parallel removal of the PEC rows and columns, 5–10 %): in EMerge since
  FennisRobert/EMerge#78 (Rust, 9–13× faster than scipy's indexing, bit-identical).
- The far field kernel of `farfield_post.stratton_chu_multi` (phase factors once for all ports, 3.7–4.2×
  faster than one call per port): `farfield_post` calls EMerge's `emr.sc_multi` (#76), which is about
  twice as fast again.
- The curved elements (`emerge_patches.apply_curved`, the element matrices in `curvilinear.py`,
  `ned2_kernels.py`): developed in Hertzon and moved to EMerge's `hertzon` branch with #77. `curvilinear.py` keeps the curved map for the plots.
  Since EMerge 3.1.0 they are part of EMerge itself (`Settings.higher_order_elements`, geometry in
  `emerge/_emerge/curvature.py`), with the midpoints of the edges from gmsh or, for refined meshes, projected on the
  CAD faces.
- With EMerge 3.1.0: `curved_ports.py` (port modes, excitation and S-parameter integrals on the curved triangles of a
  wave port) and `emerge_patches.apply_port_straight_faces` (only the port faces themselves stay straight, not every
  curved face connected to them). EMerge solves the port modes on the curved triangles itself: Coax50 after one pass
  has a port Z0 of 49.96 Ohm (line 50.05 Ohm).
- `emerge_patches.apply_curved_conductors` (the tetrahedra inside conductors leave the validity check of the curved
  elements, so a thin PEC wall keeps its round faces): a fix in EMerge itself, `CurvedGeometry` leaves out the
  tetrahedra that the assembly leaves out.
- `bridge._with_conductor_sheets`, which passed conductor sheets to the error estimate like PEC faces.
  It changed nothing: microstrip and hairpin give the same meshes and S-parameters without it (the face
  terms of EMerge's estimate contribute practically nothing, see
  `emerge-integration/fehlerschaetzer/amr-vergleich-results.md` in the project files).
- `_thin_conductor_new_mesh` (fixed in EMerge 3.0.0b5).
- `apply_thin_conductor`, which kept `tet_to_field` in the numbering the system was assembled with. EMerge
  `77beeb6` makes the split itself right: every tetrahedron on one side of the sheet uses the copied DoFs,
  in the assembly as in the fields, so both sides of a thin conductor are solved separately.
- The worker thread fixes of `mt_pardiso` (shared routine, release of the factorizations, pipelined
  assembly), see above.
- `_robust_eigs`, the ARPACK retry of the port mode solve: since 3.0.0b5 EMerge factorizes the shift once,
  oversamples the Krylov space and skips a failing shift. No failure in three waveport runs without it nor
  in any benchmark run.
- Replacements written for EMerge 2.8.9 that never run on EMerge 3, because EMerge 3 has the code in its
  compiled core: parallel error estimate (`fast_error.py`), vectorised mesh import (`Mesh3D._pre_update`),
  element matrices and CSC pattern (`fast_assembly`), `AMRPoints` size field patch. About 1300 lines.
  After the removal: same meshes, S-parameters and far fields, times within the noise (−7 % to −0 %).

## Hertzon features built on EMerge (stay in Hertzon)

Hertzon's own refinement methods, lazy field evaluation, stored boundary
fields for far fields after the solve, far field quantities (realized gain, efficiency, superposition of
ports), face matching. The curved elements were developed in Hertzon and now live in EMerge's `hertzon` branch (#77); Hertzon
switches them on and draws the curved tetrahedra.

## Open issues found on the way (Hertzon)

- **Interpolating sweep not reproducible**: the same waveport run needs either 25–29 or 250 solutions
  (limit), with up to 0.13 difference in S above cutoff. Below the waveguide cutoff the fit does not
  converge, and whether the reduced basis accepts a check point depends on the run.
- **Fast sweep memory**: the Rotman lens sweep (11 ports, 49k tetrahedra, 9 frequencies) grows past 14 GB.
- **Symmetry planes and ports** (done): EMerge solves the part of the port in the model, a lumped port with the
  impedance Z / `ImpedanceMultiplier`. Hertzon's port post-processing gives Zo, the reference impedances and S for
  the full structure (`zmult` in `ports.json`, `results.impedance_multipliers`). The line of a port simulation (`port_parasitics`) is cut by
  the same planes. S-parameters to a port beside the plane and the plotted fields stay those of the part in the model.
  Far fields are mirrored at symmetry planes (`farfield_post.mirrored`, same scaling as EMerge's
  `farfield(syms=...)` after #75); directivity and pattern do not depend on the port impedance.
