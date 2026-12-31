"""Radiated emission by direction: the polar cuts of the report "Emission Pattern" and what the emission reports of this
folder say about the sources (the ports with the same Group in Edit Sources > Signals)."""
from __future__ import annotations

import json

import numpy as np

from ..solver import emission as EM
from . import theme

HORIZONTAL, FRONT, SIDE, ALL = "Horizontal", "Vertical at 0 deg", "Vertical at 90 deg", "All three"
CUTS = (ALL, HORIZONTAL, FRONT, SIDE)
SCALES = ("µV/m", "dBµV/m")
LIMIT_STYLE = json.dumps({"color": "#c0392b", "style": "Dashed"})


def sources(design) -> list[str]:
    """The names of the sources of a design that radiate on their own; [] with fewer than two."""
    from ..model import signals as SG
    s = SG.get(design)
    names = list(EM.groups(s, list(s["ports"])))
    return names if len(names) > 1 else []


def quantities(design, kind: str) -> list[str]:
    """The quantities of an emission report on top of the fixed ones: the level and, in the table, the share of every source."""
    names = sources(design)
    return [EM.group_quantity(n) for n in names] + ([EM.group_quantity(n, "Share") for n in names] if kind == "Emission Table" else [])


def cuts_of(report) -> list[str]:
    cut = report.props.get("cut", ALL)
    return list(CUTS[1:]) if cut == ALL else [cut if cut in CUTS else HORIZONTAL]


def cut_values(field: np.ndarray, cut: str) -> np.ndarray:
    """A cut through the field in every degree (theta, phi): over the azimuth, or from straight up through the azimuth of the
    cut, down and back up on the other side."""
    if cut == HORIZONTAL:
        return field[90]
    at = 90 if cut == SIDE else 0
    return np.r_[field[:, at], field[179::-1, at + 180]]


def cut_data(r: dict, at: float | None, cut: str) -> dict:
    """A cut as the data of a report: over the angle in degrees, the levels in dBµV/m. measured: angles and levels of the
    measurement, for the horizontal cut at fixed angles of the turntable."""
    f = at or EM.worst(r, 1)[0]["freq"]
    p = r["pattern"](f)
    db = lambda x: 20 * np.log10(np.maximum(x, 1e-15) * 1e6)  # noqa: E731
    out = {"Emission": db(cut_values(p["all"], cut)), "Limit": np.full(361, db(p["limit"]))}
    for n, x in p["parts"].items():
        out[EM.group_quantity(n)] = db(cut_values(x, cut))
    data = {"freq": np.arange(361.0), "xaxis": "Variable", "xlabel": "Azimuth [deg]" if cut == HORIZONTAL else "Angle from the top [deg]",
            "xunit": "deg", "emission": r, "antenna": out, "at": p["freq"], "R": p["R"], "measured": None}
    if cut == HORIZONTAL:
        a = r["over_azimuth"](p["freq"])
        out["EmissionFullTurn"] = a["EmissionFullTurn"]
        if a["measured"] is not None:
            data["measured"] = a["measured"], np.interp(a["measured"], a["Azimuth"], a["Emission"])
    else:
        out["EmissionFullTurn"] = np.full(361, np.nan)
    return data


def axis_name(R, theta: float, phi: float) -> str:
    """The model axis in a direction of the test site ('+X'); '' between the axes."""
    t, p = np.radians([theta, phi])
    u = np.asarray(R, float) @ [np.sin(t) * np.cos(p), np.sin(t) * np.sin(p), np.cos(t)]
    k = int(np.argmax(abs(u)))
    return ("+" if u[k] > 0 else "-") + "XYZ"[k] if abs(u[k]) > 0.999 else ""


