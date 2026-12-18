"""scrub_images: read the text an image carries, or refuse it. Part of scrub; keep it beside scrub.py.

PNG, JPEG, GIF, WebP and ICO are read chunk by chunk: known chunks pass, text chunks and ICC profiles are
returned for scanning, and metadata (EXIF, XMP, IPTC), unknown chunks and bytes after the image's end are
refused. Standard library only.
"""
import re, struct, zlib

LIMIT = 64 << 20                          # unpacked bytes per top-level file (all containers together)
PNG_OK = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"bKGD", b"pHYs", b"sBIT", b"hIST",
          b"tIME", b"acTL", b"fcTL", b"fdAT", b"iCCP"}
WEBP_OK = {b"VP8 ", b"VP8L", b"VP8X", b"ALPH", b"ANIM", b"ANMF", b"ICCP"}


class Refused(Exception):
    """A file or container scrub cannot read, so it cannot say the file is clean."""


class Budget:
    """One decompression allowance per top-level file, shared by every container inside it."""

    def __init__(self):
        self.left = LIMIT

    def take(self, n):
        self.left -= n
        if self.left < 0:
            raise Refused(f"unpacks to more than {LIMIT >> 20} MB")


def inflate(data, budget):
    z = zlib.decompressobj()
    out = z.decompress(data, max(budget.left, 0) + 1)
    budget.take(len(out))
    return out


def png_texts(d, budget):
    """PNG: known chunks only; text chunks are read; EXIF, XMP, ImageMagick raw profiles, unknown chunks and bytes after
    IEND are refused."""
    i, out = 8, []
    while i + 8 <= len(d):
        n, typ = struct.unpack(">I4s", d[i:i + 8])
        body, i = d[i + 8:i + 8 + n], i + 12 + n
        if i > len(d):
            raise Refused("PNG is truncated")
        if typ in (b"tEXt", b"zTXt", b"iTXt"):
            k, _, rest = body.partition(b"\0")
            if typ == b"zTXt":
                v = inflate(rest[1:], budget)
            elif typ == b"iTXt":
                lang, _, rest = rest[2:].partition(b"\0")
                tk, _, v = rest.partition(b"\0")
                v = lang + b" " + tk + b" " + (inflate(v, budget) if body[len(k) + 1] else v)
            else:
                v = rest
            text = (k + b" " + v).decode("utf-8", "replace")
            if re.search(r"(?i)xmp|raw profile|exif|iptc", k.decode("latin-1")) or "<x:xmpmeta" in text:
                raise Refused(f"PNG carries {k.decode('latin-1')} metadata; strip it")
            out.append(text)
        elif typ == b"iCCP":
            k, _, rest = body.partition(b"\0")
            out.append(k.decode("latin-1") + " " + inflate(rest[1:], budget).decode("latin-1"))
        elif typ not in PNG_OK:
            raise Refused(f"PNG chunk {typ.decode('latin-1')!r} is metadata scrub does not read; strip it")
        if typ == b"IEND":
            if d[i:].strip(b"\0"):
                raise Refused("data after the end of the PNG")
            return out
    raise Refused("PNG is truncated")


