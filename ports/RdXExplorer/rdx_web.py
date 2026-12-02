"""Painel web do RdX Explorer: servidor HTTP mínimo (só biblioteca padrão) para gerenciar
arquivos pelo navegador do celular, na mesma rede Wi-Fi.

Segurança: chave aleatória por sessão (vem no QR Code, vira cookie), acesso restrito à pasta
raiz (links simbólicos que saem dela são recusados) e o servidor só existe enquanto a tela
do painel está aberta. HTTP simples: use só em rede de confiança."""
import hmac
import json
import mimetypes
import os
import secrets
import shutil
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlsplit

CHUNK = 256 * 1024


def local_ip():
    """IP da rede local (Wi-Fi) ou None se não houver rede."""
    ip = None
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(0.5)
        s.connect(("10.255.255.255", 1))      # UDP: não envia nada, só escolhe a rota
        ip = s.getsockname()[0]
    except OSError:
        ip = None
    finally:
        s.close()
    if not ip or ip.startswith("127.") or ip.startswith("0."):
        try:
            for a in socket.gethostbyname_ex(socket.gethostname())[2]:
                if not a.startswith("127."):
                    return a
        except OSError:
            pass
        return None
    return ip


def valid_name(n):
    return bool(n) and n not in (".", "..") and "/" not in n and "\\" not in n and "\0" not in n \
        and len(n.encode("utf-8", "replace")) <= 255


class Panel:
    def __init__(self, root, lang="pt", port=8080):
        self.root = os.path.realpath(root)
        self.lang = lang if lang in ("pt", "en", "es") else "en"
        self.port = port
        self.key = secrets.token_urlsafe(9)
        self.ip = None
        self.httpd = None
        self.thread = None
        self.events = []                      # (hora, texto) mais recentes
        self.clients = set()
        self.error = ""
        self.lock = threading.Lock()

    # ---- ciclo de vida ------------------------------------------------
    def start(self):
        self.ip = local_ip()
        panel = self
        last = None
        for port in range(self.port, self.port + 20):
            try:
                self.httpd = ThreadingHTTPServer(("0.0.0.0", port), _make_handler(panel))
                self.port = port
                break
            except OSError as e:
                last = e
        if self.httpd is None:
            self.error = str(last)
            return False
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.3},
                                       daemon=True)
        self.thread.start()
        return True

    def stop(self):
        h, self.httpd = self.httpd, None
        if h is not None:
            try:
                h.shutdown()
                h.server_close()
            except Exception:
                pass

    @property
    def url(self):
        return "http://%s:%d/?k=%s" % (self.ip or "0.0.0.0", self.port, self.key)

    def note(self, txt):
        with self.lock:
            self.events.append((time.strftime("%H:%M:%S"), txt))
            del self.events[:-30]

    # ---- caminhos -----------------------------------------------------
    def resolve(self, rel):
        """Caminho absoluto dentro da raiz, ou None se tentar sair dela."""
        rel = (rel or "").strip("/")
        full = os.path.realpath(os.path.join(self.root, rel))
        if full == self.root or full.startswith(self.root + os.sep):
            return full
        return None

    def relof(self, full):
        r = os.path.relpath(full, self.root)
        return "" if r == "." else r.replace(os.sep, "/")


