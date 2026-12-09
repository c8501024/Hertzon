"""The remote service starts without a console window on Windows (#734)."""
from pathlib import Path

from hertzon.remote import __main__ as rmain
from hertzon.remote import local


def test_console_python_prefers_python_exe(tmp_path):
    (tmp_path / "python.exe").write_bytes(b"")
    (tmp_path / "pythonw.exe").write_bytes(b"")
    assert local.console_python(tmp_path / "pythonw.exe") == tmp_path / "python.exe"
    assert local.console_python(tmp_path / "python.exe") == tmp_path / "python.exe"


def test_service_command_windows_has_no_window_and_no_detach(tmp_path):
    (tmp_path / "python.exe").write_bytes(b"")
    (tmp_path / "pythonw.exe").write_bytes(b"")
    cmd, kw = local.service_command(tmp_path / "pythonw.exe", windows=True)
    assert cmd == [str(tmp_path / "python.exe"), "-m", "hertzon.remote", "serve"]
    flags = kw["creationflags"]
    assert flags & 0x08000000                 # CREATE_NO_WINDOW
    assert flags & 0x00000200                 # CREATE_NEW_PROCESS_GROUP: Ctrl+C in Hertzon's console stays there
    assert not flags & 0x00000008             # no DETACHED_PROCESS: that makes a console program open a window


def test_service_command_posix():
    cmd, kw = local.service_command("/opt/venv/bin/python", windows=False)
    assert cmd[0] == str(Path("/opt/venv/bin/python")) and kw == {"start_new_session": True}


def test_windows_start_script_hides_the_console():
    text = rmain.windows_start_script(r"C:\Users\Jürgen\Hertzon\.venv\Scripts\python.exe",
                                      r"C:\Users\Jürgen\Hertzon", "--cores 8")
    assert 'CreateObject("WScript.Shell")' in text
    assert 'sh.CurrentDirectory = "C:\\Users\\Jürgen\\Hertzon"' in text
    # the quotes around the interpreter are doubled inside the VBScript string; window style 0 = hidden
    assert ('sh.Run """C:\\Users\\Jürgen\\Hertzon\\.venv\\Scripts\\python.exe"" -m hertzon.remote serve '
            '--cores 8", 0, False') in text
    assert "pythonw" not in text


def test_legacy_args():
    cmd = '@echo off\r\ncd /d "C:\\H"\r\nstart "" "C:\\H\\.venv\\Scripts\\pythonw.exe" -m hertzon.remote serve --cores 8\r\n'
    assert rmain._legacy_args(cmd) == "--cores 8"
    assert rmain._legacy_args(cmd.replace(" --cores 8", "")) == ""


def test_options_page_follows_a_stopped_service(tmp_path, monkeypatch):
    import os
    import time
    from types import SimpleNamespace
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path))
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from hertzon.gui.dialogs import OptionsDialog
    from hertzon.solver import sparta_setup
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(local, "status", lambda: None)
    monkeypatch.setattr(local, "share_addresses", lambda: ["here:47820"])
    monkeypatch.setattr(sparta_setup, "installed_version", lambda: None)
    win = SimpleNamespace(settings=QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat),
                          edit_new_primitives=False, doc=SimpleNamespace(display_quality="normal"),
                          solver=SimpleNamespace(show_emerge_log=False))
    dlg = OptionsDialog(win)
    dlg.show()

    def wait(cond):
        end = time.monotonic() + 10
        while time.monotonic() < end and not cond():
            app.processEvents()
            time.sleep(0.01)
        return cond()
    assert wait(lambda: dlg.share_btn.isEnabled())
    assert dlg._share_timer.isActive()
    dlg._share_show({"hertzon": "x", "cores": 4})           # the service was running ...
    assert dlg.share_btn.text() == "Stop Service"
    dlg._share_poll()                                         # ... and is gone now (window closed, crash)
    assert wait(lambda: dlg.share_btn.text() == "Start Service")
    assert dlg.share_state.text() == "Not running"
    # an answer from before a start or stop with the button is ignored
    dlg._share_show({"hertzon": "x", "cores": 4})
    dlg._share_poll()
    dlg._share_gen += 1
    wait(lambda: not dlg._share_polling)
    for _ in range(20):
        app.processEvents()
        time.sleep(0.01)
    assert dlg.share_btn.text() == "Stop Service"
    dlg.close()
