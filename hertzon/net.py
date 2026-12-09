"""HTTPS certificates of the operating system for every connection Hertzon makes itself (bench submission,
update check, cloud APIs).

Python checks a server certificate against a fixed list of root certificates. On Windows that list is read once
from the Windows store, but Windows itself adds most root certificates only when a program first asks the
system to verify a chain that needs them (automatic root update). A fresh Windows, or one right after an update,
then lacks the root of a site that every browser reaches, and Python fails with "CERTIFICATE_VERIFY_FAILED:
unable to get local issuer certificate". The same happens behind a company or university proxy that inspects
TLS with its own root, which the IT department installs in the system store only. truststore (MIT) verifies with
the system's own verifier instead (Windows CryptoAPI, macOS Security framework, OpenSSL's system store on
Linux), which fetches missing roots and knows the installed ones, as a browser does.
"""
from __future__ import annotations

_DONE = False


def use_os_certificates() -> bool:
    """Verify HTTPS with the operating system's certificate store from now on (once per process; True when
    truststore is in use). Without truststore Python's own check stays."""
    global _DONE
    if _DONE:
        return True
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception:  # noqa: BLE001  (not installed, or a Python truststore does not support)
        return False
    _DONE = True
    return True
