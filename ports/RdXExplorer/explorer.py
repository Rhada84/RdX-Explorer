#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
RdX Explorer - extrai zip, 7z, rar, tar e outros no R36S (dArkOS).
Extração: libarchive (via ctypes). Interface: SDL2 + SDL2_ttf (via ctypes).
Não precisa de pygame nem de instalar nada.
"""
import ctypes
import errno
import json
import os
import shutil
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from ctypes import (byref, c_char_p, c_int, c_int64, c_size_t, c_uint, c_uint8,
                    c_uint32, c_void_p, POINTER)

VERSION = "1.0.0-beta.3"
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
try:
    import rdx_docs
    IMPORT_ERR = ""
except Exception as _e:          # sem o leitor, o resto do app continua funcionando
    rdx_docs = None
    IMPORT_ERR = str(_e)
try:
    import rdx_web
    import rdx_qr
    WEB_ERR = ""
except Exception as _e:          # sem o painel web o resto do app continua funcionando
    rdx_web = rdx_qr = None
    WEB_ERR = str(_e)
try:
    from rdx_i18n import T, set_lang, get_lang, detect_lang, LANGS, LANG_NAMES
except Exception:                # sem o módulo de traduções o app continua em português
    LANGS = ["pt"]
    LANG_NAMES = {"pt": "Português (BR)"}

    def T(s):
        return s

    def set_lang(code):
        pass

    def get_lang():
        return "pt"

    def detect_lang():
        return "pt"
CONFIG = os.path.join(HERE, "botoes.json")              # perfis que vêm no pacote
USER_CONFIG = os.path.join(HERE, "botoes_usuario.json")  # perfis calibrados neste aparelho
SCREEN = os.path.join(HERE, "tela.txt")                  # opcional: "854x480" pede esse modo de vídeo
SCREEN_CFG = os.path.join(HERE, "tela.json")             # modo de vídeo escolhido em "Ajustar tela"
SCREEN_TEST = os.path.join(HERE, "tela_teste.json")      # modo em teste (volta sozinho se ninguém confirmar)
SCREEN_MODES = ["auto", "640x480", "720x480", "800x480", "854x480", "960x540", "1280x720"]
READER_CFG = os.path.join(HERE, "leitor.json")           # fonte, tema e posição de leitura
RECAL = os.path.join(HERE, "recalibrar")   # crie este arquivo vazio para refazer os botões
LOG = os.path.join(HERE, "log.txt")

ARCHIVE_EXTS = (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst", ".tar.lz",
                ".zip", ".7z", ".rar", ".tar", ".tgz", ".tbz2", ".txz",
                ".cab", ".iso", ".lzh", ".lha", ".cpio", ".cbz", ".cbr")

# Botões já configurados (R36S clone do usuário). Um botoes.json na pasta tem prioridade.
# "x" (marcar arquivos) usa o padrão do gamepad do RK3326; refaça com "recalibrar" se não responder.
DEFAULT_MAP = {"up": ("b", 8), "down": ("b", 9), "left": ("b", 10),
               "right": ("b", 11), "a": ("b", 1), "b": ("b", 0), "start": ("b", 13),
               "x": ("b", 2), "y": ("b", 3), "select": ("b", 12), "l": ("b", 4), "r": ("b", 5)}
DEFAULT_ONLY = ("up", "down", "left", "right", "a", "b", "start", "x")   # l/r só existem se calibrados
ACTIONS = tuple(DEFAULT_MAP.keys())


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), msg))
    except OSError:
        pass


def _load(names):
    last = None
    for n in names:
        try:
            return ctypes.CDLL(n)
        except OSError as e:
            last = e
    raise OSError("Biblioteca não encontrada (%s): %s" % (names[0], last))


# --------------------------------------------------------------------------
# libarchive
# --------------------------------------------------------------------------
_arc = None


def arc():
    global _arc
    if _arc is not None:
        return _arc
    L = _load(["libarchive.so.13", "libarchive.so"])
    L.archive_read_new.restype = c_void_p
    for fn in ("archive_read_support_filter_all", "archive_read_support_format_all",
               "archive_read_close", "archive_read_free", "archive_read_data_skip"):
        getattr(L, fn).argtypes = [c_void_p]
    L.archive_read_open_filename.argtypes = [c_void_p, c_char_p, c_size_t]
    L.archive_read_next_header.argtypes = [c_void_p, POINTER(c_void_p)]
    L.archive_read_extract.argtypes = [c_void_p, c_void_p, c_int]
    L.archive_entry_pathname.argtypes = [c_void_p]
    L.archive_entry_pathname.restype = c_char_p
    L.archive_entry_set_pathname.argtypes = [c_void_p, c_char_p]
    L.archive_entry_hardlink.argtypes = [c_void_p]
    L.archive_entry_hardlink.restype = c_char_p
    L.archive_entry_set_hardlink.argtypes = [c_void_p, c_char_p]
    L.archive_entry_filetype.argtypes = [c_void_p]
    L.archive_entry_filetype.restype = c_uint
    L.archive_entry_size.argtypes = [c_void_p]
    L.archive_entry_size.restype = c_int64
    L.archive_entry_size_is_set.argtypes = [c_void_p]
    L.archive_entry_size_is_set.restype = c_int
    L.archive_filter_bytes.argtypes = [c_void_p, c_int]
    L.archive_filter_bytes.restype = c_int64
    L.archive_error_string.argtypes = [c_void_p]
    L.archive_error_string.restype = c_char_p
    if hasattr(L, "archive_read_add_passphrase"):          # libarchive 3.2 ou mais nova
        L.archive_read_add_passphrase.argtypes = [c_void_p, c_char_p]
    if hasattr(L, "archive_entry_is_encrypted"):
        L.archive_entry_is_encrypted.argtypes = [c_void_p]
        L.archive_entry_is_encrypted.restype = c_int
    _arc = L
    return L


A_OK, A_EOF, A_WARN, A_FATAL = 0, 1, -20, -30
# TIME | SECURE_SYMLINKS | SECURE_NODOTDOT | SPARSE  (sem PERM/OWNER: o cartão é exFAT)
EXTRACT_FLAGS = 0x0004 | 0x0100 | 0x0200 | 0x1000
S_IFMT, S_IFDIR = 0o170000, 0o040000


def safe_rel(name):
    """Caminho relativo seguro (sem '..' e sem barra inicial) ou None."""
    n = name.replace("\\", "/")
    parts = [p for p in n.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None
    return "/".join(parts)


def archive_stem(filename):
    low = filename.lower()
    for ext in sorted(ARCHIVE_EXTS, key=len, reverse=True):
        if low.endswith(ext):
            return filename[:-len(ext)] or filename
    return os.path.splitext(filename)[0] or filename


TEXT_EXTS = (".txt", ".log", ".md", ".json", ".xml", ".cfg", ".ini", ".conf", ".sh", ".py",
             ".srt", ".yml", ".yaml", ".nfo", ".lst", ".m3u", ".cue")
SHEET_EXTS = (".xlsx", ".csv", ".tsv")
DOC_EXTS = (".pdf", ".docx") + SHEET_EXTS + TEXT_EXTS
SYS_NAMES = {"system volume information", "$recycle.bin", "lost+found", "thumbs.db", "desktop.ini",
             "ntuser.dat", "found.000", "$rmmetadata", "pagefile.sys", "hiberfil.sys", "swapfile.sys"}
SHOW_ALL = True


def is_system(name):
    """Arquivos/pastas de sistema ou ocultos: nunca aparecem."""
    low = name.lower()
    return low.startswith(".") or low in SYS_NAMES


def protected(path):
    """Raiz e pastas do primeiro nível (/usr, /etc, /roms...) não podem ser apagadas/movidas/renomeadas."""
    p = os.path.normpath(path)
    return p == "/" or os.path.dirname(p) == "/"


def is_doc(filename):
    return filename.lower().endswith(DOC_EXTS)


def is_archive(filename):
    low = filename.lower()
    return any(low.endswith(e) for e in ARCHIVE_EXTS)


def is_pw_error(txt):
    low = txt.lower()
    return "assphrase" in low or "ncrypt" in low or "assword" in low


def is_7z_rar(path):
    low = path.lower()
    if low.endswith((".7z", ".rar")):
        return True
    try:
        with open(path, "rb") as f:
            h = f.read(8)
        return h.startswith(b"7z\xbc\xaf\x27\x1c") or h.startswith(b"Rar!")
    except OSError:
        return False


def find_7z():
    """Caminho do 7-Zip (7zz) que acompanha o app em bin/, ou o do sistema se houver."""
    cands = [os.path.join(HERE, "bin", "7zz")]
    for n in ("7zz", "7zzs", "7z", "7za"):
        w = shutil.which(n)
        if w:
            cands.append(w)
    for c in cands:
        if os.path.isfile(c):
            if not os.access(c, os.X_OK):
                try:
                    os.chmod(c, 0o755)
                except OSError:
                    pass
            if os.access(c, os.X_OK):
                return c
    return None


class Need7z(Exception):
    """O libarchive não consegue abrir (7z/RAR com senha): quem resolve é o 7-Zip."""


WRONG_PW = ("wrong password", "data error in encrypted", "crc failed in encrypted",
            "cannot open encrypted archive")


def add_passphrases(L, a, pws):
    """Entrega as senhas conhecidas ao libarchive; ele tenta uma por uma em cada item."""
    if not pws or not hasattr(L, "archive_read_add_passphrase"):
        return
    for p in pws:
        try:
            L.archive_read_add_passphrase(a, p.encode("utf-8"))
        except Exception:
            pass


class ExtractJob(threading.Thread):
    def __init__(self, path, dest, passwords=None):
        super().__init__(daemon=True)
        self.path = path
        self.dest = dest
        self.passwords = list(passwords or [])
        self.status = "run"   # run | ok | err | needpw
        self.cur = ""
        self.files = 0
        self.pct = 0
        self.warns = 0
        self.msg = ""
        self.cancel = False

    def _pw_check(self, L, a):
        """True se o libarchive pediu senha (ou recusou a que foi dada). Se o formato não
        decifra de jeito nenhum (7z/RAR), levanta um erro claro."""
        e = L.archive_error_string(a)
        txt = e.decode("utf-8", "replace") if e else ""
        low = txt.lower()
        if "passphrase required" in low or "incorrect passphrase" in low:
            self.status = "needpw"
            return True
        if is_pw_error(txt):
            raise Need7z()
        return False

    def run(self):
        try:
            self._run_lib()
        except Need7z:
            self._run_7zz()
            return
        # 7z/RAR que o libarchive não conseguiu (senha, cabeçalho cifrado, método não suportado):
        # tenta o 7-Zip embutido antes de desistir
        if self.status == "err" and not self.cancel and is_7z_rar(self.path) and find_7z():
            log("libarchive falhou (%s); tentando o 7-Zip" % self.msg)
            self.status, self.msg, self.files, self.pct, self.warns = "run", "", 0, 0, 0
            self._run_7zz()

    def _run_7zz(self):
        """7z/RAR com senha: usa o 7-Zip embutido. Extrai numa pasta temporária ao lado do
        destino; só se a senha servir o conteúdo é movido para o destino (sem lixo se errar)."""
        self.files = 0
        self.pct = 0
        try:
            exe = find_7z()
            if not exe:
                raise RuntimeError(T("7-Zip não encontrado (pasta bin)"))
            stage = self.dest.rstrip("/") + ".rdx-tmp"
            # sem senha conhecida testa uma senha qualquer: se o arquivo for cifrado o 7-Zip
            # responde "wrong password" (e o app pede a senha); se não for, ele extrai normalmente
            for pw in (self.passwords or ["rdx-sem-senha"]):
                if self.cancel:
                    self.status, self.msg = "err", T("Cancelado")
                    return
                shutil.rmtree(stage, ignore_errors=True)
                os.makedirs(stage, exist_ok=True)
                rc, out = self._call_7zz(exe, pw, stage)
                if self.cancel:
                    shutil.rmtree(stage, ignore_errors=True)
                    self.status, self.msg = "err", T("Cancelado")
                    return
                low = out.lower()
                if rc in (0, 1) and not any(k in low for k in WRONG_PW):
                    self._commit_stage(stage)
                    self.pct = 100
                    self.status = "ok"
                    if rc == 1:
                        self.warns += 1
                    return
                shutil.rmtree(stage, ignore_errors=True)
                if any(k in low for k in WRONG_PW):
                    continue                      # senha errada: tenta a próxima conhecida
                log("7zz rc=%s: %s" % (rc, out[-400:]))
                raise RuntimeError(T("Erro ao extrair") + " (7-Zip %s)" % rc)
            self.status = "needpw"
            self.files = 0
        except Exception as e:  # noqa
            self.status = "err"
            self.msg = str(e) or e.__class__.__name__
            log("ERRO 7zz: " + traceback.format_exc())
        finally:
            if self.status == "needpw":
                try:
                    os.rmdir(self.dest)           # pasta criada vazia; não deixa para trás
                except OSError:
                    pass

    def _call_7zz(self, exe, pw, stage):
        env = dict(os.environ)
        env.setdefault("LC_ALL", "C.UTF-8")
        args = [exe, "x", "-y", "-aoa", "-bb1", "-bsp1", "-bse1", "-bso1", "-p" + pw,
                "-o" + stage, "--", self.path]
        try:
            pr = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, env=env)
        except PermissionError:
            # cartão montado sem permissão de executar: roda uma cópia em /tmp
            try:
                tmp = os.path.join(tempfile.gettempdir(), "rdx-7zz")
                shutil.copyfile(exe, tmp)
                os.chmod(tmp, 0o755)
                args[0] = tmp
                pr = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, env=env)
            except OSError as e:
                raise RuntimeError(T("7-Zip não pôde ser executado") + ": " + str(e))
        except OSError as e:
            raise RuntimeError(T("7-Zip não pôde ser executado") + ": " + str(e))
        buf = b""
        tail = b""
        n = 0
        try:
            while True:
                if self.cancel:
                    pr.kill()
                    break
                chunk = os.read(pr.stdout.fileno(), 4096)
                if not chunk:
                    break
                tail = (tail + chunk)[-3000:]
                buf += chunk
                parts = re.split(rb"[\r\n\x08]+", buf)
                buf = parts.pop()
                for ln in parts:
                    m = re.match(rb"\s*(\d+)%(?:\s+\d+)?(?:\s+-\s+(.*))?$", ln)
                    if m:
                        self.pct = min(99, int(m.group(1)))
                        if m.group(2):
                            self.cur = m.group(2).decode("utf-8", "replace")
                    elif ln.startswith((b"- ", b"T ")):
                        n += 1
                        self.cur = ln[2:].decode("utf-8", "replace")
                        self.files = n
        finally:
            try:
                pr.stdout.close()
            except Exception:
                pass
            rc = pr.wait()
        return rc, tail.decode("utf-8", "replace")

    def _commit_stage(self, stage):
        """Move o que o 7-Zip extraiu para o destino (juntando pastas), descartando links
        que apontem para fora."""
        root = os.path.realpath(stage)
        count = 0
        for dp, dn, fn in os.walk(stage):
            for f in list(fn) + list(dn):
                fp = os.path.join(dp, f)
                if os.path.islink(fp):
                    t = os.path.realpath(fp)
                    if not (t == root or t.startswith(root + os.sep)):
                        os.remove(fp)
                        self.warns += 1
        os.makedirs(self.dest, exist_ok=True)
        for dp, dn, fn in os.walk(stage):
            rel = os.path.relpath(dp, stage)
            out = self.dest if rel == "." else os.path.join(self.dest, rel)
            os.makedirs(out, exist_ok=True)
            for f in fn:
                dst = os.path.join(out, f)
                if os.path.isdir(dst) and not os.path.islink(dst):
                    shutil.rmtree(dst)
                shutil.move(os.path.join(dp, f), dst)
                count += 1
        shutil.rmtree(stage, ignore_errors=True)
        self.files = count

    def _run_lib(self):
        a = None
        L = None
        try:
            L = arc()
            size = max(os.path.getsize(self.path), 1)
            os.makedirs(self.dest, exist_ok=True)
            a = L.archive_read_new()
            L.archive_read_support_filter_all(a)
            L.archive_read_support_format_all(a)
            add_passphrases(L, a, self.passwords)
            r = L.archive_read_open_filename(a, os.fsencode(self.path), 65536)
            if r != A_OK:
                if self._pw_check(L, a):
                    return
                raise RuntimeError(self._err(L, a, T("Não consegui abrir o arquivo")))
            entry = c_void_p()
            last_err = ""
            while True:
                if self.cancel:
                    self.status, self.msg = "err", T("Cancelado")
                    return
                r = L.archive_read_next_header(a, byref(entry))
                if r == A_EOF:
                    break
                if r < A_WARN:
                    if self._pw_check(L, a):
                        return
                    raise RuntimeError(self._err(L, a, T("Arquivo danificado ou formato não suportado")))
                raw = L.archive_entry_pathname(entry)
                if raw is None:
                    continue
                rel = safe_rel(os.fsdecode(raw))
                if not rel:
                    continue
                full = os.path.join(self.dest, rel)
                L.archive_entry_set_pathname(entry, os.fsencode(full))
                hl = L.archive_entry_hardlink(entry)
                if hl:
                    hrel = safe_rel(os.fsdecode(hl))
                    if hrel:
                        L.archive_entry_set_hardlink(entry, os.fsencode(os.path.join(self.dest, hrel)))
                self.cur = rel
                r = L.archive_read_extract(a, entry, EXTRACT_FLAGS)
                if r == A_OK or r == A_WARN:
                    self.files += 1
                    if r == A_WARN:
                        self.warns += 1
                else:
                    try:
                        need_pw = self._pw_check(L, a)
                    except Need7z:
                        need_pw = None
                    if need_pw is None or need_pw:
                        try:                      # o libarchive deixa um arquivo vazio/lixo do item que falhou
                            if os.path.isfile(full):
                                os.remove(full)
                        except OSError:
                            pass
                        if need_pw is None:
                            raise Need7z()
                        return
                    if r <= A_FATAL:
                        raise RuntimeError(self._err(L, a, T("Erro ao extrair")))
                    self.warns += 1
                    last_err = self._err(L, a, "")
                    log("falha em %s: %s" % (rel, last_err))
                self.pct = min(99, int(L.archive_filter_bytes(a, 0) * 100 / size))
            self.pct = 100
            self.status = "ok"
            if self.files == 0 and last_err:
                self.status, self.msg = "err", last_err
        except Need7z:
            raise
        except Exception as e:  # noqa
            self.status = "err"
            self.msg = str(e) or e.__class__.__name__
            log("ERRO extração: " + traceback.format_exc())
        finally:
            if a is not None and L is not None:
                try:
                    L.archive_read_close(a)
                    L.archive_read_free(a)
                except Exception:
                    pass

    @staticmethod
    def _err(L, a, default):
        e = L.archive_error_string(a)
        txt = e.decode("utf-8", "replace") if e else default
        if is_pw_error(txt):
            return T("Arquivo protegido por senha")
        return txt or default


class BatchJob(threading.Thread):
    """Extrai uma lista de (arquivo, destino) em sequência, uma de cada vez.
    Se um arquivo pedir senha, `ask` é preenchido e a thread espera a interface responder
    (answer). Senhas que funcionaram são reaproveitadas nos próximos arquivos do lote."""

    def __init__(self, jobs, delete_after):
        super().__init__(daemon=True)
        self.jobs = jobs
        self.delete_after = delete_after
        self.total = len(jobs)
        self.idx = 0
        self.cur = None          # ExtractJob em andamento
        self.results = []
        self.deleted = 0
        self.status = "run"      # run | done
        self.cancel = False
        self.good_pw = []        # senhas que já funcionaram neste lote
        self.ask = None          # {"name": ..., "wrong": bool} enquanto espera uma senha
        self.pw_answer = None
        self.pw_event = threading.Event()

    def request_cancel(self):
        self.cancel = True
        j = self.cur
        if j is not None:
            j.cancel = True
        self.pw_answer = None
        self.pw_event.set()

    def answer(self, pw):
        """Chamado pela interface: a senha digitada, ou None para pular este arquivo."""
        self.pw_answer = pw
        self.ask = None
        self.pw_event.set()

    def _extract(self, path, dest):
        typed = []
        while True:
            j = ExtractJob(path, dest, typed + self.good_pw)
            self.cur = j
            j.run()          # roda aqui mesmo, sem nova thread
            if j.status != "needpw":
                break
            if self.cancel:
                j.status, j.msg = "err", T("Cancelado")
                break
            self.pw_event.clear()
            self.pw_answer = None
            self.ask = {"name": os.path.basename(path), "wrong": bool(typed)}
            self.pw_event.wait()
            pw = self.pw_answer
            if pw is None or self.cancel:
                j.status, j.msg = "err", T("Cancelado") if self.cancel else T("Senha não informada")
                if j.files == 0:                  # não deixa pasta vazia para trás
                    try:
                        os.rmdir(dest)
                    except OSError:
                        pass
                break
            typed = [pw]
        if j.status == "ok" and typed and typed[0] not in self.good_pw:
            self.good_pw.insert(0, typed[0])
        return j

    def run(self):
        try:
            for i, (path, dest) in enumerate(self.jobs):
                if self.cancel:
                    break
                self.idx = i
                j = self._extract(path, dest)
                res = {"path": path, "dest": dest, "status": j.status, "files": j.files,
                       "warns": j.warns, "msg": j.msg, "deleted": False}
                # só apaga o original se tudo foi extraído sem nenhum item ignorado
                if self.delete_after and j.status == "ok" and j.warns == 0 and j.files > 0:
                    try:
                        os.remove(path)
                        res["deleted"] = True
                        self.deleted += 1
                    except OSError as ex:
                        res["msg"] = T("Não consegui apagar o original")
                        log("remover %s: %s" % (path, ex))
                self.results.append(res)
        except Exception:
            log("ERRO lote: " + traceback.format_exc())
        finally:
            self.status = "done"


class ScanJob(threading.Thread):
    """Lê o conteúdo de um ou mais arquivos (sem extrair): total descompactado e lista."""
    MAX_ENTRIES = 20000

    def __init__(self, paths, keep=False):
        super().__init__(daemon=True)
        self.paths = paths
        self.keep = keep
        self.entries = []        # (nome, tamanho, é_pasta)
        self.items = 0
        self.total = 0
        self.done = False
        self.msg = ""
        self.encrypted = False
        self.cancel = False

    def run(self):
        try:
            L = arc()
            for p in self.paths:
                if self.cancel:
                    break
                self._scan(L, p)
        except Exception as e:  # noqa
            self.msg = str(e) or e.__class__.__name__
            log("ERRO leitura: " + traceback.format_exc())
        finally:
            self.done = True

    def _scan(self, L, path):
        a = L.archive_read_new()
        try:
            L.archive_read_support_filter_all(a)
            L.archive_read_support_format_all(a)
            if L.archive_read_open_filename(a, os.fsencode(path), 65536) != A_OK:
                e = L.archive_error_string(a)
                if is_pw_error(e.decode("utf-8", "replace") if e else ""):
                    self.encrypted = True         # cabeçalho cifrado: não dá para listar sem senha
                    return
                raise RuntimeError(ExtractJob._err(L, a, T("Não consegui abrir o arquivo")))
            entry = c_void_p()
            while not self.cancel:
                r = L.archive_read_next_header(a, byref(entry))
                if r == A_EOF:
                    break
                if r < A_WARN:
                    e = L.archive_error_string(a)
                    if is_pw_error(e.decode("utf-8", "replace") if e else ""):
                        self.encrypted = True
                        return
                    raise RuntimeError(ExtractJob._err(L, a, T("Arquivo danificado ou formato não suportado")))
                raw = L.archive_entry_pathname(entry)
                name = safe_rel(os.fsdecode(raw)) if raw else None
                if hasattr(L, "archive_entry_is_encrypted") and L.archive_entry_is_encrypted(entry):
                    self.encrypted = True
                if name:
                    isdir = (L.archive_entry_filetype(entry) & S_IFMT) == S_IFDIR
                    size = L.archive_entry_size(entry) if L.archive_entry_size_is_set(entry) else 0
                    self.items += 1
                    if not isdir:
                        self.total += max(0, size)
                    if self.keep and len(self.entries) < self.MAX_ENTRIES:
                        self.entries.append((name, max(0, size), isdir))
                L.archive_read_data_skip(a)
        finally:
            try:
                L.archive_read_close(a)
                L.archive_read_free(a)
            except Exception:
                pass


# --------------------------------------------------------------------------
# SDL2 (ctypes)
# --------------------------------------------------------------------------
class SDL_Rect(ctypes.Structure):
    _fields_ = [("x", c_int), ("y", c_int), ("w", c_int), ("h", c_int)]


class SDL_Color(ctypes.Structure):
    _fields_ = [("r", c_uint8), ("g", c_uint8), ("b", c_uint8), ("a", c_uint8)]


W, H = 640, 480

# Paleta no estilo ES File Explorer
BLUE = (33, 150, 243)
BLUE_D = (25, 118, 210)
BG = (250, 250, 250)
PATHBAR = (236, 239, 241)
SEP = (225, 228, 230)
SEL = (187, 222, 251)
MARK = (220, 237, 200)
MARK_SEL = (165, 214, 167)
TXT = (33, 33, 33)
TXT2 = (117, 117, 117)
DISABLED = (176, 176, 176)
WHITE = (255, 255, 255)
GREEN = (67, 160, 71)
RED = (229, 57, 53)
ORANGE = (251, 140, 0)
YELLOW = (255, 235, 59)
YELLOW_B = (255, 160, 0)
YELLOW_F = (255, 202, 40)
GREY_B = (120, 144, 156)
GREY_F = (176, 190, 197)
FOOT = (238, 238, 238)
DLG = (255, 255, 255)          # fundo das janelas
BOX = (240, 240, 240)          # caixas/barras neutras
BLUE_T = (25, 118, 210)        # azul de texto
HINT_K = (97, 97, 97)
HINT_T = (66, 66, 66)
THEMES = {
    "claro": dict(BG=(250, 250, 250), PATHBAR=(236, 239, 241), SEP=(225, 228, 230), SEL=(187, 222, 251),
                  MARK=(220, 237, 200), MARK_SEL=(165, 214, 167), TXT=(33, 33, 33), TXT2=(117, 117, 117),
                  DISABLED=(176, 176, 176), FOOT=(238, 238, 238), DLG=(255, 255, 255), BOX=(240, 240, 240),
                  BLUE_T=(25, 118, 210), HINT_K=(97, 97, 97), HINT_T=(66, 66, 66)),
    "escuro": dict(BG=(30, 30, 32), PATHBAR=(44, 44, 48), SEP=(60, 60, 64), SEL=(30, 66, 104),
                   MARK=(38, 60, 40), MARK_SEL=(48, 88, 54), TXT=(236, 236, 236), TXT2=(160, 160, 165),
                   DISABLED=(100, 100, 104), FOOT=(44, 44, 48), DLG=(46, 46, 50), BOX=(62, 62, 68),
                   BLUE_T=(110, 185, 250), HINT_K=(110, 110, 116), HINT_T=(205, 205, 210)),
}
THEME = "claro"
SORT_MODE = 0
SORT_NAMES = ["Nome", "Data", "Tamanho"]
OPTS = os.path.join(HERE, "opcoes.json")


def apply_theme(name):
    global THEME
    if name not in THEMES:
        name = "claro"
    THEME = name
    g = globals()
    for k, v in THEMES[name].items():
        g[k] = v

K_UP, K_DOWN, K_LEFT, K_RIGHT = 0x40000052, 0x40000051, 0x40000050, 0x4000004F
K_RETURN, K_ESC, K_BACKSPACE, K_X = 13, 27, 8, 0x78
K_Y, K_TAB = 0x79, 9
KEYMAP = {K_UP: "up", K_DOWN: "down", K_LEFT: "left", K_RIGHT: "right",
          K_RETURN: "a", K_BACKSPACE: "b", K_ESC: "start", K_X: "x", K_Y: "y", K_TAB: "select"}

CALIB_STEPS = [("up", "CIMA"), ("down", "BAIXO"), ("left", "ESQUERDA"),
               ("right", "DIREITA"), ("a", "A (confirmar)"),
               ("b", "B (voltar)"), ("start", "START (menu)"),
               ("x", "X (marcar arquivos)"), ("y", "Y (arquivo)"), ("select", "SELECT"),
               ("l", "L (página acima)"), ("r", "R (página abaixo)"),
               ("ah", "ANALÓG. ESQUERDA"), ("av", "ANALÓG. CIMA")]
CALIB_OPT = ("y", "select", "l", "r", "ah", "av")      # passos que dá para pular

# modos de destino: (descrição, em outra pasta?, cria pasta com o nome do arquivo?)
DEST_MODES = [("Ao lado, em subpasta com o nome", False, True),
              ("Ao lado, direto (sem subpasta)", False, False),
              ("Outra pasta, em subpasta com o nome", True, True),
              ("Outra pasta, direto (sem subpasta)", True, False)]

EXT_STYLE = {
    "pdf": ("PDF", (229, 57, 53)), "docx": ("DOC", (25, 118, 210)),
    "xlsx": ("XLS", (46, 125, 50)), "csv": ("CSV", (46, 125, 50)), "tsv": ("TSV", (46, 125, 50)),
    "zip": ("ZIP", (251, 140, 0)), "cbz": ("CBZ", (251, 140, 0)),
    "7z": ("7Z", (0, 150, 136)),
    "rar": ("RAR", (142, 36, 170)), "cbr": ("CBR", (142, 36, 170)),
    "tar": ("TAR", (84, 110, 122)), "tgz": ("TGZ", (84, 110, 122)),
    "tbz2": ("TBZ", (84, 110, 122)), "txz": ("TXZ", (84, 110, 122)),
    "iso": ("ISO", (0, 121, 107)), "cab": ("CAB", (96, 125, 139)),
}


def ext_style(name):
    low = name.lower()
    for e in (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst", ".tar.lz"):
        if low.endswith(e):
            return "TAR", (84, 110, 122)
    ext = os.path.splitext(low)[1][1:]
    return EXT_STYLE.get(ext, ((ext[:3].upper() or "?"), (120, 144, 156)))


def find_font():
    cands = [os.path.join(HERE, "font.ttf"),
             "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
             "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
             "/usr/share/fonts/truetype/freefont/FreeSans.ttf"]
    for c in cands:
        if os.path.isfile(c):
            return c
    for root in ("/usr/share/fonts", "/usr/local/share/fonts", "/roms"):
        for dp, _dn, fn in os.walk(root):
            for f in fn:
                if f.lower().endswith(".ttf"):
                    return os.path.join(dp, f)
    return None


def human(n):
    n = float(n)
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return ("%d %s" % (n, u)) if u == "B" else ("%.1f %s" % (n, u))
        n /= 1024


def fmt_date(ts):
    try:
        return time.strftime("%d/%m/%Y %H:%M", time.localtime(ts))
    except (OverflowError, OSError, ValueError):
        return ""


def nearest_free(path):
    """Espaço livre (bytes) no disco onde `path` está/ficaria, ou None."""
    p = path
    while p and not os.path.exists(p):
        nxt = os.path.dirname(p)
        if nxt == p:
            break
        p = nxt
    try:
        st = os.statvfs(p or "/")
        return st.f_bavail * st.f_frsize
    except OSError:
        return None


class TextLoader(threading.Thread):
    """Lê arquivos de texto simples para o leitor (mesma interface do rdx_docs.DocLoader)."""
    def __init__(self, path):
        super().__init__(daemon=True)
        self.path = path
        self.kind = "txt"
        self.blocks = []
        self.done = False
        self.msg = ""
        self.pages = 0
        self.page_done = 0
        self.cancel = False

    def run(self):
        try:
            with open(self.path, "rb") as f:
                data = f.read(3000000)
            try:
                txt = data.decode("utf-8")
            except UnicodeDecodeError:
                txt = data.decode("latin-1")
            for line in txt.splitlines():
                if self.cancel:
                    break
                line = line.replace("\t", "    ").replace("\x00", "")
                if line.strip():
                    self.blocks.append({"t": "p", "runs": [(line, 0)], "scale": 1.0, "align": "l",
                                        "indent": 0, "label": ""})
                else:
                    self.blocks.append({"t": "sp"})
            if len(data) >= 3000000:
                self.blocks.append({"t": "sep", "text": T("(arquivo cortado em 3 MB)")})
            if not self.blocks:
                self.msg = T("Arquivo vazio")
        except OSError as ex:
            self.msg = T("Não consegui abrir: %s") % ex.strerror
        finally:
            self.done = True


def unique_name(folder, name):
    if not os.path.lexists(os.path.join(folder, name)):
        return name
    stem, ext = os.path.splitext(name)
    i = 2
    while os.path.lexists(os.path.join(folder, "%s (%d)%s" % (stem, i, ext))):
        i += 1
    return "%s (%d)%s" % (stem, i, ext)


def tree_size(path):
    try:
        if os.path.islink(path) or os.path.isfile(path):
            return os.lstat(path).st_size
        tot = 0
        for dp, dn, fn in os.walk(path):
            for f in fn:
                try:
                    tot += os.lstat(os.path.join(dp, f)).st_size
                except OSError:
                    pass
        return tot
    except OSError:
        return 0


class FileOp(threading.Thread):
    """Copiar / mover / excluir em segundo plano, com progresso e cancelamento."""
    def __init__(self, kind, items, dest=None, move=False):
        super().__init__(daemon=True)
        self.kind, self.items, self.dest, self.move = kind, list(items), dest, move
        self.status = "run"
        self.cancel = False
        self.errors = []
        self.cur = ""
        self.total = 0
        self.done = 0
        self.ok = 0

    def request_cancel(self):
        self.cancel = True

    def _copy_file(self, src, dst):
        try:
            with open(src, "rb") as fi, open(dst, "wb") as fo:
                while True:
                    if self.cancel:
                        raise InterruptedError
                    b = fi.read(1 << 20)
                    if not b:
                        break
                    fo.write(b)
                    self.done += len(b)
        except BaseException:
            try:
                os.remove(dst)
            except OSError:
                pass
            raise
        try:
            shutil.copystat(src, dst)
        except OSError:
            pass

    def _copy_tree(self, src, dst):
        os.makedirs(dst)
        with os.scandir(src) as it:
            entries = list(it)
        for e in entries:
            if self.cancel:
                raise InterruptedError
            d = os.path.join(dst, e.name)
            try:
                if e.is_symlink():
                    os.symlink(os.readlink(e.path), d)
                elif e.is_dir():
                    self._copy_tree(e.path, d)
                else:
                    self.cur = e.name
                    self._copy_file(e.path, d)
            except InterruptedError:
                raise
            except OSError as ex:
                self.errors.append("%s: %s" % (e.name, ex.strerror or ex))
        try:
            shutil.copystat(src, dst)
        except OSError:
            pass

    def run(self):
        try:
            if self.kind == "delete":
                self.total = len(self.items)
                for p in self.items:
                    if self.cancel:
                        break
                    self.cur = os.path.basename(p)
                    try:
                        if os.path.islink(p) or os.path.isfile(p):
                            os.remove(p)
                        else:
                            shutil.rmtree(p)
                        self.ok += 1
                    except OSError as ex:
                        self.errors.append("%s: %s" % (self.cur, ex.strerror or ex))
                    self.done += 1
            else:
                self.cur = T("Calculando...")
                sizes = {p: tree_size(p) for p in self.items}
                self.total = max(1, sum(sizes.values()))
                for src in self.items:
                    if self.cancel:
                        break
                    name = os.path.basename(src.rstrip("/"))
                    self.cur = name
                    try:
                        if not os.path.lexists(src):
                            raise OSError(errno.ENOENT, T("não existe mais"))
                        if os.path.isdir(src) and (self.dest == src or self.dest.startswith(src.rstrip("/") + "/")):
                            raise OSError(errno.EINVAL, T("não dá para colocar a pasta dentro dela mesma"))
                        if self.move and os.path.dirname(src.rstrip("/")) == self.dest.rstrip("/"):
                            self.done += sizes[src]
                            continue
                        dst = os.path.join(self.dest, unique_name(self.dest, name))
                        if self.move:
                            try:
                                os.rename(src, dst)
                                self.done += sizes[src]
                            except OSError as ex:
                                if ex.errno != errno.EXDEV:
                                    raise
                                self._do_copy(src, dst)
                                if os.path.isdir(src) and not os.path.islink(src):
                                    shutil.rmtree(src)
                                else:
                                    os.remove(src)
                        else:
                            self._do_copy(src, dst)
                        self.ok += 1
                    except InterruptedError:
                        break
                    except OSError as ex:
                        self.errors.append("%s: %s" % (name, ex.strerror or ex))
        except Exception as ex:       # noqa
            self.errors.append(T("erro: %s") % ex)
            log("FileOp: " + traceback.format_exc())
        finally:
            self.status = "done"

    def _do_copy(self, src, dst):
        if os.path.islink(src):
            os.symlink(os.readlink(src), dst)
        elif os.path.isdir(src):
            self._copy_tree(src, dst)
        else:
            self._copy_file(src, dst)


def free_text(path):
    f = nearest_free(path)
    return (T("Livre: ") + human(f)) if f is not None else ""


def dest_for(path, mode, other_dir):
    _label, other, sub = DEST_MODES[mode]
    base = other_dir if other else os.path.dirname(path)
    return os.path.join(base, archive_stem(os.path.basename(path))) if sub else base


def list_dir(path, dirs_only=False):
    """Retorna lista de (rótulo, tipo, caminho, tamanho, data).
    dirs_only=True é o modo 'escolher pasta' (ganha a linha 'Usar esta pasta')."""
    items = []
    if dirs_only:
        items.append(("Usar esta pasta", "use", path, 0, 0))
    if path != "/":
        items.append(("..", "up", os.path.dirname(path.rstrip("/")) or "/", 0, 0))
    dirs, files = [], []
    try:
        with os.scandir(path) as it:
            for e in it:
                if is_system(e.name):
                    continue
                try:
                    if e.is_dir():
                        try:
                            m = e.stat().st_mtime
                        except OSError:
                            m = 0
                        dirs.append((e.name, m))
                    elif not dirs_only and e.is_file() and (SHOW_ALL or is_archive(e.name) or is_doc(e.name)):
                        st = e.stat()
                        files.append((e.name, st.st_size, st.st_mtime))
                except OSError:
                    pass
    except OSError as ex:
        log("scandir %s: %s" % (path, ex))
    if SORT_MODE == 1:
        dirs.sort(key=lambda x: -x[1])
        files.sort(key=lambda x: -x[2])
    elif SORT_MODE == 2:
        dirs.sort(key=lambda x: x[0].lower())
        files.sort(key=lambda x: -x[1])
    else:
        dirs.sort(key=lambda x: x[0].lower())
        files.sort(key=lambda x: x[0].lower())
    for d, m in dirs:
        items.append((d, "dir", os.path.join(path, d), 0, m))
    for f, s, m in files:
        items.append((f, "file" if is_archive(f) else ("doc" if is_doc(f) else "other"), os.path.join(path, f), s, m))
    return items


ROWH = {"mode": 46, "folder": 46, "delete": 40, "view": 40, "go": 46}


def main():
    global W, H, SORT_MODE, SHOW_ALL
    log("=== iniciando RdX Explorer v%s ===" % VERSION)
    if rdx_docs is not None:
        rdx_docs.LOGGER = log
    elif IMPORT_ERR:
        log("leitor indisponível: " + IMPORT_ERR)
    sdl = _load(["libSDL2-2.0.so.0", "libSDL2.so"])
    ttf = _load(["libSDL2_ttf-2.0.so.0", "libSDL2_ttf.so"])
    try:
        arc()   # carrega a libarchive antes de usar threads
    except OSError as e:
        log("libarchive: %s" % e)

    sdl.SDL_Init.argtypes = [c_uint32]
    sdl.SDL_GetError.restype = c_char_p
    sdl.SDL_CreateWindow.argtypes = [c_char_p, c_int, c_int, c_int, c_int, c_uint32]
    sdl.SDL_CreateWindow.restype = c_void_p
    sdl.SDL_CreateRenderer.argtypes = [c_void_p, c_int, c_uint32]
    sdl.SDL_CreateRenderer.restype = c_void_p
    sdl.SDL_RenderSetLogicalSize.argtypes = [c_void_p, c_int, c_int]
    sdl.SDL_SetRenderDrawColor.argtypes = [c_void_p, c_uint8, c_uint8, c_uint8, c_uint8]
    sdl.SDL_SetRenderDrawBlendMode.argtypes = [c_void_p, c_int]
    sdl.SDL_RenderClear.argtypes = [c_void_p]
    sdl.SDL_RenderFillRect.argtypes = [c_void_p, POINTER(SDL_Rect)]
    sdl.SDL_RenderPresent.argtypes = [c_void_p]
    sdl.SDL_RenderCopy.argtypes = [c_void_p, c_void_p, c_void_p, POINTER(SDL_Rect)]
    sdl.SDL_CreateTextureFromSurface.argtypes = [c_void_p, c_void_p]
    sdl.SDL_CreateTextureFromSurface.restype = c_void_p
    sdl.SDL_FreeSurface.argtypes = [c_void_p]
    sdl.SDL_DestroyTexture.argtypes = [c_void_p]
    sdl.SDL_QueryTexture.argtypes = [c_void_p, c_void_p, c_void_p, POINTER(c_int), POINTER(c_int)]
    sdl.SDL_PollEvent.argtypes = [c_void_p]
    sdl.SDL_Delay.argtypes = [c_uint32]
    sdl.SDL_JoystickOpen.argtypes = [c_int]
    sdl.SDL_JoystickOpen.restype = c_void_p
    sdl.SDL_ShowCursor.argtypes = [c_int]
    sdl.SDL_SetHint.argtypes = [c_char_p, c_char_p]
    sdl.SDL_GetRendererOutputSize.argtypes = [c_void_p, POINTER(c_int), POINTER(c_int)]
    sdl.SDL_GetWindowSize.argtypes = [c_void_p, POINTER(c_int), POINTER(c_int)]
    sdl.SDL_GetDisplayBounds.argtypes = [c_int, POINTER(SDL_Rect)]
    sdl.SDL_JoystickNumButtons.argtypes = [c_void_p]
    sdl.SDL_JoystickNumAxes.argtypes = [c_void_p]
    sdl.SDL_JoystickNumHats.argtypes = [c_void_p]
    sdl.SDL_JoystickNameForIndex.argtypes = [c_int]
    sdl.SDL_JoystickNameForIndex.restype = c_char_p
    ttf.TTF_SetFontStyle.argtypes = [c_void_p, c_int]
    ttf.TTF_OpenFont.argtypes = [c_char_p, c_int]
    ttf.TTF_OpenFont.restype = c_void_p
    ttf.TTF_RenderUTF8_Blended.argtypes = [c_void_p, c_char_p, SDL_Color]
    ttf.TTF_RenderUTF8_Blended.restype = c_void_p
    ttf.TTF_SizeUTF8.argtypes = [c_void_p, c_char_p, POINTER(c_int), POINTER(c_int)]

    sdl.SDL_SetHint(b"SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", b"1")
    # VIDEO | JOYSTICK
    if sdl.SDL_Init(0x00000020 | 0x00000200) != 0:
        raise RuntimeError("SDL_Init: %s" % sdl.SDL_GetError())
    if ttf.TTF_Init() != 0:
        raise RuntimeError("TTF_Init falhou")
    font_path = find_font()
    if not font_path:
        raise RuntimeError("Nenhuma fonte .ttf encontrada (coloque um font.ttf na pasta RdXExplorer)")
    log("fonte: " + font_path)

    def parse_mode(t):
        try:
            a, b = str(t).strip().lower().split("x")
            a, b = int(a), int(b)
            return (a, b) if 320 <= a <= 3840 and 240 <= b <= 2160 else None
        except (ValueError, AttributeError):
            return None

    # modo de vídeo: teste pendente > tela.json > tela.txt > automático
    testing = None
    modo = "auto"
    try:
        with open(SCREEN_TEST, "r") as f:
            t = json.load(f).get("modo", "auto")
        os.remove(SCREEN_TEST)           # apaga já: se travar, a próxima abertura volta ao normal
        testing = t
        modo = t
        log("teste de tela: %s" % t)
    except (OSError, ValueError, AttributeError):
        pass
    if testing is None:
        try:
            with open(SCREEN_CFG, "r") as f:
                modo = json.load(f).get("modo", "auto")
        except (OSError, ValueError, AttributeError):
            try:
                with open(SCREEN, "r") as f:
                    modo = f.read().strip().lower()
                    log("tela.txt: " + modo)
            except OSError:
                modo = "auto"
    want = parse_mode(modo) if modo != "auto" else None
    saved_modo = modo if testing is None else None
    pos = 0x1FFF0000
    win = None
    if want:
        win = sdl.SDL_CreateWindow(b"RdX Explorer", 0, 0, want[0], want[1], 0x1)   # modo de vídeo explícito
        if not win:
            log("modo %s falhou: %s" % (modo, sdl.SDL_GetError()))
    if not win:
        want = None
        win = sdl.SDL_CreateWindow(b"RdX Explorer", pos, pos, 640, 480, 0x1001)  # fullscreen desktop
    if not win:
        win = sdl.SDL_CreateWindow(b"RdX Explorer", pos, pos, 640, 480, 0)
    if not win:
        raise RuntimeError("SDL_CreateWindow: %s" % sdl.SDL_GetError())
    ren = sdl.SDL_CreateRenderer(win, -1, 0)
    if not ren:
        raise RuntimeError("SDL_CreateRenderer: %s" % sdl.SDL_GetError())
    ow, oh, ww, wh = c_int(), c_int(), c_int(), c_int()
    sdl.SDL_GetRendererOutputSize(ren, byref(ow), byref(oh))
    sdl.SDL_GetWindowSize(win, byref(ww), byref(wh))
    try:
        db = SDL_Rect()
        sdl.SDL_GetDisplayBounds(0, byref(db))
        log("display 0: %dx%d" % (db.w, db.h))
    except Exception:
        pass
    log("tela: janela %dx%d, saída do renderizador %dx%d (modo %s)" % (ww.value, wh.value, ow.value, oh.value, modo))
    # A interface é desenhada com 480 de altura (tamanho de letra e botões de sempre) e o SDL
    # estica para a tela real; a largura acompanha a proporção da tela (640 em 4:3, ~854 em 16:9).
    if ow.value >= 160 and oh.value >= 120:
        W = min(960, max(640, int(round(480.0 * ow.value / oh.value))))
    else:
        W = 640
    H = 480
    log("interface: %dx%d" % (W, H))
    sdl.SDL_RenderSetLogicalSize(ren, W, H)
    sdl.SDL_ShowCursor(0)

    joys = []
    joy_names = []
    for i in range(sdl.SDL_NumJoysticks()):
        j = sdl.SDL_JoystickOpen(i)
        if j:
            joys.append(j)
            nm = sdl.SDL_JoystickNameForIndex(i)
            joy_names.append("%s|%db%da%dh" % (nm.decode("utf-8", "replace") if nm else "?",
                                               sdl.SDL_JoystickNumButtons(j), sdl.SDL_JoystickNumAxes(j),
                                               sdl.SDL_JoystickNumHats(j)))
    log("joysticks: %d %s" % (len(joys), joy_names))

    # ---------------- desenho ----------------
    fonts = {}

    def font(size, style=0):
        k = (size, style)
        if k not in fonts:
            f = ttf.TTF_OpenFont(font_path.encode(), size)
            if f and style:
                ttf.TTF_SetFontStyle(f, style & 3)
            fonts[k] = f
        return fonts[k]

    cache = {}
    fit_cache = {}

    def text_w(s, size, style=0):
        w, h = c_int(), c_int()
        ttf.TTF_SizeUTF8(font(size, style), s.encode("utf-8"), byref(w), byref(h))
        return w.value

    def fit(s, size, maxw, left=False):
        k = (s, size, maxw, left)
        if k in fit_cache:
            return fit_cache[k]
        out = s
        if text_w(s, size) > maxw:
            lo, hi = 0, len(s)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                cand = ("…" + s[len(s) - mid:]) if left else (s[:mid] + "…")
                if text_w(cand, size) <= maxw:
                    lo = mid
                else:
                    hi = mid - 1
            out = ("…" + s[len(s) - lo:]) if left else (s[:lo] + "…")
        if len(fit_cache) > 2000:
            fit_cache.clear()
        fit_cache[k] = out
        return out

    def draw_text(s, x, y, size=18, color=TXT, maxw=None, center=False, left_cut=False, style=0):
        if not s:
            return
        if maxw:
            s = fit(s, size, maxw, left_cut)
        key = (s, size, color, style)
        ent = cache.get(key)
        if ent is None:
            surf = ttf.TTF_RenderUTF8_Blended(font(size, style), s.encode("utf-8"),
                                              SDL_Color(color[0], color[1], color[2], 255))
            if not surf:
                return
            tex = sdl.SDL_CreateTextureFromSurface(ren, surf)
            sdl.SDL_FreeSurface(surf)
            w, h = c_int(), c_int()
            sdl.SDL_QueryTexture(tex, None, None, byref(w), byref(h))
            ent = (tex, w.value, h.value)
            if len(cache) > 500:
                for t, _w, _h in cache.values():
                    sdl.SDL_DestroyTexture(t)
                cache.clear()
            cache[key] = ent
        tex, w, h = ent
        if center:
            x = x - w // 2
        r = SDL_Rect(x, y, w, h)
        sdl.SDL_RenderCopy(ren, tex, None, byref(r))

    def draw_text_r(s, xr, y, size=18, color=TXT):
        """Texto alinhado à direita em xr."""
        draw_text(s, xr - text_w(s, size), y, size, color)

    def rect(x, y, w, h, color, alpha=255):
        sdl.SDL_SetRenderDrawBlendMode(ren, 1 if alpha < 255 else 0)
        sdl.SDL_SetRenderDrawColor(ren, color[0], color[1], color[2], alpha)
        r = SDL_Rect(x, y, w, h)
        sdl.SDL_RenderFillRect(ren, byref(r))

    # ---- ícones (formas simples) ----
    def icon_folder(x, y, back, front):
        rect(x, y + 2, 15, 8, back)
        rect(x, y + 6, 34, 24, back)
        rect(x, y + 12, 34, 18, front)

    def icon_archive(x, y, name):
        label, col = ext_style(name)
        rect(x + 4, y, 26, 30, col)
        rect(x + 22, y, 8, 8, WHITE, 90)      # canto dobrado
        rect(x + 4, y + 22, 26, 8, (0, 0, 0), 55)
        draw_text(label, x + 17, y + 12, 11, WHITE, center=True)

    def icon_up(x, y):
        icon_folder(x, y, GREY_B, GREY_F)
        draw_text("↑", x + 17, y + 6, 20, WHITE, center=True)

    # ---- componentes ----
    def hint(x, key, label, fs=16, gap=16):
        kw = text_w(key, fs - 2) + 12
        rect(x, H - 29, kw, 22, HINT_K)
        draw_text(key, x + 6, H - 28, fs - 2, WHITE)
        draw_text(label, x + kw + 6, H - 29, fs, HINT_T)
        return x + kw + 6 + text_w(label, fs) + gap

    def footer(hints):
        hints = [(k, T(l)) for k, l in hints]
        rect(0, H - 36, W, 36, FOOT)
        rect(0, H - 36, W, 1, SEP)
        # se não couber na largura da tela, reduz a letra e os espaços
        for fs, gap in ((16, 16), (14, 10), (13, 7), (12, 5)):
            tot = 12 + sum(text_w(k, fs - 2) + 12 + 6 + text_w(l, fs) + gap for k, l in hints)
            if tot <= W - 4:
                break
        x = 12
        for k, lbl in hints:
            x = hint(x, k, lbl, fs, gap)

    def button(x, y, key, label, color):
        kw = text_w(key, 15) + 12
        lw = text_w(label, 18)
        bw = kw + lw + 30
        rect(x, y, bw, 36, color)
        rect(x + 8, y + 7, kw, 22, (0, 0, 0), 60)
        draw_text(key, x + 14, y + 9, 15, WHITE)
        draw_text(label, x + kw + 20, y + 7, 18, WHITE)
        return bw

    def dialog(title, head_color, h, w=560):
        w = min(w, W - 24)
        rect(0, 0, W, H, (0, 0, 0), 150)
        x = (W - w) // 2
        y = (H - h) // 2
        rect(x + 4, y + 6, w, h, (0, 0, 0), 90)
        rect(x, y, w, h, DLG)
        rect(x, y, w, 44, head_color)
        draw_text(title, x + 18, y + 9, 22, WHITE, w - 36)
        return x, y, w, h

    def progress(x, y, w, h, pct, color=BLUE):
        rect(x, y, w, h, SEP)
        rect(x, y, int(w * max(0, min(100, pct)) / 100.0), h, color)

    # ---------------- entrada ----------------
    buf = ctypes.create_string_buffer(64)
    addr = ctypes.addressof(buf)
    axis_state = {}

    def poll():
        """Retorna (acao_teclado, token_joystick, soltou) ou None. Um evento por chamada."""
        if not sdl.SDL_PollEvent(addr):
            return None
        raw = bytes(buf)
        t = struct.unpack_from("<I", raw, 0)[0]
        if t == 0x100:
            return ("quit", None, False)
        if t == 0x300:  # KEYDOWN
            sym = struct.unpack_from("<i", raw, 20)[0]
            return (KEYMAP.get(sym), None, False)
        if t == 0x603:  # JOYBUTTONDOWN
            return (None, ("b", raw[12]), False)
        if t == 0x604:  # JOYBUTTONUP
            return (None, ("b", raw[12]), True)
        if t == 0x602:  # JOYHATMOTION
            if raw[13] != 0:
                return (None, ("h", raw[12], raw[13]), False)
            return (None, ("h", raw[12], 0), True)
        if t == 0x600:  # JOYAXISMOTION
            ax = raw[12]
            v = struct.unpack_from("<h", raw, 16)[0]
            new = 1 if v > 16000 else (-1 if v < -16000 else 0)
            old = axis_state.get(ax, 0)
            axis_state[ax] = new
            if new != 0 and new != old:
                return (None, ("a", ax, new), False)
            if new == 0 and old != 0:
                return (None, ("a", ax, 0), True)
        return (None, None, False)

    # ---------------- mapeamento ----------------
    def dev_key():
        return ";".join(joy_names) or "teclado"

    def read_json(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def build_inv(prof):
        """Perfil (dict) -> {token: ação}. Analógico: ESQ/DIR e CIMA/BAIXO viram direcionais."""
        tok = {}
        for k in ACTIONS:
            v = prof.get(k)
            if isinstance(v, (list, tuple)) and len(v) >= 2:
                tok[k] = tuple(v)
        for k in DEFAULT_ONLY:     # o que faltar usa o padrão, se o botão estiver livre
            if k not in tok and DEFAULT_MAP[k] not in tok.values():
                tok[k] = DEFAULT_MAP[k]
        m = {v: k for k, v in tok.items()}
        an = prof.get("analog") if isinstance(prof.get("analog"), dict) else {}
        h = an.get("h") if isinstance(an.get("h"), list) and len(an["h"]) == 2 else [0, -1]
        vv = an.get("v") if isinstance(an.get("v"), list) and len(an["v"]) == 2 else [1, -1]
        for (ax, dr), act in (((h[0], h[1]), "left"), ((h[0], -h[1]), "right"),
                              ((vv[0], vv[1]), "up"), ((vv[0], -vv[1]), "down")):
            m.setdefault(("a", ax, dr), act)
        return m

    def load_mapping():
        """Perfil de botões deste aparelho (botoes_usuario.json, por tipo de controle).
        Retorna {token: ação} ou None se ainda não foi configurado."""
        prof = read_json(USER_CONFIG).get(dev_key())
        if isinstance(prof, dict) and "up" in prof:
            log("perfil de botões carregado (%s)" % dev_key())
            prof_box["p"] = prof
            return build_inv(prof)
        return None

    def save_mapping(d, analog, skipped=()):
        full = read_json(USER_CONFIG)
        prof = {k: list(v) for k, v in d.items()}
        if analog:
            prof["analog"] = {k: list(v) for k, v in analog.items()}
        if skipped:
            prof["pulados"] = sorted(set(skipped))
        full[dev_key()] = prof
        with open(USER_CONFIG, "w", encoding="utf-8") as f:
            json.dump(full, f, indent=1)
        log("botões salvos em botoes_usuario.json (%s)" % dev_key())
        return build_inv(prof)

    o_ = read_json(OPTS)
    apply_theme(o_.get("tema", "claro"))
    SORT_MODE = o_.get("ordem", 0) if o_.get("ordem", 0) in (0, 1, 2) else 0
    SHOW_ALL = bool(o_.get("todos", True))
    set_lang(o_["lang"] if o_.get("lang") in LANGS else detect_lang())

    def save_opts():
        try:
            with open(OPTS, "w", encoding="utf-8") as f:
                json.dump({"tema": THEME, "ordem": SORT_MODE, "todos": SHOW_ALL, "lang": get_lang()}, f)
        except OSError as ex:
            log("opcoes.json: %s" % ex)

    prof_box = {}
    inv = load_mapping()
    state = "browse"
    calib_i = 0
    calib_got = {}
    calib_analog = {}
    calib_skipped = []
    calib_steps = CALIB_STEPS
    calib_msg = ""
    restart = False
    srow = 0
    smode = SCREEN_MODES.index(saved_modo) if saved_modo in SCREEN_MODES else 0
    test_until = 0
    if testing is not None:
        state = "screen_test"
        test_until = time.time() + 12
    if state != "screen_test" and joys and (inv is None or os.path.exists(RECAL)):
        state = "calib"
        log("calibração: %s" % ("arquivo recalibrar" if inv is not None else "primeiro uso deste controle"))
    pp = prof_box.get("p")
    if pp and joys and state == "browse":
        # perfil antigo sem os botões novos (Y, SELECT...): pergunta só os que faltam
        falta = [st for st in CALIB_STEPS if st[0] not in pp and st[0] not in pp.get("pulados", [])
                 and not (st[0] in ("ah", "av") and "analog" in pp)]
        if falta:
            calib_steps = falta
            calib_got = {k: tuple(pp[k]) for k in ACTIONS if isinstance(pp.get(k), list)}
            calib_analog = {k: tuple(v) for k, v in (pp.get("analog") or {}).items()}
            calib_skipped = list(pp.get("pulados", []))
            calib_i = 0
            state = "calib"
            log("calibração parcial: %s" % [st[0] for st in falta])
    if inv is None:
        inv = {tuple(v): k for k, v in DEFAULT_MAP.items() if k in DEFAULT_ONLY}

    # ---------------- estado do navegador ----------------
    cwd = "/roms" if os.path.isdir("/roms") else os.path.expanduser("~")
    items = list_dir(cwd)
    free_txt = free_text(cwd)
    sel = 0
    top = 0
    HEAD_H = 44
    PATH_Y, PATH_H = HEAD_H, 28
    LIST_Y = PATH_Y + PATH_H
    ROW_H = 46
    ROWS = (H - 36 - LIST_Y) // ROW_H
    CROW = 30
    CROWS = (H - 36 - LIST_Y) // CROW
    job = None
    marked = set()
    clip = None                # área de transferência: {"mode": "copy"|"cut", "paths": [...]}
    fo = None                  # operação de arquivos em andamento
    kb = {}                    # teclado na tela
    msgbox = {}
    del_items = []
    dsel = 0
    oprow = 0
    ren_target = None
    running = True

    # estado do seletor de pasta
    pcwd = cwd
    pitems = []
    psel = ptop = 0

    # estado do diálogo de extração
    dest_mode = 0
    dest_dir = None            # pasta escolhida para os modos "outra pasta"
    dlg = {}
    csel = ctop = 0            # cursor da tela de conteúdo
    mrow = 0                   # cursor do menu
    web = None                 # painel web (rdx_web.Panel) enquanto a tela estiver aberta
    web_qr = {"url": None, "m": None}

    def web_open():
        nonlocal web, state
        if rdx_web is None or rdx_qr is None:
            show_msg(T("Painel web indisponível"), [WEB_ERR[:60] or "rdx_web"], RED)
            return
        root_ = "/roms" if os.path.isdir("/roms") else os.path.expanduser("~")
        web = rdx_web.Panel(root_, get_lang())
        if not web.start():
            show_msg(T("Não foi possível iniciar o painel web"), [web.error[:60]], RED)
            web = None
            return
        web_qr["url"] = None
        state = "web"

    def web_close():
        nonlocal web, state
        if web is not None:
            web.stop()
            web = None
        state = "browse"
        refresh()

    def clamp_view(n_items, s, t, rows):
        if s < t:
            t = s
        if s >= t + rows:
            t = s - rows + 1
        return max(0, t)

    def go(path):
        nonlocal cwd, items, sel, top, free_txt
        if os.path.isdir(path):
            cwd = path
            items = list_dir(cwd)
            free_txt = free_text(cwd)
            sel = top = 0

    def pgo(path):
        nonlocal pcwd, pitems, psel, ptop
        if os.path.isdir(path):
            pcwd = path
            pitems = list_dir(pcwd, dirs_only=True)
            psel = ptop = 0

    def dlg_rows():
        rows = ["mode"]
        if DEST_MODES[dest_mode][1]:
            rows.append("folder")
        rows.append("delete")
        if len(dlg["items"]) == 1:
            rows.append("view")
        rows.append("go")
        return rows

    def current_dests():
        return [dest_for(p, dest_mode, dest_dir or cwd) for p in dlg["items"]]

    def open_confirm(paths):
        nonlocal state, dlg
        single = len(paths) == 1
        scan = ScanJob(list(paths), keep=single)
        scan.start()
        dlg = {"items": list(paths), "delete": False, "scan": scan, "row": 0}
        dlg["row"] = len(dlg_rows()) - 1     # começa em "Extrair": A, A continua sendo o caminho rápido
        state = "confirm"

    def close_confirm():
        nonlocal state
        try:
            dlg["scan"].cancel = True
        except Exception:
            pass
        state = "browse"

    def toggle_mark(path):
        if path in marked:
            marked.discard(path)
        else:
            marked.add(path)

    def menu_rows():
        n = len([p for p in marked if is_archive(p) and os.path.isfile(p)])
        cur_file = bool(items) and items[sel][1] in ("file", "doc", "other", "dir")
        return [(T("Extrair arquivos marcados (%d)") % n, "extract", n > 0),
                (T("Marcar todos os itens desta pasta"), "markall", any(i[1] in ("file", "doc", "other", "dir") for i in items)),
                (T("Desmarcar tudo"), "clear", bool(marked)),
                (T("Marcar / desmarcar o item selecionado"), "toggle", cur_file),
                (T("Painel web  (celular via QR Code)"), "web", True),
                (T("Opções  (tela, botões, tema, idioma)"), "options", True),
                (T("Sair  (START + SELECT)"), "exit", True)]

    # ---------------- operações com arquivos (Y) ----------------
    def kb_rows():
        lg = get_lang()
        r3 = {"pt": "asdfghjklç", "es": "asdfghjklñ"}.get(lg, "asdfghjkl;")
        r5 = "áéíóúü¿¡:;" if lg == "es" else "áéíóúãõâêô"
        return ["1234567890", "qwertyuiop", r3, "zxcvbnm.-_", r5, "()[]+&'!#,"]

    KB_ACTS = ["Maiús.", "Espaço", "Apagar", "OK", "Cancelar"]

    def refresh(select=None):
        nonlocal items, free_txt, sel, top
        items = list_dir(cwd)
        free_txt = free_text(cwd)
        if select:
            sel = 0
            for i_, it in enumerate(items):
                if it[2] == select:
                    sel = i_
        else:
            sel = min(sel, max(0, len(items) - 1))
        top = clamp_view(len(items), sel, 0 if select else top, ROWS)

    def targets():
        t = sorted(p for p in marked if os.path.lexists(p))
        if t:
            return t
        if items and items[sel][1] not in ("up", "use"):
            return [items[sel][2]]
        return []

    def ops_rows():
        t = targets()
        prot = any(protected(p) for p in t)
        cnt = T(" (%d itens)") % len(t) if len(t) > 1 else ""
        pasta = ""
        if clip:
            pasta = "  (%d, %s)" % (len(clip["paths"]), T("copiar") if clip["mode"] == "copy" else T("mover"))
        return [("copy", T("Copiar") + cnt, bool(t)),
                ("cut", T("Recortar (mover)") + cnt, bool(t) and not prot),
                ("paste", T("Colar aqui") + pasta, bool(clip)),
                ("rename", T("Renomear"), len(t) == 1 and not prot),
                ("delete", T("Excluir") + cnt, bool(t) and not prot),
                ("mkdir", T("Nova pasta"), True)]

    def open_ops():
        nonlocal state, oprow
        state = "ops"
        oprow = 0

    def show_msg(title, lines, color, back="browse"):
        nonlocal state, msgbox
        msgbox = {"title": title, "lines": lines, "color": color, "back": back}
        state = "msg"

    def kb_open(title, text, cb, pw=False, cancel=None):
        nonlocal state, kb
        kb = {"title": title, "text": text, "cur": len(text), "shift": False, "r": 1, "c": 0, "cb": cb,
              "pw": pw, "show": False, "cancel": cancel}
        state = "kb"

    def pw_submit(txt):
        nonlocal state
        if not txt:               # senha vazia: continua pedindo
            return
        job.answer(txt)
        state = "working"

    def pw_cancel():
        nonlocal state
        job.answer(None)
        state = "working"

    def do_rename(txt):
        nonlocal state
        old = ren_target
        name = txt.strip()
        if not name or name in (".", "..") or "/" in name:
            show_msg(T("Nome inválido"), [T("Use um nome sem barra (/).")], RED, "kb")
            return
        new = os.path.join(os.path.dirname(old), name)
        if new == old:
            state = "browse"
            return
        if os.path.lexists(new):
            show_msg(T("Já existe"), [T("Já há um item com o nome \"%s\".") % name], RED, "kb")
            return
        try:
            os.rename(old, new)
        except OSError as ex:
            show_msg(T("Não consegui renomear"), [str(ex.strerror or ex)], RED, "kb")
            return
        if old in marked:
            marked.discard(old)
            marked.add(new)
        state = "browse"
        refresh(new)

    def do_mkdir(txt):
        nonlocal state
        name = txt.strip()
        if not name or name in (".", "..") or "/" in name:
            show_msg(T("Nome inválido"), [T("Use um nome sem barra (/).")], RED, "kb")
            return
        new = os.path.join(cwd, name)
        if os.path.lexists(new):
            show_msg(T("Já existe"), [T("Já há um item com o nome \"%s\".") % name], RED, "kb")
            return
        try:
            os.mkdir(new)
        except OSError as ex:
            show_msg(T("Não consegui criar a pasta"), [str(ex.strerror or ex)], RED, "kb")
            return
        state = "browse"
        refresh(new)

    def run_op(k):
        nonlocal state, clip, fo, ren_target, del_items, dsel
        t = targets()
        if k in ("copy", "cut"):
            clip = {"mode": k, "paths": t}
            marked.clear()
            state = "browse"
        elif k == "paste" and clip:
            fo = FileOp("paste", clip["paths"], cwd, move=(clip["mode"] == "cut"))
            fo.start()
            state = "fileop"
        elif k == "rename" and len(t) == 1:
            ren_target = t[0]
            kb_open(T("Renomear"), os.path.basename(t[0]), do_rename)
        elif k == "delete" and t:
            del_items = t
            dsel = 0
            state = "delconf"
        elif k == "mkdir":
            kb_open(T("Nova pasta"), "", do_mkdir)
        else:
            state = "browse"

    def finish_fileop():
        nonlocal state, fo, clip
        errs = list(fo.errors)
        if fo.kind == "delete":
            for p in fo.items:
                if not os.path.lexists(p):
                    marked.discard(p)
        elif fo.move:
            clip = None
        cancelled = fo.cancel
        n_ok = fo.ok
        fo = None
        refresh()
        if errs or cancelled:
            lines = ([T("Cancelado. Concluídos: %d") % n_ok] if cancelled else []) + errs[:4]
            if len(errs) > 4:
                lines.append(T("... e mais %d") % (len(errs) - 4))
            show_msg(T("Concluído com problemas") if errs else T("Cancelado"), lines, ORANGE)
        else:
            state = "browse"

    def kb_input(act):
        nonlocal state
        r, c = kb["r"], kb["c"]
        t, cur = kb["text"], kb["cur"]
        if act == "up":
            if r == 0:
                r, c = 6, min(4, c // 2)
            elif r == 6:
                r, c = 5, min(9, c * 2)
            else:
                r -= 1
        elif act == "down":
            if r == 5:
                r, c = 6, min(4, c // 2)
            elif r == 6:
                r, c = 0, min(9, c * 2)
            else:
                r += 1
        elif act in ("left", "right"):
            n = 5 if r == 6 else 10
            c = (c + (1 if act == "right" else -1)) % n
        elif act == "l":
            kb["cur"] = max(0, cur - 1)
        elif act == "r":
            kb["cur"] = min(len(t), cur + 1)
        elif act == "y":
            kb["shift"] = not kb["shift"]
        elif act == "select":
            if kb.get("pw"):
                kb["show"] = not kb["show"]
        elif act == "x":
            if len(t) < 120:
                kb["text"], kb["cur"] = t[:cur] + " " + t[cur:], cur + 1
        elif act == "b":
            if cur > 0:
                kb["text"], kb["cur"] = t[:cur - 1] + t[cur:], cur - 1
        elif act == "start":
            kb["cb"](kb["text"])
            return
        elif act == "a":
            if r < 6:
                ch = kb_rows()[r][c]
                if kb["shift"]:
                    ch = ch.upper()
                if len(t) < 120:
                    kb["text"], kb["cur"] = t[:cur] + ch + t[cur:], cur + 1
            elif c == 0:
                kb["shift"] = not kb["shift"]
            elif c == 1:
                if len(t) < 120:
                    kb["text"], kb["cur"] = t[:cur] + " " + t[cur:], cur + 1
            elif c == 2:
                if cur > 0:
                    kb["text"], kb["cur"] = t[:cur - 1] + t[cur:], cur - 1
            elif c == 3:
                kb["cb"](kb["text"])
                return
            else:
                if kb.get("cancel"):
                    kb["cancel"]()
                else:
                    state = "browse"
                return
        kb["r"], kb["c"] = r, c

    def draw_ops():
        rows = ops_rows()
        t = targets()
        ttl = "Y · %s" % (os.path.basename(t[0]) if len(t) == 1 else T("%d itens") % len(t) if t else T("Pasta atual"))
        x, y, w, h = dialog(ttl, BLUE, 44 + len(rows) * 42 + 44, w=480)
        for i, (k, lbl, en) in enumerate(rows):
            ry = y + 52 + i * 42
            if i == oprow:
                rect(x + 8, ry, w - 16, 38, SEL)
                rect(x + 8, ry, 4, 38, BLUE)
            draw_text(lbl, x + 24, ry + 8, 19, (RED if k == "delete" and en else TXT) if en else DISABLED, w - 48)
        draw_text(T("Cima/Baixo escolher   A confirmar   B fechar"), x + w // 2, y + h - 28, 14, TXT2, w - 20,
                  center=True)

    def draw_delconf():
        names = [os.path.basename(p) for p in del_items]
        x, y, w, h = dialog(T("Excluir?"), RED, 270)
        draw_text(T("%d item será excluído:" if len(names) == 1 else "%d itens serão excluídos:") % len(names),
                  x + 20, y + 58, 18, TXT)
        for i, nm in enumerate(names[:3]):
            draw_text(("▸ " if os.path.isdir(del_items[i]) else "• ") + nm, x + 28, y + 86 + i * 22, 16, TXT2, w - 56)
        if len(names) > 3:
            draw_text(T("... e mais %d") % (len(names) - 3), x + 28, y + 152, 15, TXT2)
        draw_text(T("Não dá para desfazer."), x + 20, y + 174, 16, RED)
        bw = (w - 60) // 2
        for i, lbl in enumerate((T("Cancelar"), T("Excluir"))):
            bx = x + 20 + i * (bw + 20)
            on = i == dsel
            col = (RED if i == 1 else BLUE) if on else BOX
            rect(bx, y + h - 56, bw, 40, col)
            draw_text(lbl, bx + bw // 2, y + h - 48, 20, WHITE if on else TXT, center=True)

    def draw_fileop():
        verbo = {"delete": T("Excluindo..."), "paste": T("Movendo...") if fo.move else T("Copiando...")}[fo.kind]
        x, y, w, h = dialog(verbo, BLUE, 210)
        draw_text(fo.cur, x + 20, y + 62, 18, TXT, w - 40)
        pct = 100.0 * fo.done / fo.total if fo.total else 0
        progress(x + 20, y + 100, w - 40, 22, pct)
        if fo.kind == "delete":
            draw_text(T("%d de %d") % (min(fo.done, fo.total), fo.total), x + 20, y + 132, 16, TXT2)
        else:
            draw_text(T("%s de %s  (%d%%)") % (human(fo.done), human(fo.total), int(pct)), x + 20, y + 132, 16, TXT2)
        draw_text(T("B cancelar"), x + w // 2, y + h - 34, 15, TXT2, center=True)

    def draw_msg():
        n = len(msgbox["lines"])
        x, y, w, h = dialog(msgbox["title"], msgbox["color"], 150 + n * 24)
        for i, ln in enumerate(msgbox["lines"]):
            draw_text(ln, x + 20, y + 62 + i * 24, 17, TXT, w - 40)
        button(x + 18, y + h - 54, "A", "OK", GREEN)

    def draw_kb():
        dw = min(W - 24, 760)
        kw = (dw - 24) // 10
        h = 44 + 66 + 7 * 38 + 34
        x, y, w, h = dialog(kb["title"], BLUE, h, w=dw)
        # campo de texto
        fx, fy, fw_ = x + 12, y + 52, w - 24
        rect(fx, fy, fw_, 40, BOX)
        rect(fx, fy + 38, fw_, 2, BLUE)
        shown_txt = kb["text"] if (not kb.get("pw") or kb.get("show")) else "*" * len(kb["text"])
        pre = shown_txt[:kb["cur"]]
        post = shown_txt[kb["cur"]:]
        pw = min(text_w(pre, 20), fw_ - 40)
        draw_text(pre, fx + 8, fy + 8, 20, TXT, fw_ - 40, left_cut=True)
        if int(time.time() * 2) % 2 == 0:
            rect(fx + 8 + pw + 1, fy + 6, 2, 28, BLUE)
        draw_text(post, fx + 8 + pw + 5, fy + 8, 20, TXT, max(10, fw_ - pw - 24))
        gy = fy + 50
        for r_, row in enumerate(kb_rows()):
            for c_, chh in enumerate(row):
                kx = x + 12 + c_ * kw
                on = (kb["r"] == r_ and kb["c"] == c_)
                rect(kx, gy + r_ * 38, kw - 4, 34, BLUE if on else BOX)
                draw_text(chh.upper() if kb["shift"] else chh, kx + (kw - 4) // 2, gy + r_ * 38 + 4, 20,
                          WHITE if on else TXT, center=True)
        aw = (dw - 24) // 5
        for c_, lbl in enumerate(KB_ACTS):
            kx = x + 12 + c_ * aw
            on = (kb["r"] == 6 and kb["c"] == c_)
            lit = c_ == 0 and kb["shift"]
            rect(kx, gy + 6 * 38, aw - 4, 34, BLUE if on else (BLUE_D if lit else BOX))
            draw_text(T(lbl), kx + (aw - 4) // 2, gy + 6 * 38 + 6, 18, WHITE if (on or lit) else TXT, center=True)
        draw_text(T("A digitar  B apagar  Y maiúsc.  L R cursor  SELECT mostrar  START ok") if kb.get("pw")
                  else T("A digitar  B apagar  X espaço  Y maiúsc.  L R cursor  START ok"),
                  x + w // 2, y + h - 26, 13, TXT2, w - 20, center=True)

    # ---------------- opções ----------------
    orow = 0

    def start_calib():
        nonlocal state, calib_i, calib_got, calib_analog, calib_skipped, calib_steps, calib_msg
        state = "calib"
        calib_i = 0
        calib_got = {}
        calib_analog = {}
        calib_skipped = []
        calib_steps = CALIB_STEPS
        calib_msg = ""

    def cycle_sort(d=1):
        nonlocal items, sel, top, pitems, psel, ptop
        global SORT_MODE
        cur = items[sel][2] if items else None
        SORT_MODE = (SORT_MODE + d) % 3
        items = list_dir(cwd)
        sel = 0
        for i_, it in enumerate(items):
            if it[2] == cur:
                sel = i_
        top = clamp_view(len(items), sel, 0, ROWS)
        if pitems:
            pitems = list_dir(pcwd, dirs_only=True)
            psel = ptop = 0
        save_opts()

    def opt_rows():
        return [("tema", T("Tema"), T("Dia (claro)") if THEME == "claro" else T("Noite (escuro)")),
                ("ordem", T("Ordenar a lista por"), T(SORT_NAMES[SORT_MODE])),
                ("todos", T("Mostrar todos os arquivos"), T("Sim") if SHOW_ALL else T("Só compactados e docs")),
                ("idioma", T("Idioma"), LANG_NAMES.get(get_lang(), get_lang())),
                ("botoes", T("Configurar botões"), None),
                ("tela", T("Ajustar tela (resolução)"), None),
                ("voltar", T("Voltar"), None)]

    def toggle_opt(k, d):
        if k == "tema":
            apply_theme("escuro" if THEME == "claro" else "claro")
            rd_cfg["theme"] = 1 if THEME == "escuro" else 0
            save_opts()
        elif k == "ordem":
            cycle_sort(d)
        elif k == "todos":
            global SHOW_ALL
            SHOW_ALL = not SHOW_ALL
            refresh()
            save_opts()
        elif k == "idioma":
            i_ = LANGS.index(get_lang()) if get_lang() in LANGS else 0
            set_lang(LANGS[(i_ + d) % len(LANGS)])
            refresh()                 # o "Livre: ..." do topo também muda de idioma
            save_opts()

    def draw_options():
        rows = opt_rows()
        x, y, w, h = dialog(T("Opções"), BLUE, 44 + len(rows) * 46 + 50, w=560)
        draw_text_r("v" + VERSION, x + w - 16, y + 12, 16, WHITE)
        for i, (k, lbl, val) in enumerate(rows):
            ry = y + 52 + i * 46
            if i == orow:
                rect(x + 8, ry, w - 16, 42, SEL)
                rect(x + 8, ry, 4, 42, BLUE)
            en = not (k == "botoes" and not joys)
            draw_text(lbl, x + 24, ry + 10, 19, TXT if en else DISABLED)
            if val is not None:
                draw_text_r("◄  %s  ►" % val, x + w - 24, ry + 10, 19, BLUE_T)
        draw_text(T("Cima/Baixo escolher   Esq/Dir ou A alterar   B voltar"), x + w // 2, y + h - 28, 14, TXT2, w - 20,
                  center=True)

    # ---------------- telas ----------------
    def draw_list(title, its, s, t, path, hints, marks=True):
        rect(0, 0, W, H, BG)
        rect(0, 0, W, HEAD_H, BLUE)
        draw_text(title, 16, 9, 24, WHITE)
        fw = 0
        if free_txt and title == "RdX Explorer":
            fw = text_w(free_txt, 15)
            draw_text(free_txt, W - 14 - fw, 14, 15, WHITE)
        xr = W - 14 - fw - (24 if fw else 0)
        if marks and marked:
            lbl = T("%d marcado" if len(marked) == 1 else "%d marcados") % len(marked)
            draw_text_r(lbl, xr, 13, 16, YELLOW)
            xr -= text_w(lbl, 16) + 22
        if marks and clip:
            draw_text_r((T("Copiar ") if clip["mode"] == "copy" else T("Mover ")) + str(len(clip["paths"])), xr, 13, 16,
                        (255, 204, 128))
        rect(0, PATH_Y, W, PATH_H, PATHBAR)
        cnt = ("%d/%d" % (s + 1, len(its)) if its else "0") + "  ·  " + T(SORT_NAMES[SORT_MODE])
        cw = text_w(cnt, 14)
        draw_text(path, 12, PATH_Y + 4, 17, BLUE_T, W - 40 - cw, left_cut=True)
        draw_text(cnt, W - 12 - cw, PATH_Y + 6, 14, TXT2)
        if not its:
            draw_text(T("Pasta vazia"), W // 2, LIST_Y + 80, 20, TXT2, center=True)
        for i in range(t, min(len(its), t + ROWS)):
            label, kind, p, size, mtime = its[i]
            y = LIST_Y + (i - t) * ROW_H
            is_marked = marks and kind in ("file", "doc", "other", "dir") and p in marked
            if i == s:
                rect(0, y, W, ROW_H, MARK_SEL if is_marked else SEL)
                rect(0, y, 5, ROW_H, BLUE)
            elif is_marked:
                rect(0, y, W, ROW_H, MARK)
            rect(62, y + ROW_H - 1, W - 62, 1, SEP)
            ix, iy = 16, y + 8
            tw = W - 100 - (30 if is_marked else 0)
            if kind == "up":
                icon_up(ix, iy)
                draw_text("..", 62, y + 3, 19, TXT)
                draw_text(T("Subir um nível"), 62, y + 27, 14, TXT2)
            elif kind == "use":
                icon_folder(ix, iy, GREEN, (129, 199, 132))
                draw_text(T("✓  Usar esta pasta"), 62, y + 3, 19, GREEN)
                draw_text(p, 62, y + 27, 14, TXT2, W - 100, left_cut=True)
            elif kind == "dir":
                icon_folder(ix, iy, YELLOW_B, YELLOW_F)
                draw_text(label, 62, y + 3, 19, TXT, W - 100)
                if marks:
                    draw_text(T("Pasta  ·  ") + fmt_date(mtime), 62, y + 27, 14, TXT2, W - 100)
                if is_marked:
                    draw_text("✓", W - 40, y + 8, 26, GREEN)
            else:
                icon_archive(ix, iy, label)
                draw_text(label, 62, y + 3, 19, TXT, tw)
                draw_text("%s  ·  %s  ·  %s" % (ext_style(label)[0], human(size), fmt_date(mtime)),
                          62, y + 27, 14, TXT2, tw)
                if is_marked:
                    draw_text("✓", W - 40, y + 8, 26, GREEN)
        if len(its) > ROWS:
            track_h = ROWS * ROW_H
            rect(W - 8, LIST_Y, 6, track_h, SEP)
            th = max(24, track_h * ROWS // len(its))
            ty = LIST_Y + (track_h - th) * t // max(1, len(its) - ROWS)
            rect(W - 8, ty, 6, th, BLUE)
        footer(hints)

    def draw_contents():
        sc = dlg["scan"]
        rect(0, 0, W, H, BG)
        rect(0, 0, W, HEAD_H, BLUE)
        draw_text(T("Conteúdo do arquivo"), 16, 9, 24, WHITE)
        rect(0, PATH_Y, W, PATH_H, PATHBAR)
        info = T("%d itens  ·  %s%s") % (sc.items, human(sc.total), "" if sc.done else " …")
        iw = text_w(info, 15)
        draw_text(os.path.basename(dlg["items"][0]), 12, PATH_Y + 4, 17, BLUE_T, W - 40 - iw)
        draw_text(info, W - 12 - iw, PATH_Y + 5, 15, TXT2)
        ents = sc.entries
        if not ents:
            if sc.msg:
                draw_text(sc.msg, W // 2, LIST_Y + 80, 18, RED, W - 60, center=True)
            elif not sc.done:
                draw_text(T("Lendo o conteúdo..."), W // 2, LIST_Y + 80, 20, TXT2, center=True)
            else:
                draw_text(T("Arquivo vazio"), W // 2, LIST_Y + 80, 20, TXT2, center=True)
        for i in range(ctop, min(len(ents), ctop + CROWS)):
            name, size, isdir = ents[i]
            y = LIST_Y + (i - ctop) * CROW
            if i == csel:
                rect(0, y, W, CROW, SEL)
                rect(0, y, 5, CROW, BLUE)
            rect(14, y + CROW - 1, W - 14, 1, SEP)
            if isdir:
                draw_text("▸ " + name, 14, y + 4, 17, YELLOW_B, W - 40, left_cut=True)
            else:
                draw_text(name, 14, y + 4, 17, TXT, W - 150, left_cut=True)
                draw_text_r(human(size), W - 22, y + 6, 15, TXT2)
        if len(ents) > CROWS:
            track_h = CROWS * CROW
            rect(W - 8, LIST_Y, 6, track_h, SEP)
            th = max(24, track_h * CROWS // len(ents))
            ty = LIST_Y + (track_h - th) * ctop // max(1, len(ents) - CROWS)
            rect(W - 8, ty, 6, th, BLUE)
        footer([("B", "Voltar"), ("◄ ►", "Página")])

    def draw_confirm():
        paths = dlg["items"]
        single = len(paths) == 1
        rows = dlg_rows()
        h = 164 + sum(ROWH[r] for r in rows) + 34
        title = T("Extrair este arquivo?") if single else T("Extrair %d arquivos?") % len(paths)
        x, y, w, h = dialog(title, BLUE, h)
        sc = dlg["scan"]
        dests = current_dests()
        if single:
            icon_archive(x + 18, y + 56, os.path.basename(paths[0]))
            draw_text(os.path.basename(paths[0]), x + 64, y + 54, 20, TXT, w - 84)
            try:
                csz = os.path.getsize(paths[0])
            except OSError:
                csz = 0
            draw_text("%s  ·  %s" % (ext_style(paths[0])[0], human(csz)), x + 64, y + 80, 14, TXT2)
        else:
            icon_archive(x + 18, y + 56, paths[0])
            draw_text(T("%d arquivos marcados") % len(paths), x + 64, y + 54, 20, TXT, w - 84)
            csz = 0
            for p in paths:
                try:
                    csz += os.path.getsize(p)
                except OSError:
                    pass
            draw_text(T("Total compactado: %s") % human(csz), x + 64, y + 80, 14, TXT2)
        # conteúdo / espaço
        if sc.msg:
            draw_text(T("Não consegui ler o conteúdo: ") + sc.msg, x + 18, y + 112, 15, ORANGE, w - 36)
        elif sc.done:
            draw_text(T("Descompactado: %s  ·  %d itens") % (human(sc.total), sc.items)
                      + (("  ·  " + T("Com senha")) if sc.encrypted else ""), x + 18, y + 112, 16, TXT)
        else:
            draw_text(T("Descompactado: calculando…  (%d itens)") % sc.items, x + 18, y + 112, 16, TXT2)
        free = nearest_free(dests[0]) if dests else None
        if free is not None:
            if sc.done and not sc.msg and sc.total > free:
                draw_text(T("ESPAÇO INSUFICIENTE: precisa de %s, livre %s") % (human(sc.total), human(free)),
                          x + 18, y + 136, 16, RED, w - 36)
            else:
                draw_text(T("Livre no destino: %s") % human(free), x + 18, y + 136, 15, TXT2)
        # linhas
        ry = y + 164
        cur = rows[dlg["row"]]
        for r in rows:
            rh = ROWH[r]
            focus = (r == cur)
            if focus and r != "go":
                rect(x + 8, ry, w - 16, rh - 4, SEL)
                rect(x + 8, ry, 4, rh - 4, BLUE)
            if r == "mode":
                draw_text(T("Destino  →  ") + (dests[0] if single else T("(ao lado de cada arquivo)")
                                             if not DEST_MODES[dest_mode][1] else dest_dir or cwd),
                          x + 20, ry + 2, 14, TXT2, w - 40, left_cut=True)
                draw_text("◄", x + 20, ry + 20, 18, BLUE_T)
                draw_text(T(DEST_MODES[dest_mode][0]), x + 46, ry + 20, 18, TXT, w - 110)
                draw_text("►", x + w - 40, ry + 20, 18, BLUE_T)
            elif r == "folder":
                draw_text(T("Pasta de destino  (A para trocar)"), x + 20, ry + 2, 14, TXT2)
                draw_text(dest_dir or cwd, x + 20, ry + 20, 18, BLUE_T, w - 60, left_cut=True)
            elif r == "delete":
                on = dlg["delete"]
                rect(x + 20, ry + 5, 26, 26, TXT2)
                rect(x + 22, ry + 7, 22, 22, RED if on else WHITE)
                if on:
                    draw_text("✓", x + 33, ry + 6, 20, WHITE, center=True)
                lbl = T("Apagar o original depois") if single else T("Apagar os originais depois")
                draw_text(lbl, x + 58, ry + 7, 19, TXT)
                if on:
                    draw_text_r(T("só se não houver erros"), x + w - 20, ry + 10, 14, RED)
            elif r == "view":
                draw_text(T("Ver o conteúdo do arquivo"), x + 20, ry + 8, 19, BLUE_T)
                draw_text("›", x + w - 34, ry + 4, 26, BLUE_T)
            elif r == "go":
                if focus:
                    rect(x + 14, ry, w - 28, rh - 4, BLUE_D)
                rect(x + 18, ry + 4, w - 36, rh - 12, BLUE)
                draw_text(T("Extrair") if single else T("Extrair %d arquivos") % len(paths), x + w // 2, ry + 8,
                          20, WHITE, center=True)
            ry += rh
        draw_text(T("Cima/Baixo escolher   Esq/Dir alterar   A confirmar   B cancelar"), x + w // 2, y + h - 26,
                  14, TXT2, w - 20, center=True)

    def draw_menu():
        rows = menu_rows()
        x, y, w, h = dialog(T("Menu"), BLUE, 44 + len(rows) * 42 + 44, w=480)
        for i, (lbl, _id, en) in enumerate(rows):
            ry = y + 52 + i * 42
            if i == mrow:
                rect(x + 8, ry, w - 16, 38, SEL)
                rect(x + 8, ry, 4, 38, BLUE)
            draw_text(lbl, x + 24, ry + 8, 19, TXT if en else DISABLED, w - 48)
        draw_text(T("Cima/Baixo escolher   A confirmar   B fechar"), x + w // 2, y + h - 28, 14, TXT2, w - 20,
                  center=True)

    def draw_web():
        rect(0, 0, W, H, BG)
        rect(0, 0, W, 44, BLUE)
        draw_text(T("Painel web"), 16, 8, 22, WHITE)
        pw_ = web
        ip_ = pw_.ip
        top_ = 56
        if not ip_:
            draw_text(T("Sem conexão Wi-Fi"), W // 2, 150, 26, RED, center=True)
            draw_text(T("Conecte o console a uma rede Wi-Fi e abra o painel de novo."), W // 2, 195, 17, TXT2, W - 40,
                      center=True)
            footer([("B", "Parar e voltar")])
            return
        url = pw_.url
        if web_qr["url"] != url:
            try:
                web_qr["m"] = rdx_qr.make_qr(url, "L")
            except Exception:
                web_qr["m"] = None
            web_qr["url"] = url
        m = web_qr["m"]
        avail = H - top_ - 44
        qsz = 0
        if m:
            n = len(m)
            sc = max(3, min(avail // (n + 8), int(W * 0.36) // (n + 8)))
            qsz = (n + 8) * sc
            qx, qy = 14, top_ + (avail - qsz) // 2
            rect(qx, qy, qsz, qsz, (255, 255, 255))
            # desenha em faixas (horizontais e verticais) para não aparecerem frestas entre
            # módulos vizinhos quando a tela escala a imagem por um fator quebrado
            def runs(get):
                for a_ in range(n):
                    b_ = 0
                    while b_ < n:
                        if get(a_, b_):
                            c_ = b_
                            while c_ < n and get(a_, c_):
                                c_ += 1
                            yield a_, b_, c_ - b_
                            b_ = c_
                        else:
                            b_ += 1
            for yy, x0, ln in runs(lambda a_, b_: m[a_][b_]):
                rect(qx + (x0 + 4) * sc, qy + (yy + 4) * sc, ln * sc, sc, (0, 0, 0))
            for xx, y0, ln in runs(lambda a_, b_: m[b_][a_]):
                rect(qx + (xx + 4) * sc, qy + (y0 + 4) * sc, sc, ln * sc, (0, 0, 0))
        tx = 14 + qsz + 18
        tw = W - tx - 12

        def wrapped(txt, yy, size, color):
            line = ""
            for wd in txt.split(" "):
                cand = (line + " " + wd).strip()
                if line and text_w(cand, size) > tw:
                    draw_text(line, tx, yy, size, color, tw)
                    yy += size + 6
                    line = wd
                else:
                    line = cand
            draw_text(line, tx, yy, size, color, tw)
            return yy + size + 8

        yy = top_ + 2
        yy = wrapped(T("1. Conecte o celular na mesma rede Wi-Fi"), yy, 16, TXT)
        yy = wrapped(T("2. Escaneie o QR Code com a câmera"), yy, 16, TXT)
        yy = wrapped(T("3. Ou abra este endereço no navegador:"), yy, 16, TXT)
        draw_text("http://%s:%d" % (ip_, pw_.port), tx, yy + 2, 21, BLUE_T, tw)
        yy += 34
        draw_text(T("Chave desta sessão: %s") % pw_.key, tx, yy, 15, TXT2, tw)
        draw_text(T("Pasta compartilhada: %s") % pw_.root, tx, yy + 22, 15, TXT2, tw)
        draw_text(T("Aparelhos conectados: %d") % len(pw_.clients), tx, yy + 48, 16, GREEN, tw)
        with pw_.lock:
            ev = list(pw_.events[-3:])
        for i, (hh, tt) in enumerate(ev):
            draw_text("%s  %s" % (hh, tt), tx, yy + 74 + i * 18, 14, TXT2, tw)
        wrapped(T("Rede local, sem criptografia: use só em Wi-Fi confiável."), H - 36 - 52, 13, ORANGE)
        footer([("B", "Parar e voltar")])

    def draw_working():
        j = job
        single = j.total == 1
        x, y, w, h = dialog(T("Extraindo...") if single else T("Extraindo %d arquivos...") % j.total, BLUE,
                            240 if single else 280)
        cur = j.cur
        name = os.path.basename(j.jobs[min(j.idx, j.total - 1)][0])
        yy = y + 58
        if not single:
            draw_text(T("Arquivo %d de %d") % (j.idx + 1, j.total), x + 20, yy, 16, TXT2)
            progress(x + 20, yy + 24, w - 40, 8, (j.idx * 100 + (cur.pct if cur else 0)) / j.total, GREEN)
            yy += 44
        draw_text(name, x + 20, yy, 18, TXT, w - 40)
        pct = cur.pct if cur else 0
        progress(x + 20, yy + 38, w - 40, 28, pct)
        draw_text("%d%%" % pct, x + w // 2, yy + 41, 18, TXT, center=True)
        draw_text(T("%d arquivos") % (cur.files if cur else 0), x + 20, yy + 82, 16, TXT2)
        draw_text(cur.cur if cur else "", x + 20, yy + 110, 14, TXT2, w - 40, left_cut=True)
        draw_text(T("B para cancelar"), x + 20, y + h - 30, 14, TXT2)

    def draw_done():
        j = job
        res = j.results
        single = j.total == 1
        n_ok = sum(1 for r in res if r["status"] == "ok")
        problems = [r for r in res if r["status"] != "ok" or r["warns"] or r["msg"]]
        if single and res:
            r = res[0]
            ok = r["status"] == "ok"
            x, y, w, h = dialog(T("Concluído") if ok else T("Erro ao extrair"), GREEN if ok else RED, 290)
            draw_text(os.path.basename(r["path"]), x + 20, y + 56, 16, TXT2, w - 40)
            if ok:
                draw_text(T("%d arquivos extraídos") % r["files"], x + 20, y + 86, 24, GREEN)
                draw_text(T("Em:"), x + 20, y + 124, 14, TXT2)
                draw_text(r["dest"], x + 20, y + 142, 17, BLUE_T, w - 40, left_cut=True)
                if r["warns"]:
                    draw_text(T("%d itens ignorados (nomes/links não suportados)") % r["warns"],
                              x + 20, y + 176, 15, ORANGE, w - 40)
                if j.delete_after:
                    if r["deleted"]:
                        draw_text(T("Arquivo original apagado"), x + 20, y + 200, 16, GREEN)
                    else:
                        draw_text(T("Original mantido (houve erro ou itens ignorados)"), x + 20, y + 200, 16, ORANGE, w - 40)
            else:
                draw_text(r["msg"] or T("Erro desconhecido"), x + 20, y + 90, 19, RED, w - 40)
                draw_text(T("Detalhes em log.txt"), x + 20, y + 130, 15, TXT2)
            button(x + 18, y + h - 54, "A", "OK", GREEN if ok else RED)
            return
        cancelled = j.cancel
        all_fail = (n_ok == 0)
        head = RED if (all_fail and not cancelled) else (ORANGE if (problems or cancelled) else GREEN)
        title = T("Cancelado") if cancelled else (T("Erro ao extrair") if all_fail else
                                                   (T("Concluído com avisos") if problems else T("Concluído")))
        shown = problems[:4]
        h = 200 + len(shown) * 24 + (20 if len(problems) > 4 else 0)
        x, y, w, h = dialog(title, head, max(h, 250))
        draw_text(T("%d de %d extraídos") % (n_ok, j.total), x + 20, y + 62, 24, GREEN if n_ok == j.total else ORANGE)
        yy = y + 100
        if j.delete_after:
            draw_text(T("Originais apagados: %d") % j.deleted, x + 20, yy, 16, TXT)
            yy += 26
        if cancelled:
            draw_text(T("Os arquivos já extraídos foram mantidos"), x + 20, yy, 15, TXT2, w - 40)
            yy += 26
        for r in shown:
            msg = r["msg"] or (T("%d itens ignorados") % r["warns"])
            draw_text("• %s: %s" % (os.path.basename(r["path"]), msg), x + 20, yy, 15, ORANGE if r["status"] == "ok" else RED, w - 40)
            yy += 24
        if len(problems) > 4:
            draw_text(T("... e mais %d") % (len(problems) - 4), x + 20, yy, 14, TXT2)
        draw_text(T("Detalhes em log.txt") if problems else "", x + 20, y + h - 70, 14, TXT2)
        button(x + 18, y + h - 54, "A", "OK", GREEN if head == GREEN else head)

    def finish_job():
        """Depois do lote: limpa marcas dos extraídos e atualiza a lista."""
        nonlocal items, free_txt, sel, top
        for r in job.results:
            if r["status"] == "ok":
                marked.discard(r["path"])
        for p in list(marked):
            if not os.path.exists(p):
                marked.discard(p)
        items = list_dir(cwd)
        free_txt = free_text(cwd)
        sel = min(sel, max(0, len(items) - 1))
        top = clamp_view(len(items), sel, top, ROWS)

    browse_hints = [("A", "Abrir"), ("B", "Voltar"), ("X", "Marcar"), ("L R", "Pular"), ("Y", "Arquivo"),
                    ("SELECT", "Ordem"), ("START", "Menu")]
    pick_hints = [("A", "Abrir / Escolher"), ("B", "Subir"), ("START", "Cancelar")]


    # ---------------- leitor de PDF / DOCX ----------------
    RD_SIZES = [14, 16, 18, 22, 26]
    RD_THEMES = [((255, 255, 255), (33, 33, 33), (130, 130, 130)),
                 ((34, 34, 34), (225, 225, 225), (150, 150, 150)),
                 ((244, 236, 216), (60, 48, 36), (140, 125, 105))]
    RD_PAD = 16
    rd = None
    rd_cfg = {"fs": 1, "theme": 0, "pos": {}}
    rd_cfg.update({k: v for k, v in read_json(READER_CFG).items() if k in rd_cfg})
    if not isinstance(rd_cfg["pos"], dict):
        rd_cfg["pos"] = {}
    rd_cfg["fs"] = min(max(int(rd_cfg["fs"]) if isinstance(rd_cfg["fs"], int) else 1, 0), len(RD_SIZES) - 1)
    rd_cfg["theme"] = rd_cfg["theme"] % len(RD_THEMES) if isinstance(rd_cfg["theme"], int) else 0
    wcache = {}
    RD_TOP = HEAD_H + 6
    RD_BOT = H - 36 - 4

    def wwidth(w, size, st):
        k = (w, size, st)
        v = wcache.get(k)
        if v is None:
            if len(wcache) > 60000:
                wcache.clear()
            v = wcache[k] = text_w(w, size, st)
        return v

    def rd_wrap(runs, size, wrapw):
        """Quebra os trechos em linhas: lista de (segmentos, largura)."""
        items = []
        for txt, st in runs:
            for pi, part in enumerate(txt.split("\n")):
                if pi:
                    items.append(None)
                for w in part.split(" "):
                    if w:
                        items.append((w, st))
        sp = wwidth(" ", size, 0)
        out, segs, width = [], [], 0
        for it in items:
            if it is None:
                out.append((segs, width))
                segs, width = [], 0
                continue
            w, st = it
            ww = wwidth(w, size, st)
            if ww > wrapw:                      # palavra maior que a linha: corta
                if segs:
                    out.append((segs, width))
                    segs, width = [], 0
                n = max(1, int(len(w) * wrapw / ww) - 1)
                for ci in range(0, len(w), n):
                    ch = w[ci:ci + n]
                    out.append(([(ch, st)], wwidth(ch, size, st)))
                continue
            add = ww + (sp if segs else 0)
            if segs and width + add > wrapw:
                out.append((segs, width))
                segs, width, add = [], 0, ww
            if segs and segs[-1][1] == st:
                segs[-1] = (segs[-1][0] + " " + w, st)
            else:
                segs.append(((" " if segs else "") + w, st))
            width += add
        if segs or not out:
            out.append((segs, width))
        return out

    def rd_add_block(r, b, fs, wrapw, bi):
        L = r["lines"]
        r["first"].append(len(L))
        t = b.get("t")
        if t == "sp":
            L.append(("sp", bi, max(4, fs // 2)))
        elif t == "sep":
            r["seps"].append(len(L))
            L.append(("sep", bi, b.get("text", ""), fs + 18))
        elif t == "cols":
            r["cw"] = b.get("w", [])
        elif t == "row":
            cells = b.get("cells", [])
            cwpx = int(wwidth("0", fs, 0) * 1.18)
            widths, xs, x_ = [], [], 0
            for i_ in range(len(cells)):
                n_ = r["cw"][i_] if i_ < len(r["cw"]) else 8
                wpx = min(32, max(3, n_)) * cwpx + 14
                xs.append(x_)
                widths.append(wpx)
                x_ += wpx
            r["maxw"] = max(r["maxw"], x_)
            L.append(("row", bi, cells, b.get("num", []), xs, widths, fs, bool(b.get("hdr")), int(fs * 1.35) + 5))
        else:
            size = max(10, int(fs * b.get("scale", 1.0)))
            ind = int(min(max(0, b.get("indent", 0)), wrapw // 3))
            lab = b.get("label", "") or ""
            if lab:
                ind = max(ind, text_w(lab, size) + 12)
            align = b.get("align", "l")
            for k, (segs, width) in enumerate(rd_wrap(b.get("runs", []), size, wrapw - ind)):
                L.append(("t", bi, segs, size, align, ind, width, lab if k == 0 else "", int(size * 1.35) + 1))

    def rd_layout(budget=0.012, until_bi=None):
        r = rd
        ld = r["loader"]
        if ld is None:
            return
        fs = RD_SIZES[rd_cfg["fs"]]
        wrapw = W - 2 * RD_PAD - 10
        t0 = time.time()
        blocks = ld.blocks
        n = len(blocks)
        while r["nb"] < n:
            if until_bi is None and time.time() - t0 > budget:
                break
            if until_bi is not None and r["nb"] > until_bi:
                break
            rd_add_block(r, blocks[r["nb"]], fs, wrapw, r["nb"])
            r["nb"] += 1
            g = r["goto"]
            if g is not None and r["nb"] > g:
                r["top"] = r["first"][g]
                r["goto"] = None

    def rd_line_h(ln):
        return ln[2] if ln[0] == "sp" else (ln[3] if ln[0] == "sep" else ln[8])

    def rd_is_sheet():
        return rd["loader"] is not None and rd["loader"].kind in ("xlsx", "csv")

    def rd_view_h():
        return RD_BOT - RD_TOP

    def rd_last_top():
        L = rd["lines"]
        acc, i = 0, len(L)
        while i > 0 and acc + rd_line_h(L[i - 1]) <= rd_view_h():
            i -= 1
            acc += rd_line_h(L[i])
        return max(0, i)

    def rd_clamp():
        L = rd["lines"]
        mx = rd_last_top() if rd["loader"].done else max(0, len(L) - 1)
        rd["top"] = min(max(0, rd["top"]), mx)

    def rd_scroll(n):
        rd["goto"] = None
        rd["top"] += n
        rd_clamp()

    def rd_page(sign):
        L = rd["lines"]
        rd["goto"] = None
        top = rd["top"]
        acc = 0
        keep = int(RD_SIZES[rd_cfg["fs"]] * 1.35) + 2
        if sign > 0:
            while top < len(L) - 1 and acc + rd_line_h(L[top]) <= rd_view_h() - keep:
                acc += rd_line_h(L[top])
                top += 1
        else:
            while top > 0 and acc + rd_line_h(L[top - 1]) <= rd_view_h() - keep:
                top -= 1
                acc += rd_line_h(L[top])
        rd["top"] = top
        rd_clamp()

    def rd_save_pos():
        r = rd
        if not r or r["loader"] is None:
            return
        try:
            L = r["lines"]
            if L and r["top"] > 0 and r["top"] < len(L):
                rd_cfg["pos"][r["path"]] = L[r["top"]][1]
            else:
                rd_cfg["pos"].pop(r["path"], None)
            if len(rd_cfg["pos"]) > 60:
                for k in list(rd_cfg["pos"])[:len(rd_cfg["pos"]) - 60]:
                    rd_cfg["pos"].pop(k, None)
            with open(READER_CFG, "w", encoding="utf-8") as f:
                json.dump(rd_cfg, f)
        except OSError as ex:
            log("leitor.json: %s" % ex)

    def rd_open(path):
        nonlocal rd, state
        r = {"path": path, "loader": None, "lines": [], "first": [], "seps": [], "nb": 0,
             "top": 0, "goto": rd_cfg["pos"].get(path), "err": "", "cw": [], "hx": 0, "maxw": 0}
        if path.lower().endswith(TEXT_EXTS):
            r["loader"] = TextLoader(path)
            r["loader"].start()
        elif rdx_docs is None:
            r["err"] = T("Leitor indisponível (falta rdx_docs.py)")
        else:
            r["loader"] = rdx_docs.DocLoader(path)
            r["loader"].start()
        rd = r
        state = "reader"
        log("leitor: abrindo " + path)

    def rd_close():
        nonlocal rd, state
        if rd and rd["loader"] is not None:
            rd["loader"].cancel = True
            rd_save_pos()
        rd = None
        state = "browse"

    def rd_refont():
        """Troca o tamanho da letra mantendo o ponto em que a pessoa está."""
        r = rd
        L = r["lines"]
        bi = L[r["top"]][1] if L and r["top"] < len(L) else 0
        r["lines"], r["first"], r["seps"], r["nb"] = [], [], [], 0
        r["goto"] = None
        r["cw"], r["maxw"] = [], 0
        rd_layout(until_bi=bi)
        r["top"] = r["first"][bi] if bi < len(r["first"]) else 0

    def draw_reader():
        r = rd
        bg, fg, dim = RD_THEMES[rd_cfg["theme"]]
        rect(0, 0, W, H, bg)
        rect(0, 0, W, HEAD_H, BLUE)
        draw_text(os.path.basename(r["path"]), 16, 11, 21, WHITE, W - 200)
        ld = r["loader"]
        if ld is not None:
            rd_layout()
            rd_clamp()
        L = r["lines"]
        info = ""
        if ld is not None:
            if not ld.done and ld.pages:
                info = T("Carregando %d/%d") % (ld.page_done, ld.pages)
            elif not ld.done:
                info = T("Carregando...")
            elif L:
                if ld.kind in ("pdf", "xlsx") and r["seps"]:
                    import bisect
                    pg = bisect.bisect_right(r["seps"], r["top"])
                    info = "%s %d/%d" % (T("Pág") if ld.kind == "pdf" else T("Aba"), max(1, pg), len(r["seps"]))
                else:
                    info = "%d%%" % min(100, (r["top"] * 100) // max(1, len(L) - 1))
        if info:
            draw_text_r(info, W - 14, 14, 16, WHITE)
        # corpo
        if not L:
            if r["err"] or (ld is not None and ld.done):
                msg = r["err"] or (ld.msg or T("Documento vazio"))
                draw_text(msg, W // 2, H // 2 - 20, 19, RED, W - 60, center=True)
            else:
                draw_text(T("Abrindo o documento..."), W // 2, H // 2 - 30, 20, dim, center=True)
                if ld is not None and ld.pages:
                    draw_text(T("página %d de %d") % (ld.page_done, ld.pages), W // 2, H // 2 + 2, 16, dim, center=True)
        y = RD_TOP
        i = r["top"]
        while i < len(L) and y < RD_BOT:
            ln = L[i]
            h = rd_line_h(ln)
            if ln[0] == "sep":
                rect(RD_PAD, y + h // 2, W - 2 * RD_PAD, 1, dim)
                if ln[2]:
                    tw = text_w(ln[2], 13)
                    rect(W // 2 - tw // 2 - 8, y + h // 2 - 9, tw + 16, 18, bg)
                    draw_text(ln[2], W // 2, y + h // 2 - 8, 13, dim, center=True)
            elif ln[0] == "row":
                _k, _bi, cells, nums, xs, widths, size, hdr, _h = ln
                if hdr:
                    rect(0, y, W, h, dim, 45)
                rect(0, y + h - 1, W, 1, dim, 60)
                for i_, cell in enumerate(cells):
                    x_ = RD_PAD - r["hx"] + xs[i_]
                    if x_ + widths[i_] < 0 or x_ > W:
                        continue
                    if i_ > 0:
                        rect(x_ - 7, y, 1, h, dim, 50)
                    if not cell:
                        continue
                    cwid = widths[i_] - 14
                    st_ = 1 if hdr else 0
                    tx = x_
                    if i_ < len(nums) and nums[i_] and not hdr:
                        tx = x_ + cwid - min(cwid, text_w(cell, size, st_))
                    draw_text(cell, tx, y + 3, size, fg, cwid, style=st_)
            elif ln[0] == "t":
                _k, _bi, segs, size, align, ind, width, lab, _h = ln
                x0 = RD_PAD + ind
                avail = W - 2 * RD_PAD - ind
                if align == "c":
                    x = x0 + (avail - width) // 2
                elif align == "r":
                    x = x0 + avail - width
                else:
                    x = x0
                if lab:
                    draw_text(lab, x - text_w(lab, size) - 6, y, size, fg)
                for txt, st in segs:
                    draw_text(txt, x, y, size, fg, style=st)
                    x += wwidth(txt, size, st)
            y += h
            i += 1
        # barra de rolagem
        if L and len(L) > 1:
            tr = RD_BOT - RD_TOP
            th = max(20, min(tr, tr * 20 // len(L)))
            ty = RD_TOP + (tr - th) * r["top"] // max(1, len(L) - 1)
            rect(W - 5, RD_TOP, 3, tr, dim, 60)
            rect(W - 5, ty, 3, th, BLUE)
        footer(reader_hints_sheet if rd_is_sheet() else reader_hints)

    reader_hints = [("◄ ► L R", "Página"), ("X Y", "Fonte"), ("A", "Tema"), ("START", "Topo/Fim"), ("B", "Fechar")]

    reader_hints_sheet = [("◄ ►", "Colunas"), ("L R", "Página"), ("X Y", "Fonte"), ("A", "Tema"),
                          ("START", "Topo/Fim"), ("B", "Fechar")]

    def reader_input(act):
        r = rd
        if rd_is_sheet() and act in ("left", "right"):
            mx = max(0, r["maxw"] - (W - 2 * RD_PAD) + 20)
            r["hx"] = min(mx, max(0, r["hx"] + (110 if act == "right" else -110)))
            return
        if act == "up":
            rd_scroll(-3)
        elif act == "down":
            rd_scroll(3)
        elif act in ("left", "l"):
            rd_page(-1)
        elif act in ("right", "r"):
            rd_page(1)
        elif act == "x" and r["loader"] is not None:
            rd_cfg["fs"] = (rd_cfg["fs"] + 1) % len(RD_SIZES)
            rd_refont()
        elif act == "y" and r["loader"] is not None:
            rd_cfg["fs"] = (rd_cfg["fs"] - 1) % len(RD_SIZES)
            rd_refont()
        elif act == "a":
            rd_cfg["theme"] = (rd_cfg["theme"] + 1) % len(RD_THEMES)
        elif act == "start":
            if r["top"] > 0:
                rd_scroll(-10 ** 9)
            else:
                r["top"] = rd_last_top()
        elif act == "b":
            rd_close()

    # ---------------- loop principal ----------------
    unmapped_log = [0]
    down_toks = set()
    held = None            # botão segurado: [id do botão, ação, próximo disparo]
    pending = []
    while running:
        now_ = time.time()
        if state == "screen_test" and now_ > test_until:
            log("teste de tela sem confirmação: voltando ao modo anterior")
            restart = True
            running = False
            break
        if held and now_ >= held[2] and state != "calib":
            held[2] = now_ + 0.06
            pending.append((held[1], None, False))
        while True:
            ev = pending.pop(0) if pending else poll()
            if ev is None:
                break
            act, tok, rel = ev
            if rel:
                if tok is not None and tok[0] == "b":
                    down_toks.discard(tuple(tok))
                if held and tok is not None and held[0] == tuple(tok[:2]):
                    held = None
                continue
            if tok is not None and tok[0] == "b":
                down_toks.add(tuple(tok))
                if state not in ("calib", "screen_test"):
                    ds_ = {inv.get(t_) for t_ in down_toks}
                    if "start" in ds_ and "select" in ds_:      # START + SELECT = sair
                        log("saindo (START+SELECT)")
                        running = False
                        break
            if act == "quit":
                running = False
                break
            if state == "screen_test":
                if act is not None or tok is not None:      # qualquer botão confirma
                    try:
                        with open(SCREEN_CFG, "w") as f:
                            json.dump({"modo": testing}, f)
                    except OSError as ex:
                        log("tela.json: %s" % ex)
                    log("tela confirmada: %s" % testing)
                    smode = SCREEN_MODES.index(testing) if testing in SCREEN_MODES else 0
                    state = "calib" if (joys and inv is None) else "browse"
                continue
            if state == "calib":
                if act == "start":      # ESC no PC: pula a calibração
                    state = "browse"
                    continue
                if tok is not None and tok[2:3] != (0,) and tok[0] in ("b", "h", "a"):
                    key = calib_steps[calib_i][0]
                    adv = False
                    if key in ("ah", "av"):
                        if tok[0] == "a" and (key == "ah" or tok[1] != calib_analog.get("h", (None,))[0]):
                            calib_analog["h" if key == "ah" else "v"] = (tok[1], tok[2])
                            adv = True
                        elif tok[0] != "a":
                            adv = True               # qualquer botão pula o analógico
                            calib_skipped.append(key)
                    elif tok in calib_got.values():
                        if key in CALIB_OPT:
                            adv = True               # botão já usado = pular este passo
                            calib_skipped.append(key)
                        else:
                            calib_msg = T("Botão já usado, escolha outro")
                    else:
                        calib_got[key] = tok
                        adv = True
                    if adv:
                        calib_msg = ""
                        calib_i += 1
                        if calib_i >= len(calib_steps):
                            inv = save_mapping(calib_got, calib_analog, calib_skipped)
                            try:
                                os.remove(RECAL)
                            except OSError:
                                pass
                            state = "browse"
                continue
            if act is None and tok is not None:
                act = inv.get(tuple(tok))
                if act in ("up", "down", "left", "right", "l", "r"):
                    held = [tuple(tok[:2]), act, time.time() + 0.4]
            if act is None:
                if tok is not None and unmapped_log[0] < 25:
                    unmapped_log[0] += 1
                    log("botão sem função: %s" % (tok,))
                continue

            if state == "browse":
                if act == "up" and items:
                    sel = (sel - 1) % len(items)
                elif act == "down" and items:
                    sel = (sel + 1) % len(items)
                elif act in ("left", "l") and items:
                    sel = max(0, sel - ROWS)
                elif act in ("right", "r") and items:
                    sel = min(len(items) - 1, sel + ROWS)
                elif act == "b":
                    if cwd != "/":
                        go(os.path.dirname(cwd.rstrip("/")) or "/")
                elif act == "x" and items:
                    if items[sel][1] in ("file", "doc", "other", "dir"):
                        toggle_mark(items[sel][2])
                        sel = min(len(items) - 1, sel + 1)
                elif act == "select":
                    cycle_sort()
                elif act == "y":
                    open_ops()
                elif act == "a" and items:
                    label, kind, path, size, _m = items[sel]
                    if kind in ("up", "dir"):
                        go(path)
                    elif kind == "doc":
                        rd_open(path)
                    elif kind == "other":
                        open_ops()
                    else:
                        open_confirm([path])
                elif act == "start":
                    mrow = 0
                    state = "menu"
                top = clamp_view(len(items), sel, top, ROWS)
            elif state == "menu":
                rows = menu_rows()
                if act == "up":
                    mrow = (mrow - 1) % len(rows)
                elif act == "down":
                    mrow = (mrow + 1) % len(rows)
                elif act in ("b", "start"):
                    state = "browse"
                elif act == "a":
                    lbl, mid, en = rows[mrow]
                    if en:
                        state = "browse"
                        if mid == "extract":
                            open_confirm(sorted(p for p in marked if is_archive(p) and os.path.isfile(p)))
                        elif mid == "markall":
                            for it in items:
                                if it[1] in ("file", "doc", "other", "dir"):
                                    marked.add(it[2])
                        elif mid == "clear":
                            marked.clear()
                        elif mid == "toggle":
                            toggle_mark(items[sel][2])
                        elif mid == "web":
                            web_open()
                        elif mid == "options":
                            state = "options"
                            orow = 0
                        elif mid == "exit":
                            running = False
            elif state == "confirm":
                rows = dlg_rows()
                r = rows[dlg["row"]]
                if act == "up":
                    dlg["row"] = (dlg["row"] - 1) % len(rows)
                elif act == "down":
                    dlg["row"] = (dlg["row"] + 1) % len(rows)
                elif act in ("left", "right"):
                    d = 1 if act == "right" else -1
                    if r == "mode":
                        dest_mode = (dest_mode + d) % len(DEST_MODES)
                    elif r == "delete":
                        dlg["delete"] = not dlg["delete"]
                elif act == "a":
                    if r == "mode":
                        dest_mode = (dest_mode + 1) % len(DEST_MODES)
                    elif r == "folder":
                        pgo(dest_dir or cwd)
                        state = "pick"
                    elif r == "delete":
                        dlg["delete"] = not dlg["delete"]
                    elif r == "view":
                        csel = ctop = 0
                        state = "contents"
                    elif r == "go":
                        jobs = list(zip(dlg["items"], current_dests()))
                        dlg["scan"].cancel = True
                        job = BatchJob(jobs, dlg["delete"])
                        job.start()
                        state = "working"
                elif act in ("b", "start"):
                    close_confirm()
                dlg["row"] = min(dlg["row"], len(dlg_rows()) - 1)
            elif state == "contents":
                n = len(dlg["scan"].entries)
                if act == "up" and n:
                    csel = (csel - 1) % n
                elif act == "down" and n:
                    csel = (csel + 1) % n
                elif act in ("left", "l") and n:
                    csel = max(0, csel - CROWS)
                elif act in ("right", "r") and n:
                    csel = min(n - 1, csel + CROWS)
                elif act in ("b", "a", "start"):
                    state = "confirm"
                ctop = clamp_view(n, csel, ctop, CROWS)
            elif state == "pick":
                n = len(pitems)
                if act == "up" and n:
                    psel = (psel - 1) % n
                elif act == "down" and n:
                    psel = (psel + 1) % n
                elif act == "select":
                    cycle_sort()
                elif act in ("left", "l") and n:
                    psel = max(0, psel - ROWS)
                elif act in ("right", "r") and n:
                    psel = min(n - 1, psel + ROWS)
                elif act == "a" and n:
                    label, kind, path, _s, _m = pitems[psel]
                    if kind == "use":
                        dest_dir = path
                        state = "confirm"
                    else:
                        pgo(path)
                elif act == "b":
                    if pcwd != "/":
                        pgo(os.path.dirname(pcwd.rstrip("/")) or "/")
                    else:
                        state = "confirm"
                elif act == "start":
                    state = "confirm"
                ptop = clamp_view(len(pitems), psel, ptop, ROWS)
            elif state == "ops":
                rows_ = ops_rows()
                if act == "up":
                    oprow = (oprow - 1) % len(rows_)
                elif act == "down":
                    oprow = (oprow + 1) % len(rows_)
                elif act == "a":
                    if rows_[oprow][2]:
                        run_op(rows_[oprow][0])
                elif act in ("b", "y", "start"):
                    state = "browse"
            elif state == "kb":
                kb_input(act)
            elif state == "delconf":
                if act in ("left", "right", "up", "down"):
                    dsel = 1 - dsel
                elif act == "a":
                    if dsel == 1:
                        fo = FileOp("delete", del_items)
                        fo.start()
                        state = "fileop"
                    else:
                        state = "browse"
                elif act in ("b", "start"):
                    state = "browse"
            elif state == "fileop":
                if act == "b" and fo:
                    fo.request_cancel()
            elif state == "web":
                if act in ("b", "start", "a"):
                    web_close()
            elif state == "msg":
                if act in ("a", "b", "start"):
                    state = msgbox.get("back", "browse")
            elif state == "reader":
                reader_input(act)
            elif state == "screen":
                if act in ("up", "down"):
                    srow = 1 - srow
                elif act == "left" and srow == 0:
                    smode = (smode - 1) % len(SCREEN_MODES)
                elif act == "right" and srow == 0:
                    smode = (smode + 1) % len(SCREEN_MODES)
                elif act == "a":
                    try:
                        with open(SCREEN_TEST, "w") as f:
                            json.dump({"modo": SCREEN_MODES[smode]}, f)
                        restart = True
                        running = False
                        break
                    except OSError as ex:
                        log("tela_teste.json: %s" % ex)
                elif act in ("b", "start"):
                    state = "options"
            elif state == "options":
                rows_ = opt_rows()
                if act == "up":
                    orow = (orow - 1) % len(rows_)
                elif act == "down":
                    orow = (orow + 1) % len(rows_)
                elif act in ("left", "right") and rows_[orow][0] in ("tema", "ordem", "todos", "idioma"):
                    toggle_opt(rows_[orow][0], 1 if act == "right" else -1)
                elif act == "a":
                    k_ = rows_[orow][0]
                    if k_ in ("tema", "ordem", "todos", "idioma"):
                        toggle_opt(k_, 1)
                    elif k_ == "botoes":
                        if joys:
                            start_calib()
                    elif k_ == "tela":
                        state = "screen"
                        srow = 0
                    else:
                        state = "menu"
                elif act in ("b", "start"):
                    state = "menu"
            elif state == "working":
                if act == "b":
                    job.request_cancel()
            elif state == "done":
                if act in ("a", "b"):
                    finish_job()
                    state = "browse"
                elif act == "start":
                    finish_job()
                    state = "browse"

        if state == "working" and job is not None and job.ask:
            ask_ = job.ask
            kb_open((T("Senha incorreta: %s") if ask_["wrong"] else T("Senha: %s")) % ask_["name"], "",
                    pw_submit, pw=True, cancel=pw_cancel)
        if state == "working" and job is not None and job.status == "done":
            state = "done"
        if state == "fileop" and fo is not None and fo.status == "done":
            finish_fileop()

        # ---- desenho ----
        if state == "pick":
            draw_list(T("Escolher pasta de destino"), pitems, psel, ptop, pcwd, pick_hints, marks=False)
        elif state == "contents":
            draw_contents()
        elif state == "reader":
            draw_reader()
        else:
            draw_list("RdX Explorer", items, sel, top, cwd, browse_hints)
            if state == "calib":
                x, y, w, h = dialog(T("Configurar botões"), BLUE, 290)
                step = calib_steps[calib_i]
                draw_text(T("Empurre o analógico:") if step[0] in ("ah", "av") else T("Pressione o botão:"),
                          x + w // 2, y + 66, 20, TXT2, center=True)
                draw_text(T(step[1]), x + w // 2, y + 100, 40, BLUE_T, w - 40, center=True)
                draw_text(T("%d de %d") % (calib_i + 1, len(calib_steps)), x + w // 2, y + 160, 18, TXT2, center=True)
                if calib_msg:
                    draw_text(calib_msg, x + w // 2, y + 195, 18, RED, center=True)
                if step[0] in CALIB_OPT:
                    draw_text(T("Opcional: para pular, aperte um botão já usado") if step[0] in ("l", "r")
                              else T("Opcional: para pular, aperte qualquer botão"), x + w // 2, y + 225, 15, ORANGE, w - 30, center=True)
                draw_text(T("Para pular tudo: ESC no teclado"), x + w // 2, y + h - 34, 14, TXT2, center=True)
            elif state == "options":
                draw_options()
            elif state == "ops":
                draw_ops()
            elif state == "kb":
                draw_kb()
            elif state == "delconf":
                draw_delconf()
            elif state == "fileop":
                draw_fileop()
            elif state == "msg":
                draw_msg()
            elif state == "screen":
                x, y, w, h = dialog(T("Ajustar tela"), BLUE, 330)
                draw_text(T("Tela detectada: %dx%d") % (ow.value, oh.value), x + 20, y + 58, 17, TXT2)
                draw_text(T("Interface: %dx%d") % (W, H), x + 20, y + 82, 17, TXT2)
                rect(x + 12, y + 116, w - 24, 46, SEL if srow == 0 else BOX)
                m_ = SCREEN_MODES[smode]
                draw_text(T("Resolução:"), x + 24, y + 128, 20, TXT)
                draw_text_r("◄  %s  ►" % (T("Automático") if m_ == "auto" else m_), x + w - 24, y + 128, 20, BLUE_T)
                rect(x + 12, y + 172, w - 24, 46, BLUE if srow == 1 else BOX)
                draw_text(T("Aplicar e testar"), x + w // 2, y + 183, 21, WHITE if srow == 1 else TXT, center=True)
                draw_text(T("O app reinicia. Se a imagem sumir, espere 12 s:"), x + w // 2, y + 240, 14, TXT2, w - 30, center=True)
                draw_text(T("ele volta sozinho ao modo anterior."), x + w // 2, y + 260, 14, TXT2, w - 30, center=True)
                draw_text(T("Cima/Baixo escolher   Esq/Dir alterar   A aplicar   B fechar"), x + w // 2, y + h - 30, 13, TXT2, w - 20, center=True)
            elif state == "screen_test":
                x, y, w, h = dialog(T("Teste de tela %s") % (T("automática") if testing == "auto" else testing), ORANGE, 230)
                left_ = max(0, int(test_until - time.time()))
                draw_text(T("Se você está vendo isto bem,"), x + w // 2, y + 70, 20, TXT, center=True)
                draw_text(T("aperte qualquer botão para manter."), x + w // 2, y + 98, 20, TXT, center=True)
                draw_text(T("Sem resposta em %d s: volta ao modo anterior.") % left_, x + w // 2, y + 150, 17, RED, center=True)
                rect(0, 0, W, 3, RED); rect(0, H - 3, W, 3, RED); rect(0, 0, 3, H, RED); rect(W - 3, 0, 3, H, RED)
            elif state == "menu":
                draw_menu()
            elif state == "web":
                draw_web()
            elif state == "confirm":
                draw_confirm()
            elif state == "working":
                draw_working()
            elif state == "done":
                draw_done()
        sdl.SDL_RenderPresent(ren)
        sdl.SDL_Delay(30)

    try:
        dlg.get("scan") and setattr(dlg["scan"], "cancel", True)
    except Exception:
        pass
    if job is not None and job.status == "run":
        job.request_cancel()
        job.join(2.0)
    if state == "reader" and rd:
        rd_save_pos()
    if web is not None:
        web.stop()
    sdl.SDL_Quit()
    log("=== fim ===")
    if restart and not os.environ.get("RDX_NOEXEC"):
        try:
            os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)])
        except OSError as ex:
            log("reinício falhou: %s" % ex)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log("ERRO FATAL:\n" + traceback.format_exc())
        sys.exit(1)
