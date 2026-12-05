"""Check the paper against the team's writing rules.

python -m src.eval.check_paper paper/main.tex

Rules checked on the text a reader sees (comments, LaTeX commands, math, and TODO placeholders removed):
  1. No colon anywhere, including the title, captions, and the generated tables the paper includes.
  2. Plain words: flags words from a list of uncommon or inflated words, and very long words for a second look.
  3. At most three commas in one sentence (sentences of more than 35 words are listed as a warning).
  4. Every figure and table has a caption and a label, and is cited with ref in the text outside comments.
Also lists citation keys missing from the bib file and the TODO placeholders that remain. Exit code 1 means a rule
(1, 3 or 4) or a citation check failed.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

MAX_COMMAS = 3
LONG_SENTENCE = 35
HARD_WORDS = {
    "utilize", "utilizes", "utilized", "utilizing", "utilise", "leverage", "leverages", "leveraged", "leveraging",
    "facilitate", "facilitates", "elucidate", "paradigm", "salient", "furthermore", "moreover", "nonetheless",
    "notwithstanding", "thereby", "wherein", "whereby", "hitherto", "aforementioned", "myriad", "plethora", "nuanced",
    "holistic", "delve", "delves", "underscore", "underscores", "intricate", "pivotal", "commence", "endeavor",
    "endeavour", "ascertain", "albeit", "heretofore", "henceforth", "efficacy", "efficacious", "ameliorate",
    "exacerbate", "exacerbates", "substantiate", "corroborate", "corroborates", "juxtapose", "ubiquitous",
    "multifaceted", "meticulous", "meticulously", "seamlessly", "crucially", "notably", "inasmuch", "insofar", "viz",
    "ergo", "posit", "posits", "instantiate", "instantiation", "operationalize", "operationalizes", "elicit",
    "elicits", "garner", "garners", "commensurate", "concomitant", "salience", "aforesaid", "thusly",
}
LONG_WORD = 15
LONG_OK = {"reproducibility", "acknowledgements", "acknowledgments", "conversationally", "disaggregation"}
ABBREVIATIONS = ["e.g.", "i.e.", "et al.", "vs.", "Fig.", "Figs.", "Eq.", "cf.", "approx."]
# Commands whose arguments are not prose: number of optional [..] groups is free, value = brace groups to drop.
DROP = {"label": 1, "ref": 1, "eqref": 1, "cite": 1, "citep": 1, "citet": 1, "citealp": 1, "citeauthor": 1,
        "input": 1, "include": 1, "includegraphics": 1, "fittable": 1, "fitmax": 1, "url": 1, "bibliography": 1,
        "bibliographystyle": 1, "vspace": 1, "hspace": 1, "todo": 1, "IfFileExists": 1, "parbox": 1,
        "resizebox": 2, "multicolumn": 2, "cmidrule": 1, "begin": 1, "end": 1, "textwidth": 0, "linewidth": 0,
        "columnwidth": 0, "label*": 1}


def _blank(chars: list[str], start: int, end: int):
    for i in range(start, end):
        if chars[i] != "\n":
            chars[i] = " "


def _group(text: str, i: int, open_: str, close: str) -> int:
    """End index (exclusive) of the balanced group starting at text[i] == open_, or i if there is none."""
    if i >= len(text) or text[i] != open_:
        return i
    depth = 0
    for j in range(i, len(text)):
        if text[j] == "\\":
            continue
        if text[j] == open_ and (j == 0 or text[j - 1] != "\\"):
            depth += 1
        elif text[j] == close and (j == 0 or text[j - 1] != "\\"):
            depth -= 1
            if depth == 0:
                return j + 1
    return len(text)


def _skip_space(text: str, i: int) -> int:
    while i < len(text) and text[i] in " \t":
        i += 1
    return i


def strip_comments(tex: str) -> str:
    return "\n".join(re.sub(r"(?<!\\)%.*", lambda m: " " * len(m.group()), line) for line in tex.split("\n"))


def visible_text(tex: str) -> tuple[str, int]:
    """Text a reader sees, same length as tex (removed parts become spaces), and the number of TODO placeholders."""
    tex = strip_comments(tex)
    # A sentence may start with a macro, so keep a capitalized word in its place (same length, for line numbers).
    tex = re.sub(r"\\ours(?![A-Za-z])", "LADL ", tex)
    tex = re.sub(r"\\citet\{[^}]*\}", lambda m: "Ref" + " " * (len(m.group()) - 3), tex)
    chars = list(tex)
    # keep only the title and the document body
    body = tex.find("\\begin{document}")
    title = tex.find("\\title{")
    keep = []
    if title >= 0:
        keep.append((title, _group(tex, title + len("\\title"), "{", "}")))
    if body >= 0:
        keep.append((body, len(tex)))
    mask = [False] * len(tex)
    for a, b in keep:
        for i in range(a, b):
            mask[i] = True
    for i, k in enumerate(mask):
        if not k and chars[i] != "\n":
            chars[i] = " "
    todos = 0
    for m in re.finditer(r"(?<!\\)\$[^$]*(?<!\\)\$", tex):  # inline math
        _blank(chars, m.start(), m.end())
    i = 0
    while i < len(tex):
        m = re.compile(r"\\([A-Za-z]+\*?)").match(tex, i)
        if not m or chars[i] == " ":
            i += 1
            continue
        name, end = m.group(1), m.end()
        if name == "todo":
            todos += 1
        if name in DROP:
            n, j = DROP[name], end
            j = _skip_space(tex, j)
            if name == "cmidrule":
                j = _group(tex, j, "(", ")")
            while True:  # optional arguments
                k = _group(tex, _skip_space(tex, j), "[", "]")
                if k == _skip_space(tex, j):
                    break
                j = k
            for _ in range(n):
                j2 = _group(tex, _skip_space(tex, j), "{", "}")
                if j2 == _skip_space(tex, j):
                    break
                j = j2
            if name == "begin" and re.match(r"\{(tabular|tabularx)\}", tex[end:end + 12]):
                j = _group(tex, _skip_space(tex, j), "{", "}")  # column spec
            if name == "begin":
                k = _group(tex, _skip_space(tex, j), "[", "]")  # float placement after the environment name
                j = k if k != _skip_space(tex, j) else j
            _blank(chars, i, j)
            i = j
        else:
            _blank(chars, i, end)
            i = end
    out = "".join(chars)
    out = re.sub(r"\\\\|\\[,;! ]|[{}&~]", lambda m: " " * len(m.group()), out)
    out = out.replace("\\%", " %").replace("\\_", " _").replace("\\&", " &")
    return out, todos


def line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def sentences(text: str) -> list[tuple[int, str]]:
    protected = text
    for abbr in ABBREVIATIONS:
        protected = protected.replace(abbr, abbr.replace(".", "\x00"))
    out, start = [], 0
    for m in re.finditer(r"[.!?](?=\s+[A-Z(`\"'])|\n\s*\n", protected):
        chunk = protected[start:m.end()]
        if chunk.strip():
            lead = len(chunk) - len(chunk.lstrip())
            out.append((start + lead, " ".join(chunk.split()).replace("\x00", ".")))
        start = m.end()
    tail = protected[start:]
    if tail.strip():
        out.append((start + len(tail) - len(tail.lstrip()), " ".join(tail.split()).replace("\x00", ".")))
    return out


def floats(tex: str) -> list[dict]:
    body = strip_comments(tex)
    out = []
    for m in re.finditer(r"\\begin\{(figure\*?|table\*?)\}(.*?)\\end\{\1\}", body, flags=re.S):
        labels = re.findall(r"\\label\{([^}]*)\}", m.group(2))
        label = labels[0] if labels else None
        outside = body[:m.start()] + body[m.end():]
        cited = bool(label) and re.search(r"\\(?:ref|autoref|cref)\{" + re.escape(label) + r"\}", outside) is not None
        out.append(dict(kind=m.group(1), line=line_of(body, m.start()), label=label,
                        caption="\\caption" in m.group(2), cited=cited))
    return out


def included_tables(tex: str, root: Path) -> list[Path]:
    body = strip_comments(tex)
    body = body[max(0, body.find("\\begin{document}")):]
    names = re.findall(r"\\(?:fittable|fitmax)\{([^}]*)\}", body) + re.findall(r"\\input\{tables/([^}]*)\}", body)
    return [root / "tables" / (n if n.endswith(".tex") else f"{n}.tex") for n in names]


def bib_keys(path: Path) -> set[str]:
    return set(re.findall(r"@\w+\{([^,\s]+),", path.read_text())) if path.exists() else set()


def check(path: Path) -> tuple[list[str], list[str], int]:
    """Returns (errors, warnings, todo count) as printable lines."""
    tex = path.read_text()
    text, todos = visible_text(tex)
    errors, warnings = [], []
    for m in re.finditer(r"[:：]", text):
        snippet = " ".join(text[max(0, m.start() - 40):m.end() + 40].split())
        errors.append(f"rule 1, colon, line {line_of(text, m.start())}: ...{snippet}...")
    for table in included_tables(tex, path.parent):
        if not table.exists():
            errors.append(f"table file missing: {table}")
            continue
        raw = re.sub(r"(?<!\\)\$[^$]*\$", "", strip_comments(table.read_text()))
        for n, line in enumerate(raw.split("\n"), 1):
            if ":" in line or "：" in line:
                errors.append(f"rule 1, colon in {table.name} line {n}: {line.strip()[:80]}")
    prose = list(text)  # table cells are not sentences
    for m in re.finditer(r"\\begin\{tabular\}.*?\\end\{tabular\}", tex, flags=re.S):
        _blank(prose, m.start(), m.end())
    for pos, s in sentences("".join(prose)):
        words = re.findall(r"[A-Za-z][A-Za-z'-]*", s)
        commas = len(re.findall(r",(?!\d)|(?<!\d),", s))  # 2,000 is a number, not a comma
        if commas > MAX_COMMAS:
            errors.append(f"rule 3, {commas} commas, line {line_of(text, pos)}: {s[:110]}")
        elif len(words) > LONG_SENTENCE:
            warnings.append(f"long sentence ({len(words)} words), line {line_of(text, pos)}: {s[:110]}")
    for m in re.finditer(r"[A-Za-z]+", text):
        w = m.group().lower()
        if w in HARD_WORDS:
            warnings.append(f"rule 2, uncommon word '{m.group()}', line {line_of(text, m.start())}")
        elif len(w) >= LONG_WORD and w not in LONG_OK:
            warnings.append(f"rule 2, long word '{m.group()}', line {line_of(text, m.start())} (plain alternative?)")
    for f in floats(tex):
        name = f["label"] or f"{f['kind']} at line {f['line']}"
        if not f["caption"]:
            errors.append(f"rule 4, {name} has no caption")
        if not f["label"]:
            errors.append(f"rule 4, {f['kind']} at line {f['line']} has no label")
        elif not f["cited"]:
            errors.append(f"rule 4, {name} is not cited with ref outside comments")
    keys = bib_keys(path.parent / "references.bib")
    for group in re.findall(r"\\cite[a-z]*\{([^}]*)\}", strip_comments(tex)):
        for key in (k.strip() for k in group.split(",")):
            if key not in keys:
                errors.append(f"citation key '{key}' is not in references.bib")
    return errors, warnings, todos


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tex", nargs="?", default="paper/main.tex")
    ap.add_argument("--quiet-warnings", action="store_true")
    a = ap.parse_args()
    errors, warnings, todos = check(Path(a.tex))
    print(f"{len(errors)} rule problems, {len(warnings)} warnings, {todos} TODO placeholders left")
    for e in errors:
        print("  ERROR  " + e)
    if not a.quiet_warnings:
        for w in warnings:
            print("  WARN   " + w)
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
