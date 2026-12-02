# -*- coding: utf-8 -*-
"""
RdX Explorer - leitores de DOCX e PDF em Python puro (só biblioteca padrão).

O resultado é uma lista de "blocos" prontos para a tela de leitura:
  {"t": "p",   "runs": [(texto, estilo)], "scale": 1.0, "align": "l|c|r", "indent": 0, "label": ""}
  {"t": "sp"}                         espaço entre parágrafos
  {"t": "sep", "text": "Página 3"}    separador / quebra de página
estilo: 0 normal, 1 negrito, 2 itálico, 3 negrito+itálico
"""
import mmap
import math
import os
import re
import threading
import unicodedata
import zipfile
import zlib
import xml.etree.ElementTree as ET

try:
    from rdx_i18n import T
except Exception:          # sem o módulo de traduções, fica em português
    def T(s):
        return s

LOGGER = None


def _log(msg):
    try:
        if LOGGER:
            LOGGER(msg)
    except Exception:
        pass


MAX_XML = 96 * 1024 * 1024
MAX_STREAM = 64 * 1024 * 1024
MAX_BLOCKS = 300000


class DocError(Exception):
    pass


# ==========================================================================
# DOCX
# ==========================================================================
WNS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _w(t):
    return "{%s}%s" % (WNS, t)


def _tag(el):
    t = el.tag
    return t.rsplit("}", 1)[-1] if isinstance(t, str) else ""


def _val(el, default=None):
    if el is None:
        return default
    return el.get(_w("val"), default)


def _on(el):
    """Propriedade booleana (<w:b/>): ligada se existir e val não for 0/false/off."""
    if el is None:
        return None
    v = el.get(_w("val"))
    if v is None:
        return True
    return v.lower() not in ("0", "false", "off", "none")


class _Styles:
    def __init__(self, root):
        self.s = {}
        if root is None:
            return
        for st in root.iter(_w("style")):
            sid = st.get(_w("styleId"))
            if not sid:
                continue
            ppr = st.find(_w("pPr"))
            rpr = st.find(_w("rPr"))
            d = {"name": (_val(st.find(_w("name"))) or "").lower(),
                 "based": _val(st.find(_w("basedOn"))),
                 "b": _on(rpr.find(_w("b"))) if rpr is not None else None,
                 "i": _on(rpr.find(_w("i"))) if rpr is not None else None,
                 "outline": None, "num": None}
            if ppr is not None:
                o = ppr.find(_w("outlineLvl"))
                if o is not None:
                    try:
                        d["outline"] = int(_val(o))
                    except (TypeError, ValueError):
                        pass
                np_ = ppr.find(_w("numPr"))
                if np_ is not None:
                    nid = _val(np_.find(_w("numId")))
                    if nid is not None:
                        d["num"] = (nid, _val(np_.find(_w("ilvl")), "0"))
            self.s[sid] = d

    def _chain(self, sid):
        seen = 0
        while sid and sid in self.s and seen < 12:
            yield self.s[sid]
            sid = self.s[sid]["based"]
            seen += 1

    def flag(self, sid, key):
        for d in self._chain(sid):
            if d[key] is not None:
                return d[key]
        return None

    def numpr(self, sid):
        for d in self._chain(sid):
            if d["num"]:
                return d["num"]
        return None

    def heading_level(self, sid):
        """0 = título, 1..9 = Heading N, None = parágrafo comum."""
        for d in self._chain(sid):
            name = d["name"]
            if name.startswith("heading "):
                try:
                    return int(name.split()[1])
                except (IndexError, ValueError):
                    return 2
            if name == "title":
                return 0
            if name == "subtitle":
                return 2
            if d["outline"] is not None and d["outline"] < 9:
                return d["outline"] + 1
        return None


def _letters(n, upper):
    s = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(97 + r) + s
    return s.upper() if upper else s


