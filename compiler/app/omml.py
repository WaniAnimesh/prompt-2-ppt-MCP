"""Pure-Python LaTeX to OOXML Office Math (OMML) converter (ENH-05).

Produces editable native Office Math XML (``<a14:m><m:oMathPara><m:oMath>...</m:oMath></m:oMathPara></a14:m>``)
without any proprietary XSLT or external TeX runtime.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from xml.sax.saxutils import escape as xml_escape

OMML_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
A14_NS = "http://schemas.microsoft.com/office/drawing/2010/main"

# Symbol commands mapped directly to Unicode characters inside <m:r><m:t>
_SYMBOL_COMMANDS: dict[str, str] = {
    # Greek lowercase
    "alpha": "α",
    "beta": "β",
    "gamma": "γ",
    "delta": "δ",
    "epsilon": "ϵ",
    "varepsilon": "ε",
    "zeta": "ζ",
    "eta": "η",
    "theta": "θ",
    "vartheta": "ϑ",
    "iota": "ι",
    "kappa": "κ",
    "lambda": "λ",
    "mu": "μ",
    "nu": "ν",
    "xi": "ξ",
    "pi": "π",
    "varpi": "ϖ",
    "rho": "ρ",
    "varrho": "ϱ",
    "sigma": "σ",
    "varsigma": "ς",
    "tau": "τ",
    "upsilon": "υ",
    "phi": "ϕ",
    "varphi": "φ",
    "chi": "χ",
    "psi": "ψ",
    "omega": "ω",
    # Greek uppercase
    "Gamma": "Γ",
    "Delta": "Δ",
    "Theta": "Θ",
    "Lambda": "Λ",
    "Xi": "Ξ",
    "Pi": "Π",
    "Sigma": "Σ",
    "Upsilon": "Υ",
    "Phi": "Φ",
    "Psi": "Ψ",
    "Omega": "Ω",
    # Calculus / physics / operators / relations
    "nabla": "∇",
    "partial": "∂",
    "infty": "∞",
    "hbar": "ℏ",
    "ell": "ℓ",
    "cdot": "·",
    "times": "×",
    "div": "÷",
    "pm": "±",
    "mp": "∓",
    "circ": "°",
    "ast": "∗",
    "star": "⋆",
    "oplus": "⊕",
    "otimes": "⊗",
    "le": "≤",
    "leq": "≤",
    "ge": "≥",
    "geq": "≥",
    "ne": "≠",
    "neq": "≠",
    "approx": "≈",
    "equiv": "≡",
    "sim": "∼",
    "simeq": "≃",
    "cong": "≅",
    "propto": "∝",
    "to": "→",
    "rightarrow": "→",
    "leftarrow": "←",
    "leftrightarrow": "↔",
    "Rightarrow": "⇒",
    "Leftarrow": "⇐",
    "Leftrightarrow": "⇔",
    "mapsto": "↦",
    "mid": "|",
    "parallel": "∥",
    "perp": "⊥",
    "cup": "∪",
    "cap": "∩",
    "in": "∈",
    "notin": "∉",
    "subset": "⊂",
    "subseteq": "⊆",
    "supset": "⊃",
    "supseteq": "⊇",
    "emptyset": "∅",
    "forall": "∀",
    "exists": "∃",
    "neg": "¬",
    "land": "∧",
    "lor": "∨",
    "langle": "⟨",
    "rangle": "⟩",
    "lceil": "⌈",
    "rceil": "⌉",
    "lfloor": "⌊",
    "rfloor": "⌋",
    "dots": "…",
    "ldots": "…",
    "cdots": "⋯",
    "vdots": "⋮",
    "ddots": "⋱",
    "prime": "′",
    "degree": "°",
}

# N-ary operators mapped to <m:nary>
_NARY_OPERATORS: dict[str, str] = {
    "sum": "∑",
    "prod": "∏",
    "int": "∫",
    "iint": "∬",
    "iiint": "∭",
    "oint": "∮",
    "bigcup": "⋃",
    "bigcap": "⋂",
}

# Named upright functions
_FUNCTION_NAMES: frozenset[str] = frozenset(
    {
        "sin",
        "cos",
        "tan",
        "cot",
        "sec",
        "csc",
        "arcsin",
        "arccos",
        "arctan",
        "sinh",
        "cosh",
        "tanh",
        "exp",
        "log",
        "ln",
        "det",
        "dim",
        "ker",
        "hom",
        "deg",
        "gcd",
        "arg",
        "max",
        "min",
        "sup",
        "inf",
        "lim",
        "limsup",
        "liminf",
        "Pr",
    }
)

# Limit-style operators (subscripts rendered underneath via <m:limLow>)
_LIM_OPERATORS: frozenset[str] = frozenset({"lim", "max", "min", "sup", "inf", "limsup", "liminf"})

# Accent commands mapped to Unicode combining / accent character for <m:acc>
_ACCENTS: dict[str, str] = {
    "hat": "\u0302",
    "widehat": "\u0302",
    "bar": "\u0304",
    "overline": "\u0304",
    "vec": "\u20D7",
    "tilde": "\u0303",
    "widetilde": "\u0303",
    "dot": "\u0307",
    "ddot": "\u0308",
}

_SPACING_COMMANDS: dict[str, str] = {
    ",": "\u2009",
    ";": "\u2005",
    ":": "\u2005",
    "!": "",
    " ": " ",
    "quad": "\u2001",
    "qquad": "\u2001\u2001",
}

_MATHBB_MAP: dict[str, str] = {
    "C": "ℂ",
    "E": "𝔼",
    "H": "ℍ",
    "N": "ℕ",
    "P": "ℙ",
    "Q": "ℚ",
    "R": "ℝ",
    "Z": "ℤ",
}

_MATHCAL_MAP: dict[str, str] = {
    "A": "𝒜",
    "B": "ℬ",
    "C": "𝒞",
    "D": "𝒟",
    "E": "ℰ",
    "F": "ℱ",
    "G": "𝒢",
    "H": "ℋ",
    "I": "ℐ",
    "L": "ℒ",
    "M": "ℳ",
    "N": "𝒩",
    "O": "𝒪",
    "P": "𝒫",
    "R": "ℛ",
    "S": "𝒮",
    "X": "𝒳",
}

_MATRIX_ENVS: dict[str, tuple[str, str]] = {
    "matrix": ("", ""),
    "pmatrix": ("(", ")"),
    "bmatrix": ("[", "]"),
    "Bmatrix": ("{", "}"),
    "vmatrix": ("|", "|"),
    "Vmatrix": ("‖", "‖"),
}

_TOKEN_RE = re.compile(
    r"""
    (?P<cmd>\\[A-Za-z]+|\\.)
    |(?P<lbrace>\{)
    |(?P<rbrace>\})
    |(?P<lbrack>\[)
    |(?P<rbrack>\])
    |(?P<sup_>\^)
    |(?P<sub_>_)
    |(?P<amp>&)
    |(?P<ws>\s+)
    |(?P<other>.)
    """,
    re.VERBOSE,
)


@dataclass(frozen=True)
class OmmlConversionResult:
    """Result of converting a LaTeX math string to native OOXML Office Math."""

    latex: str
    omml_xml: str | None
    display_text: str
    unsupported_commands: list[str]
    is_native: bool


def _m_run(text: str, *, style: str = "i") -> str:
    """Build an <m:r> element with optional style ('p'=plain, 'b'=bold, 'i'=italic, 'bi'=bold-italic)."""
    if not text:
        return ""
    escaped = xml_escape(text)
    if style == "i":
        return f"<m:r><m:t>{escaped}</m:t></m:r>"
    return f'<m:r><m:rPr><m:sty m:val="{style}"/></m:rPr><m:t>{escaped}</m:t></m:r>'


def _m_delim(inner_xml: str, beg: str, end: str) -> str:
    beg_attr = f'<m:begChr m:val="{xml_escape(beg)}"/>' if beg else '<m:begChr m:val=""/>'
    end_attr = f'<m:endChr m:val="{xml_escape(end)}"/>' if end else '<m:endChr m:val=""/>'
    return f"<m:d><m:dPr>{beg_attr}{end_attr}</m:dPr><m:e>{inner_xml}</m:e></m:d>"


class _LatexToOmmlParser:
    def __init__(self, latex: str) -> None:
        cleaned = latex.strip()
        if cleaned.startswith("$$") and cleaned.endswith("$$"):
            cleaned = cleaned[2:-2].strip()
        elif cleaned.startswith("$") and cleaned.endswith("$"):
            cleaned = cleaned[1:-1].strip()
        self.tokens: list[tuple[str, str]] = [
            (m.lastgroup or "other", m.group(0)) for m in _TOKEN_RE.finditer(cleaned)
        ]
        self.pos = 0
        self.unsupported: list[str] = []
        self.plain_parts: list[str] = []

    def _record_unsupported(self, cmd: str) -> None:
        if cmd not in self.unsupported:
            self.unsupported.append(cmd)

    def _peek(self) -> tuple[str, str] | None:
        while self.pos < len(self.tokens) and self.tokens[self.pos][0] == "ws":
            self.pos += 1
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _next(self) -> tuple[str, str] | None:
        tok = self._peek()
        if tok is not None:
            self.pos += 1
        return tok

    def _peek_raw(self) -> tuple[str, str] | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def parse(self) -> str:
        return self._parse_sequence(stop_tokens=set())

    def _parse_sequence(self, stop_tokens: set[str], *, style: str = "i") -> str:
        chunks: list[str] = []
        while True:
            tok = self._peek()
            if tok is None:
                break
            kind, val = tok
            if val in stop_tokens:
                break
            if kind == "cmd" and val == r"\right" and r"\right" in stop_tokens:
                break
            if kind == "cmd" and val == r"\end" and r"\end" in stop_tokens:
                break
            if kind == "cmd" and val == r"\\" and r"\\" in stop_tokens:
                break
            chunks.append(self._parse_atom_with_scripts(style=style))
        return "".join(chunks)

    def _parse_group_or_atom(self, *, style: str = "i") -> str:
        tok = self._peek()
        if tok is None:
            return ""
        if tok[0] == "lbrace":
            self._next()
            inner = self._parse_sequence(stop_tokens={"}"}, style=style)
            nxt = self._peek()
            if nxt and nxt[0] == "rbrace":
                self._next()
            return inner
        return self._parse_atom(style=style)

    def _read_plain_group(self) -> str:
        """Read raw text inside a {...} group (used for \\begin{env}, \\text{...}, \\operatorname{...})."""
        tok = self._peek()
        if tok is None:
            return ""
        if tok[0] != "lbrace":
            _, val = self._next()  # type: ignore[misc]
            return val
        self._next()  # consume '{'
        depth = 1
        out: list[str] = []
        while self.pos < len(self.tokens) and depth > 0:
            kind, val = self.tokens[self.pos]
            self.pos += 1
            if kind == "lbrace":
                depth += 1
                out.append(val)
            elif kind == "rbrace":
                depth -= 1
                if depth > 0:
                    out.append(val)
            else:
                out.append(val)
        return "".join(out)

    def _read_optional_bracket(self) -> str | None:
        tok = self._peek()
        if tok is None or tok[0] != "lbrack":
            return None
        self._next()
        inner = self._parse_sequence(stop_tokens={"]"})
        nxt = self._peek()
        if nxt and nxt[0] == "rbrack":
            self._next()
        return inner

    def _parse_atom_with_scripts(self, *, style: str = "i") -> str:
        tok = self._peek()
        if tok is None:
            return ""

        # Check for n-ary operators (\sum, \int, \prod, etc.)
        if tok[0] == "cmd":
            cmd_name = tok[1][1:]
            if cmd_name in _NARY_OPERATORS:
                self._next()
                chr_sym = _NARY_OPERATORS[cmd_name]
                sub_xml, sup_xml = self._parse_sub_sup(style=style)
                sub_hide = "" if sub_xml else '<m:subHide m:val="1"/>'
                sup_hide = "" if sup_xml else '<m:supHide m:val="1"/>'
                return (
                    f"<m:nary><m:naryPr><m:chr m:val=\"{xml_escape(chr_sym)}\"/>"
                    f"{sub_hide}{sup_hide}</m:naryPr>"
                    f"<m:sub>{sub_xml}</m:sub><m:sup>{sup_xml}</m:sup><m:e/></m:nary>"
                )
            if cmd_name in _LIM_OPERATORS:
                self._next()
                base_xml = _m_run(cmd_name, style="p")
                sub_xml, sup_xml = self._parse_sub_sup(style=style)
                if sub_xml and not sup_xml:
                    return f"<m:limLow><m:e>{base_xml}</m:e><m:lim>{sub_xml}</m:lim></m:limLow>"
                if sub_xml and sup_xml:
                    return f"<m:sSubSup><m:e>{base_xml}</m:e><m:sub>{sub_xml}</m:sub><m:sup>{sup_xml}</m:sup></m:sSubSup>"
                if sup_xml:
                    return f"<m:sSup><m:e>{base_xml}</m:e><m:sup>{sup_xml}</m:sup></m:sSup>"
                return base_xml

        base = self._parse_atom(style=style)
        sub_xml, sup_xml = self._parse_sub_sup(style=style)
        if sub_xml and sup_xml:
            return f"<m:sSubSup><m:e>{base}</m:e><m:sub>{sub_xml}</m:sub><m:sup>{sup_xml}</m:sup></m:sSubSup>"
        if sub_xml:
            return f"<m:sSub><m:e>{base}</m:e><m:sub>{sub_xml}</m:sub></m:sSub>"
        if sup_xml:
            return f"<m:sSup><m:e>{base}</m:e><m:sup>{sup_xml}</m:sup></m:sSup>"
        return base

    def _parse_sub_sup(self, *, style: str = "i") -> tuple[str, str]:
        sub_xml = ""
        sup_xml = ""
        while True:
            tok = self._peek()
            if tok is None:
                break
            if tok[0] == "sub_" and not sub_xml:
                self._next()
                sub_xml = self._parse_group_or_atom(style=style)
            elif tok[0] == "sup_" and not sup_xml:
                self._next()
                sup_xml = self._parse_group_or_atom(style=style)
            else:
                break
        return sub_xml, sup_xml

    def _read_delimiter_char(self) -> str:
        tok = self._next()
        if tok is None:
            return ""
        kind, val = tok
        if val == ".":
            return ""
        if kind == "cmd":
            name = val[1:]
            if name in {"{", "}"}:
                return name
            if name == "|":
                return "‖"
            if name in _SYMBOL_COMMANDS:
                return _SYMBOL_COMMANDS[name]
            self._record_unsupported(val)
            return ""
        return val

    def _parse_atom(self, *, style: str = "i") -> str:
        tok = self._next()
        if tok is None:
            return ""
        kind, val = tok

        if kind == "lbrace":
            inner = self._parse_sequence(stop_tokens={"}"}, style=style)
            nxt = self._peek()
            if nxt and nxt[0] == "rbrace":
                self._next()
            return inner

        if kind == "cmd":
            cmd_name = val[1:]

            # Escaped single-character commands
            if cmd_name in _SPACING_COMMANDS:
                sp = _SPACING_COMMANDS[cmd_name]
                return _m_run(sp, style="p") if sp else ""
            if cmd_name in {"{", "}", "%", "#", "&", "$", "_"}:
                return _m_run(cmd_name, style="p")
            if cmd_name == "|":
                return _m_run("‖", style="p")

            # Fractions and binomials
            if cmd_name in {"frac", "dfrac", "tfrac"}:
                num = self._parse_group_or_atom(style=style)
                den = self._parse_group_or_atom(style=style)
                return f"<m:f><m:num>{num}</m:num><m:den>{den}</m:den></m:f>"
            if cmd_name == "binom":
                num = self._parse_group_or_atom(style=style)
                den = self._parse_group_or_atom(style=style)
                frac = f'<m:f><m:fPr><m:type m:val="noBar"/></m:fPr><m:num>{num}</m:num><m:den>{den}</m:den></m:f>'
                return _m_delim(frac, "(", ")")

            # Radicals
            if cmd_name == "sqrt":
                deg = self._read_optional_bracket()
                body = self._parse_group_or_atom(style=style)
                if deg is not None:
                    return f"<m:rad><m:deg>{deg}</m:deg><m:e>{body}</m:e></m:rad>"
                return f'<m:rad><m:radPr><m:degHide m:val="1"/></m:radPr><m:deg/><m:e>{body}</m:e></m:rad>'

            # Delimiters (\left ... \right)
            if cmd_name == "left":
                beg = self._read_delimiter_char()
                inner = self._parse_sequence(stop_tokens={r"\right"}, style=style)
                nxt = self._peek()
                end = ""
                if nxt and nxt[0] == "cmd" and nxt[1] == r"\right":
                    self._next()
                    end = self._read_delimiter_char()
                return _m_delim(inner, beg, end)

            # Accents (\hat, \bar, \vec, \tilde, \dot, \ddot)
            if cmd_name in _ACCENTS:
                accent_chr = _ACCENTS[cmd_name]
                body = self._parse_group_or_atom(style=style)
                return f'<m:acc><m:accPr><m:chr m:val="{xml_escape(accent_chr)}"/></m:accPr><m:e>{body}</m:e></m:acc>'

            # Styled text / fonts
            if cmd_name in {"mathbf", "boldsymbol", "bm"}:
                return self._parse_group_or_atom(style="b")
            if cmd_name in {"mathrm", "operatorname"}:
                return self._parse_group_or_atom(style="p")
            if cmd_name == "text":
                raw_text = self._read_plain_group()
                return _m_run(raw_text, style="p")
            if cmd_name == "mathbb":
                raw_text = self._read_plain_group().strip()
                mapped = "".join(_MATHBB_MAP.get(ch, ch) for ch in raw_text)
                return _m_run(mapped, style="p")
            if cmd_name == "mathcal":
                raw_text = self._read_plain_group().strip()
                mapped = "".join(_MATHCAL_MAP.get(ch, ch) for ch in raw_text)
                return _m_run(mapped, style="p")

            # Extensible right arrow (\xrightarrow[below]{above})
            if cmd_name == "xrightarrow":
                _ = self._read_optional_bracket()
                above = self._parse_group_or_atom(style="p")
                return f'<m:limUpp><m:e>{_m_run("→", style="p")}</m:e><m:lim>{above}</m:lim></m:limUpp>'

            # Environments (\begin{bmatrix} ... \end{bmatrix})
            if cmd_name == "begin":
                env_name = self._read_plain_group().strip()
                if env_name not in _MATRIX_ENVS:
                    self._record_unsupported(f"\\begin{{{env_name}}}")
                    # Consume until matching \end{env_name} so we can report any other unsupported cmds
                    while self.pos < len(self.tokens):
                        k, v = self.tokens[self.pos]
                        self.pos += 1
                        if k == "cmd" and v == r"\end":
                            _ = self._read_plain_group()
                            break
                    return ""
                return self._parse_matrix(env_name, style=style)

            # Named functions
            if cmd_name in _FUNCTION_NAMES:
                return _m_run(cmd_name, style="p")

            # Direct Unicode math symbols
            if cmd_name in _SYMBOL_COMMANDS:
                sym = _SYMBOL_COMMANDS[cmd_name]
                run_style = "b" if style == "b" else "p"
                return _m_run(sym, style=run_style)

            # Unknown LaTeX command -> record as unsupported!
            self._record_unsupported(val)
            return ""

        # Plain characters (digits, operators, punctuation upright; letters italic unless style overrides)
        if val.isdigit() or val in "+-=(),.;:!?/|<>[ ]'":
            run_style = "b" if style == "b" else "p"
            return _m_run(val, style=run_style)
        return _m_run(val, style=style)

    def _parse_matrix(self, env_name: str, *, style: str = "i") -> str:
        beg, end = _MATRIX_ENVS[env_name]
        rows_xml: list[str] = []
        current_cells: list[str] = []
        while True:
            cell = self._parse_sequence(stop_tokens={"&", r"\\", r"\end"}, style=style)
            current_cells.append(f"<m:e>{cell}</m:e>")
            tok = self._peek()
            if tok is None:
                break
            if tok[0] == "amp":
                self._next()
                continue
            if tok[0] == "cmd" and tok[1] == r"\\":
                self._next()
                rows_xml.append(f"<m:mr>{''.join(current_cells)}</m:mr>")
                current_cells = []
                continue
            if tok[0] == "cmd" and tok[1] == r"\end":
                self._next()
                _ = self._read_plain_group()
                break
            break
        if current_cells:
            rows_xml.append(f"<m:mr>{''.join(current_cells)}</m:mr>")
        matrix_xml = f"<m:m>{''.join(rows_xml)}</m:m>"
        if beg or end:
            return _m_delim(matrix_xml, beg, end)
        return matrix_xml


def latex_to_omml(latex: str) -> OmmlConversionResult:
    """Convert a LaTeX math expression to native OOXML Office Math (OMML).

    When unsupported commands or environments are encountered, ``is_native`` is ``False``,
    ``omml_xml`` is ``None``, and ``unsupported_commands`` lists every unsupported command.
    """
    raw = (latex or "").strip()
    if not raw:
        return OmmlConversionResult(latex="", omml_xml=None, display_text="", unsupported_commands=[], is_native=False)

    parser = _LatexToOmmlParser(raw)
    body_xml = parser.parse()
    if parser.unsupported or not body_xml:
        return OmmlConversionResult(
            latex=raw,
            omml_xml=None,
            display_text=raw,
            unsupported_commands=parser.unsupported,
            is_native=False,
        )
    omml_xml = (
        f'<m:oMathPara xmlns:m="{OMML_NS}">'
        f"<m:oMath>{body_xml}</m:oMath>"
        f"</m:oMathPara>"
    )
    # Extract readable display text from <m:t> nodes for SVG/alt fallback previews
    display_text = "".join(re.findall(r"<m:t>(.*?)</m:t>", body_xml))
    return OmmlConversionResult(
        latex=raw,
        omml_xml=omml_xml,
        display_text=display_text,
        unsupported_commands=[],
        is_native=True,
    )


def find_unsupported_omml_commands(latex: str) -> list[str]:
    """Return unsupported LaTeX commands that cannot be converted to native OMML."""
    return latex_to_omml(latex).unsupported_commands


def omml_paragraph_xml(omml_xml: str) -> str:
    """Wrap an <m:oMathPara> string in <a14:m> for insertion into a PowerPoint <a:p>."""
    return f'<a14:m xmlns:a14="{A14_NS}">{omml_xml}</a14:m>'


__all__ = [
    "A14_NS",
    "OMML_NS",
    "OmmlConversionResult",
    "find_unsupported_omml_commands",
    "latex_to_omml",
    "omml_paragraph_xml",
]
