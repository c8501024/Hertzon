"""HTTPS uses the certificate store of the operating system (hertzon/net.py): on Windows Python's own list lacks
roots that Windows adds only on demand, so the bench submission failed with CERTIFICATE_VERIFY_FAILED."""
import ssl

import pytest

truststore = pytest.importorskip("truststore")


def test_use_os_certificates_injects_truststore():
    from hertzon import net
    net._DONE = False
    try:
        assert net.use_os_certificates()
        assert isinstance(ssl.create_default_context(), truststore.SSLContext)
        assert net.use_os_certificates()          # a second call is harmless
    finally:
        truststore.extract_from_ssl()
        net._DONE = False


def test_without_truststore_python_check_stays(monkeypatch):
    import builtins

    from hertzon import net
    real = builtins.__import__

    def no_truststore(name, *a, **k):
        if name == "truststore":
            raise ImportError(name)
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_truststore)
    net._DONE = False
    assert not net.use_os_certificates()
    assert not isinstance(ssl.create_default_context(), truststore.SSLContext)
