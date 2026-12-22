# Notes for contributors and coding assistants

- Follow the design principles in [docs/PRINCIPLES.md](docs/PRINCIPLES.md). In particular, every export
  (images, GIFs, plots, reports, data) must be WYSIWYG: it reproduces exactly what the user sees, with the
  same size, speed, colours, scales and view. Any deviation is an explicit user option, never a default.
- Pull requests target the `dev` branch (see "Branches and releases" in the README).
- Any change that can affect meshing, adaptive refinement, ports or the solver is measured against the last
  release before the pull request: initial and final tetrahedra, passes, total time, peak memory and the
  S-parameters against a finer reference, at least on a thin substrate (patch on 0.1 and 0.25 mm), the
  edge-coupled filter on 0.508 mm and the hairpin filter. Put the table in the pull request. A model that gets
  slower (beyond about 10 % noise), needs more memory or gets less accurate is never accepted as the price of
  something else without the maintainer's explicit approval. `tests/test_mesh_gate.py` checks the initial mesh
  sizes in CI; update its baselines only after that approval.
- The 2.5D method of moments behind the "Planar MoM" solution type lives in its own repository,
  [hertzon-mom](https://github.com/c8501024/hertzon-mom). Every change to the MoM itself (meshing, Green's
  functions, ports, sweeps, fields, far field) is made there, with its tests, and Hertzon then moves its pin
  (the commit archive of `hertzon-mom` in `pyproject.toml`, then `uv lock`). Hertzon only translates designs
  and results (`hertzon/solver/planar.py`); no MoM code and no patches of hertzon-mom inside Hertzon.
