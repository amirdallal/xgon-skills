#!/usr/bin/env python3
"""readme-check: a README that breaks the house standard (README-STANDARD.md) cannot be released.

Run in a repo root:
  python readme_check.py [--root .] [--owner amirdallal] [--repo NAME] [--branch main] [--generator make_signature.py]
                         [--publish]

Exit 1 with one line per problem, 0 when the README follows the standard. It checks that:
  - signature.json exists and make_signature.py, re-run into a temp folder, reproduces the committed .github/ SVGs,
    signature.txt and readme-snippet.md byte for byte;
  - README.md starts with `# <name>` followed by the snippet from readme-snippet.md;
  - every relative image path in the README (<source srcset>, <img src>, Markdown images) exists in the repo;
  - the `##` sections appear in the standard's order;
  - every <img> and Markdown image has alt text, and the <img> inside <picture> is an absolute raw.githubusercontent.com URL;
  - there are at most four badges.
Code fences and HTML comments are skipped (GitHub does not render them), so an example inside one is never checked.
With --publish (the publish gate, after the PNGs are rendered and committed) it also requires both PNGs to exist, the
fallback URL's repo path to exist, and each PNG's pixel size to match its SVG (2x for the signature, 1280x640 for the
social preview). Without --publish PNGs are never rendered or compared: they only exist from the publish gate on.
Standard library only.
"""
import argparse, json, re, struct, subprocess, sys, tempfile
from pathlib import Path

# README-STANDARD.md section 2 ("The README, top to bottom"), items 4 to 11, lines 52-63. Items 1-3 (title,
# one sentence, badges) sit above the first `##`; item 12 is the footer line. Matched case-insensitively.
REQUIRED_SECTIONS = (
    "See it work",
    "Quick start",
    "Who it is for, and who it is not for",
    "How it works",
    "Use it",
    "What it does not do",
    "How AI was used",
    "Contributing, security, licence, citation",
)
GENERATED = ("signature-light.svg", "signature-dark.svg", "signature-narrow-light.svg", "signature-narrow-dark.svg",
             "signature.txt", "readme-snippet.md")
PNGS = ("signature-light.png", "social-preview.png")
OUT = ".github"
RAW = "https://raw.githubusercontent.com/"
MAX_BADGES = 4

FENCE = re.compile(r"^\s*(```|~~~)")
COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.S)
HEADING2 = re.compile(r"^##(?!#)\s+(.*?)\s*#*\s*$")
HTML_IMG = re.compile(r"<img\b[^>]*>", re.I | re.S)
ALT = re.compile(r"\balt\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", re.I)
SRC = re.compile(r"\bsrc\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", re.I)
PICTURE = re.compile(r"<picture\b.*?</picture>", re.I | re.S)
MD_IMG = re.compile(r"!\[([^\]]*)\](?:\(\s*<?([^)\s>]*)>?[^)]*\)|\[[^\]]*\])")
BADGE_URL = re.compile(r"shields\.io|badgen\.net|/badge(?:\.svg)?\b|badge\.svg|bestpractices\.dev|scorecard", re.I)


def find_generator(explicit):
    here = Path(__file__).resolve().parent
    for cand in ([Path(explicit)] if explicit else []) + [here / "make_signature.py",
                                                         here.parent / "readme" / "make_signature.py"]:
        if cand.is_file():
            return cand
    return None


def strip_fences(text):
    """Blank out fenced code blocks (keeping line numbers) so examples inside them are not checked."""
    out, inside = [], False
    for line in text.split("\n"):
        if FENCE.match(line):
            inside = not inside
            out.append("")
        else:
            out.append("" if inside else line)
    return "\n".join(out)


def strip_comments(text):
    """Blank out HTML comments (keeping line numbers): GitHub does not render them, so an example image path or a
    heading inside one is not checked. An unclosed `<!--` hides the rest of the file, as it does on GitHub."""
    return COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), text)


def strip_unrendered(text):
    """What GitHub renders as README content: no code fences, no HTML comments."""
    return strip_comments(strip_fences(text))


def line_of(text, pos):
    return text.count("\n", 0, pos) + 1


