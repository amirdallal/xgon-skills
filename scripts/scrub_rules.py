"""scrub_rules: what scrub calls private, and how text is folded before it is matched. Part of scrub; keep it beside
scrub.py. Standard library only."""
import html, math, re, unicodedata
from collections import Counter
from pathlib import Path
from urllib.parse import unquote

SEG, WIN, OVER = 65536, 8192, 2048        # text is scanned in pieces of whole lines; long lines in overlapping windows
ENTROPY_MIN = 3.5

# ---- folding: what a reader sees as the same word becomes the same characters --------------------------------------
FOLD = {**dict.fromkeys(map(ord, "‘’‚‛′´"), "'"),
        **dict.fromkeys(map(ord, "“”„″"), '"'),
        **dict.fromkeys(map(ord, "‐‑‒–—―−﹣－"), "-"),
        **dict.fromkeys([*range(0, 9), 11, 12, *range(14, 32), 127, 0x85, 0x2028, 0x2029])}
PCT = re.compile(r"(?:%[0-9A-Fa-f]{2})+")
ESC = re.compile(r"\\u([0-9A-Fa-f]{4})|\\x([0-9A-Fa-f]{2})")
SPACES, TAGS, CAMEL = re.compile(r"[^\S\n]+"), re.compile(r"<[^<>\n]{0,300}>"), re.compile(r"(?<=[a-z])(?=[A-Z])")
NONWORD, BS_ESC = re.compile(r"(?<!\d)[\W_]+|[\W_]+(?!\d)"), re.compile(r"\\[nrt]")  # digit-run-digit kept
_MARKS = None


def strip_marks(t):
    """Drop combining marks and invisible format characters (zero-width, soft hyphen, bidi, tags)."""
    global _MARKS
    if _MARKS is None:
        cps = [c for c in [*range(0x80, 0x30000), *range(0xE0000, 0xE1000)]
               if unicodedata.category(chr(c)) in ("Mn", "Me", "Cf")]
        runs, a = [], cps[0]
        for p, c in zip(cps, cps[1:] + [None]):
            if c != p + 1:
                runs.append(f"{re.escape(chr(a))}-{re.escape(chr(p))}")
                a = c
        _MARKS = re.compile("[" + "".join(runs) + "]")
    return _MARKS.sub("", t)


def normalise(t):
    """The text a reader sees: entities, %XX and \\u escapes decoded, compatibility forms folded (NFKD, no accents,
    no invisible characters, straight quotes and dashes), runs of spaces collapsed. Line breaks are kept."""
    t = t.replace("\r\n", "\n").replace("\r", "\n")
    if "&" in t:
        t = html.unescape(t)
    if "%" in t:
        t = PCT.sub(lambda m: unquote(m.group(0), errors="replace"), t)
    if "\\" in t:
        t = ESC.sub(lambda m: chr(int(m.group(1) or m.group(2), 16)), t)
    if not t.isascii():
        t = strip_marks(unicodedata.normalize("NFKD", t))
    return SPACES.sub(" ", t.translate(FOLD))


def squash(t):
    """Words only: tags and escapes removed, camelCase split, every run of punctuation, `_` or space made one space."""
    if "<" in t:
        t = TAGS.sub("", t)
    return NONWORD.sub(" ", CAMEL.sub(" ", BS_ESC.sub(" ", t)))


def segments(t):
    """(first line, text) pieces: whole lines packed up to SEG characters, each piece repeating the previous piece's last
    two lines so a name wrapped across the cut is still whole; a line longer than WIN is cut into overlapping windows,
    the first one carrying the two lines before it and the next piece carrying the line's tail."""
    buf, start, size = [], 1, 0
    for n, line in enumerate(t.split("\n"), 1):
        if len(line) > WIN:
            head = buf[-2:]
            if buf:
                yield start, "\n".join(buf)
            for i in range(0, max(len(line) - OVER, 1), WIN - OVER):
                yield (n - len(head), "\n".join(head + [line[:WIN]])) if i == 0 else (n, line[i:i + WIN])
            buf, start, size = [line[-OVER:]], n, OVER
            continue
        if buf and size + len(line) > SEG:
            yield start, "\n".join(buf)
            buf, start = buf[-2:], n - len(buf[-2:])
            size = sum(map(len, buf))
        buf.append(line)
        size += len(line) + 1
    if buf:
        yield start, "\n".join(buf)