def _make_handler(panel):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "RdXExplorer"

        def log_message(self, *a):
            pass

        # ---- util ----
        def _auth(self):
            ck = self.headers.get("Cookie", "")
            for part in ck.split(";"):
                k, _, v = part.strip().partition("=")
                if k == "rdx" and hmac.compare_digest(v, panel.key):
                    return True
            return False

        def _send(self, code, body=b"", ctype="text/plain; charset=utf-8", extra=None):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

        def _body_json(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > 65536:
                raise ValueError("body")
            return json.loads(self.rfile.read(n) or b"{}")

        def _guard_api(self):
            if not self._auth() or self.headers.get("X-RDX") != "1":
                self._json({"err": "auth"}, 403)
                return False
            return True

        # ---- GET ----
        def do_GET(self):
            u = urlsplit(self.path)
            q = parse_qs(u.query)
            if u.path == "/":
                k = (q.get("k") or [""])[0]
                if k and hmac.compare_digest(k, panel.key):
                    panel.clients.add(self.client_address[0])
                    panel.note("+ " + self.client_address[0])
                    self._send(302, b"", extra={
                        "Location": "/",
                        "Set-Cookie": "rdx=%s; Path=/; HttpOnly; SameSite=Strict" % panel.key})
                    return
                if self._auth():
                    self._send(200, PAGE.replace("__LANG__", panel.lang), "text/html; charset=utf-8")
                else:
                    self._send(403, DENIED, "text/html; charset=utf-8")
                return
            if not self._auth():
                self._json({"err": "auth"}, 403)
                return
            if u.path == "/api/list":
                full = panel.resolve((q.get("p") or [""])[0])
                if not full or not os.path.isdir(full):
                    self._json({"err": "notfound"}, 404)
                    return
                items = []
                try:
                    for n in os.listdir(full):
                        if n.startswith("."):
                            continue
                        fp = os.path.join(full, n)
                        try:
                            st = os.stat(fp)
                        except OSError:
                            continue
                        items.append({"n": n, "d": os.path.isdir(fp), "s": st.st_size, "m": int(st.st_mtime)})
                except OSError:
                    self._json({"err": "denied"}, 403)
                    return
                items.sort(key=lambda i: (not i["d"], i["n"].lower()))
                try:
                    free = shutil.disk_usage(full).free
                except OSError:
                    free = 0
                self._json({"p": panel.relof(full), "items": items, "free": free})
            elif u.path == "/dl":
                self._download((q.get("p") or [""])[0])
            else:
                self._json({"err": "notfound"}, 404)

        def do_HEAD(self):
            self.do_GET()

        def _download(self, rel):
            full = panel.resolve(rel)
            if not full or not os.path.isfile(full):
                self._json({"err": "notfound"}, 404)
                return
            size = os.path.getsize(full)
            start, end = 0, size - 1
            code = 200
            rng = self.headers.get("Range", "")
            if rng.startswith("bytes=") and "," not in rng:
                a, _, b = rng[6:].partition("-")
                try:
                    if a == "":
                        start = max(0, size - int(b))
                    else:
                        start = int(a)
                        end = min(size - 1, int(b)) if b else size - 1
                    if start > end or start >= size:
                        raise ValueError
                    code = 206
                except ValueError:
                    self._send(416, b"", extra={"Content-Range": "bytes */%d" % size})
                    return
            name = os.path.basename(full)
            ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(name))
            if code == 206:
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
            self.end_headers()
            if self.command == "HEAD":
                return
            panel.note("↓ " + name)
            try:
                with open(full, "rb") as f:
                    f.seek(start)
                    left = end - start + 1
                    while left > 0:
                        buf = f.read(min(CHUNK, left))
                        if not buf:
                            break
                        self.wfile.write(buf)
                        left -= len(buf)
            except (OSError, ConnectionError):
                self.close_connection = True

        # ---- POST ----
        def do_POST(self):
            u = urlsplit(self.path)
            q = parse_qs(u.query)
            if not self._guard_api():
                return
            try:
                if u.path == "/api/up":
                    self._upload(q)
                    return
                d = self._body_json()
                if u.path == "/api/mkdir":
                    base = panel.resolve(d.get("p", ""))
                    name = d.get("name", "")
                    if not base or not os.path.isdir(base) or not valid_name(name):
                        self._json({"err": "bad"}, 400)
                        return
                    dst = os.path.join(base, name)
                    if os.path.lexists(dst):
                        self._json({"err": "exists"}, 409)
                        return
                    os.mkdir(dst)
                    panel.note("+ " + name + "/")
                    self._json({"ok": 1})
                elif u.path == "/api/rename":
                    src = panel.resolve(d.get("p", ""))
                    name = d.get("name", "")
                    if not src or src == panel.root or not valid_name(name):
                        self._json({"err": "bad"}, 400)
                        return
                    dst = os.path.join(os.path.dirname(src), name)
                    if os.path.lexists(dst):
                        self._json({"err": "exists"}, 409)
                        return
                    os.rename(src, dst)
                    panel.note("✎ " + name)
                    self._json({"ok": 1})
                elif u.path == "/api/delete":
                    src = panel.resolve(d.get("p", ""))
                    if not src or src == panel.root:
                        self._json({"err": "bad"}, 400)
                        return
                    raw = os.path.join(panel.root, (d.get("p", "")).strip("/"))
                    if os.path.islink(raw):
                        os.remove(raw)           # apaga só o link, nunca o alvo
                    elif os.path.isdir(src):
                        shutil.rmtree(src)
                    else:
                        os.remove(src)
                    panel.note("✕ " + os.path.basename(src))
                    self._json({"ok": 1})
                else:
                    self._json({"err": "notfound"}, 404)
            except (ValueError, json.JSONDecodeError):
                self._json({"err": "bad"}, 400)
            except OSError as e:
                self._json({"err": "os", "msg": e.strerror or str(e)}, 500)

        def _upload(self, q):
            base = panel.resolve((q.get("p") or [""])[0])
            name = unquote((q.get("name") or [""])[0])
            try:
                n = int(self.headers.get("Content-Length") or -1)
            except ValueError:
                n = -1
            if not base or not os.path.isdir(base) or not valid_name(name) or n < 0:
                self._json({"err": "bad"}, 400)
                return
            stem, ext = os.path.splitext(name)
            dst, i = os.path.join(base, name), 1
            while os.path.lexists(dst):            # nunca sobrescreve: "nome (1).ext"
                dst = os.path.join(base, "%s (%d)%s" % (stem, i, ext))
                i += 1
            try:
                if n > shutil.disk_usage(base).free - 8 * 1024 * 1024:
                    self._json({"err": "space"}, 507)
                    self.close_connection = True
                    return
            except OSError:
                pass
            part = dst + ".rdx-part"
            ok = False
            try:
                with open(part, "wb") as f:
                    left = n
                    while left > 0:
                        buf = self.rfile.read(min(CHUNK, left))
                        if not buf:
                            raise ConnectionError("cortado")
                        f.write(buf)
                        left -= len(buf)
                os.replace(part, dst)
                ok = True
            except (OSError, ConnectionError):
                pass
            finally:
                if not ok:
                    try:
                        os.remove(part)
                    except OSError:
                        pass
            if ok:
                panel.note("↑ " + os.path.basename(dst))
                self._json({"ok": 1, "name": os.path.basename(dst)})
            else:
                self.close_connection = True
                try:
                    self._json({"err": "io"}, 500)
                except OSError:
                    pass

    return H


