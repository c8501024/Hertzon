"""Figures for papers: templates and "PDF + LaTeX", shared by the exports of the 3D view and of the reports.

Widths: an IEEE column is 3.5 in (88.9 mm) wide, a figure across both columns 7.16 in (181.9 mm). IEEE asks for
lettering of about 9 to 10 pt at the printed size, more than 300 dpi for colour pictures and 600 dpi for line art,
and a figure of at most 8.8 in height (IEEE Author Center).

"PDF + LaTeX" is a PDF without lettering and a .pdf_tex file that puts the lettering over it, so that it appears in
the font of the paper:

    \\usepackage{graphicx,xcolor}
    ...
    \\begin{figure}
      \\centering
      \\input{model.pdf_tex}
      \\caption{...}
    \\end{figure}

An optional \\def\\svgwidth{0.8\\columnwidth} before \\input changes the width; the lettering keeps its size.
"""
from __future__ import annotations
import re
from dataclasses import dataclass
from pathlib import Path

MM_PER_INCH = 25.4
TEX_POINTS = 72.27          # TeX points per inch


@dataclass(frozen=True)
class ExportPreset:
    name: str
    width_in: float             # printed width
    font_pt: float = 9.0        # size of the lettering at the printed width
    dpi: int = 600              # of pictures (PNG, and pictures inside a PDF, SVG or EPS)
    background: str = "white"

    @property
    def width_mm(self) -> float:
        return self.width_in * MM_PER_INCH


PRESETS = {p.name: p for p in (ExportPreset("IEEE_TAP_SingleColumn", 3.5),
                               ExportPreset("IEEE_TAP_DoubleColumn", 7.16))}


@dataclass
class TexLabel:
    """Lettering at (x, y), both as fractions of the figure from its lower left corner."""
    x: float
    y: float
    text: str
    size_pt: float = 9.0
    color: tuple = (0.0, 0.0, 0.0)
    align: str = "c"            # the point of the text at (x, y): l, r, t, b and pairs of them; c is the centre
    angle: float = 0.0          # degrees
    bold: bool = False
    italic: bool = False


_TEX = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "$": r"\$", "&": r"\&", "#": r"\#", "%": r"\%",
        "_": r"\_", "^": r"\textasciicircum{}", "~": r"\textasciitilde{}", "<": r"\textless{}",
        ">": r"\textgreater{}", "|": r"\textbar{}", "µ": r"\ensuremath{\mu}", "μ": r"\ensuremath{\mu}",
        "Ω": r"\ensuremath{\Omega}", "°": r"\ensuremath{^\circ}", "−": r"\ensuremath{-}", "·": r"\ensuremath{\cdot}",
        "×": r"\ensuremath{\times}", "²": r"\ensuremath{^2}", "³": r"\ensuremath{^3}", "∞": r"\ensuremath{\infty}",
        "–": "--", "—": "---", "\n": " "}
_GREEK = {"α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "varepsilon", "η": "eta", "θ": "theta",
          "λ": "lambda", "π": "pi", "ρ": "rho", "σ": "sigma", "τ": "tau", "φ": "varphi", "ϕ": "phi", "ψ": "psi",
          "ω": "omega", "Γ": "Gamma", "Δ": "Delta", "Θ": "Theta", "Λ": "Lambda", "Σ": "Sigma", "Φ": "Phi", "Ψ": "Psi"}
_TEX |= {c: rf"\ensuremath{{\{name}}}" for c, name in _GREEK.items()}


def _tex_math(formula: str) -> str:
    """The inside of $...$ for LaTeX: matplotlib's own \\mathdefault (log axes) and the letters outside ASCII."""
    formula = formula.replace(r"\mathdefault", r"\mathrm")
    formula = re.sub(r"(?<!\\)([%#])", r"\\\1", formula)
    return "".join(c if c.isascii() and c != "\n" else _TEX.get(c, c) for c in formula)


def tex_escape(text: str) -> str:
    """Text as LaTeX shows it: names with _, % or # and the units and Greek letters of Hertzon. A formula between
    dollar signs, such as $S_{11}$, stays a formula, as matplotlib draws it in a plot."""
    dollars = text.count("$") - text.count(r"\$")
    parts = re.split(r"(?<!\\)\$", text) if dollars and dollars % 2 == 0 else [text]
    return "".join(f"${_tex_math(part)}$" if k % 2 else "".join(_TEX.get(c, c) for c in part.replace(r"\$", "$"))
                   for k, part in enumerate(parts))


def tex_path(pdf_path: str) -> str:
    """The .pdf_tex file next to a PDF."""
    return str(Path(pdf_path).with_suffix(".pdf_tex"))


def write_pdf_tex(pdf_path: str, width_in: float, height_in: float, labels: list) -> str:
    """The .pdf_tex file for the PDF without lettering at pdf_path. No LaTeX installation is needed for this."""
    pdf = Path(pdf_path)
    out = [f"% Lettering of {pdf.name}, written by Hertzon. In the paper: \\input{{{pdf.stem}.pdf_tex}}",
           "% Needs \\usepackage{graphicx,xcolor}. For another width: \\def\\svgwidth{0.8\\columnwidth} before \\input.",
           "% If both files are in a folder of their own: \\graphicspath{{folder/}} finds the PDF.",
           r"\begingroup%",
           r"\makeatletter%",
           r"\ifx\svgwidth\undefined%",
           rf"  \setlength{{\unitlength}}{{{width_in * TEX_POINTS:.4f}pt}}%",
           r"  \ifdim\unitlength>\linewidth\setlength{\unitlength}{\linewidth}\fi%",
           r"\else%",
           r"  \setlength{\unitlength}{\svgwidth}%",
           r"\fi%",
           r"\global\let\svgwidth\undefined%",
           r"\makeatother%",
           rf"\begin{{picture}}(1,{height_in / width_in:.6f})%",
           rf"  \put(0,0){{\includegraphics[width=\unitlength]{{\detokenize{{{pdf.name}}}}}}}%"]
    for t in labels:
        style = rf"\fontsize{{{t.size_pt:.2f}}}{{{1.2 * t.size_pt:.2f}}}\selectfont"
        style += r"\bfseries" * t.bold + r"\itshape" * t.italic
        r, g, b = (min(1.0, max(0.0, c)) for c in t.color)
        body = rf"\color[rgb]{{{r:.3f},{g:.3f},{b:.3f}}}{style} {tex_escape(t.text)}"
        align = "" if t.align == "c" else f"[{t.align}]"
        box = rf"\makebox(0,0){align}{{{body}}}"
        if t.angle:
            box = rf"\rotatebox{{{t.angle:g}}}{{{box}}}"
        out.append(rf"  \put({t.x:.6f},{t.y * height_in / width_in:.6f}){{{box}}}%")
    out += [r"\end{picture}%", r"\endgroup%", ""]
    path = tex_path(pdf_path)
    Path(path).write_text("\n".join(out), encoding="utf-8")
    return path