# ---- secrets ---------------------------------------------------------------------------------------------------------
def entropy(s):
    n = len(s)
    return -sum(c / n * math.log2(c / n) for c in Counter(s).values())


def random_enough(v):
    """High entropy for the value's own alphabet: hex and digit-only values cannot reach the mixed-case threshold."""
    if v.isdigit():
        return len(v) >= 16 and entropy(v) > 2.8
    if re.fullmatch(r"[0-9a-fA-F]+", v):
        return entropy(v) > 2.9
    return entropy(v) > ENTROPY_MIN


SECRETS = [  # (name, regex, optional check on the match). Written so that this file does not match itself.
    ("private-key", re.compile(r"-{4,5} ?BEGIN[ A-Z0-9]*PRIVATE KEY(?: BLOCK)? ?-{4,5}"), None),
    ("putty-private-key", re.compile(r"PuTTY-User-Key-File-\d"), None),
    ("age-secret-key", re.compile(r"AGE-SECRET-KEY-1[0-9A-Z]{20,}"), None),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), None),
    ("github-token", re.compile(r"\bgh[opsur]_[A-Za-z0-9]{30,}"), None),
    ("github-pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}"), None),
    ("gitlab-token", re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}"), None),
    ("stripe-key", re.compile(r"\b(?:sk|rk)_(?:live|test)_[0-9A-Za-z]{10,}"), None),
    ("stripe-webhook-secret", re.compile(r"\bwhsec_[0-9A-Za-z+/=]{16,}"), None),
    ("slack-token", re.compile(r"\bxox[abprs]-[0-9A-Za-z-]{10,}|\bxapp-\d-[A-Za-z0-9-]{20,}"), None),
    ("slack-webhook", re.compile(r"https://hooks\.slack\.com/(?:services|workflows|triggers)/[A-Za-z0-9/_-]{20,}"), None),
    ("anthropic-key", re.compile(r"\bsk-ant-[0-9A-Za-z_-]{20,}"), None),
    ("openai-key", re.compile(r"\bsk-(?:proj|svcacct|admin)-[0-9A-Za-z_-]{20,}"), None),
    ("openai-key-legacy", re.compile(r"\bsk-[A-Za-z0-9]{32,}"), None),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}"), None),
    ("google-oauth-secret", re.compile(r"\bGOCSPX-[0-9A-Za-z_-]{20,}"), None),
    ("google-access-token", re.compile(r"\bya29\.[0-9A-Za-z_-]{20,}"), None),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), None),
    ("resend-key", re.compile(r"\bre_[A-Za-z0-9_]{24,}"),
     lambda v: re.search(r"[A-Z]", v) and re.search(r"\d", v) and entropy(v) > ENTROPY_MIN),
    ("sendgrid-key", re.compile(r"\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{30,}"), None),
    ("npm-token", re.compile(r"\bnpm_[A-Za-z0-9]{36}"), None),
    ("pypi-token", re.compile(r"\bpypi-AgE[A-Za-z0-9_-]{40,}"), None),
    ("huggingface-token", re.compile(r"\bhf_[A-Za-z0-9]{30,}"), None),
    ("shopify-token", re.compile(r"\bshp(?:at|ss|ca|pa)_[a-fA-F0-9]{32}"), None),
    ("telegram-bot-token", re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_-]{30,}"), None),
    ("supabase-secret", re.compile(r"\bsb_secret_[A-Za-z0-9_-]{20,}"), None),
    ("twilio-api-key", re.compile(r"\bSK[0-9a-f]{32}\b"), None),
    ("plaid-access-token", re.compile(r"\baccess-(?:production|development|sandbox)-[0-9a-f]{8}-[0-9a-f-]{27}"), None),
    ("jwk-private", re.compile(r"\"d\"\s*:\s*\"[A-Za-z0-9_-]{32,}\""), None),
]
# NAME= / name: / "apiKey": / NAME: string = / NAME ?? / NAME := / 'name' => for TOKEN, KEY, SECRET, PASSWORD, PASS,
# PWD, PRIVATE with an optional short suffix (SECRET_KEY_BASE, API_KEY_V2), and --token / --password flags.
_VALUE = r"[\"']?(?:\$\{\w+:-)?([A-Za-z0-9_\-+/=.~!@#$%^&*]{16,})"
ASSIGNED = re.compile(r"(?<![A-Za-z0-9_.-])([A-Za-z0-9_.-]*(?:TOKEN|KEY|SECRET|PASSWORD|PASSWD|PASS|PWD|PRIVATE)"
                      r"(?:[_-][A-Za-z0-9]{1,8})?)[\"']?(?:[ \t]*:[ \t]*[A-Za-z]\w*)?[ \t]*(?::=|=>|[:=]|\?\?|\|\|)"
                      r"[ \t]*" + _VALUE, re.I)