def check_signature(root, spec_path, gen, owner, repo, branch):
    problems = []
    with tempfile.TemporaryDirectory() as tmp:
        r = subprocess.run([sys.executable, str(gen), str(spec_path.resolve()), "--out", OUT, "--owner", owner,
                            "--repo", repo, "--branch", branch], cwd=tmp, capture_output=True, text=True)
        if r.returncode:
            return [f"signature.json: make_signature.py refused it: {(r.stderr or r.stdout).strip()}"], None
        for name in GENERATED:
            want, have = Path(tmp, OUT, name), root / OUT / name
            if not have.is_file():
                problems.append(f"{OUT}/{name}: missing: run make_signature.py on signature.json and commit the output")
            elif have.read_bytes() != want.read_bytes():
                problems.append(f"{OUT}/{name}: differs from what make_signature.py generates from signature.json: "
                                "regenerate it, never edit it by hand")
        snippet = Path(tmp, OUT, "readme-snippet.md").read_text(encoding="utf-8")
    return problems, snippet


def check_sections(text):
    """The required `##` headings must each appear, in the standard's order. Other `##` headings may sit between."""
    problems, seen = [], []
    for n, line in enumerate(text.split("\n"), 1):
        m = HEADING2.match(line)
        if m:
            seen.append((" ".join(m.group(1).split()).lower(), n))
    last, last_name = 0, None
    for want in REQUIRED_SECTIONS:
        hits = [n for name, n in seen if name == want.lower()]
        if not hits:
            problems.append(f"README.md: missing section '## {want}' (README-STANDARD.md section 2)")
            continue
        if hits[0] < last:
            problems.append(f"README.md:{hits[0]}: section '## {want}' is out of order: the standard puts it "
                            f"after '## {last_name}'")
        else:
            last, last_name = hits[0], want
    return problems


def check_images(text):
    problems, badges = [], 0
    first_h2 = next((m.start() for m in re.finditer(r"^##(?!#)\s", text, re.M)), len(text))
    pictures = [(m.start(), m.end()) for m in PICTURE.finditer(text)]

    def in_picture(pos):
        return any(a <= pos < b for a, b in pictures)

    for m in HTML_IMG.finditer(text):
        tag, n = m.group(0), line_of(text, m.start())
        alt = ALT.search(tag)
        if not alt or not (alt.group(1) or alt.group(2) or "").strip():
            problems.append(f"README.md:{n}: <img> without alt text: say what the picture shows")
        src = SRC.search(tag)
        url = (src.group(1) or src.group(2) or "") if src else ""
        if in_picture(m.start()):
            if not url.startswith(RAW):
                problems.append(f"README.md:{n}: the <img> fallback inside <picture> must be an absolute {RAW} URL")
        elif m.start() < first_h2 or BADGE_URL.search(url):
            badges += 1
    for m in MD_IMG.finditer(text):
        n = line_of(text, m.start())
        if not m.group(1).strip():
            problems.append(f"README.md:{n}: Markdown image without alt text: say what the picture shows")
        if m.start() < first_h2 or BADGE_URL.search(m.group(2) or ""):
            badges += 1
    if badges > MAX_BADGES:
        problems.append(f"README.md: {badges} badges: the standard allows at most {MAX_BADGES} "
                        "(version, CI, licence, OpenSSF)")
    return problems


SRCSET = re.compile(r"\bsrcset\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", re.I)
SOURCE = re.compile(r"<source\b[^>]*>", re.I | re.S)


def local_target(url):
    """A repo-relative path from an image reference, or None for URLs, data: URIs and anchors."""
    url = url.strip().split("#")[0].split("?")[0]
    if not url or re.match(r"^[a-z][a-z0-9+.-]*:|^//", url, re.I):
        return None
    return url.lstrip("/") if url.startswith("/") else url


def image_refs(text):
    """(line, url) for every image reference: <img src>, <source srcset>, Markdown images."""
    refs = []
    for m in HTML_IMG.finditer(text):
        src = SRC.search(m.group(0))
        if src:
            refs.append((line_of(text, m.start()), src.group(1) or src.group(2) or ""))
    for m in SOURCE.finditer(text):
        ss = SRCSET.search(m.group(0))
        for cand in (ss.group(1) or ss.group(2) or "").split(",") if ss else ():
            if cand.strip():
                refs.append((line_of(text, m.start()), cand.split()[0]))
    for m in MD_IMG.finditer(text):
        if m.group(2):
            refs.append((line_of(text, m.start()), m.group(2)))
    return refs


