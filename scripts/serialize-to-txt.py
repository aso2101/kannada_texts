#!/usr/bin/env python3
"""Serialize the TEI authority files in tei/ to plain text files in txt/.

Usage:
    python3 serialize-to-txt.py              # convert every tei/**/*.xml
    python3 serialize-to-txt.py FILE.xml ... # convert only the given files

Conventions of the output:
  * each verse line (<l>) is on its own line; after the last line of a verse
    comes a reference label, "// Abbr.chapter.verse [meter]", where
    Abbr is the @n of the root <TEI>, chapter is built from the @n of the
    enclosing <div>s (if any), verse from lg/@n, and the meter from lg/@met.
    Parts that are missing are simply left out.
  * <choice> is rendered with its <reg> (else <corr>, <abbr>, first child);
  * <app> is rendered with its <lem>; <rdg> is dropped;
  * <note> (and the header, comments, <sic>, <orig>, <expan>) are omitted;
  * <lb/> starts a new line (with a trailing hyphen if break="no"), <pb/>
    becomes "[p. N]" on its own line.

Files that are not well-formed XML are reported and skipped; the exit status
is 1 if any file failed.
"""
import re
import sys
from pathlib import Path

from lxml import etree

TEI = "http://www.tei-c.org/ns/1.0"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"

ROOT = Path(__file__).resolve().parent.parent
TEI_DIR = ROOT / "tei"
TXT_DIR = ROOT / "txt"

# Elements whose content is never output.
OMIT = {"teiHeader", "note", "rdg", "sic", "orig", "expan", "fw", "witDetail",
        "back", "front"}
# Elements that merely contain other block-level elements.
STRUCTURAL = {"TEI", "text", "group", "body", "div", "lg", "list"}
# Preference order for the child of <choice> that is displayed.
CHOICE_PREF = ("reg", "corr", "abbr", "lem")

SEPARATOR = "-" * 69


def local(el):
    """Local name of an element ('' for comments, PIs, entities)."""
    if not isinstance(el.tag, str):
        return ""
    return etree.QName(el).localname


def ancestors(el, name):
    """Ancestors named `name`, outermost first."""
    return [a for a in reversed(list(el.iterancestors())) if local(a) == name]


