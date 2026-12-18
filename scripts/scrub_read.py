"""scrub_read: turn a file's bytes into the texts a reader could see, or refuse it. Part of scrub; keep it beside scrub.py.

parts() decodes UTF-8, UTF-16 and UTF-32 text (BOM or NUL pattern), unpacks zip (docx, xlsx, pptx, jar, ...), gzip and
tar with their comments and header fields, reads text chunks out of PNG, GIF, WebP and ICO, base64 data URIs and
notebook outputs, and refuses everything else: PDF, image metadata or chunks it does not know, bytes after an image's
end, fonts, unknown binaries, and any file it fails to parse. Standard library only.
"""
import base64, binascii, html, io, json, re, struct, tarfile, zipfile, zlib
from urllib.parse import unquote

from scrub_images import IMAGES, LIMIT, Budget, Refused, inflate, webp_texts  # noqa: F401

MAX_DEPTH = 4                              # containers inside containers
CTRL = re.compile(r"[\x00-\x08\x0e-\x1a\x1c-\x1f\x7f]")    # ESC is allowed: coloured logs are text
DATA, HEADER_MAX = re.compile(r"(?i)data:"), 4096
BASE64_HEADER = re.compile(r"(?i);\s*base64\s*$")
END = re.compile(r"[\"'`()<>]|\s+[\w-]+=")              # where a data: URI ends in HTML, CSS, Markdown, JSON
MIME = re.compile(r"(?i)[\w.+-]*(?:/[\w.+-]+)?(?:;|$)")
TEMPLATE = re.compile(r"(?:[$#]?\{\{?[^{}]{0,80}\}\}?|%[sv])+")                    # `${img}`, `{{ src }}`, `%s`
CALL = re.compile(r"(?:\$?\{\{?[^{}]{0,80}\}\}?)*\$?\{\{?[\w$]+(?:\.[\w$]+)+")      # `${bytes.toString(`
JSON_ESC = re.compile(r"\\(?:u([0-9A-Fa-f]{4})|([nrtfb/\\]))")
RUNS = re.compile(rb"(?:[\x20-\x7e\t]|[\xc2-\xf4][\x80-\xbf]{1,3}){5,}")  # what `strings` shows, UTF-8 included
RUNS16 = re.compile(rb"(?:[\x20-\x7e]\x00){5,}|(?:\x00[\x20-\x7e]){5,}")  # and UTF-16 text
NB_BINARY = re.compile(r"(?i)(?:png|jpe?g|gif|pdf|(?:image|audio|video|font|model)/(?!svg)[\w.+-]+|application/(?!(?:json|"
                       r"javascript|xml|x-latex|[\w.-]+\+(?:json|xml))$)[\w.+-]+)$")