FLAG = re.compile(r"(?<![\w-])(--?(?:token|password|passwd|api[-_]?key|secret|auth))[= ]+" + _VALUE, re.I)
BEARER = re.compile(r"\b(Bearer|Basic)[ \t]+([A-Za-z0-9._~+/=-]{16,})")
PUBLIC_NAME = re.compile(r"(?i)publishable|public|site_?key|anon|cache_?key")
_PART = r"(?:[A-Z]?[a-z]+\d*|[A-Z]+|\d+)"
NOT_A_VALUE = re.compile(r"[A-Za-z_$]+(?:\.[A-Za-z_$]+)+|\$?[A-Z]+(?:_[A-Z0-9]+)+|pk_(?:live|test)_\w+"  # code, env names
                         r"|[A-Za-z][a-z]{2,}(?:[A-Z][a-z]+)+"                                      # camelCase words
                         rf"|{_PART}(?:[-_.]{_PART})+"                                              # kebab, snake
                         r"|(?:~|\.{1,2})?/?\.?[a-z0-9][a-z0-9._-]*(?:/\.?[a-z0-9][a-z0-9._-]*)+")   # paths
URL_CREDS = re.compile(r"(?<![\w+.-])[A-Za-z][A-Za-z0-9+.-]{1,20}://[^\s/:@'\"]{0,64}:([^\s/@'\"]{1,128})@[\w.\[-]")
URL_TOKEN = re.compile(r"(?<![\w+.-])[A-Za-z][A-Za-z0-9+.-]{1,20}://([A-Za-z0-9_-]{20,})@[\w.\[-]")
CLI_CREDS = re.compile(r"(?<![\w-])(?:-u|--user)[ \t]+[\"']?[^\s:'\"]+:([^\s'\"@]{6,})")
PLACEHOLDER = re.compile(r"\$\{?\w+\}?|<[^>]*>|\[[^\]]*\]|\{\{?[^}]*\}?\}|\*+|x+|\.+|%s|your[\w-]*|(?:pass(?:word)?|"
                         r"passwd|pwd|secret|changeme|postgres|user|example|guest|root|admin|test)\d*", re.I)


def secret_hits(text):
    for name, rx, ok in SECRETS:
        for m in rx.finditer(text):
            if ok is None or ok(m.group(0)):
                yield name, m.group(0), m.start()
                break
    for rx in (ASSIGNED, FLAG):
        for m in rx.finditer(text):
            v = m.group(2)
            if random_enough(v) and not NOT_A_VALUE.fullmatch(v) and not PUBLIC_NAME.search(m.group(1)):
                yield "assigned-" + m.group(1).upper().lstrip("-"), v, m.start(2)
    for m in BEARER.finditer(text):
        if random_enough(m.group(2)) and not NOT_A_VALUE.fullmatch(m.group(2)):
            yield "authorization-" + m.group(1).lower(), m.group(2), m.start(2)
    for kind, rx in (("url-credentials", URL_CREDS), ("cli-credentials", CLI_CREDS)):
        for m in rx.finditer(text):
            if not PLACEHOLDER.fullmatch(m.group(1)):
                yield kind, m.group(1), m.start(1)
    for m in URL_TOKEN.finditer(text):
        if random_enough(m.group(1)):
            yield "url-token", m.group(1), m.start(1)


# ---- built-in contact and path rules: on with or without a blocklist ------------------------------------------------
NOT_EMAIL = re.compile(r"(?:^|\.)(?:example\.(?:com|org|net)|noreply\.github\.com|test|example|invalid|localhost|"
                       r"png|jpe?g|gif|svg|webp|avif|ico|js|mjs|cjs|ts|tsx|jsx|css|json|md|html?|py|map|zip)$", re.I)


