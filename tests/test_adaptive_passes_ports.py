"""The AdaptivePasses solution shows the S-parameters of every pass with the same port post-processing as
LastAdaptive (de-embedded lumped port parasitics, wave-port de-embedding, renormalization), also for results
stored before the passes kept their post-processed S (#778)."""
import numpy as np
import pytest

from hertzon.solver.results import ResultStore

F = 2.45e9
PORTS = [{"number": 1, "name": "P1", "kind": "Lumped Port", "modes": 1, "renorm": None, "renorm_ohm": None,
          "deembed": 0.0, "port_l": 0.4e-9, "port_c": 0.15e-12},
         {"number": 2, "name": "P2", "kind": "Lumped Port", "modes": 1, "renorm": None, "renorm_ohm": None,
          "deembed": 0.0, "port_l": 0.4e-9, "port_c": 0.15e-12}]


def _S(a):
    return np.array([[0.3 + 0.2j * a, 0.6 - 0.1j], [0.6 - 0.1j, 0.25 - 0.3j * a]])


def _flat(S):
    return [[float(v.real), float(v.imag)] for v in np.asarray(S).ravel()]


def _z11(S, z0=50.0):
    return z0 * (1 + S[0, 0]) / (1 - S[0, 0])


def test_a_new_pass_keeps_the_post_processed_s_of_last_adaptive(tmp_path):
    import hertzon.solver.bridge as B
    st = ResultStore(tmp_path)
    st.write_json("ports.json", PORTS)
    passes = []
    for n, a in ((1, 1.0), (2, 0.8)):
        passes.append({"pass": n, "tets": 1000 * n, "S": [_flat(_S(a))]})
        B._save_pass_results(tmp_path, [F], [_S(a)], np.array([50.0, 50.0]), passes, 0.02)
        last = st.sparams("LastAdaptive")
        sp = passes[-1]["S_ports"][0]
        assert np.allclose(np.array([v[0] + 1j * v[1] for v in sp]).reshape(2, 2), last["S"][0], atol=1e-12)
    # the solver's S stays with the pass (Delta S is judged on it), the post-processed one differs
    assert np.allclose(np.array([v[0] + 1j * v[1] for v in passes[-1]["S"][0]]).reshape(2, 2), _S(0.8))
    assert not np.allclose(last["S"][0], _S(0.8))
    st.write_json("convergence.json", {"passes": passes, "frequencies": [F], "converged": True})

    from hertzon.gui.reports import adaptive_pass_data
    d = adaptive_pass_data(st, "AdaptivePasses")
    assert np.allclose(d["S"][-1], last["S"][0], atol=1e-12)
    assert _z11(d["S"][-1]).imag == pytest.approx(_z11(last["S"][0]).imag)


def test_older_results_are_post_processed_when_shown(tmp_path):
    """Passes stored without "S_ports" (0.4.20 and older): the post-processing is applied when the
    AdaptivePasses solution is shown, so the last pass equals LastAdaptive."""
    from hertzon.gui.reports import adaptive_pass_data
    from hertzon.solver.results import deembed_renormalize, port_entries
    st = ResultStore(tmp_path)
    st.write_json("ports.json", PORTS)
    raw = [_S(1.0), _S(0.8)]
    S_last, z = deembed_renormalize(raw[-1][None], np.array([50.0, 50.0]), port_entries(PORTS), None, freq=[F])
    st.save_sparams("LastAdaptive", np.array([F]), S_last, z, PORTS)
    st.write_json("convergence.json", {"frequencies": [F], "converged": True,
                                       "passes": [{"pass": n + 1, "S": [_flat(s)]} for n, s in enumerate(raw)]})
    d = adaptive_pass_data(st, "AdaptivePasses")
    assert np.allclose(d["S"][-1], S_last[0], atol=1e-12)
    assert not np.allclose(d["S"][0], raw[0])
    # without parasitics nothing changes, to the last bit
    plain = [dict(q, port_l=0.0, port_c=0.0) for q in PORTS]
    st.write_json("ports.json", plain)
    st.save_sparams("LastAdaptive", np.array([F]), raw[-1][None], np.array([50.0, 50.0]), plain)
    d = adaptive_pass_data(st, "AdaptivePasses")
    assert np.array_equal(d["S"][0], raw[0]) and np.array_equal(d["S"][-1], raw[-1])


def test_older_wave_port_results_are_de_embedded_and_renormalized(tmp_path):
    from hertzon.gui.reports import adaptive_pass_data
    from hertzon.solver.results import deembed_renormalize, port_entries
    ports = [{"number": i, "name": f"W{i}", "kind": "Wave Port", "modes": 1, "renorm": "50", "renorm_ohm": 50.0,
              "deembed": 0.004} for i in (1, 2)]
    st = ResultStore(tmp_path)
    st.write_json("ports.json", ports)
    z_solver = np.array([47.0, 52.0])
    gamma = np.array([[1j * 70.0, 1j * 70.0]])
    raw = _S(0.9)
    S_last, z = deembed_renormalize(raw[None], z_solver, port_entries(ports), gamma / 1j, freq=[F])
    st.save_sparams("LastAdaptive", np.array([F]), S_last, z, ports, gamma=gamma, z0_solver=z_solver)
    st.write_json("convergence.json", {"frequencies": [F], "converged": True, "passes": [{"pass": 1, "S": [_flat(raw)]}]})
    d = adaptive_pass_data(st, "AdaptivePasses")
    assert np.allclose(d["S"][0], S_last[0], atol=1e-12)
    assert not np.allclose(d["S"][0], raw)


def test_older_terminal_results_remove_the_lumped_parasitics(tmp_path):
    from hertzon.gui.reports import adaptive_pass_data
    from hertzon.solver.results import deembed_lumped_terminals
    st = ResultStore(tmp_path)
    st.write_json("ports.json", PORTS)
    terms = [{"port": q["name"], "number": q["number"], "terminals": [q["name"]], "reference": "", "zref": [50.0]}
             for q in PORTS]
    raw = _S(1.0)
    S_last = deembed_lumped_terminals(raw[None], [F], np.array([50.0, 50.0]), PORTS)
    st.save_sparams("LastAdaptive", np.array([F]), S_last, np.array([50.0, 50.0]), PORTS, terminals=terms)
    st.write_json("convergence.json", {"frequencies": [F], "converged": True, "passes": [{"pass": 1, "S": [_flat(raw)]}]})
    d = adaptive_pass_data(st, "AdaptivePasses")
    assert np.allclose(d["S"][0], S_last[0], atol=1e-12)