class Serializer:
    def __init__(self, tree):
        self.root = tree.getroot()
        self.abbrev = self.root.get("n") or ""
        self.out = []  # list of output lines

    # ---- references ---------------------------------------------------
    def label(self, el, own_n=None):
        """Build 'Abbr.chapter.verse' for a verse/sūtra element."""
        parts = [d.get("n") for d in ancestors(el, "div") if d.get("n")]
        if own_n:
            parts.append(own_n)
        return ".".join([p for p in [self.abbrev] + parts if p])

    # ---- inline content -----------------------------------------------
    def inline(self, el):
        """Return the running text of `el`, including its tail-less children.

        Whitespace is preserved here and collapsed by the caller, because
        spaces at element boundaries can be significant ("ga<app>..</app>").
        """
        buf = [el.text or ""]
        for child in el:
            buf.append(self.inline_child(child))
            buf.append(child.tail or "")
        return "".join(buf)

    def inline_child(self, el):
        name = local(el)
        if name == "" or name in OMIT:  # comments, PIs, omitted elements
            return ""
        if name == "choice":
            return self.choice(el)
        if name == "app":
            lem = el.find(f"{{{TEI}}}lem")
            return self.inline(lem) if lem is not None else ""
        if name == "lb":
            if el.get("break") == "no":
                return "\x01\n"  # hyphen added in text_lines unless already present
            return "\n"
        if name == "pb":
            return f"\n[p. {el.get('n', '')}]\n"
        if name in ("add", "supplied"):
            return "[" + self.inline(el) + "]"
        if name == "gap":
            return "[…]"
        if name == "q":
            return "“" + self.inline(el) + "”"
        if name == "ref":
            return "(- " + self.inline(el) + ")"
        if name == "label":
            return "[" + self.inline(el) + "]"
        if name == "item":
            return "\n - " + self.inline(el) + "\n"
        if name in ("l", "p", "head", "ab", "trailer", "lg", "div", "list"):
            # block element met inside inline content: put it on its own line
            return "\n" + self.inline(el) + "\n"
        return self.inline(el)

    def choice(self, el):
        for pref in CHOICE_PREF:
            hit = el.find(f"{{{TEI}}}{pref}")
            if hit is not None:
                return self.inline(hit)
        for child in el:
            if local(child) and local(child) not in OMIT:
                return self.inline(child)
        return ""

    def text_lines(self, el):
        """Inline text of `el` as a list of cleaned lines."""
        raw = self.inline(el)
        lines = []
        for line in raw.split("\n"):
            hyphen = line.endswith("\x01")  # marker from lb[@break=no]
            line = re.sub(r"\s+", " ", line.replace("\x01", "")).strip()
            if hyphen and line and not line.endswith("-"):
                line += "-"
            if line:
                lines.append(line)
        return lines

    # ---- output helpers -----------------------------------------------
    def emit(self, *lines):
        self.out.extend(lines)

    def blank(self):
        if self.out and self.out[-1] != "":
            self.out.append("")

    # ---- block structure ----------------------------------------------
    def block(self, el):
        name = local(el)
        if name == "" or name in OMIT:
            return
        handler = getattr(self, "do_" + name, None)
        if handler:
            handler(el)
        elif name in STRUCTURAL:
            self.children(el)
        else:
            self.paragraph(el)

    def children(self, el):
        if el.text and el.text.strip():
            self.emit(re.sub(r"\s+", " ", el.text).strip())
        for child in el:
            self.block(child)

    def paragraph(self, el):
        lines = self.text_lines(el)
        if lines:
            self.emit(*lines)
            self.blank()

    def do_TEI(self, el):
        self.children(el)

    def do_text(self, el):
        n = el.get("n")
        multiple = len(ancestors(el, "group")) > 0
        if multiple and n:
            self.blank()
            self.emit(f"=== {self.abbrev}.{n} ===")
            self.blank()
        self.children(el)
        self.blank()

    def do_div(self, el):
        self.children(el)
        self.blank()
        if local(el.getparent()) == "body" and el.getnext() is not None \
                and local(el.getnext()) == "div":
            self.emit(SEPARATOR)
            self.blank()

    def do_head(self, el):
        if el.get("type") == "toc":
            return
        lines = self.text_lines(el)
        if not lines:
            return
        n = el.getparent().get("n") if local(el.getparent()) == "div" \
            and el.getparent().get("type") == "section" else None
        text = " ".join(lines)
        self.emit(f"[{n + '. ' if n else ''}{text}]")
        self.blank()

    def do_pb(self, el):
        self.blank()
        self.emit(f"[p. {el.get('n', '')}]")

    def do_lg(self, el):
        if el.get("type") == "sūtra":
            n = ([d.get("n") for d in ancestors(el, "div") if d.get("n")] or [""])[-1]
            self.emit(f"SŪTRAṀ {n}".rstrip())
        # a verse: the <l> children, plus whatever else sits inside the <lg>
        last_l = None
        for child in el:
            if local(child) == "l":
                last_l = child
        for child in el:
            if child is last_l:
                self.verse_line(child, final=True)
            else:
                self.block(child)
        self.blank()

    def verse_line(self, l, final):
        lines = self.text_lines(l)
        if not lines:
            return
        if final:
            lg = l.getparent()
            ref = self.label(lg, lg.get("n"))
            suffix = f" // {ref}" if ref else ""
            if lg.get("met"):
                suffix += f" [{lg.get('met')}]"
            lines[-1] += suffix
        self.emit(*lines)

    def do_l(self, el):
        # <l> outside any <lg>
        lines = self.text_lines(el)
        if lines:
            self.emit(*lines)

    def do_ab(self, el):
        lines = self.text_lines(el)
        if not lines:
            return
        if el.get("type") == "sūtra" and el.getparent().get("n"):
            ref = self.label(el)
            lines[-1] += f" // {ref}"
        self.emit(*lines)
        self.blank()

    def do_p(self, el):
        lines = self.text_lines(el)
        if lines:
            self.emit(*lines)
            if not (el.getnext() is not None
                    and local(el.getnext()) == "list"
                    and el.getnext().get("type") == "examples"):
                self.blank()

    def do_list(self, el):
        for child in el:
            self.block(child)
        self.blank()

    def do_item(self, el):
        lines = self.text_lines(el)
        if lines:
            self.emit(" - " + lines[0], *lines[1:])

    def do_trailer(self, el):
        self.blank()
        self.paragraph(el)

    def do_label(self, el):
        lines = self.text_lines(el)
        if lines:
            self.emit("[" + " ".join(lines) + "]")

    def do_quote(self, el):
        self.paragraph(el)

    def do_cit(self, el):
        self.children(el)

    # ---- driver -----------------------------------------------------------
    def run(self):
        self.children(self.root)
        # collapse runs of blank lines, strip leading/trailing blanks
        text = "\n".join(self.out)
        text = re.sub(r"\n{3,}", "\n\n", text).strip("\n")
        return text + "\n"


def convert(src, dst):
    tree = etree.parse(str(src), etree.XMLParser(remove_comments=True))
    text = Serializer(tree).run()
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(text, encoding="utf-8")


def main(argv):
    files = [Path(a).resolve() for a in argv] if argv else sorted(
        p for p in TEI_DIR.glob("**/*.xml") if p.is_file())
    failed = 0
    for src in files:
        try:
            dst = TXT_DIR / src.relative_to(TEI_DIR).with_suffix(".txt")
        except ValueError:
            print(f"SKIP {src}: not inside {TEI_DIR}", file=sys.stderr)
            failed += 1
            continue
        try:
            convert(src, dst)
        except etree.XMLSyntaxError as ex:
            print(f"FAIL {src.relative_to(ROOT)}: {ex}", file=sys.stderr)
            failed += 1
        except Exception as ex:  # keep going with the other files
            print(f"FAIL {src.relative_to(ROOT)}: {type(ex).__name__}: {ex}",
                  file=sys.stderr)
            failed += 1
    print(f"{len(files) - failed}/{len(files)} files serialized")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
