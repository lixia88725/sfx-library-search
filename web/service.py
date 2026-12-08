import os,sys,re,json,sqlite3,time,hashlib,uuid,threading,subprocess as sp,shutil,csv,mimetypes
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import quote
from threading import Lock
import numpy as np,torch,open_clip
from huggingface_hub import snapshot_download
sys.path.insert(0,str(Path(__file__).resolve().parent))
from config import cfg
APP=Path(__file__).resolve().parent; BASE=Path(cfg['base']); STORE=Path(cfg['store']);STORE.mkdir(parents=True,exist_ok=True);os.chmod(STORE,0o700);PORT=cfg['port'];IP=cfg['ip']; TS_CLI=cfg['tailscale_cli']; lock=Lock();cliplock=Lock();torch.set_num_threads(4)
def db():return sqlite3.connect(STORE/'lists.db',timeout=10)
with db() as c:c.executescript('create table if not exists lists(id text primary key,data text);create table if not exists clips(id text primary key,rel text,pos int,n int,sr int);')
with np.load(cfg.get('index_path',BASE/'full-v1/active-sfx.npz'),allow_pickle=False) as z: rows=json.loads(str(z['rows']));V=z['vectors'];modelid=str(z['model']).split(':')[1]
sys.path.insert(0,str(APP.parent/'scripts'))
from portable_index import REPO,snapshot
if modelid!=REPO:raise ValueError('Index model differs from the supported CLAP2-S model')
local=snapshot(Path(cfg.get('model_cache',BASE/'clap2/hf/hub')));model,_=open_clip.create_model_from_pretrained(local);model.eval();tok=open_clip.get_tokenizer(local); aliases={}
if cfg.get('aliases'):
 with Path(cfg['aliases']).open(encoding='utf-8-sig') as f:
  for r in csv.DictReader(f):aliases[r['库内相对路径']]=r['SHA256']
def search(q,dirs=None,persist=True):
 if dirs is None:
  if re.search('[\u3400-\u9fff]',q):
   from translate_query import translate
   dirs=[translate(q)]
  else:dirs=[q]
 if not dirs or any(not x.strip() or re.search('[\u3400-\u9fff]',x) for x in dirs):raise ValueError('查询翻译未完成，请试英文描述。')
 with lock,torch.inference_mode(): scores=V@model.encode_text(tok(dirs),normalize=True).numpy().T
 ranked=[np.argsort(-scores[:,j],kind='stable') for j in range(len(dirs))];used=set();result=[];rec=[]
 for rr in zip(*ranked):
  for i in rr:
   k,pos,n,sr=rows[i];key=aliases.get(k,k)
   if key in used:continue
   used.add(key);cid=hashlib.sha256(json.dumps(rows[i],ensure_ascii=False).encode()).hexdigest()[:32];result.append(dict(id=cid,name=Path(k).name,start=pos/sr,end=(pos+n)/sr));rec.append((cid,k,pos,n,sr))
   if len(result)==8:break
  if len(result)==8:break
 lid=uuid.uuid4().hex;obj=dict(id=lid,query=q,items=result)
 with db() as c:
  c.executemany('insert or ignore into clips values(?,?,?,?,?)',rec)
  if persist:c.execute('insert into lists values(?,?)',(lid,json.dumps(obj,ensure_ascii=False)))
 return obj
srclock=Lock()
def source(rel):
 import shlex
 k=Path(rel);assert not k.is_absolute() and '..' not in k.parts
 cache=STORE/'sources';cache.mkdir(exist_ok=True);dest=cache/(hashlib.sha256(rel.encode()).hexdigest()+k.suffix)
 with srclock:
  if not dest.exists():
   tmp=dest.with_suffix('.part')
   try:
    with tmp.open('wb') as fh:
     if cfg.get('ssh_host'):
      sp.run(['ssh','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=6',cfg['ssh_host'],'cat '+shlex.quote(cfg['source_root'].rstrip('/')+'/'+rel)],stdout=fh,check=True,timeout=180)
     else:
      root=Path(cfg['source_root']).resolve(); target=(root/k).resolve()
      if not target.is_relative_to(root):raise ValueError('source outside root')
      with target.open('rb') as src:shutil.copyfileobj(src,fh)
    assert tmp.stat().st_size>0;os.replace(tmp,dest)
   finally:tmp.unlink(missing_ok=True)
   files=sorted(cache.glob('*'),key=lambda p:p.stat().st_mtime);size=sum(p.stat().st_size for p in files)
   for old in files:
    if size<=2*1024**3:break
    if old!=dest:size-=old.stat().st_size;old.unlink()
  return dest
