"""The solver process allows two OpenMP runtimes."""



def test_the_solver_process_allows_two_openmp_runtimes(monkeypatch):
    """"OMP: Error #15: Initializing libiomp5md.dll, but found libiomp5md.dll already initialized" aborted the solver
    (exit code 3) at the first PARDISO call: the solver process sets KMP_DUPLICATE_LIB_OK before it imports anything."""
    import os
    from hertzon.solver import run
    monkeypatch.delenv("KMP_DUPLICATE_LIB_OK", raising=False)
    run.allow_duplicate_openmp()
    assert os.environ["KMP_DUPLICATE_LIB_OK"] == "TRUE"
    monkeypatch.setenv("KMP_DUPLICATE_LIB_OK", "FALSE")             # an explicit choice of the user stays
    run.allow_duplicate_openmp()
    assert os.environ["KMP_DUPLICATE_LIB_OK"] == "FALSE"
