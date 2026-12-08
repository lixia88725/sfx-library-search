"""Loopback-only guest listener. Only grants survive a service restart."""
from collections import OrderedDict, deque
from contextlib import closing
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import secrets
import sqlite3
import threading
import time

from config import cfg
HOST = cfg['guest_host']
ORIGIN = 'https://' + HOST
COOKIE = '__Host-sfxguest'
TOKEN = re.compile(r'[A-Za-z0-9_-]{43}')
ID = r'([0-9a-f]{32})'
MEDIA = re.compile(r'/api/(?:original|preview|wave)/' + ID)
BOOT = b'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>Sound Library</title>
<p id="msg">Open a valid guest invitation to continue.</p><script>
(async()=>{const m=/^#guest=([A-Za-z0-9_-]{43})$/.exec(location.hash);
history.replaceState(null,'','/');if(!m)return;
try{const r=await fetch('/guest/enter',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:m[1]})});if(r.ok){location.replace('/');return}}catch{}
document.getElementById('msg').textContent='Invitation unavailable. Request a new link or try again later.'})()
</script></html>'''


def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def text(value):
    return isinstance(value, str) and 0 < len(value) <= 500 and value.strip() and all(c.isprintable() or c==' ' for c in value)


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError()
    return obj


class Denied(Exception):
    pass


def start(H, search, APP, STORE):
    path = STORE / 'guest.sqlite3'
    with closing(sqlite3.connect(path)) as con, con:
        con.execute('CREATE TABLE IF NOT EXISTS grants(id TEXT PRIMARY KEY,digest TEXT UNIQUE NOT NULL,expires INTEGER NOT NULL)')
    path.chmod(0o600)
    # No raw tokens in the registry. Each exchange allocates a distinct history.
    sessions = {}
    rates = {}
    lock = threading.RLock()
    work = threading.BoundedSemaphore(2)
    last_clean = 0

    def cleanup():
        nonlocal last_clean
        if time.monotonic() - last_clean < 30:
            return
        with lock, closing(sqlite3.connect(path, timeout=1)) as con, con:
            con.execute('DELETE FROM grants WHERE expires<=?', (int(time.time()),))
            live = set(con.execute('SELECT id,digest FROM grants'))
            for key, (grant, _) in list(sessions.items()):
                if grant not in live:
                    del sessions[key]
            for key in list(rates):
                if not rates[key] or rates[key][-1] <= time.monotonic()-60:
                    del rates[key]
            last_clean = time.monotonic()

    def rate(key, maximum):
        with lock:
            now = time.monotonic()
            window = rates.setdefault(key, deque())
            while window and window[0] <= now-60:
                window.popleft()
            if len(window) >= maximum:
                raise Denied(429)
            window.append(now)

    def grant_for(d):
        with closing(sqlite3.connect(path, timeout=1)) as con:
            return con.execute('SELECT id,digest FROM grants WHERE digest=? AND expires>?', (d,int(time.time()))).fetchone()

    class Guest(BaseHTTPRequestHandler):
        # Do not inherit private routes or their dispatch, even for new verbs.
        timeout = 12
        sendb = H.sendb

        def log_message(self, *args):
            pass

        def end_headers(self):
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; media-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            super().end_headers()

        def send_error(self, code, *args, **kwargs):
            self.close_connection = True
            self.sendb({'error':'请求未完成。'}, status=code)

        def only(self, name):
            vals = self.headers.get_all(name, [])
            if len(vals)>1:
                raise Denied(400)
            return vals[0] if vals else None

        def session(self):
            cookie = self.only('Cookie') or ''
            fields = [v.strip()[len(COOKIE)+1:] for v in cookie.split(';') if v.strip().startswith(COOKIE+'=')]
            if len(fields)!=1 or not TOKEN.fullmatch(fields[0]):
                return None
            with lock:
                s = sessions.get(digest(fields[0]))
            return s if s and grant_for(s[0][1]) == s[0] else None

        def guard(self):
            # This is the sole route back into H. Check the live grant and clip
            # membership again here, rather than trusting a prior dispatch flag.
            m = MEDIA.fullmatch(self.path)
            if self.command not in ('GET','HEAD') or not m or self.only('Host') != HOST:
                return False
            s = self.session()
            with lock:
                return bool(s and any(i['id']==m[1] for obj in s[1].values() for i in obj['items']))

        def body(self, length):
            if (self.only('Content-Type') or '').lower() not in ('application/json','application/json; charset=utf-8'):
                raise Denied(415)
            if not length or length=='0':
                raise Denied(400)
            raw = self.rfile.read(int(length))
            if len(raw)!=int(length):
                raise Denied(400)
            try:
                obj = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object)
                if not isinstance(obj,dict):
                    raise ValueError()
            except (ValueError, RecursionError):
                raise Denied(400) from None
            return obj

        def dispatch(self):
            if self.only('Host')!=HOST:
                raise Denied(403)
            origin = self.only('Origin')
            post = self.command=='POST'
            if (origin is not None or post or self.command=='DELETE') and origin!=ORIGIN:
                raise Denied(403)
            parts = self.requestline.split()
            if len(parts)!=3 or parts[1]!=self.path or not re.fullmatch(r'/[A-Za-z0-9/-]{0,85}',self.path):
                raise Denied(404)
            length = self.only('Content-Length')
            if self.only('Transfer-Encoding') is not None or self.only('Content-Encoding') is not None:
                raise Denied(400)
            if length is not None and (not re.fullmatch('[0-9]{1,4}',length) or int(length)>8000):
                raise Denied(413)
            if not post and length not in (None,'0'):
                raise Denied(400)
            if post and self.path=='/guest/enter':
                rate('enter',30)
                obj = self.body(length)
                if set(obj)!={'token'} or not isinstance(obj['token'],str) or not TOKEN.fullmatch(obj['token']):
                    raise Denied(400)
                grant = grant_for(digest(obj['token']))
                if not grant:
                    raise Denied(403)
                secret = secrets.token_urlsafe(32)
                with lock:
                    if len(sessions)>=1024 or sum(s[0]==grant for s in sessions.values())>=64:
                        raise Denied(429)
                    sessions[digest(secret)] = (grant, OrderedDict())
                self.send_response(204)
                self.send_header('Set-Cookie', f'{COOKIE}={secret}; Path=/; Secure; HttpOnly; SameSite=Strict')
                self.end_headers()
                return
            s = self.session()
            read = self.command in ('GET','HEAD')
            if read and (self.path=='/guest/enter' or self.path=='/' and not s):
                return self.sendb(BOOT,'text/html; charset=utf-8')
            if not s:
                raise Denied(403)
            grant, history = s
            m = re.fullmatch('/api/list/'+ID,self.path)
            if m and self.command=='DELETE':
                with lock:
                    if history.pop(m[1],None) is None:
                        raise Denied(404)
                return self.sendb({'ok':True})
            if read:
                if self.path=='/api/recent':
                    with lock:
                        recent = [dict(id=v['id'],query=v['query'],count=len(v['items'])) for v in reversed(history.values())]
                    return self.sendb(recent)
                page = re.fullmatch('/s/'+ID,self.path)
                if m or page:
                    with lock:
                        obj = history.get((m or page)[1])
                    if not obj:
                        raise Denied(404)
                    if m:
                        return self.sendb(obj)
                if self.path=='/' or page:
                    # A fresh fragment must work even with an existing cookie.
                    html = (APP/'index.html').read_bytes().replace(b'<head>', b'''<head><script>if(location.hash)location.replace('/guest/enter'+location.hash)</script><style>#gear,#prefs{display:none!important}</style>''',1)
                    return self.sendb(html,'text/html; charset=utf-8')
                if MEDIA.fullmatch(self.path):
                    r = self.only('Range')
                    if r is not None and not re.fullmatch(r'bytes=(?:[0-9]{1,19}-[0-9]{0,19}|-[0-9]{1,19})',r):
                        raise Denied(416)
                    if not self.guard():
                        raise Denied(404)
                    return H.do_GET(self)
            if not post or self.path not in ('/api/search','/api/improve'):
                raise Denied(404)
            obj = self.body(length)
            improve = self.path=='/api/improve'
            if obj.keys()-({'query'} if improve else {'query','directions'}) or not text(obj.get('query')):
                raise Denied(400)
            dirs = obj.get('directions')
            if 'directions' in obj and not (isinstance(dirs,list) and 1<=len(dirs)<=4 and all(text(x) for x in dirs)):
                raise Denied(400)
            rate((grant,improve), 5 if improve else 15)
            if not work.acquire(False):
                raise Denied(429)
            try:
                q = obj['query'].strip()
                if improve:
                    import query_ai
                    result = query_ai.improve({'query':q})
                else:
                    result = search(q,dirs,persist=False)
                if not self.session():
                    raise Denied(403)
                if not improve:
                    with lock:
                        history[result['id']] = result
                        if len(history)>30:
                            history.popitem(last=False)
                return self.sendb(result)
            finally:
                work.release()

        def handle_guest(self):
            try:
                self.dispatch()
            except Denied as exc:
                self.send_error(exc.args[0])
            except (OSError,sqlite3.Error,ValueError,RuntimeError):
                self.send_error(503)

        do_GET = do_POST = do_HEAD = do_DELETE = handle_guest

    class Server(ThreadingHTTPServer):
        slots = threading.BoundedSemaphore(24)

        def process_request(self, request, address):
            if not self.slots.acquire(False):
                return self.shutdown_request(request)
            try:
                super().process_request(request,address)
            except BaseException:
                self.slots.release()
                raise

        def process_request_thread(self,request,address):
            try:
                super().process_request_thread(request,address)
            finally:
                self.slots.release()

        def service_actions(self):
            try:
                cleanup()
            except sqlite3.Error:
                pass  # Live authorization still checks the database on each request.

        def handle_error(self,*args):
            pass  # Never log request data, including for malformed requests.

    server = Server(('127.0.0.1',cfg['guest_port']),Guest)
    threading.Thread(target=server.serve_forever,daemon=True,name='guest-web').start()
    return server