def jpeg_texts(d, budget):
    """Plain JPEG only: a JFIF APP0, an ICC APP2 and an Adobe APP14 pass; EXIF, XMP, IPTC, comments, other APPn and
    bytes after the end are refused."""
    i, out = 2, []
    while i + 2 <= len(d):
        if d[i] != 0xFF:
            raise Refused("JPEG is malformed")
        m = d[i + 1]
        if m == 0xFF:
            i += 1
            continue
        if m == 0xD9:
            if d[i + 2:].strip(b"\0"):
                raise Refused("data after the end of the JPEG (a second image or a trailer)")
            return out
        if m == 0x01 or 0xD0 <= m <= 0xD7:
            i += 2
            continue
        n = struct.unpack(">H", d[i + 2:i + 4])[0]
        body = d[i + 4:i + 2 + n]
        ok = {0xE0: (b"JFIF\0", b"JFXX\0"), 0xE2: (b"ICC_PROFILE\0",), 0xEE: (b"Adobe",)}
        if m in ok and body.startswith(ok[m]):
            if m == 0xE2:
                out.append(body.decode("latin-1"))
        elif not (0xC0 <= m <= 0xDF):
            raise Refused(f"JPEG carries a metadata segment (marker {m:02X}); strip it")
        i += 2 + n
        while m == 0xDA:                                  # entropy-coded data runs to the next real marker
            j = d.find(b"\xff", i)
            if j == -1 or j + 1 >= len(d):
                raise Refused("JPEG is truncated")
            if d[j + 1] == 0 or 0xD0 <= d[j + 1] <= 0xD7 or d[j + 1] == 0xFF:
                i = j + 1 + (d[j + 1] != 0xFF)
            else:
                i, m = j, None
    raise Refused("JPEG is truncated")


def gif_texts(d, budget):
    def blocks(i, keep):
        out = []
        while d[i]:
            if keep:
                out.append(d[i + 1:i + 1 + d[i]])
            i += 1 + d[i]
        return b"".join(out), i + 1
    i, out = 13 + (3 << ((d[10] & 7) + 1) if d[10] & 0x80 else 0), []
    while True:
        if d[i] == 0x3B:
            if d[i + 1:].strip(b"\0"):
                raise Refused("data after the end of the GIF")
            return out
        if d[i] == 0x21:
            label = d[i + 1]
            body, i = blocks(i + 2, True)
            if label in (0xFE, 0x01):
                out.append(body.decode("latin-1"))
            elif label == 0xFF and not (body[:11] in (b"NETSCAPE2.0", b"ANIMEXTS1.0") and len(body) == 14):
                raise Refused("GIF carries application metadata (XMP?); strip it")
            elif label not in (0xF9, 0xFF):
                raise Refused("GIF carries an unknown extension")
        elif d[i] == 0x2C:
            f = d[i + 9]
            _, i = blocks(i + 11 + (3 << ((f & 7) + 1) if f & 0x80 else 0), False)
        else:
            raise Refused("GIF is malformed")


def webp_texts(d, budget):
    end, i, out = 8 + struct.unpack("<I", d[4:8])[0], 12, []
    if end != len(d):
        raise Refused("WebP size does not match the file (truncated or data after the end)")
    while i < end:
        typ, n = d[i:i + 4], struct.unpack("<I", d[i + 4:i + 8])[0]
        if typ not in WEBP_OK or i + 8 + n > end:
            raise Refused(f"WebP chunk {typ.decode('latin-1')!r} is metadata scrub does not read, or is malformed")
        if typ == b"ICCP":
            out.append(d[i + 8:i + 8 + n].decode("latin-1"))
        i += 8 + n + (n & 1)
    return out


def ico_texts(d, budget):
    count, out, last = struct.unpack("<H", d[4:6])[0], [], 6
    if not count:
        raise Refused("ICO holds no image")
    for k in range(count):
        size, off = struct.unpack("<II", d[14 + 16 * k:22 + 16 * k])
        img, last = d[off:off + size], max(last, off + size, 22 + 16 * k)
        if img.startswith(b"\x89PNG\r\n\x1a\n"):
            out += png_texts(img, budget)
        elif img[:4] != b"\x28\0\0\0" or len(img) != size:
            raise Refused("ICO entry is neither a PNG nor a bitmap")
    if len(d) > last:
        raise Refused("data after the last ICO image")
    return out


IMAGES = {b"\x89PNG\r\n\x1a\n": png_texts, b"\xff\xd8\xff": jpeg_texts, b"GIF87a": gif_texts, b"GIF89a": gif_texts,
          b"\x00\x00\x01\x00": ico_texts}