def check_image_files(root, text):
    """Every relative image path in the README must exist in the repo (the snippet regenerating itself proves nothing)."""
    problems = []
    for n, url in image_refs(text):
        rel = local_target(url)
        if rel is not None and not (root / rel).is_file():
            problems.append(f"README.md:{n}: image '{url}' does not exist in the repo")
    return problems


def png_size(path):
    data = path.read_bytes()[:24]
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", data[16:24])


def svg_size(path):
    m = re.search(r"<svg\b[^>]*?\bwidth=\"(\d+)\"[^>]*?\bheight=\"(\d+)\"", path.read_text(encoding="utf-8"))
    return (int(m.group(1)), int(m.group(2))) if m else None


def check_publish(root, text, owner, repo, branch):
    """Publish gate: the PNGs are rendered and committed, the fallback URL resolves to one, sizes match the SVG."""
    problems, out = [], root / OUT
    for name in PNGS:
        if not (out / name).is_file():
            problems.append(f"{OUT}/{name}: missing: render the PNGs (CI does not) and commit them before publishing")
    marker = f"{RAW}{owner}/{repo}/{branch}/"
    for n, url in image_refs(text):
        if url.startswith(RAW):
            if not url.startswith(marker):
                problems.append(f"README.md:{n}: image URL '{url}' is not under {marker}")
            elif not (root / url[len(marker):].split("?")[0]).is_file():
                problems.append(f"README.md:{n}: image URL path '{url[len(marker):]}' does not exist in the repo")
    wants = {"signature-light.png": svg_size(out / "signature-light.svg") if (out / "signature-light.svg").is_file() else None,
             "social-preview.png": (1280, 640)}
    if wants["signature-light.png"]:
        wants["signature-light.png"] = tuple(2 * v for v in wants["signature-light.png"])
    for name, want in wants.items():
        if (out / name).is_file() and want:
            have = png_size(out / name)
            if have is None:
                problems.append(f"{OUT}/{name}: not a readable PNG")
            elif have != want:
                problems.append(f"{OUT}/{name}: is {have[0]}x{have[1]} px, expected {want[0]}x{want[1]}: re-render it")
    return problems


def check(root, owner="amirdallal", repo=None, branch="main", generator=None, publish=False):
    root = Path(root)
    problems, snippet, name = [], None, root.resolve().name
    spec_path = root / "signature.json"
    if not spec_path.is_file():
        problems.append("signature.json: missing: every README starts from its signature picture")
    else:
        try:
            name = json.loads(spec_path.read_text(encoding="utf-8"))["name"]
        except (ValueError, KeyError) as e:
            problems.append(f"signature.json: unreadable: {e}")
        gen = find_generator(generator)
        if gen is None:
            problems.append("make_signature.py not found: keep it beside readme_check.py or pass --generator")
        elif len(problems) == 0:
            sig_problems, snippet = check_signature(root, spec_path, gen, owner, repo or name, branch)
            problems += sig_problems
    readme = root / "README.md"
    if not readme.is_file():
        return problems + ["README.md: missing"]
    raw = readme.read_text(encoding="utf-8").replace("\r\n", "\n")
    if raw.split("\n", 1)[0] != f"# {name}":
        problems.append(f"README.md:1: the first line must be '# {name}'")
    elif snippet is not None and not raw.split("\n", 1)[1].lstrip("\n").startswith(snippet):
        problems.append(f"README.md:2: the title must be followed by the snippet from {OUT}/readme-snippet.md, unchanged")
    text = strip_unrendered(raw)
    problems += check_sections(text) + check_images(text) + check_image_files(root, text)
    if publish:
        problems += check_publish(root, text, owner, repo or name, branch)
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(prog="readme-check", description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=".")
    ap.add_argument("--owner", default="amirdallal")
    ap.add_argument("--repo", help="defaults to the name in signature.json")
    ap.add_argument("--branch", default="main")
    ap.add_argument("--generator", help="path to make_signature.py")
    ap.add_argument("--publish", action="store_true",
                    help="publish gate: also require the rendered PNGs, their URL paths and their pixel sizes")
    a = ap.parse_args(argv)
    problems = check(a.root, a.owner, a.repo, a.branch, a.generator, a.publish)
    for p in problems:
        print(p)
    print(f"readme-check: {len(problems)} problem(s)" if problems else "readme-check: README follows the standard",
          file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
