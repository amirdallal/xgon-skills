#!/usr/bin/env python3
"""scrub: copy a private source path into a fresh public tree, and refuse anything private in it.

  python scrub.py export <source-path> <dest-dir> [--blocklist FILE] [--allow FILE]
      Copy only the files git tracks under <source-path> into <dest-dir> (which must not exist, or be empty),
      refuse any file a `path:` rule names (at any depth), then run `check` on the copy. On hits the copy is deleted.
  python scrub.py check <dir> [--blocklist FILE] [--allow FILE]
      Scan every file's text and every file and folder name for blocklist rules, contact details, home paths and
      secrets. Text is read as UTF-8, UTF-16 or UTF-32; zip (docx, xlsx, ...), gzip and tar are unpacked; PNG, JPEG,
      GIF, WebP and ICO images are read for text chunks. Anything else scrub cannot read (PDF, image metadata, fonts,
      unknown binaries) is a hit: scrub fails closed.
  python scrub.py check <dir> --secrets-only [--allow FILE]
      No blocklist: for a public repo's CI, where the private blocklist never exists. --allow names a file of
      `allow:TEXT` lines (a public address in LICENSE, say) that the built-in rules then let through.

Exit codes: 0 clean, 1 hits found, 2 usage, blocklist or destination error, 3 export refused (path rule, symlink,
submodule). Standard library only, no network calls. Needs scrub_scan.py, scrub_rules.py, scrub_read.py and scrub_images.py beside it. A matched
secret is never printed: only its first 4 characters. The same goes for a file or folder name that holds one.
"""
import argparse, os, re, shutil, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scrub_rules import Blocklist, BlocklistError  # noqa: E402
from scrub_scan import Scan, report_line, shown  # noqa: E402

EXIT_CLEAN, EXIT_HITS, EXIT_USAGE, EXIT_REFUSED = 0, 1, 2, 3


def fail(msg, code=EXIT_USAGE):
    print("scrub: " + msg, file=sys.stderr)
    sys.exit(code)


def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True)
    if r.returncode:
        fail(f"git {' '.join(args)} failed in {cwd}: {r.stderr.decode('utf-8', 'replace').strip()}")
    return r.stdout.decode("utf-8")


def check(root, bl):
    """Print one line per hit and return the number of hits."""
    root = Path(root)
    if not root.is_dir():
        fail(f"{root} is not a folder")
    sc = Scan(bl)
    def unlistable(e):                                    # os.walk skips a folder it cannot list unless told
        try:
            rel = Path(e.filename).relative_to(root).as_posix()
        except (TypeError, ValueError):
            rel = str(e.filename)
        sc.hit(rel, 0, f"refused could not list it ({type(e).__name__}); fails closed")
    for dirpath, dirnames, filenames in os.walk(root, onerror=unlistable):
        dirnames[:] = sorted(d for d in dirnames if d != ".git")
        base = Path(dirpath)
        files = sorted(f for f in filenames if f != ".git")
        for name in dirnames + files:
            sc.name((base / name).relative_to(root).as_posix(), name, base.relative_to(root).as_posix())
        for name in files:
            rel = (base / name).relative_to(root).as_posix()
            try:
                data = (base / name).read_bytes()
            except OSError as e:
                sc.hit(rel, 0, f"refused could not read it ({type(e).__name__}); fails closed")
                continue
            sc.blob(rel, data)
    for line in sc.found:
        print(report_line(bl, line))
    print(f"scrub: {len(sc.found)} hit(s) in {root}" if sc.found else f"scrub: clean: {root}", file=sys.stderr)
    return len(sc.found)


def export(source, dest, bl):
    src, dest = Path(source).resolve(), Path(dest)
    if not src.exists():
        fail(f"{source} does not exist")
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        fail(f"{dest} already exists and is not empty: export only into a fresh empty folder")
    top = Path(git(src if src.is_dir() else src.parent, "rev-parse", "--show-toplevel").strip()).resolve()
    rel_src = src.relative_to(top).as_posix()
    rel_src = "" if rel_src == "." else rel_src
    files = [f for f in git(top, "ls-files", "-z", "--", rel_src or ".").split("\0") if f]
    if not files:
        fail(f"git tracks no files under {source}")
    refused, plan, root = [], [], dest.resolve()
    for f in files:
        inner = Path(f).name if src.is_file() else (f[len(rel_src) + 1:] if rel_src else f)
        for label, rx in bl.paths:
            if rx.match(f):
                refused.append(f"{shown(bl, f)}: {label}")
        p = top / f
        if ".git" in f.split("/") or p.is_symlink() or not p.is_file():
            refused.append(f"{shown(bl, f)}: not a regular tracked file (symlink, submodule or .git)")
        d = (root / inner).resolve()
        if not inner or Path(inner).is_absolute() or root not in d.parents:
            fail(f"{f} would be written outside {dest} (as {inner!r}): nothing was copied")
        plan.append((p, d))
    if refused:
        for line in refused:
            print(line)
        fail(f"export refused: {len(refused)} file(s) above may not leave the private repo", EXIT_REFUSED)
    existed, hits = dest.exists(), 1

    def wipe():
        for p in (list(dest.iterdir()) if existed else [dest]) if dest.exists() else []:
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    unread = []
    try:
        for s, d in plan:
            d.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copyfile(s, d)
            except OSError as e:                          # a tracked file it cannot read was never checked
                unread.append(f"{s.relative_to(top).as_posix()}:0: refused could not read it ({type(e).__name__}); fails closed")
        for line in unread:
            print(report_line(bl, line))
        print(f"scrub: exported {len(plan) - len(unread)} tracked file(s) to {dest}", file=sys.stderr)
        hits = check(dest, bl) + len(unread)
    except BaseException:                                 # a crash or Ctrl-C must not leave an unchecked copy behind
        wipe()
        print(f"scrub: export stopped; deleted the partial copy in {dest}", file=sys.stderr)
        raise
    if hits:
        wipe()
        print(f"scrub: deleted the copy in {dest}: fix the source and export again", file=sys.stderr)
    return hits


def default_blocklist():
    here = Path(__file__).resolve().parent
    r = subprocess.run(["git", "-C", str(here), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    roots = ([Path(r.stdout.strip())] if r.returncode == 0 else []) + [here.parents[1]]
    for root in roots:
        if (root / "blocklist.txt").is_file():
            return root / "blocklist.txt"
    fail("no blocklist.txt found: pass --blocklist FILE (or, in a public repo's CI, check --secrets-only)")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="scrub", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("export", help="copy git-tracked files into a fresh folder, then check it")
    ex.add_argument("source")
    ex.add_argument("dest")
    ck = sub.add_parser("check", help="scan a folder for blocklist rules, contact details and secrets")
    ck.add_argument("dir")
    ck.add_argument("--secrets-only", action="store_true", help="skip the blocklist (public CI)")
    for p in (ex, ck):
        p.add_argument("--blocklist")
        p.add_argument("--allow", help="a file of allow:TEXT lines, added to the blocklist's own")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "check" and a.secrets_only:
            if a.blocklist:
                fail("--secrets-only and --blocklist do not go together")
            bl = Blocklist()
        else:
            bl = Blocklist(a.blocklist or default_blocklist())
        if a.allow:
            bl.allows += Blocklist(a.allow, allows_only=True).allows
    except BlocklistError as e:
        fail(str(e))
    hits = check(a.dir, bl) if a.cmd == "check" else export(a.source, a.dest, bl)
    return EXIT_HITS if hits else EXIT_CLEAN


if __name__ == "__main__":
    sys.exit(main())