def _roman(n, upper):
    vals = [(1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"),
            (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")]
    out = ""
    for v, r in vals:
        while n >= v:
            out += r
            n -= v
    return out.upper() if upper else out


def _numfmt(fmt, n):
    if fmt == "lowerLetter":
        return _letters(n, False)
    if fmt == "upperLetter":
        return _letters(n, True)
    if fmt == "lowerRoman":
        return _roman(n, False)
    if fmt == "upperRoman":
        return _roman(n, True)
    if fmt == "decimalZero":
        return "%02d" % n
    return str(n)


class _Numbering:
    def __init__(self, root):
        self.abs = {}
        self.num = {}
        self.counters = {}
        if root is None:
            return
        for an in root.iter(_w("abstractNum")):
            aid = an.get(_w("abstractNumId"))
            lv = {}
            for l in an.findall(_w("lvl")):
                try:
                    il = int(l.get(_w("ilvl"), "0"))
                except ValueError:
                    continue
                start = _val(l.find(_w("start")), "1")
                try:
                    start = int(start)
                except ValueError:
                    start = 1
                lv[il] = (_val(l.find(_w("numFmt")), "decimal"), _val(l.find(_w("lvlText")), "%1."), start)
            self.abs[aid] = lv
        for n in root.iter(_w("num")):
            nid = n.get(_w("numId"))
            a = _val(n.find(_w("abstractNumId")))
            if nid is not None:
                self.num[nid] = a

    def label(self, num):
        nid, il = num
        try:
            il = int(il)
        except (TypeError, ValueError):
            il = 0
        lv = self.abs.get(self.num.get(nid), {})
        cur = lv.get(il)
        cnt = self.counters.setdefault(nid, {})
        for k in [k for k in cnt if k > il]:
            del cnt[k]
        start = cur[2] if cur else 1
        cnt[il] = cnt.get(il, start - 1) + 1
        fmt, text, _s = cur or ("decimal", "%1.", 1)
        if fmt == "bullet":
            return "•" if il == 0 else "–"
        if fmt == "none":
            return ""

        def sub(m):
            k = int(m.group(1)) - 1
            f = lv.get(k, ("decimal", "", 1))[0]
            return _numfmt(f, cnt.get(k, 1))
        return re.sub(r"%(\d)", sub, text)


class DocxReader:
    def __init__(self, path, loader):
        self.path = path
        self.L = loader
        self.blocks = loader.blocks
        self.styles = _Styles(None)
        self.numbering = _Numbering(None)
        self.last_sp = True

    @staticmethod
    def _xml(z, name):
        info = z.getinfo(name)
        if info.file_size > MAX_XML:
            raise DocError(T("Documento grande demais para abrir aqui"))
        return ET.fromstring(z.read(name))

    def run(self):
        try:
            z = zipfile.ZipFile(self.path)
        except zipfile.BadZipFile:
            raise DocError(T("Arquivo .docx inválido (se for um .doc antigo, salve como .docx)"))
        with z:
            names = set(z.namelist())
            if "word/document.xml" not in names:
                raise DocError(T("Arquivo .docx inválido"))
            doc = self._xml(z, "word/document.xml")
            if "word/styles.xml" in names:
                self.styles = _Styles(self._xml(z, "word/styles.xml"))
            if "word/numbering.xml" in names:
                self.numbering = _Numbering(self._xml(z, "word/numbering.xml"))
        body = doc.find(_w("body"))
        if body is None:
            raise DocError(T("Documento vazio"))
        self._body(body)
        if not any(b["t"] == "p" for b in self.blocks):
            self.L.msg = T("Documento sem texto")

    # ---- estrutura ----
    def _body(self, body):
        for el in body:
            if len(self.blocks) > MAX_BLOCKS or self.L.cancel:
                return
            t = _tag(el)
            if t == "p":
                self._para(el)
            elif t == "tbl":
                self._table(el)
            elif t == "sdt":
                c = el.find(_w("sdtContent"))
                if c is not None:
                    self._body(c)

    def _para_info(self, p):
        ppr = p.find(_w("pPr"))
        sid = jc = num = None
        ind = 0.0
        outline = None
        if ppr is not None:
            sid = _val(ppr.find(_w("pStyle")))
            jc = _val(ppr.find(_w("jc")))
            np_ = ppr.find(_w("numPr"))
            if np_ is not None:
                nid = _val(np_.find(_w("numId")))
                if nid is not None and nid != "0":
                    num = (nid, _val(np_.find(_w("ilvl")), "0"))
            ie = ppr.find(_w("ind"))
            if ie is not None:
                left = ie.get(_w("left")) or ie.get(_w("start"))
                try:
                    ind = int(left) / 20.0
                except (TypeError, ValueError):
                    ind = 0.0
            o = ppr.find(_w("outlineLvl"))
            if o is not None:
                try:
                    outline = int(_val(o))
                except (TypeError, ValueError):
                    pass
        if num is None and sid:
            n2 = self.styles.numpr(sid)
            if n2 and n2[0] != "0":
                num = n2
        level = self.styles.heading_level(sid)
        if level is None and outline is not None and outline < 9:
            level = outline + 1
        b = self.styles.flag(sid, "b") if sid else None
        i = self.styles.flag(sid, "i") if sid else None
        runs = []
        self._collect(p, runs, b, i)
        align = {"center": "c", "right": "r", "end": "r"}.get(jc, "l")
        return runs, {"level": level, "align": align, "num": num, "ind": ind}

    @staticmethod
    def _add(runs, text, style):
        if not text:
            return
        if runs and runs[-1][1] == style and runs[-1][0] != "\f":
            runs[-1][0] += text
        else:
            runs.append([text, style])

    def _collect(self, el, runs, b, i):
        for ch in el:
            t = _tag(ch)
            if t == "r":
                rb, ri = b, i
                rpr = ch.find(_w("rPr"))
                if rpr is not None:
                    xb = rpr.find(_w("b"))
                    xi = rpr.find(_w("i"))
                    rs = _val(rpr.find(_w("rStyle")))
                    if rs:
                        sb, si = self.styles.flag(rs, "b"), self.styles.flag(rs, "i")
                        if sb is not None:
                            rb = sb
                        if si is not None:
                            ri = si
                    if xb is not None:
                        rb = _on(xb)
                    if xi is not None:
                        ri = _on(xi)
                style = (1 if rb else 0) | (2 if ri else 0)
                for c in ch:
                    ct = _tag(c)
                    if ct == "t":
                        self._add(runs, c.text or "", style)
                    elif ct == "tab":
                        self._add(runs, "    ", style)
                    elif ct in ("br", "cr"):
                        if c.get(_w("type")) == "page":
                            runs.append(["\f", 0])
                        else:
                            self._add(runs, "\n", style)
                    elif ct == "noBreakHyphen":
                        self._add(runs, "-", style)
                    elif ct in ("drawing", "pict", "object"):
                        if not (runs and runs[-1][0].endswith("[imagem]")):
                            self._add(runs, "[imagem]", 2)
            elif t in ("hyperlink", "smartTag", "ins", "fldSimple", "customXml", "moveTo", "sdtContent"):
                self._collect(ch, runs, b, i)
            elif t == "sdt":
                c = ch.find(_w("sdtContent"))
                if c is not None:
                    self._collect(c, runs, b, i)

    def _gap(self):
        if not self.last_sp:
            self.blocks.append({"t": "sp"})
            self.last_sp = True

    def _para(self, p):
        runs, info = self._para_info(p)
        segs = [[]]
        for r in runs:
            if r[0] == "\f":
                segs.append([])
            else:
                segs[-1].append(r)
        for k, seg in enumerate(segs):
            if k > 0:
                self.blocks.append({"t": "sep", "text": ""})
                self.last_sp = True
            text = "".join(r[0] for r in seg)
            if not text.strip():
                if k == 0 and len(segs) == 1:
                    self._gap()
                continue
            level = info["level"]
            scale = 1.0
            bold = 0
            if level is not None:
                scale = {0: 1.6, 1: 1.45, 2: 1.3, 3: 1.15}.get(level, 1.05)
                bold = 1
                self._gap()
            label = ""
            ind = min(200.0, info["ind"] * 1.2)
            if info["num"]:
                label = self.numbering.label(info["num"])
                try:
                    ind += 22 * int(info["num"][1])
                except (TypeError, ValueError):
                    pass
            self.blocks.append({"t": "p", "runs": [(r[0], r[1] | bold) for r in seg], "scale": scale,
                                "align": info["align"], "indent": ind, "label": label})
            self.last_sp = False

    def _table(self, tbl):
        for tr in tbl.findall(_w("tr")):
            cells = []
            for tc in tr.findall(_w("tc")):
                cruns = []
                for p in tc.iter(_w("p")):
                    r, _i = self._para_info(p)
                    r = [x for x in r if x[0] != "\f"]
                    if r and cruns:
                        cruns.append(["  ", 0])
                    cruns.extend(r)
                if "".join(x[0] for x in cruns).strip():
                    cells.append(cruns)
            if not cells:
                continue
            runs = []
            for k, c in enumerate(cells):
                if k:
                    runs.append(("  │  ", 0))
                runs.extend((x[0], x[1]) for x in c)
            self.blocks.append({"t": "p", "runs": runs, "scale": 1.0, "align": "l", "indent": 0, "label": ""})
            self.last_sp = False
        self._gap()


# ==========================================================================
# PDF
# ==========================================================================
class Name(str):
    __slots__ = ()


class Kw(str):
    __slots__ = ()


class Ref:
    __slots__ = ("n", "g")

    def __init__(self, n, g=0):
        self.n = n
        self.g = g


class Stream:
    __slots__ = ("d", "start", "end")

    def __init__(self, d, start, end):
        self.d = d
        self.start = start
        self.end = end


_WS = frozenset(b"\x00\t\n\x0c\r ")
_DELIM = frozenset(b"()<>[]{}/%")
_TOKEN = re.compile(rb"[^\x00\t\n\x0c\r ()<>\[\]{}/%]+")
_REF = re.compile(rb"(\d{1,10})[\x00\t\n\x0c\r ]+(\d{1,5})[\x00\t\n\x0c\r ]+R(?![A-Za-z0-9])")
_NAME_ESC = re.compile(rb"#([0-9A-Fa-f]{2})")
_OCT = frozenset(b"01234567")
_ESC = {110: 10, 114: 13, 116: 9, 98: 8, 102: 12}


def _skip_ws(buf, i, n):
    while i < n:
        c = buf[i]
        if c in _WS:
            i += 1
        elif c == 37:
            while i < n and buf[i] not in (10, 13):
                i += 1
        else:
            break
    return i


def parse_value(buf, i, n, refs=True):
    i = _skip_ws(buf, i, n)
    if i >= n:
        raise IndexError("fim")
    c = buf[i]
    if c == 47:  # /Nome
        j = i + 1
        while j < n and buf[j] not in _WS and buf[j] not in _DELIM:
            j += 1
        raw = bytes(buf[i + 1:j])
        if b"#" in raw:
            raw = _NAME_ESC.sub(lambda m: bytes([int(m.group(1), 16)]), raw)
        return Name(raw.decode("latin-1")), j
    if c == 40:  # (string)
        depth = 1
        j = i + 1
        out = bytearray()
        while j < n:
            ch = buf[j]
            if ch == 92:
                j += 1
                if j >= n:
                    break
                e = buf[j]
                if e in _ESC:
                    out.append(_ESC[e])
                    j += 1
                elif e in _OCT:
                    k, v, cnt = j, 0, 0
                    while k < n and cnt < 3 and buf[k] in _OCT:
                        v = v * 8 + buf[k] - 48
                        k += 1
                        cnt += 1
                    out.append(v & 255)
                    j = k
                elif e == 13:
                    j += 1
                    if j < n and buf[j] == 10:
                        j += 1
                elif e == 10:
                    j += 1
                else:
                    out.append(e)
                    j += 1
            elif ch == 40:
                depth += 1
                out.append(ch)
                j += 1
            elif ch == 41:
                depth -= 1
                j += 1
                if depth == 0:
                    break
                out.append(ch)
            else:
                out.append(ch)
                j += 1
        return bytes(out), j
    if c == 60:  # < ou <<
        if i + 1 < n and buf[i + 1] == 60:
            d = {}
            j = i + 2
            while True:
                j = _skip_ws(buf, j, n)
                if j >= n:
                    return d, j
                if buf[j] == 62:
                    return d, (j + 2 if buf[j + 1:j + 2] == b">" else j + 1)
                k, j = parse_value(buf, j, n, refs)
                if not isinstance(k, Name):
                    continue
                j = _skip_ws(buf, j, n)
                if j >= n or buf[j] == 62:
                    d[str(k)] = None
                    continue
                v, j = parse_value(buf, j, n, refs)
                d[str(k)] = v
        e = buf.find(b">", i)
        if e < 0:
            e = n
        hx = re.sub(rb"[^0-9A-Fa-f]", b"", bytes(buf[i + 1:e]))
        if len(hx) % 2:
            hx += b"0"
        return bytes.fromhex(hx.decode("ascii")), e + 1
    if c == 91:  # [array]
        arr = []
        j = i + 1
        while True:
            j = _skip_ws(buf, j, n)
            if j >= n:
                break
            if buf[j] == 93:
                j += 1
                break
            v, j = parse_value(buf, j, n, refs)
            arr.append(v)
        return arr, j
    if c in _DELIM:
        return Kw(chr(c)), i + 1
    m = _TOKEN.match(buf, i)
    if not m:
        return Kw(chr(c)), i + 1
    tok = m.group()
    j = m.end()
    if refs and tok.isdigit():
        m2 = _REF.match(buf, i)
        if m2:
            return Ref(int(m2.group(1)), int(m2.group(2))), m2.end()
    if tok == b"true":
        return True, j
    if tok == b"false":
        return False, j
    if tok == b"null":
        return None, j
    try:
        if b"." in tok:
            return float(tok), j
        return int(tok), j
    except ValueError:
        return Kw(tok.decode("latin-1")), j


# ---- filtros ----
def _inflate(data, limit):
    d = zlib.decompressobj()
    try:
        return d.decompress(data, limit)
    except zlib.error:
        d = zlib.decompressobj()
        out = bytearray()
        for k in range(0, len(data), 128):
            try:
                out += d.decompress(data[k:k + 128])
            except zlib.error:
                break
            if len(out) > limit:
                break
        return bytes(out)


def _lzw(data, early=1):
    out = bytearray()
    table = [bytes([k]) for k in range(256)] + [b"", b""]
    bits, nb, pos, prev = 9, 0, 0, None
    acc = 0
    for byte in data:
        acc = (acc << 8) | byte
        nb += 8
        while nb >= bits:
            code = (acc >> (nb - bits)) & ((1 << bits) - 1)
            nb -= bits
            acc &= (1 << nb) - 1
            if code == 256:
                table = table[:258]
                bits = 9
                prev = None
                continue
            if code == 257:
                return bytes(out)
            if prev is None:
                if code >= len(table):
                    return bytes(out)
                entry = table[code]
            else:
                if code < len(table):
                    entry = table[code]
                elif code == len(table):
                    entry = prev + prev[:1]
                else:
                    return bytes(out)
                table.append(prev + entry[:1])
            out += entry
            prev = entry
            ln = len(table) + early
            bits = 9 if ln < 512 else 10 if ln < 1024 else 11 if ln < 2048 else 12
            if len(out) > MAX_STREAM:
                return bytes(out)
    return bytes(out)


def _predict(data, p):
    if not isinstance(p, dict):
        return data
    pred = p.get("Predictor", 1)
    if not isinstance(pred, int) or pred < 2:
        return data
    cols = int(p.get("Columns", 1) or 1)
    colors = int(p.get("Colors", 1) or 1)
    bpc = int(p.get("BitsPerComponent", 8) or 8)
    bpp = max(1, (colors * bpc + 7) // 8)
    rl = (colors * bpc * cols + 7) // 8
    if pred == 2:
        if bpc != 8:
            return data
        out = bytearray(data)
        for r in range(0, len(out) - rl + 1, rl):
            for k in range(bpp, rl):
                out[r + k] = (out[r + k] + out[r + k - bpp]) & 255
        return bytes(out)
    out = bytearray()
    prev = bytearray(rl)
    step = rl + 1
    for r in range(0, len(data) - step + 1, step):
        ft = data[r]
        row = bytearray(data[r + 1:r + step])
        if ft == 1:
            for k in range(bpp, rl):
                row[k] = (row[k] + row[k - bpp]) & 255
        elif ft == 2:
            for k in range(rl):
                row[k] = (row[k] + prev[k]) & 255
        elif ft == 3:
            for k in range(rl):
                left = row[k - bpp] if k >= bpp else 0
                row[k] = (row[k] + ((left + prev[k]) >> 1)) & 255
        elif ft == 4:
            for k in range(rl):
                a = row[k - bpp] if k >= bpp else 0
                b = prev[k]
                c = prev[k - bpp] if k >= bpp else 0
                pp = a + b - c
                pa, pb, pc = abs(pp - a), abs(pp - b), abs(pp - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[k] = (row[k] + pr) & 255
        out += row
        prev = row
    return bytes(out)


class PdfDoc:
    _OBJ = re.compile(rb"(?<![0-9])(\d{1,10})[\x00\t\n\x0c\r ]+(\d{1,5})[\x00\t\n\x0c\r ]+obj(?![A-Za-z])")

    def __init__(self, buf):
        self.buf = buf
        self.n = len(buf)
        self.offs = {}
        self.in_stm = {}
        self.cache = {}
        self.stm_cache = {}
        self._index()

    def _index(self):
        buf = self.buf
        objstms = []
        for m in self._OBJ.finditer(buf):
            num = int(m.group(1))
            self.offs[num] = m.end()
            if b"/ObjStm" in buf[m.end():m.end() + 400]:
                objstms.append(num)
        for sn in objstms:
            try:
                st = self.get(sn)
                if not isinstance(st, Stream) or str(st.d.get("Type")) != "ObjStm":
                    continue
                data = self.stream_data(st)
                first = int(self.res(st.d.get("First")))
                cnt = int(self.res(st.d.get("N")))
                nums = re.findall(rb"\d+", data[:first])
                for k in range(min(cnt, len(nums) // 2)):
                    on, off = int(nums[2 * k]), int(nums[2 * k + 1])
                    if on not in self.offs:
                        self.in_stm[on] = (sn, first + off)
            except Exception:
                continue

    def find_root(self):
        last = None
        for m in re.finditer(rb"/Root[\x00\t\n\x0c\r ]+(\d+)[\x00\t\n\x0c\r ]+\d+[\x00\t\n\x0c\r ]+R", self.buf):
            last = int(m.group(1))
        return last

    def is_encrypted(self):
        tail_start = max(0, self.n - 2 * 1024 * 1024)
        return self.buf.find(b"/Encrypt", tail_start) >= 0

    def _parse_indirect(self, pos):
        buf, n = self.buf, self.n
        v, j = parse_value(buf, pos, n)
        j = _skip_ws(buf, j, n)
        if isinstance(v, dict) and buf[j:j + 6] == b"stream":
            j += 6
            if buf[j:j + 2] == b"\r\n":
                j += 2
            elif buf[j:j + 1] in (b"\n", b"\r"):
                j += 1
            ln = self.res(v.get("Length"))
            end = None
            if isinstance(ln, int) and ln >= 0 and j + ln <= n:
                if buf[j + ln:j + ln + 20].lstrip().startswith(b"endstream"):
                    end = j + ln
            if end is None:
                e = buf.find(b"endstream", j)
                end = n if e < 0 else e
                if buf[end - 2:end] == b"\r\n":
                    end -= 2
                elif buf[end - 1:end] in (b"\n", b"\r"):
                    end -= 1
            return Stream(v, j, end)
        return v

    def get(self, num):
        if isinstance(num, Ref):
            num = num.n
        if num in self.cache:
            return self.cache[num]
        obj = None
        try:
            if num in self.offs:
                obj = self._parse_indirect(self.offs[num])
            elif num in self.in_stm:
                sn, off = self.in_stm[num]
                data = self._stm_data(sn)
                obj, _j = parse_value(data, off, len(data))
        except Exception:
            obj = None
        if len(self.cache) > 4000:
            self.cache.clear()
        self.cache[num] = obj
        return obj

    def _stm_data(self, sn):
        if sn not in self.stm_cache:
            if len(self.stm_cache) > 8:
                self.stm_cache.clear()
            self.stm_cache[sn] = self.stream_data(self.get(sn))
        return self.stm_cache[sn]

    def res(self, v):
        for _ in range(24):
            if isinstance(v, Ref):
                v = self.get(v.n)
            else:
                return v
        return None

    def stream_data(self, st, limit=MAX_STREAM):
        data = bytes(self.buf[st.start:st.end])
        flt = self.res(st.d.get("Filter", st.d.get("F")))
        parms = self.res(st.d.get("DecodeParms", st.d.get("DP")))
        fl = flt if isinstance(flt, list) else ([flt] if flt else [])
        pl = parms if isinstance(parms, list) else ([parms] if parms else [])
        for k, f in enumerate(fl):
            name = str(self.res(f))
            p = self.res(pl[k]) if k < len(pl) else None
            if name in ("FlateDecode", "Fl"):
                data = _predict(_inflate(data, limit), p)
            elif name in ("LZWDecode", "LZW"):
                early = p.get("EarlyChange", 1) if isinstance(p, dict) else 1
                data = _predict(_lzw(data, early), p)
            elif name in ("ASCIIHexDecode", "AHx"):
                hx = re.sub(rb"[^0-9A-Fa-f]", b"", data.split(b">")[0])
                data = bytes.fromhex((hx + (b"0" if len(hx) % 2 else b"")).decode())
            elif name in ("ASCII85Decode", "A85"):
                import base64
                d = data.strip()
                if d.startswith(b"<~"):
                    d = d[2:]
                if d.endswith(b"~>"):
                    d = d[:-2]
                data = base64.a85decode(d)
            elif name in ("RunLengthDecode", "RL"):
                out = bytearray()
                i = 0
                while i < len(data):
                    c = data[i]
                    if c == 128:
                        break
                    if c < 128:
                        out += data[i + 1:i + 2 + c]
                        i += 2 + c
                    else:
                        out += data[i + 1:i + 2] * (257 - c)
                        i += 2
                data = bytes(out)
            else:
                return b""   # DCT, JPX, CCITT... (imagens)
        return data

    def pages(self):
        root_n = self.find_root()
        root = self.res(Ref(root_n)) if root_n is not None else None
        out = []
        seen = set()

        def walk(node_ref, inherited, depth):
            if depth > 40 or len(out) > 20000:
                return
            key = node_ref.n if isinstance(node_ref, Ref) else id(node_ref)
            if key in seen:
                return
            seen.add(key)
            node = self.res(node_ref)
            if not isinstance(node, dict):
                return
            inh = dict(inherited)
            if "Resources" in node:
                inh["Resources"] = node["Resources"]
            kids = self.res(node.get("Kids"))
            if isinstance(kids, list) and str(node.get("Type", "Pages")) != "Page":
                for k in kids:
                    walk(k, inh, depth + 1)
            else:
                out.append((node, inh.get("Resources")))

        if isinstance(root, dict) and root.get("Pages") is not None:
            walk(root.get("Pages"), {}, 0)
        if not out:   # arquivo quebrado: procura as páginas direto
            for num in sorted(self.offs):
                o = self.get(num)
                if isinstance(o, dict) and str(o.get("Type")) == "Page":
                    out.append((o, o.get("Resources")))
        return out


# ---- fontes ----
_ACCENTS = {"acute": "́", "grave": "̀", "circumflex": "̂", "tilde": "̃",
            "dieresis": "̈", "ring": "̊", "cedilla": "̧", "caron": "̌",
            "ogonek": "̨", "macron": "̄", "breve": "̆", "dotaccent": "̇",
            "hungarumlaut": "̋"}
_GLYPHS = {
    "space": " ", "exclam": "!", "quotedbl": '"', "numbersign": "#", "dollar": "$", "percent": "%",
    "ampersand": "&", "quotesingle": "'", "parenleft": "(", "parenright": ")", "asterisk": "*",
    "plus": "+", "comma": ",", "hyphen": "-", "minus": "−", "period": ".", "slash": "/",
    "colon": ":", "semicolon": ";", "less": "<", "equal": "=", "greater": ">", "question": "?",
    "at": "@", "bracketleft": "[", "backslash": "\\", "bracketright": "]", "asciicircum": "^",
    "underscore": "_", "grave": "`", "quoteleft": "‘", "quoteright": "’", "braceleft": "{",
    "bar": "|", "braceright": "}", "asciitilde": "~", "endash": "–", "emdash": "—",
    "bullet": "•", "ellipsis": "…", "quotedblleft": "“", "quotedblright": "”",
    "quotesinglbase": "‚", "quotedblbase": "„", "guillemotleft": "«", "guillemotright": "»",
    "guilsinglleft": "‹", "guilsinglright": "›", "florin": "ƒ", "dagger": "†", "daggerdbl": "‡",
    "periodcentered": "·", "section": "§", "paragraph": "¶", "copyright": "©", "registered": "®",
    "trademark": "™", "degree": "°", "plusminus": "±", "multiply": "×", "divide": "÷",
    "ordfeminine": "ª", "ordmasculine": "º", "exclamdown": "¡", "questiondown": "¿", "cent": "¢",
    "sterling": "£", "yen": "¥", "currency": "¤", "brokenbar": "¦", "germandbls": "ß", "ae": "æ",
    "AE": "Æ", "oe": "œ", "OE": "Œ", "oslash": "ø", "Oslash": "Ø", "eth": "ð", "Eth": "Ð",
    "thorn": "þ", "Thorn": "Þ", "fi": "fi", "fl": "fl", "ff": "ff", "ffi": "ffi", "ffl": "ffl",
    "Euro": "€", "nbspace": " ", "sfthyphen": "-", "onesuperior": "¹", "twosuperior": "²",
    "threesuperior": "³", "onequarter": "¼", "onehalf": "½", "threequarters": "¾", "mu": "µ",
    "logicalnot": "¬", "dotlessi": "ı", "Lslash": "Ł", "lslash": "ł", "Scaron": "Š", "scaron": "š",
    "Zcaron": "Ž", "zcaron": "ž", "Ydieresis": "Ÿ", "ydieresis": "ÿ", "zero": "0", "one": "1",
    "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8",
    "nine": "9", "tilde": "˜", "circumflex": "ˆ", "dieresis": "¨", "macron": "¯", "acute": "´",
    "cedilla": "¸", "ring": "˚", "caron": "ˇ", "breve": "˘", "dotaccent": "˙", "ogonek": "˛",
    "hungarumlaut": "˝", "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "pi": "π",
    "sigma": "σ", "omega": "ω", "lambda": "λ", "theta": "θ", "infinity": "∞", "summation": "∑",
    "radical": "√", "notequal": "≠", "lessequal": "≤", "greaterequal": "≥", "approxequal": "≈",
    "arrowright": "→", "arrowleft": "←", "periodcentered ": "·",
}
# tabulação/quebras viram espaço; hífen opcional e nulos somem; área privada (bullets de Symbol/Wingdings) vira "•"
_CLEAN = {c: " " for c in (9, 10, 11, 12, 13, 0xa0, 0x2009, 0x200a, 0x202f)}
_CLEAN.update({0xad: None, 0: None, 0x200b: None, 0xfeff: None})
_CLEAN.update({c: "•" for c in range(0xF000, 0xF900)})
_LIGS = {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl",
         "ﬅ": "st", "ﬆ": "st"}


def glyph_char(name):
    if name in _GLYPHS:
        return _GLYPHS[name]
    if len(name) == 1:
        return name
    m = re.match(r"^uni([0-9A-Fa-f]{4})", name)
    if m:
        return chr(int(m.group(1), 16))
    m = re.match(r"^u([0-9A-Fa-f]{4,6})$", name)
    if m:
        try:
            return chr(int(m.group(1), 16))
        except ValueError:
            return ""
    m = re.match(r"^([A-Za-z])(acute|grave|circumflex|tilde|dieresis|ring|cedilla|caron|ogonek|"
                 r"macron|breve|dotaccent|hungarumlaut)$", name)
    if m:
        return unicodedata.normalize("NFC", m.group(1) + _ACCENTS[m.group(2)])
    if "_" in name:
        return "".join(glyph_char(p) for p in name.split("_") if p)
    if "." in name and name.split(".")[0]:
        return glyph_char(name.split(".")[0])
    return ""


def _base_encoding(name):
    codec = {"WinAnsiEncoding": "cp1252", "MacRomanEncoding": "mac_roman"}.get(name, "latin-1")
    out = []
    for c in range(256):
        if c < 32:
            out.append("")
            continue
        try:
            out.append(bytes([c]).decode(codec))
        except UnicodeDecodeError:
            out.append("")
    return out


class Font:
    def __init__(self, doc, d):
        self.readable = True
        self.sub = str(d.get("Subtype", ""))
        self.two = self.sub == "Type0"
        self.tu = {}
        self.tu_len = 0
        self.w = {}
        self.dw = 520.0
        self.has_w = False
        self.enc = None
        tu = doc.res(d.get("ToUnicode"))
        if isinstance(tu, Stream):
            try:
                self._parse_cmap(doc.stream_data(tu))
            except Exception:
                pass
        if self.two:
            desc = doc.res(d.get("DescendantFonts"))
            df = doc.res(desc[0]) if isinstance(desc, list) and desc else {}
            df = df if isinstance(df, dict) else {}
            try:
                self.dw = float(doc.res(df.get("DW")) or 1000)
            except (TypeError, ValueError):
                self.dw = 1000.0
            self._parse_w(doc, doc.res(df.get("W")))
            self.has_w = True
            if not self.tu:
                self.readable = False
        else:
            self.enc = self._build_encoding(doc, d)
            fc = doc.res(d.get("FirstChar"))
            widths = doc.res(d.get("Widths"))
            scale = 1.0
            if self.sub == "Type3":
                fm = doc.res(d.get("FontMatrix"))
                try:
                    scale = float(doc.res(fm[0])) * 1000
                except (TypeError, ValueError, IndexError):
                    scale = 1.0
            if isinstance(widths, list) and isinstance(fc, (int, float)):
                for k, wv in enumerate(widths):
                    wv = doc.res(wv)
                    if isinstance(wv, (int, float)):
                        self.w[int(fc) + k] = wv * scale
            self.has_w = bool(self.w)
            fd = doc.res(d.get("FontDescriptor"))
            mw = doc.res(fd.get("MissingWidth")) if isinstance(fd, dict) else 0
            self.dw = float(mw) if isinstance(mw, (int, float)) and mw else (self.dw if not self.has_w else 0.0)

    def _parse_w(self, doc, W):
        if not isinstance(W, list):
            return
        try:
            i = 0
            while i < len(W):
                c = doc.res(W[i])
                nxt = doc.res(W[i + 1]) if i + 1 < len(W) else None
                if isinstance(nxt, list):
                    for k, wv in enumerate(nxt):
                        self.w[int(c) + k] = float(doc.res(wv))
                    i += 2
                else:
                    wv = float(doc.res(W[i + 2]))
                    for cid in range(int(c), min(int(nxt), int(c) + 70000) + 1):
                        self.w[cid] = wv
                    i += 3
        except Exception:
            pass

    def _parse_cmap(self, data):
        def hx(s):
            return int(s, 16)

        def dec(s):
            b = bytes.fromhex(s.decode() if len(s) % 2 == 0 else s.decode() + "0")
            try:
                return b.decode("utf-16-be")
            except UnicodeDecodeError:
                return b.decode("latin-1")
        m = re.search(rb"begincodespacerange\s*<([0-9A-Fa-f]+)>", data)
        if m:
            self.tu_len = max(1, len(m.group(1)) // 2)
        for sec in re.findall(rb"beginbfchar(.*?)endbfchar", data, re.S):
            for a, b in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]*)>", sec):
                self.tu[hx(a)] = dec(b)
                if not self.tu_len:
                    self.tu_len = max(1, len(a) // 2)
        for sec in re.findall(rb"beginbfrange(.*?)endbfrange", data, re.S):
            for lo, hi, dst in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]*>|\[[^\]]*\])", sec):
                lo_i, hi_i = hx(lo), hx(hi)
                if hi_i - lo_i > 70000:
                    continue
                if dst.startswith(b"["):
                    for k, item in enumerate(re.findall(rb"<([0-9A-Fa-f]*)>", dst)):
                        self.tu[lo_i + k] = dec(item)
                else:
                    base = dec(dst[1:-1])
                    for k in range(hi_i - lo_i + 1):
                        self.tu[lo_i + k] = (base[:-1] + chr(ord(base[-1]) + k)) if base else ""
                if not self.tu_len:
                    self.tu_len = max(1, len(lo) // 2)

    def _build_encoding(self, doc, d):
        enc = doc.res(d.get("Encoding"))
        base = "WinAnsiEncoding"
        diffs = None
        if isinstance(enc, Name):
            base = str(enc)
        elif isinstance(enc, dict):
            b = doc.res(enc.get("BaseEncoding"))
            if b:
                base = str(b)
            diffs = doc.res(enc.get("Differences"))
        table = _base_encoding(base)
        if isinstance(diffs, list):
            code = None
            for item in diffs:
                item = doc.res(item)
                if isinstance(item, (int, float)):
                    code = int(item)
                elif isinstance(item, Name) and code is not None:
                    if 0 <= code < 256:
                        table[code] = glyph_char(str(item))
                    code += 1
        return table

    def decode(self, s):
        out = []
        if self.two:
            k = self.tu_len if self.tu_len in (1, 2, 3, 4) else 2
            for p in range(0, len(s) - k + 1, k):
                code = int.from_bytes(s[p:p + k], "big")
                out.append((self.tu.get(code, ""), self.w.get(code, self.dw), False))
        else:
            tu, enc, w, dw = self.tu, self.enc, self.w, self.dw
            for b in s:
                ch = tu.get(b)
                if ch is None:
                    ch = enc[b]
                out.append((ch, w.get(b, dw), b == 32))
        return out


# ---- interpretador do conteúdo da página ----
_IDENT = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _mmul(a, b):
    return (a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3],
            a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5])


_EI = re.compile(rb"[\x00\t\n\x0c\r ]EI(?=[\x00\t\n\x0c\r ]|$)")


class _Interp:
    def __init__(self, doc, fontcache):
        self.doc = doc
        self.fontcache = fontcache
        self.lines = []
        self.cur = None            # [y, fs, end_x, [partes]]
        self.chars = 0
        self.unreadable = 0
        self.ctm = _IDENT
        self.tm = self.tlm = _IDENT
        self.font = None
        self.fs = 0.0
        self.tc = self.tw = self.ts = self.tl = 0.0
        self.th = 1.0
        self.fonts = {}
        self.xobjs = {}

    def _font(self, name):
        ref = self.fonts.get(name)
        key = ref.n if isinstance(ref, Ref) else id(ref)
        if key not in self.fontcache:
            d = self.doc.res(ref)
            try:
                self.fontcache[key] = Font(self.doc, d) if isinstance(d, dict) else None
            except Exception:
                self.fontcache[key] = None
        return self.fontcache[key]

    def flush(self):
        c = self.cur
        if c:
            txt = "".join(c[3])
            if txt.strip():
                self.lines.append((c[0], c[1], txt))
        self.cur = None

    def _pos(self):
        tm, c = self.tm, self.ctm
        return (tm[4] * c[0] + tm[5] * c[2] + c[4], tm[4] * c[1] + tm[5] * c[3] + c[5])

    def show(self, s):
        f = self.font
        if f is None or not isinstance(s, bytes):
            return
        glyphs = f.decode(s)
        if not glyphs:
            return
        tm, ctm = self.tm, self.ctm
        a = tm[0] * ctm[0] + tm[1] * ctm[2]
        b = tm[0] * ctm[1] + tm[1] * ctm[3]
        c = tm[2] * ctm[0] + tm[3] * ctm[2]
        d = tm[2] * ctm[1] + tm[3] * ctm[3]
        fs_eff = self.fs * math.hypot(c, d)
        text = "".join(g[0] for g in glyphs)
        total = 0.0
        tc, tw, fs = self.tc, self.tw, self.fs
        for _ch, w, sp in glyphs:
            total += w / 1000.0 * fs + tc + (tw if sp else 0.0)
        total *= self.th
        rotated = abs(b) > abs(a)
        if not rotated and fs_eff > 1e-6 and text:
            if not f.readable:
                self.unreadable += len(glyphs)
            else:
                x, y = self._pos()
                cur = self.cur
                new = cur is None
                if not new:
                    if abs(y - cur[0]) > 0.4 * max(fs_eff, cur[1]):
                        new = True
                    else:
                        gap = x - cur[2]
                        if gap < -3 * fs_eff:
                            new = True
                        elif gap > (0.18 if f.has_w else 0.32) * fs_eff:
                            if cur[3] and not cur[3][-1].endswith(" ") and not text.startswith(" "):
                                cur[3].append(" ")
                if new:
                    self.flush()
                    self.cur = cur = [y, fs_eff, x, []]
                text = text.translate(_CLEAN)
                for lig, rep in _LIGS.items():
                    if lig in text:
                        text = text.replace(lig, rep)
                cur[3].append(text)
                cur[1] = max(cur[1] * 0.0 + fs_eff, 0.0) if not cur[1] else cur[1]
                self.chars += len(text)
                self.tm = (tm[0], tm[1], tm[2], tm[3], tm[4] + tm[0] * total, tm[5] + tm[1] * total)
                cur[2] = self._pos()[0]
                return
        self.tm = (tm[0], tm[1], tm[2], tm[3], tm[4] + tm[0] * total, tm[5] + tm[1] * total)

    def _adjust(self, num):
        adj = -num / 1000.0 * self.fs * self.th
        tm = self.tm
        self.tm = (tm[0], tm[1], tm[2], tm[3], tm[4] + tm[0] * adj, tm[5] + tm[1] * adj)
        if self.cur is not None:
            self.cur[2] = self._pos()[0]

    def execute(self, data, resources, depth=0):
        doc = self.doc
        res = doc.res(resources)
        res = res if isinstance(res, dict) else {}
        saved_fonts, saved_x = self.fonts, self.xobjs
        fd = doc.res(res.get("Font"))
        xd = doc.res(res.get("XObject"))
        if isinstance(fd, dict):
            self.fonts = fd
        if isinstance(xd, dict):
            self.xobjs = xd
        buf, n = data, len(data)
        i = 0
        ops = []
        stack = []
        while i < n:
            try:
                v, i = parse_value(buf, i, n, refs=False)
            except (IndexError, ValueError):
                break
            if not isinstance(v, Kw):
                ops.append(v)
                if len(ops) > 96:
                    del ops[:48]
                continue
            op = str(v)
            try:
                if op == "q":
                    stack.append((self.ctm, self.font, self.fs, self.tc, self.tw, self.th, self.tl, self.ts))
                elif op == "Q":
                    if stack:
                        self.ctm, self.font, self.fs, self.tc, self.tw, self.th, self.tl, self.ts = stack.pop()
                elif op == "cm" and len(ops) >= 6:
                    self.ctm = _mmul(tuple(float(x) for x in ops[-6:]), self.ctm)
                elif op == "BT":
                    self.tm = self.tlm = _IDENT
                elif op == "Tf" and len(ops) >= 2:
                    self.font = self._font(str(ops[-2]))
                    self.fs = float(ops[-1])
                elif op == "Tc" and ops:
                    self.tc = float(ops[-1])
                elif op == "Tw" and ops:
                    self.tw = float(ops[-1])
                elif op == "Tz" and ops:
                    self.th = float(ops[-1]) / 100.0
                elif op == "TL" and ops:
                    self.tl = float(ops[-1])
                elif op == "Ts" and ops:
                    self.ts = float(ops[-1])
                elif op in ("Td", "TD") and len(ops) >= 2:
                    tx, ty = float(ops[-2]), float(ops[-1])
                    if op == "TD":
                        self.tl = -ty
                    self.tlm = _mmul((1.0, 0.0, 0.0, 1.0, tx, ty), self.tlm)
                    self.tm = self.tlm
                elif op == "Tm" and len(ops) >= 6:
                    self.tm = self.tlm = tuple(float(x) for x in ops[-6:])
                elif op == "T*":
                    self.tlm = _mmul((1.0, 0.0, 0.0, 1.0, 0.0, -self.tl), self.tlm)
                    self.tm = self.tlm
                elif op == "Tj" and ops:
                    self.show(ops[-1])
                elif op == "'" and ops:
                    self.tlm = _mmul((1.0, 0.0, 0.0, 1.0, 0.0, -self.tl), self.tlm)
                    self.tm = self.tlm
                    self.show(ops[-1])
                elif op == '"' and len(ops) >= 3:
                    self.tw, self.tc = float(ops[-3]), float(ops[-2])
                    self.tlm = _mmul((1.0, 0.0, 0.0, 1.0, 0.0, -self.tl), self.tlm)
                    self.tm = self.tlm
                    self.show(ops[-1])
                elif op == "TJ" and ops and isinstance(ops[-1], list):
                    for it in ops[-1]:
                        if isinstance(it, bytes):
                            self.show(it)
                        elif isinstance(it, (int, float)):
                            self._adjust(float(it))
                elif op == "Do" and ops and depth < 4:
                    xo = doc.res(self.xobjs.get(str(ops[-1])))
                    if isinstance(xo, Stream) and str(xo.d.get("Subtype")) == "Form":
                        sv = (self.ctm, self.tm, self.tlm, self.font, self.fs)
                        mt = doc.res(xo.d.get("Matrix"))
                        if isinstance(mt, list) and len(mt) == 6:
                            try:
                                self.ctm = _mmul(tuple(float(doc.res(x)) for x in mt), self.ctm)
                            except (TypeError, ValueError):
                                pass
                        self.execute(doc.stream_data(xo), xo.d.get("Resources", resources), depth + 1)
                        self.ctm, self.tm, self.tlm, self.font, self.fs = sv
                elif op == "BI":
                    j = buf.find(b"ID", i)
                    m = _EI.search(buf, j + 2) if j >= 0 else None
                    i = m.end() if m else n
            except (ValueError, TypeError, IndexError, KeyError):
                pass
            ops = []
        self.fonts, self.xobjs = saved_fonts, saved_x


_LIST_RE = re.compile(r"^(?:[•●▪■◦○\-–—*]|\(?\d{1,3}[.)]|\(?[a-zA-Z][.)])\s+\S")


def _lines_to_blocks(lines):
    lines = [(y, fs, t.strip()) for (y, fs, t) in lines if t.strip()]
    if not lines:
        return []
    wl = sorted((fs, len(t)) for _y, fs, t in lines)
    half = sum(w for _f, w in wl) / 2.0
    acc = 0
    body = wl[-1][0]
    for fs, w in wl:
        acc += w
        if acc >= half:
            body = fs
            break
    body = body or 10.0
    gaps = sorted(g for g in (abs(lines[k][0] - lines[k - 1][0]) for k in range(1, len(lines))) if g > 0.3 * body)
    med = gaps[len(gaps) // 2] if gaps else body * 1.2
    maxlen = max(len(t) for _y, _f, t in lines)
    blocks = []
    para = []

    def flush():
        if not para:
            return
        txt = ""
        for _y, _f, t in para:
            if not txt:
                txt = t
            elif txt.endswith("-") and len(txt) > 1 and txt[-2].isalpha() and t[:1].islower():
                txt = txt[:-1] + t
            else:
                txt += " " + t
        mx = max(f for _y, f, _t in para)
        if mx > 1.18 * body and len(txt) < 220:
            scale = min(1.45, max(1.1, mx / body * 0.95))
            blocks.append({"t": "p", "runs": [(txt, 1)], "scale": scale, "align": "l", "indent": 0, "label": ""})
        else:
            blocks.append({"t": "p", "runs": [(txt, 0)], "scale": 1.0, "align": "l", "indent": 0, "label": ""})
        del para[:]

    for y, fs, t in lines:
        if para:
            py, pf, pt = para[-1]
            gap = abs(y - py)
            brk = False
            if (pf > 1.18 * body) != (fs > 1.18 * body):
                brk = True
            elif gap > 1.5 * med:
                brk = True
            elif _LIST_RE.match(t):
                brk = True
            elif len(pt) < 0.5 * maxlen and pt[-1:] in ".!?:;\"”":
                brk = True
            elif len(pt) < 0.4 * maxlen and len(t) < 0.4 * maxlen and not pt.endswith(("-", ",")):
                brk = True      # várias linhas curtas seguidas: itens de lista, versos, endereços
            if brk:
                flush()
        para.append((y, fs, t))
    flush()
    return blocks


def load_pdf(path, L):
    with open(path, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        if size == 0:
            raise DocError(T("Arquivo vazio"))
        mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            if mm[:5] != b"%PDF-" and mm.find(b"%PDF-", 0, 1024) < 0:
                raise DocError(T("Não é um PDF válido"))
            doc = PdfDoc(mm)
            if doc.is_encrypted():
                raise DocError(T("PDF protegido/criptografado (ainda não suportado)"))
            pages = doc.pages()
            if not pages:
                raise DocError(T("Não encontrei páginas (PDF danificado ou incompleto)"))
            L.pages = len(pages)
            fontcache = {}
            total_chars = 0
            unreadable = 0
            for pn, (page, res) in enumerate(pages):
                if L.cancel or len(L.blocks) > MAX_BLOCKS:
                    break
                try:
                    cont = doc.res(page.get("Contents"))
                    parts = cont if isinstance(cont, list) else [cont]
                    data = b"\n".join(doc.stream_data(s) for s in (doc.res(p) for p in parts)
                                      if isinstance(s, Stream))
                    it = _Interp(doc, fontcache)
                    it.execute(data, res if res is not None else page.get("Resources"))
                    it.flush()
                    blocks = _lines_to_blocks(it.lines)
                    total_chars += it.chars
                    unreadable += it.unreadable
                except Exception as e:  # página com problema não derruba o resto
                    _log("pdf página %d: %r" % (pn + 1, e))
                    blocks = [{"t": "p", "runs": [(T("(não consegui ler esta página)"), 2)], "scale": 1.0,
                               "align": "l", "indent": 0, "label": ""}]
                L.blocks.append({"t": "sep", "text": T("Página %d") % (pn + 1)})
                L.blocks.extend(blocks)
                L.page_done = pn + 1
            if total_chars == 0 and not L.cancel:
                if unreadable:
                    L.msg = T("As fontes deste PDF não permitem extrair o texto")
                else:
                    L.msg = T("Este PDF não tem texto (parece digitalizado/imagem)")
        finally:
            try:
                mm.close()
            except Exception:
                pass


# ---------------------------------------------------------------- planilhas (xlsx / csv)
_NS_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_NS_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
SHEET_MAX_ROWS = 20000
SHEET_MAX_COLS = 100
_DATE_BUILTIN = set(range(14, 23)) | set(range(45, 48))


def _col_index(ref):
    n = 0
    for ch in ref:
        if "A" <= ch <= "Z":
            n = n * 26 + ord(ch) - 64
        elif "a" <= ch <= "z":
            n = n * 26 + ord(ch) - 96
        else:
            break
    return max(0, n - 1)


def _fmt_number(txt):
    try:
        f = float(txt)
    except ValueError:
        return txt
    if f == int(f) and abs(f) < 1e15:
        return str(int(f))
    return format(f, ".10g")


def _serial_to_text(txt):
    import datetime
    try:
        v = float(txt)
        d = datetime.datetime(1899, 12, 30) + datetime.timedelta(days=v)
    except (ValueError, OverflowError):
        return txt
    if v == int(v):
        return d.strftime("%d/%m/%Y")
    if v < 1:
        return d.strftime("%H:%M")
    return d.strftime("%d/%m/%Y %H:%M")


def _is_date_code(code):
    c = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", code.lower())
    return any(x in c for x in ("y", "d", "m", "h", "s")) and not re.search(r"[#0?]", c)


def _sheet_kinds(z):
    """Para cada estilo (índice de cellXfs): 'date', 'pct' ou ''."""
    out = []
    try:
        root = ET.fromstring(z.read("xl/styles.xml"))
    except (KeyError, ET.ParseError):
        return out
    custom = {}
    for nf in root.iter(_NS_MAIN + "numFmt"):
        try:
            custom[int(nf.get("numFmtId"))] = nf.get("formatCode", "")
        except (TypeError, ValueError):
            pass
    xfs = root.find(_NS_MAIN + "cellXfs")
    if xfs is None:
        return out
    for xf in xfs.findall(_NS_MAIN + "xf"):
        try:
            nid = int(xf.get("numFmtId", "0"))
        except ValueError:
            nid = 0
        if nid in _DATE_BUILTIN or (nid in custom and _is_date_code(custom[nid])):
            out.append("date")
        elif nid in (9, 10) or (nid in custom and "%" in custom[nid]):
            out.append("pct")
        else:
            out.append("")
    return out


def _emit_sheet(loader, name, rows):
    """rows: lista de listas de (texto, é_número). Emite título, larguras e linhas."""
    while rows and not any(t for t, _n in rows[-1]):
        rows.pop()
    if not rows:
        return False
    ncols = max(1, min(SHEET_MAX_COLS, max(len(r) for r in rows)))
    widths = [3] * ncols
    for r in rows:
        for i, (t, _n) in enumerate(r[:ncols]):
            if len(t) > widths[i]:
                widths[i] = len(t)
    widths = [min(w, 32) for w in widths]
    loader.blocks.append({"t": "sep", "text": name})
    loader.blocks.append({"t": "cols", "w": widths})
    for k, r in enumerate(rows):
        cells = [t for t, _n in r[:ncols]] + [""] * (ncols - len(r))
        nums = [n for _t, n in r[:ncols]] + [False] * (ncols - len(r))
        loader.blocks.append({"t": "row", "cells": cells, "num": nums, "hdr": k == 0})
    return True


def _si_text(si):
    ph = set()
    for rph in si.iter(_NS_MAIN + "rPh"):
        for t in rph.iter(_NS_MAIN + "t"):
            ph.add(id(t))
    return "".join(t.text or "" for t in si.iter(_NS_MAIN + "t") if id(t) not in ph)


def load_xlsx(path, loader):
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise DocError(T("Arquivo .xlsx inválido ou protegido por senha (.xls antigo: salve como .xlsx)"))
    with z:
        names = set(z.namelist())
        if "xl/workbook.xml" not in names:
            raise DocError(T("Arquivo .xlsx inválido (se for .xls antigo, salve como .xlsx)"))
        shared = []
        if "xl/sharedStrings.xml" in names:
            for ev, el in ET.iterparse(z.open("xl/sharedStrings.xml"), events=("end",)):
                if el.tag == _NS_MAIN + "si":
                    shared.append(_si_text(el))
                    el.clear()
        kinds = _sheet_kinds(z)
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = {}
        try:
            for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")):
                rels[r.get("Id")] = r.get("Target", "")
        except (KeyError, ET.ParseError):
            pass
        sheets = []
        for sh in wb.iter(_NS_MAIN + "sheet"):
            if sh.get("state") in ("hidden", "veryHidden"):
                continue
            tgt = rels.get(sh.get(_NS_REL + "id"), "").lstrip("/")
            if not tgt.startswith("xl/"):
                tgt = "xl/" + tgt
            sheets.append((sh.get("name", "Planilha"), tgt))
        if not sheets:
            raise DocError(T("A planilha não tem abas visíveis"))
        loader.pages = len(sheets)
        any_data = False
        for si, (name, tgt) in enumerate(sheets):
            if loader.cancel:
                return
            if tgt not in names:
                continue
            rows = []
            truncated = False
            last_r = 0
            for ev, el in ET.iterparse(z.open(tgt), events=("end",)):
                if el.tag != _NS_MAIN + "row":
                    continue
                rn = int(el.get("r", last_r + 1))
                while last_r + 1 < rn and rn - last_r <= 20 and len(rows) < SHEET_MAX_ROWS:
                    rows.append([])
                    last_r += 1
                last_r = rn
                if len(rows) >= SHEET_MAX_ROWS:
                    truncated = True
                    break
                cells = []
                for c in el.findall(_NS_MAIN + "c"):
                    ci = _col_index(c.get("r", ""))
                    if ci >= SHEET_MAX_COLS:
                        continue
                    while len(cells) < ci:
                        cells.append(("", False))
                    t = c.get("t", "n")
                    v = c.find(_NS_MAIN + "v")
                    vt = v.text if v is not None and v.text is not None else ""
                    isnum = False
                    if t == "s":
                        try:
                            txt = shared[int(vt)]
                        except (ValueError, IndexError):
                            txt = ""
                    elif t == "inlineStr":
                        txt = "".join(x.text or "" for x in c.iter(_NS_MAIN + "t"))
                    elif t == "b":
                        txt = "VERDADEIRO" if vt == "1" else "FALSO"
                    elif t in ("str", "e"):
                        txt = vt
                    else:
                        try:
                            kind = kinds[int(c.get("s", "0"))]
                        except (ValueError, IndexError):
                            kind = ""
                        if not vt:
                            txt = ""
                        elif kind == "date":
                            txt = _serial_to_text(vt)
                        elif kind == "pct":
                            try:
                                txt = format(float(vt) * 100, ".10g") + "%"
                            except ValueError:
                                txt = vt
                            isnum = True
                        else:
                            txt = _fmt_number(vt)
                            isnum = True
                    cells.append((txt.replace("\n", " ").replace("\t", " "), isnum))
                rows.append(cells)
                el.clear()
            if truncated:
                rows.append([(T("(planilha cortada em %d linhas)") % SHEET_MAX_ROWS, False)])
            if _emit_sheet(loader, name, rows):
                any_data = True
            loader.page_done = si + 1
        if not any_data:
            raise DocError(T("A planilha está vazia"))


def load_csv(path, loader):
    import csv
    with open(path, "rb") as f:
        data = f.read(8000000)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    sample = text[:4096]
    delim = ","
    if path.lower().endswith(".tsv"):
        delim = "\t"
    else:
        counts = {d: sample.count(d) for d in (";", ",", "\t", "|")}
        best = max(counts, key=counts.get)
        if counts[best] > 0:
            delim = best
    rows = []
    for rec in csv.reader(text.splitlines(), delimiter=delim):
        if len(rows) >= SHEET_MAX_ROWS:
            rows.append([(T("(arquivo cortado em %d linhas)") % SHEET_MAX_ROWS, False)])
            break
        row = []
        for cell in rec[:SHEET_MAX_COLS]:
            cell = cell.replace("\t", " ")
            try:
                float(cell.replace(",", "."))
                isn = bool(cell.strip())
            except ValueError:
                isn = False
            row.append((cell, isn))
        rows.append(row)
    if not _emit_sheet(loader, os.path.basename(path), rows):
        raise DocError(T("Arquivo vazio"))
    loader.pages = 1
    loader.page_done = 1


# ==========================================================================
# carregador (thread)
# ==========================================================================
class DocLoader(threading.Thread):
    def __init__(self, path):
        super().__init__(daemon=True)
        self.path = path
        low = path.lower()
        self.kind = ("pdf" if low.endswith(".pdf") else "xlsx" if low.endswith(".xlsx")
                     else "csv" if low.endswith((".csv", ".tsv")) else "docx")
        self.blocks = []
        self.done = False
        self.msg = ""
        self.pages = 0
        self.page_done = 0
        self.cancel = False

    def run(self):
        try:
            if self.kind == "pdf":
                load_pdf(self.path, self)
            elif self.kind == "xlsx":
                load_xlsx(self.path, self)
            elif self.kind == "csv":
                load_csv(self.path, self)
            else:
                DocxReader(self.path, self).run()
        except DocError as e:
            self.msg = str(e)
        except MemoryError:
            self.msg = T("Memória insuficiente para abrir este arquivo")
        except Exception as e:  # noqa
            import traceback
            _log("ERRO leitor: " + traceback.format_exc())
            self.msg = T("Não consegui abrir: ") + (str(e) or e.__class__.__name__)
        finally:
            self.done = True