def fiction(s):
    """555-01xx numbers are reserved for fiction; 214748xxxx is the 32-bit integer limit (CSS z-index), not a phone."""
    d = re.sub(r"\D", "", s)[-10:]
    return "55501" in d or d.startswith("214748")


def nanp_ok(m, text):
    """Separators must agree (222.8671875 is a number, not a phone), and a bare 10-digit value after `=` or `:` is a
    constant in code."""
    s1, s2 = m.group(2), m.group(4)
    if m.group(1).startswith("(") != m.group(1).endswith(")"):
        return False
    if not m.group(1).startswith("(") and s1 != s2 and not (s1 == "-" and s2 == ""):
        return False
    if not s1 and not s2 and re.search(r"(?:[=:]\s?|0x)$", text[max(0, m.start() - 2):m.start()]):
        return False
    return not fiction(m.group(0))


def e164_ok(m, text):
    seps = {c for c in re.findall(r"[ .-]", m.group(0))}
    return 8 <= len(re.sub(r"\D", "", m.group(0))) <= 15 and not ("." in seps and len(seps) > 1) and not fiction(m.group(0))


_NOBODY = r"(?:you|your-?name|user|username|name|me|example|public|default|runner|shared|node|app|ubuntu|vscode)\b"
BUILTIN = [  # (kind, regex, check(match, text) or None)
    ("email", re.compile(r"(?<![\w.%+-])[\w.%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,24}\b"),
     lambda m, t: not (re.match(r"(?i)no-?reply@|git@", m.group(0)) or NOT_EMAIL.search(m.group(0).rsplit("@", 1)[1]))),
    ("phone", re.compile(r"(?<![\w.+])(\(?[2-9]\d{2}\)?)([ .-]?)([2-9]\d{2})([ .-]?)(\d{4})(?!\w|\.\d)"), nanp_ok),
    ("phone", re.compile(r"(?<![\w+])\+\d{1,3}(?:[ .()-]{0,2}\d{1,4}){2,5}(?!\d)"), e164_ok),
    ("home-path", re.compile(rf"(?i)(?<![\w])[a-z]:[\\/]+(?:(?:users|documents and settings)[\\/]+(?![<$%{{]|{_NOBODY})"
                             r"|(?:dev|tmp)[\\/])"), None),
    ("home-path", re.compile(rf"(?<![\w.~-])(?:/Users/|/home/(?=[\w.-]+/))(?!{_NOBODY}|[<$%{{])[\w.-]+"), None),
    ("home-path", re.compile(r"(?<![\w.~-])/mnt/[a-z]/|(?<![\w.~-])/[a-z]/(?:Users|dev|tmp)/|~/\.claude\b"), None),
]
SECRET_NAME = re.compile(r"(?i)\.env(?:rc|[._-](?!(?:example|sample|template)$).+)?|.+\.env|env\.(?:local|dev|"
                         r"development|prod|production|staging|test)(?:\..*)?|\.dev\.vars.*|\.npmrc|\.pypirc|\.netrc|"
                         r"\.htpasswd|\.git-credentials|credentials(?:\.json)?|.+\.tfvars|kubeconfig|"
                         r"id_(?:rsa|dsa|ecdsa|ed25519).*|.+\.(?:pem|key|p12|pfx|jks|keystore|ppk)")


# ---- the blocklist ---------------------------------------------------------------------------------------------------
class BlocklistError(Exception):
    """The blocklist cannot be trusted as written; scrub stops instead of scanning with fewer rules."""


def glob_rx(pat):
    """Matched at any depth unless it starts with '/', and everything under a matched folder matches too.
    `**/` = zero or more folders, `**` = anything, `*` = anything but '/', `?` = one character but '/'."""
    pat = pat.replace("\\", "/").rstrip("/")
    root, pat = pat.startswith("/"), pat.lstrip("/")
    out, i = [], 0
    while i < len(pat):
        if pat.startswith("**/", i):
            out.append("(?:.*/)?"); i += 3
        elif pat.startswith("**", i):
            out.append(".*"); i += 2
        elif pat[i] == "*":
            out.append("[^/]*"); i += 1
        elif pat[i] == "?":
            out.append("[^/]"); i += 1
        else:
            out.append(re.escape(pat[i])); i += 1
    return re.compile(("^" if root else "^(?:.*/)?") + "".join(out) + "(?:/.*)?$", re.I)


