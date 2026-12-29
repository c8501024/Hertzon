# Coherent passivity check for a multiport S matrix

Contributed by Jiachen Li (@utjiachenli2001), The University of Texas at Austin, in
[issue #864](https://github.com/c8501024/Hertzon/issues/864), licence GPL-2.0-or-later. The text as contributed:

**Topic**

Coherent passivity check for a multiport S matrix (skill: results-check, section 3)

**Your know-how**

### When this applies

A passive linear network with several propagating ports or modes, normalized to power waves at real positive reference impedances. Common examples include dividers and coupled antenna feeds.

### Know-how

Keep the single-port power budget. Also take the largest singular value of the **complex** S matrix at each frequency. Its square is the maximum outgoing power for unit incident power over all relative phases and amplitudes. A value above one means some simultaneous drive produces excess power. Save that frequency and the first right singular vector as a reproducible excitation. Check the port normalization, compare an actual solve there with the interpolated sweep, then inspect mesh convergence.

### How to check the result

Take a synthetic two-port with all four entries equal to 0.6. Driving either port alone returns 0.72 of the incident power. Equal in-phase drives return 1.44. A single-port check misses that violation. Now negate just S22. The magnitudes are identical, but the columns become orthogonal and the maximum power ratio drops to 0.72.

For a passive control, use three 50 Ω resistors in a π pad between two 50 Ω ports. Add a matched 90° line at port 2. At the design frequency, Hertzon’s linear circuit solver returns 0.125 of incident power for either port alone. With equal amplitudes and port 2 lagging by 90°, the ratio reaches 0.25. Reversing the phase to +90° gives a null.

This check applies at the sampled frequencies. A narrow peak between samples still needs resolution.

### References

- [Hertzon linear circuit solver](https://github.com/c8501024/Hertzon/blob/a8b428ba302968ef58ad252db2782d81d2c7f0df/hertzon/solver/circuit.py#L804)
- [Hertzon results-check](https://github.com/c8501024/Hertzon/blob/dev/claude-plugin/skills/results-check/SKILL.md)
- [Singular values and vector fitting in scikit-rf](https://scikit-rf.readthedocs.io/en/latest/api/generated/skrf.vectorFitting.VectorFitting.passivity_enforce.html)

The counterexample and numerical check were prepared with AI assistance.

The evidence here is numerical: synthetic matrices and one ideal circuit in the linear solver. It does not come from measured hardware or a 3D full-wave design. Would this fit section 3 of the skill?