def draw(tab) -> None:
    """Draw the cuts of an emission pattern report into its figure."""
    from matplotlib.ticker import MaxNLocator
    rep, fig = tab.report, tab.fig
    linear = rep.props.get("scale", SCALES[0]) == SCALES[0]
    fig.clear()
    LS = {"Solid": "-", "Dashed": "--", "Dotted": ":", "Dash-Dot": "-."}
    shown, top, limit, data = cuts_of(rep), 0.0, None, None
    axes = []
    for n, cut in enumerate(shown):
        data = tab.emission_cut(cut)
        ax = fig.add_subplot(1, len(shown), n + 1, projection="polar")
        axes.append(ax)
        flat = cut == HORIZONTAL
        ax.set_theta_zero_location("E" if flat else "N")
        ax.set_theta_direction(1 if flat else -1)
        for k, (tr, x, y) in enumerate(tab.cut_curves(cut)):
            stl = tab._style(tr)
            kw = {"color": stl["color"]} if stl.get("color") else {"color": theme.ink("black")} if tr == "Emission" else {"color": f"C{k}"}
            if tr == "Measured":
                ax.plot(np.radians(x), y, "o", ms=6, mfc=theme.ink("#c0392b"), mec=theme.paper("white"), zorder=5, label="Measured angles")
                for a in x:
                    ax.axvline(np.radians(a), color=theme.ink("#c0392b"), lw=0.7, ls=":")
            else:
                ax.plot(np.radians(x), y, LS.get(stl.get("style", "Solid"), "-"), label=tr, **kw,
                        linewidth=float(stl.get("width", 2.4 if tr == "Emission" else 1.4)))
            if tr == "Limit":
                limit = float(y[0])
            elif np.any(np.isfinite(y)):
                top = max(top, float(np.nanmax(y)))
        ticks = np.arange(0, 360, 45)
        names = [axis_name(data["R"], 90, t) if flat else axis_name(data["R"], t if t <= 180 else 360 - t, 0 if t <= 180 else 180) if cut == FRONT
                 else axis_name(data["R"], t if t <= 180 else 360 - t, 90 if t <= 180 else 270) for t in ticks]
        ax.set_thetagrids(ticks, [f"{t}°" + (f"\n{a}" if a else "") for t, a in zip(ticks, names)], fontsize=8)
        ax.tick_params(axis="y", labelsize=7)
        ax.set_rlabel_position(22.5)
        ax.grid(True, alpha=0.4)
        ax.set_title(cut if len(shown) > 1 else f"{rep.name}: {cut}, {data['at'] / 1e6:.6g} MHz, {rep_unit(rep)}", fontsize=10)
    # a limit far above the pattern would shrink it to a dot: it is named in the legend instead
    outside = limit is not None and top > 0 and linear and limit > 2.5 * top
    if limit is not None and not outside:
        top = max(top, limit)
    for ax in axes:
        ax.set_ylim(0 if linear else top - 40, (top * 1.05 or 1.0) if linear else top + 2)
        ax.yaxis.set_major_locator(MaxNLocator(4))
    fig.subplots_adjust(left=0.05, right=0.95, top=0.8 if len(shown) > 1 else 0.85, bottom=0.25, wspace=0.35)
    if len(shown) > 1:
        fig.suptitle(f"{rep.name}: {data['at'] / 1e6:.6g} MHz, {rep_unit(rep)}", fontsize=10)
    if rep.props.get("legend", "True") == "True" and axes:
        h, lab = axes[0].get_legend_handles_labels()
        if outside:
            lab = [f"Limit: {limit:.4g} µV/m, outside" if x == "Limit" else x for x in lab]
        fig.legend(h, lab, loc="lower center", ncols=min(len(h), 6), fontsize=8, frameon=False)
    tab.canvas.draw_idle()
    tab.info.setText(text(data, tab.setup_of_emission()))


def rep_unit(rep) -> str:
    return rep.props.get("scale", SCALES[0])


def text(data: dict, props: dict) -> str:
    a = data["antenna"]
    out = f"{data['at'] / 1e6:.6g} MHz, {props['Distance']}, {props['Site'].lower()}. Every direction seen from the board" + (
        ", with the reflection of the floor added in full below 1 GHz (upper bound). " if props["Site"] != "Free space" else ". ")
    out += f"Limit {10 ** (a['Limit'][0] / 20):.4g} µV/m ({a['Limit'][0]:.4g} dBµV/m). " if np.isfinite(a["Limit"][0]) else ""
    if data["emission"]["groups"]:
        out += "The parts add as waves, not as levels: they can also weaken each other."
    return out