def plain_rx(term):
    """A plain rule matches its words with any separator (or none) between them: space, newline, `_`, `-`, `.`."""
    words = re.findall(r"[^\W_]+", normalise(term))
    return r"[\W_]*".join(map(re.escape, words)) if words else re.escape(term)


def anchored(body):
    """`[x]+rest` gets a `(?<![x])` guard so a long run of x is tried once, not once per character (no O(n^2))."""
    m = re.match(r"(\[(?:\\.|[^\]\\])+\])[+*]", body)
    return f"(?<!{m.group(1)}){body}" if m else body


class Blocklist:
    """Lines: `# comment`, `re:REGEX`, `path:GLOB`, `allow:TEXT`, or a plain name. Prefixes in any case."""

    def __init__(self, path=None, allows_only=False):
        self.rules, self.allows, self.paths = [], [], []
        if path is None:
            return
        try:
            lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
        except (OSError, UnicodeDecodeError) as e:
            raise BlocklistError(f"cannot read {path} as UTF-8 text ({type(e).__name__})") from None
        for n, raw in enumerate(lines, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if re.search(r"\s#", line):
                raise BlocklistError(f"{path}:{n}: put comments on their own line (`#` must start the line)")
            m = re.match(r"(?i)(re|path|allow):\s*(.*)", line)
            kind, body = (m.group(1).lower(), m.group(2).strip()) if m else ("plain", line)
            if not body or (allows_only and kind != "allow"):
                raise BlocklistError(f"{path}:{n}: {'only allow: lines here' if body else 'empty rule'}")
            if kind == "allow":
                self.allows.append((normalise(body).lower(), squash(normalise(body)).lower().strip()))
            elif kind == "path":
                self.paths.append((line, glob_rx(body)))
            else:
                if kind == "re" and (normalise(body) != body or re.search(r"(?<!\\)(?<!\[)\^|(?<!\\)\$|\\[ntrfvAZ]"
                                                                          r"| \{|\\s(?:\\s|\{[2-9]|\+\\s)", body)):
                    raise BlocklistError(f"{path}:{n}: this re: rule can never match: scrub matches one line of text "
                                         "with accents, dashes and quotes folded and runs of spaces, tabs and "
                                         "line breaks made one space, without ^, $, \\A or \\Z anchors, so write "
                                         "the rule that way")
                first = re.findall(r"[^\W_]+", normalise(body))[:1] if kind == "plain" else []
                try:
                    rx = re.compile(anchored(plain_rx(body) if kind == "plain" else body), re.I)
                except re.error as e:
                    raise BlocklistError(f"{path}:{n}: bad regex: {e}") from None
                self.rules.append((line, rx, first[0].lower() if first else None))
        if not allows_only and not self.rules:
            raise BlocklistError(f"{path} has no rules: refusing to scan with an empty blocklist")

    @staticmethod
    def _edges_ok(low, i, j, squashed):
        left, right, after = low[i - 1:i], low[j:j + 1], low[j + 1:j + 2]
        if squashed:
            return not left.isalnum() and not right.isalnum()
        return (not re.match(r"[a-z0-9._@-]", left) and not re.match(r"[a-z0-9_-]", right)
                and not (right == "." and re.match(r"[a-z0-9]", after)))

    def _stands_alone(self, a, low):
        i = low.find(a)
        while i != -1:
            if self._edges_ok(low, i, i + len(a), False):
                return True
            i = low.find(a, i + 1)
        return False

    def allowed(self, low, start, end, squashed=False, flat_low=None):
        """A hit is allowed only inside an allow: text that stands on its own: not a subdomain of it, not followed by
        `.`+letter (allowed.evil), not after `@`, `_`, `-` or `.`. A hit in the words-only copy is allowed only if the
        allow text also stands on its own in the real text."""
        for full, sq in self.allows:
            a = sq if squashed else full
            i = low.find(a, max(0, end - len(a)))
            while i != -1 and i <= start:
                if end <= i + len(a) and self._edges_ok(low, i, i + len(a), squashed):
                    if not squashed or self._stands_alone(full, flat_low):
                        return True
                i = low.find(a, i + 1)
        return False

    def hits(self, text, squashed=False, flat_low=None):
        low = text.lower()
        for label, rx, first in self.rules:
            if first and first not in low:
                continue
            for m in rx.finditer(text):
                if not self.allowed(low, m.start(), m.end(), squashed, flat_low):
                    yield label, m
