"""Field animations for AI assistants (MCP animate_field_plot): the same as Animate and Export GIF in the window.

Computing the frames and saving a GIF can take longer than an MCP client waits for one call. The live link therefore
only starts the job (start, control "export"); it runs in the window's event loop, and the MCP server asks for
status() until it is done. One job at a time.
"""
from __future__ import annotations

from PySide6.QtCore import QTimer

from .animation import PHASE_STEPS, animation_frames


class AiAnimation:
    def __init__(self, win):
        self.win = win
        self.stage = ""                          # what the running job does ("computing", "saving gif"), "" without one
        self.done = self.total = 0               # frames computed
        self.error = ""                          # of the last job
        self.cancelled = False
        self.gif: dict | None = None             # the file the last job saved

    @property
    def running(self) -> bool:
        return bool(self.stage)

    def status(self) -> dict:
        bar = self.win.anim_bar
        out: dict = {}
        if self.running:
            out["state"] = self.stage
            if self.stage == "computing" and self.total:
                out["computed"] = f"{self.done}/{self.total}"
        elif self.error:
            out.update(state="failed", error=self.error)
        elif self.cancelled:
            out["state"] = "cancelled by the user"
        elif bar.frames:
            out["state"] = "playing" if bar.is_playing() else "paused"
        else:
            out["state"] = "no animation"
        if bar.frames and self.stage != "computing":
            i = bar.slider.value()
            out.update(plots=list(bar.names), frames=len(bar.frames), frame=i + 1, shows=bar.frames[i][0],
                       speed_fps=bar.speed.value())
            fps = bar.meter.fps()
            if fps:
                out["measured_fps"] = round(fps, 2)
        if self.gif and not self.running:
            out["gif"] = self.gif
        return out

    # ---- jobs ---------------------------------------------------------------------------------
    def _run(self, stage: str, job) -> dict:
        if self.running:
            raise RuntimeError("an animation is being computed or saved already")
        self.stage, self.error, self.cancelled, self.gif = stage, "", False, None
        self.done = self.total = 0

        def work():
            try:
                job()
            except Exception as e:  # noqa: BLE001 - reported by status()
                self.error = str(e) or type(e).__name__
                self.win.msgs.add("error", f"AI assistant, animation: {self.error}")
            finally:
                self.stage = ""
        QTimer.singleShot(0, work)
        return self.status()

    def _step(self, done: int, total: int) -> None:
        self.done, self.total = done, total

    def _save(self, path: str) -> None:
        self.stage = "saving gif"
        res = self.win.anim_bar.save_gif(path)
        if res is None:
            self.cancelled = True
        else:
            self.gif = {"path": path, **res}

    def start(self, a: dict) -> dict:
        """a: design, name, variable, start, stop, steps (deg for Phase, Hz for Frequency), phase, fps, gif,
        only (hide the other field plots)."""
        return self._run("computing", lambda: self._animate(a))

    def _animate(self, a: dict) -> None:
        w = self.win
        des = a.get("design")
        if des and des != w.doc.design_name:
            w.doc.set_design(des)
        fp = next((p for p in w.des.field_plots if p.name == a["name"]), None)
        if fp is None:
            raise RuntimeError(f"no field plot named {a['name']!r}")
        w.show_field_plot(fp.name)
        if fp.name not in w.view.overlay_actors:
            raise RuntimeError(f"'{fp.name}' cannot be drawn: "
                               + (w._overlay_info.get(fp.name) or "see the messages of the window"))
        if a.get("only"):
            for n in [n for n in w.view.overlay_actors if n != fp.name]:
                w.hide_overlay(n)
        c = w.animation_choices(fp)
        if fp.quantity.startswith("ComplexMag"):      # other plots on screen may change with the phase, not this one
            c.variables = [v for v in c.variables if v != "Phase"]
        if not c.variables:
            raise RuntimeError(c.why)
        var = a.get("variable") or c.variables[0]
        if var not in c.variables:
            raise RuntimeError(f"{fp.name} ({fp.quantity}, {fp.solution}) cannot be animated over {var.lower()}; "
                               f"possible: {', '.join(v.lower() for v in c.variables)}")
        if var == "Excitation" and self._superposed(fp):
            raise RuntimeError("Edit Sources superposes the excitations, so every one shows the same field; "
                               "set_sources(reset=true) first")
        if a.get("fps"):
            w.anim_bar.speed.setValue(int(a["fps"]))
        if w.start_animation(fp, c, var, self._frames(fp, c, var, a), self._step) is None:
            self.cancelled = True
            return
        w.msgs.add("info", f"AI assistant: {fp.name} animated over {var.lower()}")
        if a.get("gif"):
            self._save(a["gif"])

    def _superposed(self, fp) -> bool:
        from ..model import sources as SRC
        from . import fields as F
        st, _ = F.store_for(self.win.doc, fp.solution)
        return SRC.get(self.win.des, SRC.field_names(st)) is not None

    @staticmethod
    def _frames(fp, c, var: str, a: dict) -> list[tuple[str, dict]]:
        lo, hi = a.get("start"), a.get("stop")
        if var == "Phase":
            return animation_frames(fp, var, c.freqs, c.ports, start=0.0 if lo is None else lo,
                                    stop=360.0 if hi is None else hi, steps=a.get("steps") or PHASE_STEPS)
        if var == "Frequency":
            f0, f1 = min(c.freqs) if lo is None else lo, max(c.freqs) if hi is None else hi
            tol = 1e-6 * max(c.freqs)
            idx = [i for i in sorted(range(len(c.freqs)), key=lambda i: c.freqs[i])
                   if min(f0, f1) - tol <= c.freqs[i] <= max(f0, f1) + tol]
            if len(idx) < 2:
                have = sorted(c.freqs)
                raise RuntimeError(f"{len(idx)} of the {len(have)} stored frequencies ({have[0] / 1e9:.6g} to "
                                   f"{have[-1] / 1e9:.6g} GHz) in this range; an animation needs two")
            return animation_frames(fp, var, c.freqs, c.ports, phase=a.get("phase"), indices=idx)
        return animation_frames(fp, var, c.freqs, c.ports)

    def control(self, a: dict) -> dict:
        """The player on screen, also of an animation the user started: play, pause (at a frame), close, export."""
        if self.running:
            raise RuntimeError("an animation is being computed or saved; wait for it")
        bar, action = self.win.anim_bar, a["action"]
        if not bar.frames:
            raise RuntimeError("no animation is open; start one with action=start")
        if action == "export":
            return self._run("saving gif", lambda: self._save(a["gif"]))
        self.error, self.cancelled, self.gif = "", False, None
        if a.get("fps"):
            bar.speed.setValue(int(a["fps"]))
        if action == "pause":
            frame = a.get("frame")
            if frame is not None and not 1 <= int(frame) <= len(bar.frames):
                raise RuntimeError(f"frame is 1 to {len(bar.frames)}")
            bar.pause()
            if frame is not None:
                bar.slider.setValue(int(frame) - 1)
        elif action == "play":
            bar.play()
        elif action == "close":
            bar.b_close.click()
        else:
            raise RuntimeError("action is play, pause, close or export")
        return self.status()
