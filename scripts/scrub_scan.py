"""The scan behind scrub.py: one Scan per run collects hits as `path:line: message`, and report_line prints
them without the private text they warn about. Needs scrub_rules.py and scrub_read.py beside it."""
import re

from scrub_read import parts
from scrub_rules import BUILTIN, SECRET_NAME, normalise, secret_hits, segments, squash

RAW_EMAIL = re.compile(r"(?i)[a-z][\w.+-]{2,}@(?:[a-z0-9-]{2,}\.)+(?:com|org|net|io|dev|co|me|ai|app|edu|gov|us|uk|"
                       r"de|fr|il|ca|au|in|nl|info|biz)")


def redact(value):
    return value[:4] + "…"


_PRIVATE_NAME = {}


def shown(bl, rel):
    """`rel` with each file or folder name that holds private text cut to its first 4 characters: the report
    goes to logs, so it must not print the name it is warning about."""
    out = []
    for piece in re.split(r"([/!])", rel):
        if piece and piece not in ("/", "!"):
            if piece not in _PRIVATE_NAME:
                probe = Scan(bl)
                probe.text(piece, piece, prefix="name-")
                _PRIVATE_NAME[piece] = bool(probe.found)
            piece = redact(piece) if _PRIVATE_NAME[piece] else piece
        out.append(piece)
    return "".join(out)


def report_line(bl, line):
    """One hit, `path:line: message`, with private names in the path cut short. A name hit that no single
    name explains (a word cut by a folder) has every name in its path cut short."""
    m = re.match(r"^(.*):(\d+): (.*)$", line, re.S)
    if not m:
        return line
    rel, at, msg = m.groups()
    path = shown(bl, rel)
    if path == rel and msg.startswith("name-"):
        path = "".join(p if p in ("/", "!") else redact(p) for p in re.split(r"([/!])", rel) if p)
    return f"{path}:{at}: {msg}"


class Scan:
    def __init__(self, bl):
        self.bl, self.found, self.seen, self.name_labels = bl, [], set(), {}

    def hit(self, rel, line, msg):
        if (rel, line, msg) not in self.seen:
            self.seen.add((rel, line, msg))
            self.found.append(f"{rel}:{line}: {msg}")

    def name(self, rel, name, parent):
        """Rules run on the path from the scan root (`outer!member` inside a container), so a name split across folders
        is seen; a hit already reported for the parent folder is not repeated for everything inside it."""
        before, labels = len(self.found), self.name_labels.get(parent, set())
        self.text(rel, rel, prefix="name-")
        pieces = [normalise(p) for p in re.split(r"[/!]", rel)]
        if len(pieces) > 1:                               # a word cut by a folder: Zorb/lax
            joined, cuts, n = "".join(pieces), [], 0
            for p in pieces[:-1]:
                n += len(p)
                cuts.append(n)
            for label, m in self.bl.hits(joined):
                if any(m.start() < c < m.end() for c in cuts):
                    self.hit(rel, 0, f"name-blocklist {label}")
        self.found[before:] = new = [f for f in self.found[before:] if f.split(": ", 1)[1] not in labels]
        self.name_labels[rel] = labels | {f.split(": ", 1)[1] for f in new}
        if SECRET_NAME.fullmatch(name):
            self.hit(rel, 0, "name-secret " + ("dotenv-file" if "env" in name.lower() else "key-file"))

    def blob(self, rel, data):
        for kind, where, value in parts(rel, data):
            if kind == "name":
                self.name(where, value, where.rsplit("!", 1)[0])
            elif kind in ("text", "raw"):
                self.text(where, value, raw=kind == "raw")
            else:
                self.hit(where, 0, f"refused {value}")

    def text(self, rel, text, prefix="", raw=False):
        """Raw bytes of a container or image skip the words-only copy: random bytes would spell too many words."""
        bl = self.bl
        for start, seg in segments(normalise(text)):
            flat = seg.replace("\n", " ")
            low = flat.lower()

            def at(off):
                return 0 if prefix else start + seg.count("\n", 0, off)
            for label, m in bl.hits(flat):
                self.hit(rel, at(m.start()), f"{prefix}blocklist {label}")
            for label, m in () if raw else bl.hits(squash(flat), squashed=True, flat_low=low):
                self.hit(rel, at(max(low.find((m.group(0).split() or [""])[0].lower()), 0)),
                         f"{prefix}blocklist {label}")
            for kind, rx, ok in BUILTIN:
                for m in rx.finditer(flat):
                    if raw and kind == "email" and not RAW_EMAIL.fullmatch(m.group(0)):
                        continue                          # random bytes spell a short address now and then
                    if (ok is None or ok(m, flat)) and not bl.allowed(low, m.start(), m.end()):
                        self.hit(rel, at(m.start()), f"{prefix}contact {kind} {redact(m.group(0))}")
            for kind, value, off in secret_hits(seg):
                self.hit(rel, at(off), f"{prefix}secret {kind} {redact(value)}")
            if "\\\n" in seg:                             # a key continued across lines with a trailing backslash
                cuts = [m.start() - 2 * k for k, m in enumerate(re.finditer(r"\\\n", seg))]
                for kind, value, off in secret_hits(seg.replace("\\\n", "")):
                    self.hit(rel, at(off + 2 * sum(c <= off for c in cuts)), f"{prefix}secret {kind} {redact(value)}")