BOMS = ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe\x00\x00", "utf-32"), (b"\x00\x00\xfe\xff", "utf-32"),
        (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16"))
ZIP_EXTRA_OK = {0x0001, 0x000A, 0x5455, 0x7875, 0x7855, 0x000D, 0xCAFE}   # zip64, NTFS/unix times and ids, jar


def texts(data):
    """The texts a file holds if it is text (UTF-8, UTF-16 or UTF-32 with or without a BOM, or a single-byte code page),
    else None. A file that is not clean UTF-8 is also read byte by byte, so nothing hides behind a bad byte or a fake
    BOM."""
    latin = data.decode("latin-1")
    for bom, enc in BOMS:
        if data.startswith(bom):
            try:
                t = data.decode(enc)
            except UnicodeDecodeError:
                return None
            return [t, latin] if len(CTRL.findall(t)) <= len(t) * .05 else None
    if b"\0" in data:
        s = data[:4096]
        z = [s[i::4].count(0) / max(len(s[i::4]), 1) for i in range(4)]
        o, e = s[1::2].count(0) / max(len(s) // 2, 1), s[0::2].count(0) / max(len(s) - len(s) // 2, 1)
        enc = ("utf-32-le" if min(z[1:]) > .9 else "utf-32-be" if min(z[:3]) > .9 else
               "utf-16-le" if o > .5 and e < .1 else "utf-16-be" if e > .5 and o < .1 else None)
        if enc is None:
            return None
        t = data.decode(enc, "replace")
        return [t, latin] if len(CTRL.findall(t)) <= len(t) * .05 else None
    try:
        out = [data.decode("utf-8")]
    except UnicodeDecodeError:
        out = [data.decode("utf-8", "replace"), latin]
    return out if len(CTRL.findall(out[-1])) <= len(out[-1]) * .05 else None


def b64(s):
    s = re.sub(r"\s", "", s).rstrip("=")
    return base64.b64decode(s + "=" * (-len(s) % 4), validate=True)


def data_uris(text):
    """Every base64 data: URI's payload, decoded as a browser would: the payload runs to a quote, bracket, backtick or
    the end of the text; JSON escapes, entities and %XX are decoded and all whitespace dropped. A payload that does
    not decode is refused, never shortened. Linear: each `data:` looks at most HEADER_MAX characters for its comma."""
    if "data" not in text.lower() and "&" not in text and "\\u" not in text:
        return
    text = html.unescape(JSON_ESC.sub(lambda e: chr(int(e.group(1), 16)) if e.group(1) else
                                      {"n": "\n", "r": "\r", "t": "\t", "f": "\f", "b": " "}.get(e.group(2),
                                                                                                e.group(2)), text))
    i = 0
    while m := DATA.search(text, i):
        comma = text.find(",", m.end(), m.end() + HEADER_MAX)
        header = "".join(text[m.end():comma if comma != -1 else m.end() + HEADER_MAX].split())
        i = m.end()
        if comma == -1:
            if re.match(r"(?i)[\w.+/-]*;", header) and (re.search(r"(?i)base64", header) or not END.search(
                    text, m.end(), m.end() + HEADER_MAX) and len(text) - m.end() >= HEADER_MAX):
                raise Refused("a data: URI header with no comma within 4096 characters")
            continue
        if not BASE64_HEADER.search(header) or not MIME.match(header):
            continue                                      # not base64, or a pattern (`image\/\w+`), not a URI
        end = END.search(text, comma + 1)
        end = end.start() if end else len(text)
        i = end
        payload = "".join(unquote(text[comma + 1:end]).split())
        if TEMPLATE.fullmatch(payload) or text[end:end + 1] == "(" and CALL.fullmatch(payload):  # code building one
            continue
        cut = re.search(r"(?:\.\.\.|…)$", payload)
        try:
            body = b64(payload[:cut.start()] if cut else payload)
        except (binascii.Error, ValueError):
            if cut:
                continue
            raise Refused("a base64 data: URI that does not decode (or is followed by text before its end)") from None
        yield body, bool(cut)                             # an example cut short with `...` is read for text only


def notebook_parts(o, key=""):
    """Inside a notebook (any JSON with outputs): ("text", joined) for every list of strings, so a name split across
    output lines is whole, and ("blob", mime, base64) for every binary output (nbformat 3 and 4)."""
    if isinstance(o, dict):
        for k, v in o.items():
            yield from notebook_parts(v, k)
    elif isinstance(o, list):
        if o and all(isinstance(v, str) for v in o):
            yield ("blob", key, "".join(o)) if NB_BINARY.match(key) else ("text", key, "".join(o))
        else:
            for v in o:
                yield from notebook_parts(v, key)
    elif NB_BINARY.match(key):
        if not isinstance(o, str):
            raise Refused(f"notebook output {key} is not base64 text")
        yield "blob", key, o


def parts(rel, data, depth=0, budget=None):
    """Yield ("name", rel, name) for each container member, ("text", rel, text) for each readable text and
    ("refused", rel, why) for anything scrub cannot read. `rel` of a member is `outer!member`. Every container and
    image is also yielded as ("raw", rel, its printable runs), so plain text in its slack (between entries, after the
    end, in a header field or a chunk scrub does not parse) is still matched."""
    budget = budget or Budget()
    try:
        if depth > MAX_DEPTH:
            raise Refused("containers nested too deep")
        zipped, gz, tar = data[:4] in (b"PK\x03\x04", b"PK\x05\x06"), data[:2] == b"\x1f\x8b", data[257:262] == b"ustar"
        webp = data[:4] == b"RIFF" and data[8:12] == b"WEBP"
        reader = next((r for magic, r in IMAGES.items() if data.startswith(magic)), None)
        if zipped or gz or tar or webp or reader:
            runs = [r.decode("utf-8", "replace") for r in RUNS.findall(data)]
            runs += [r.decode("utf-16-le" if r[1] == 0 else "utf-16-be") for r in RUNS16.findall(data)]
            yield "raw", rel + "!raw", "\n".join(runs)
        if zipped:
            yield from _unzip(rel, data, depth, budget)
        elif gz:
            yield from _gunzip(rel, data, depth, budget)
        elif tar:
            yield from _untar(rel, data, depth, budget)
        elif data[:5] == b"%PDF-":
            raise Refused("PDF: scrub cannot read its streams or metadata; publish the source text instead")
        elif webp:
            yield from (("text", rel + "!metadata", t) for t in webp_texts(data, budget))
        elif reader:
            yield from (("text", rel + "!metadata", t) for t in reader(data, budget))
        else:
            found = texts(data)
            if found is None:
                raise Refused("binary file scrub cannot read")
            for t in found:
                yield "text", rel, t
            yield from _uri_parts(rel, found[0], depth, budget)
            if rel.lower().endswith(".ipynb") or ('"outputs"' in found[0] and found[0].lstrip()[:1] == "{"):
                try:
                    nb = json.loads(found[0])
                except ValueError:
                    if rel.lower().endswith(".ipynb"):
                        raise Refused("notebook is not valid JSON") from None
                    nb = None
                for kind, key, value in notebook_parts(nb):
                    if kind == "text":
                        yield "text", f"{rel}!{key}", value
                        yield from _uri_parts(f"{rel}!{key}", value, depth, budget)
                    elif "/" in key and not rel.lower().endswith(".ipynb") or "/" not in key:
                        try:                              # nbformat 3 keys (`png`) and other JSON: only real base64
                            body = b64(value)
                        except (binascii.Error, ValueError):
                            continue
                        yield from parts(f"{rel}!{key}", body, depth + 1, budget)
                    else:
                        yield from parts(f"{rel}!{key}", b64(value), depth + 1, budget)
    except Refused as e:
        yield "refused", rel, str(e)
    except Exception as e:                                # anything unexpected fails closed, never open
        yield "refused", rel, f"could not read it ({type(e).__name__}); fails closed"


def _uri_parts(rel, text, depth, budget):
    for body, cut_short in data_uris(text):
        if cut_short:
            yield "raw", rel + "!data-uri", "\n".join(r.decode("utf-8", "replace") for r in RUNS.findall(body))
        else:
            yield from parts(rel + "!data-uri", body, depth + 1, budget)


def _gunzip(rel, data, depth, budget):
    flg, i, meta = data[3], 10, []
    if flg & 4:
        raise Refused("gzip header carries an extra field")
    for bit in (8, 16):                                   # original file name, comment
        if flg & bit:
            j = data.index(b"\0", i)
            meta.append(data[i:j].decode("latin-1"))
            i = j + 1
    if meta:
        yield "text", rel + "!header", "\n".join(meta)
    z, out = zlib.decompressobj(47), []
    rest = data
    while rest:                                           # every member of a multi-member gzip
        out.append(z.decompress(rest, max(budget.left, 0) + 1))
        budget.take(len(out[-1]))
        if z.unconsumed_tail:
            raise Refused(f"unpacks to more than {LIMIT >> 20} MB")
        rest = z.unused_data
        if rest and rest[:2] != b"\x1f\x8b":
            raise Refused("data after the end of the gzip stream")
        z = zlib.decompressobj(47) if rest else z
    yield from parts(rel + "!gunzip", b"".join(out), depth + 1, budget)


def _unzip(rel, data, depth, budget):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if z.comment:
            yield "text", rel + "!comment", z.comment.decode("utf-8", "replace")
        for info in z.infolist():
            yield "name", f"{rel}!{info.filename}", info.filename.rstrip("/").rsplit("/", 1)[-1]
            if info.comment:
                yield "text", f"{rel}!{info.filename}!comment", info.comment.decode("utf-8", "replace")
            extra = info.extra
            while len(extra) >= 4:
                hid, n = struct.unpack("<HH", extra[:4])
                if hid not in ZIP_EXTRA_OK:
                    raise Refused(f"{info.filename} carries an unknown extra field ({hid:#06x})")
                extra = extra[4 + n:]
            if info.flag_bits & 1:
                raise Refused(f"{info.filename} is encrypted")
            with z.open(info) as f:
                body = f.read(max(budget.left, 0) + 1)
            budget.take(len(body))
            if body:
                yield from parts(f"{rel}!{info.filename}", body, depth + 1, budget)


def _untar(rel, data, depth, budget):
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        if t.pax_headers:
            yield "text", rel + "!pax", " ".join(f"{k} {v}" for k, v in t.pax_headers.items())
        for m in t.getmembers():
            yield "name", f"{rel}!{m.name}", m.name.rsplit("/", 1)[-1]
            meta = [m.uname, m.gname, m.linkname, *(f"{k} {v}" for k, v in m.pax_headers.items())]
            if any(meta):
                yield "text", f"{rel}!{m.name}!header", " ".join(meta)
            if m.size and not m.isdir() or m.isfile():    # any type with data (GNU tar extracts unknown ones as files)
                body = data[m.offset_data:m.offset_data + m.size]
                budget.take(len(body))
                yield from parts(f"{rel}!{m.name}", body, depth + 1, budget)
        if data[t.offset:].strip(b"\0"):
            raise Refused("data after the end of the tar")