DENIED = ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
          "<body style='font:18px sans-serif;padding:24px'><h2>RdX Explorer</h2>"
          "<p>Acesso negado / Access denied.<br>Escaneie o QR Code de novo / Scan the QR Code again.</p>")

PAGE = r"""<!doctype html>
<html lang="__LANG__"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RdX Explorer</title>
<style>
:root{--bg:#fafafa;--fg:#212121;--fg2:#757575;--bar:#2196f3;--card:#fff;--line:#e1e4e6;--sel:#e3f2fd;--red:#e53935}
@media(prefers-color-scheme:dark){:root{--bg:#1e1e20;--fg:#ececec;--fg2:#a0a0a5;--bar:#1565c0;--card:#2c2c30;--line:#3c3c40;--sel:#1e4268}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:16px system-ui,sans-serif}
header{position:sticky;top:0;background:var(--bar);color:#fff;padding:10px 14px;z-index:5}
header b{font-size:18px}header small{display:block;opacity:.85;margin-top:2px;overflow-wrap:anywhere}
.tools{display:flex;gap:8px;padding:10px 14px;flex-wrap:wrap}
button,.btn{background:var(--bar);color:#fff;border:0;border-radius:8px;padding:10px 14px;font:inherit;cursor:pointer}
button.g{background:var(--card);color:var(--fg);border:1px solid var(--line)}
ul{list-style:none;margin:0;padding:0}
li{display:flex;align-items:center;gap:10px;padding:12px 14px;border-bottom:1px solid var(--line);background:var(--card)}
li .ic{font-size:22px;width:28px;text-align:center}
li .nm{flex:1;min-width:0;overflow-wrap:anywhere;cursor:pointer}
li .nm small{display:block;color:var(--fg2);font-size:13px}
li .ac{display:flex;gap:6px}li .ac button{padding:6px 10px;font-size:14px}
.del{background:var(--red)!important;color:#fff!important}
#up{padding:0 14px}.pr{margin:6px 0;font-size:14px}.pr div{height:6px;background:var(--line);border-radius:3px;overflow:hidden}
.pr i{display:block;height:100%;background:var(--bar);width:0}
.empty{padding:30px;text-align:center;color:var(--fg2)}
#toast{position:fixed;left:50%;bottom:20px;transform:translateX(-50%);background:#323232;color:#fff;padding:10px 16px;border-radius:8px;display:none;max-width:90%}
</style></head><body>
<header><b>RdX Explorer</b><small id="path">/</small></header>
<div class="tools"><button id="bup" class="g">⬆ <span data-t="up"></span></button>
<button id="bmk" class="g">📁+ <span data-t="mk"></span></button>
<button id="brf" class="g">⟳</button><input id="fi" type="file" multiple hidden></div>
<div id="up"></div><ul id="ls"></ul><div class="empty" id="em" hidden></div><div id="toast"></div>
<script>
const L={pt:{up:"Enviar arquivos",mk:"Nova pasta",back:"⬅ Voltar",dl:"Baixar",rn:"Renomear",rm:"Apagar",
 nn:"Novo nome:",fn:"Nome da pasta:",cf:"Apagar “%s”? Não dá para desfazer.",emp:"Pasta vazia",
 err:"Erro",exists:"Já existe um item com esse nome",space:"Sem espaço no console",free:"livres",auth:"Sessão expirada: escaneie o QR de novo",ok:"Pronto"},
en:{up:"Upload files",mk:"New folder",back:"⬅ Back",dl:"Download",rn:"Rename",rm:"Delete",
 nn:"New name:",fn:"Folder name:",cf:"Delete “%s”? This cannot be undone.",emp:"Empty folder",
 err:"Error",exists:"An item with that name already exists",space:"No space left on the console",free:"free",auth:"Session expired: scan the QR code again",ok:"Done"},
es:{up:"Subir archivos",mk:"Nueva carpeta",back:"⬅ Volver",dl:"Descargar",rn:"Renombrar",rm:"Borrar",
 nn:"Nuevo nombre:",fn:"Nombre de la carpeta:",cf:"¿Borrar “%s”? No se puede deshacer.",emp:"Carpeta vacía",
 err:"Error",exists:"Ya existe un elemento con ese nombre",space:"Sin espacio en la consola",free:"libres",auth:"Sesión caducada: escanea el QR otra vez",ok:"Listo"}};
const t=L["__LANG__"]||L.en;let cur="";
document.querySelectorAll("[data-t]").forEach(e=>e.textContent=t[e.dataset.t]);
const $=s=>document.querySelector(s);
function toast(m){const e=$("#toast");e.textContent=m;e.style.display="block";clearTimeout(toast.h);toast.h=setTimeout(()=>e.style.display="none",3000)}
function sz(n){const u=["B","KB","MB","GB"];let i=0;while(n>=1024&&i<3){n/=1024;i++}return (i?n.toFixed(1):n)+" "+u[i]}
async function api(path,body){const r=await fetch(path,{method:"POST",headers:{"X-RDX":"1","Content-Type":"application/json"},body:JSON.stringify(body)});
 let j={};try{j=await r.json()}catch(e){}if(!r.ok){throw new Error(j.err==="exists"?t.exists:j.err==="auth"?t.auth:(j.msg||t.err))}return j}
function icon(n,d){if(d)return"📁";const e=n.split(".").pop().toLowerCase();
 if("jpg jpeg png gif webp bmp".includes(e))return"🖼";if("mp3 wav ogg flac".includes(e))return"🎵";if("mp4 mkv avi mov".includes(e))return"🎞";
 if("zip 7z rar tar gz xz".includes(e))return"🗜";if("pdf docx txt xlsx csv".includes(e))return"📄";return"📦"}
async function load(p){const r=await fetch("/api/list?p="+encodeURIComponent(p));
 if(r.status===403){toast(t.auth);return}if(!r.ok){toast(t.err);return}
 const j=await r.json();cur=j.p;$("#path").textContent="/"+cur+"   ·   "+sz(j.free)+" "+t.free;
 const ul=$("#ls");ul.innerHTML="";
 if(cur){const li=document.createElement("li");li.innerHTML='<span class="ic">⬅</span><span class="nm">'+t.back+'</span>';
  li.onclick=()=>load(cur.split("/").slice(0,-1).join("/"));ul.append(li)}
 $("#em").hidden=j.items.length>0;$("#em").textContent=t.emp;
 for(const it of j.items){const li=document.createElement("li"),full=(cur?cur+"/":"")+it.n;
  const ic=document.createElement("span");ic.className="ic";ic.textContent=icon(it.n,it.d);
  const nm=document.createElement("span");nm.className="nm";nm.textContent=it.n;
  const sm=document.createElement("small");sm.textContent=it.d?"":sz(it.s);nm.append(sm);
  nm.onclick=()=>it.d?load(full):(location.href="/dl?p="+encodeURIComponent(full));
  const ac=document.createElement("span");ac.className="ac";
  const b1=document.createElement("button");b1.className="g";b1.textContent="✎";b1.title=t.rn;
  b1.onclick=async()=>{const n=prompt(t.nn,it.n);if(n&&n!==it.n){try{await api("/api/rename",{p:full,name:n});load(cur)}catch(e){toast(e.message)}}};
  const b2=document.createElement("button");b2.className="del";b2.textContent="🗑";b2.title=t.rm;
  b2.onclick=async()=>{if(confirm(t.cf.replace("%s",it.n))){try{await api("/api/delete",{p:full});load(cur)}catch(e){toast(e.message)}}};
  ac.append(b1,b2);li.append(ic,nm,ac);ul.append(li)}}
$("#brf").onclick=()=>load(cur);
$("#bmk").onclick=async()=>{const n=prompt(t.fn);if(n){try{await api("/api/mkdir",{p:cur,name:n});load(cur)}catch(e){toast(e.message)}}};
$("#bup").onclick=()=>$("#fi").click();
function send(file,dir){return new Promise(res=>{const d=document.createElement("div");d.className="pr";
 d.innerHTML="<span></span><div><i></i></div>";d.firstChild.textContent=file.name;$("#up").append(d);
 const x=new XMLHttpRequest();x.open("POST","/api/up?p="+encodeURIComponent(dir)+"&name="+encodeURIComponent(file.name));
 x.setRequestHeader("X-RDX","1");
 x.upload.onprogress=e=>{if(e.lengthComputable)d.querySelector("i").style.width=(e.loaded*100/e.total)+"%"};
 x.onload=()=>{let j={};try{j=JSON.parse(x.responseText)}catch(e){}
  if(x.status===200){d.querySelector("i").style.width="100%";setTimeout(()=>d.remove(),1500)}
  else{d.firstChild.textContent=file.name+" — "+(j.err==="space"?t.space:t.err);d.style.color="var(--red)"}res()};
 x.onerror=()=>{d.firstChild.textContent=file.name+" — "+t.err;d.style.color="var(--red)";res()};
 x.send(file)})}
$("#fi").onchange=async e=>{const dir=cur;for(const f of e.target.files)await send(f,dir);e.target.value="";load(cur)};
load("");
</script></body></html>"""