peer_cache=set();peer_deadline=0.;peer_lock=Lock()
def tail_access(ip):
 global peer_cache,peer_deadline
 if ip in ('127.0.0.1',IP):return True
 with peer_lock:
  if time.monotonic()>=peer_deadline:
   try:
    state=json.loads(sp.check_output([TS_CLI,'status','--json'],timeout=3,stderr=sp.PIPE,env={**os.environ,'TAILSCALE_BE_CLI':'1'}));peer_cache={addr for peer in state.get('Peer',{}).values() if not peer.get('ShareeNode') for addr in peer.get('TailscaleIPs',[])} if state.get('BackendState')=='Running' else set()
    if not peer_cache:print('Empty Tailscale peers:',state.get('BackendState'),flush=True)
   except Exception as e:
    peer_cache=set();print('Tailscale lookup:',type(e).__name__,str(getattr(e,'stderr',b''))[:300],flush=True)
   peer_deadline=time.monotonic()+5
  return ip in peer_cache
class H(BaseHTTPRequestHandler):
 def sendb(self,b,t='application/json; charset=utf-8',status=200):
  if not isinstance(b,bytes):b=json.dumps(b,ensure_ascii=False).encode()
  self.send_response(status);self.send_header('Content-Type',t);self.send_header('Content-Length',str(len(b)));self.send_header('Cache-Control','no-store');self.end_headers();
  if self.command!='HEAD':self.wfile.write(b)
 def guard(self):
  host=self.headers.get('Host',''); origin=self.headers.get('Origin');return tail_access(self.client_address[0]) and host in {f'{h}:{PORT}' for h in (IP,'127.0.0.1','localhost')} and (not origin or origin=='http://'+host)
 def do_DELETE(self):
  if not self.guard():return self.sendb({'error':'未授权设备'},status=403)
  m=re.fullmatch('/api/list/([0-9a-f]{32})',self.path)
  if not m:return self.send_error(404)
  with db() as c:c.execute('delete from lists where id=?',(m.group(1),))
  self.sendb({'ok':True})
 def do_POST(self):
  if not self.guard():return self.sendb({'error':'未授权设备'},status=403)
  if self.path in ('/api/ai-settings','/api/improve'):
   if self.headers.get('Origin')!='http://'+self.headers.get('Host','') or self.headers.get_content_type()!='application/json':return self.send_error(403)
   import query_ai
   try:
    n=int(self.headers.get('Content-Length',0))
    if not 0<n<=30000:return self.send_error(413)
    data=json.loads(self.rfile.read(n));
    if not isinstance(data,dict):return self.send_error(400)
    return self.sendb((query_ai.save if self.path.endswith('settings') else query_ai.improve)(data))
   except ValueError as e:return self.sendb({'error':str(e) if not isinstance(e,json.JSONDecodeError) else '数据格式错误'},status=400)
   except Exception:return self.sendb({'error':'请求未完成，普通搜索仍可用。'},status=503)
  if self.path!='/api/search':return self.send_error(404)
  try:
   n=int(self.headers.get('Content-Length',0));assert 0<n<8000;obj=json.loads(self.rfile.read(n));q=obj['query'];assert isinstance(q,str) and 0<len(q.strip())<=500;dirs=obj.get('directions');assert dirs is None or (isinstance(dirs,list) and 0<len(dirs)<=4 and all(isinstance(x,str) and 0<len(x)<=500 for x in dirs));self.sendb(search(q.strip(),dirs))
  except (ValueError,KeyError,AssertionError):self.sendb({'error':'请填写有效的声音描述，或换一句再试。'},status=400)
  except Exception as e:print('search error:',repr(e),flush=True);self.sendb({'error':'检索暂不可用，请稍后重试。'},status=503)
 def do_HEAD(self):self.do_GET()
 def do_GET(self):
  if not self.guard():return self.sendb({'error':'未授权设备'},status=403)
  path=self.path.partition('?')[0]
  if path=='/api/ai-settings':
   import query_ai
   return self.sendb(query_ai.settings())
  if path=='/api/bundle':
   import tempfile,zipfile,unicodedata
   from urllib.parse import parse_qs,urlsplit
   ids=parse_qs(urlsplit(self.path).query).get('id',[])
   if not 2<=len(ids)<=8 or len(set(ids))!=len(ids) or not all(re.fullmatch('[0-9a-f]{32}',i) for i in ids):return self.send_error(400)
   try:
    with db() as c: rows0=[c.execute('select rel from clips where id=?',(i,)).fetchone() for i in ids]
    if not all(rows0):return self.send_error(404)
    names=[Path(r[0]).name for r in rows0];keys=[unicodedata.normalize('NFC',n).casefold() for n in names]
    with tempfile.TemporaryFile(dir=STORE) as tmp:
     with zipfile.ZipFile(tmp,'w',compression=zipfile.ZIP_STORED) as z:
      for i,(r,n,key) in enumerate(zip(rows0,names,keys),1):z.write(source(r[0]),(f'{i:02d}/' if keys.count(key)>1 else '')+n)
     length=tmp.tell();tmp.seek(0);self.send_response(200);self.send_header('Content-Type','application/zip');self.send_header('Content-Length',str(length));self.send_header('Content-Disposition','attachment; filename="Sound Library.zip"');self.end_headers()
     if self.command!='HEAD':shutil.copyfileobj(tmp,self.wfile)
    return
   except (BrokenPipeError,ConnectionResetError):return
   except Exception as e:print('bundle error:',repr(e),flush=True);return self.send_error(503)
  if path=='/api/recent':
   with db() as c: recent=[json.loads(s) for (s,) in c.execute('select data from lists order by rowid desc limit 30')]
   return self.sendb([dict(id=v['id'],query=v['query'],count=len(v['items'])) for v in recent])
  if path=='/health':return self.sendb({'windows':len(rows),'ready':True})
  if path=='/' or re.fullmatch('/s/[0-9a-f]{32}',path):return self.sendb((APP/'index.html').read_bytes(),'text/html; charset=utf-8')
  match=re.fullmatch('/api/(list|original|preview|wave)/([0-9a-f]{32})',path)
  if not match:return self.send_error(404)
  op,k=match.groups()
  try:
   with db() as c:
    if op=='list':
     obj=c.execute('select data from lists where id=?',(k,)).fetchone();return self.sendb(json.loads(obj[0])) if obj else self.send_error(404)
    row=c.execute('select rel,pos,n,sr from clips where id=?',(k,)).fetchone()
   if not row:return self.send_error(404)
   rel,pos,n,sr=row;name=Path(rel).name;t='application/octet-stream'
   if op=='original':p=source(rel)
   if op in ('preview','wave'):
    mp=STORE/(k+'.mp3');t='audio/mpeg'
    with cliplock:
     if not mp.exists():
      p=source(rel);tmp=mp.with_suffix('.part');sp.run([cfg['ffmpeg'],'-nostdin','-loglevel','error','-y','-ss',str(max(0,pos/sr-0.5)),'-i',str(p),'-t',str((n+min(pos,sr//2))/sr),'-vn','-ac','2','-ar','44100','-b:a','160k','-f','mp3',str(tmp)],check=True,timeout=40);os.replace(tmp,mp)
     if op=='wave':
      peaks=STORE/(k+'.peaks.json')
      if not peaks.exists():
       raw=sp.check_output([cfg['ffmpeg'],'-nostdin','-v','error','-i',str(mp),'-vn','-ar','12000','-ac','2','-f','f32le','-'],timeout=20);a=np.abs(np.frombuffer(raw,'<f4').reshape(-1,2)).max(axis=1);a=np.pad(a,(0,(-len(a))%160));vals=a.reshape(160,-1).max(axis=1);vals=np.sqrt(vals/max(1e-8,float(vals.max())));peaks.write_text(json.dumps(vals.round(3).tolist()))
      return self.sendb(peaks.read_bytes())
    p=mp
   with p.open('rb') as f:
    size=os.fstat(f.fileno()).st_size;start,end=0,size-1;r=self.headers.get('Range');
    if r:
     mm=re.fullmatch(r'bytes=(\d*)-(\d*)',r)
     if not mm or not any(mm.groups()):return self.send_error(416)
     a,b=mm.groups();start=int(a) if a else max(0,size-int(b));end=min(size-1,int(b)) if a and b else size-1
     if not 0<=start<=end<size:return self.send_error(416)
    self.send_response(206 if r else 200);self.send_header('Content-Type',t);self.send_header('Accept-Ranges','bytes');self.send_header('Content-Length',str(end-start+1));
    if r:self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
    if op=='original':self.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+quote(name,safe=''))
    self.end_headers();
    if self.command=='HEAD':return
    f.seek(start);remaining=end-start+1
    while remaining:
     chunk=f.read(min(262144,remaining));
     if not chunk:break
     self.wfile.write(chunk);remaining-=len(chunk)
  except (BrokenPipeError,ConnectionResetError):pass
  except Exception as e:print('media error:',repr(e),flush=True);self.sendb({'error':'素材暂不可读，请检查群晖连接'},status=503)
if __name__=='__main__':
 if cfg.get('guest_host'):
  try:
   import guest_web
   guest_web.start(H,search,APP,STORE)
  except Exception as e:print('guest listener unavailable:',type(e).__name__,flush=True)
 a=ThreadingHTTPServer(('127.0.0.1',PORT),H)
 if IP!='127.0.0.1':
  b=ThreadingHTTPServer((IP,PORT),H);threading.Thread(target=a.serve_forever,daemon=True).start();print('ready',IP,PORT,flush=True);b.serve_forever()
 else:
  print('ready',IP,PORT,flush=True);a.serve_forever()
