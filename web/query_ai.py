import json, os, tempfile, urllib.request, urllib.error
from pathlib import Path
from threading import Lock, BoundedSemaphore
ROOT=Path.home()/'.config/sound-library'
DEFAULT='你是影视音效检索助手。把用户描述转换为麦克风能录到的声音。明确的动作给一个简短描述，不臆造地面、鞋子或距离。已经清楚的描述保留。抽象情绪可给两至三个不同声音方向。中英文意思一致；不要杜撰文件名或声称听过。'
lock=Lock(); slots=BoundedSemaphore(1)
def settings():
 p=ROOT/'prompt.txt';return dict(configured=(ROOT/'deepseek.key').is_file(),prompt=p.read_text() if p.exists() else DEFAULT,defaultPrompt=DEFAULT)
def put(name,text):
 ROOT.mkdir(parents=True,mode=0o700,exist_ok=True)
 with tempfile.NamedTemporaryFile(mode='w',dir=ROOT,delete=False) as f:f.write(text);tmp=f.name
 os.replace(tmp,ROOT/name)
def save(d):
 k=d.get('key','');p=d.get('prompt');
 if not isinstance(k,str) or len(k)>1024 or any(not 33<=ord(c)<=126 for c in k) or not isinstance(p,str) or not 0<len(p.strip())<=4000:raise ValueError('请检查 Key 和提示词（最多 4000 字）。')
 with lock:
  if k:put('deepseek.key',k)
  put('prompt.txt',p.strip());return settings()
def improve(d):
 q=d.get('query');
 if not isinstance(q,str) or not 0<len(q.strip())<=500:raise ValueError('请输入不超过 500 字的描述。')
 cfg=settings()
 if not cfg['configured']:raise ValueError('请先在右上角设置 DeepSeek API Key。')
 if not slots.acquire(False):raise ValueError('正在优化另一条描述，请稍候。')
 try:
  body=dict(model='deepseek-flash',thinking={'type':'disabled'},max_tokens=600,response_format={'type':'json_object'},messages=[dict(role='system',content=cfg['prompt']+'\n仅输出 JSON 对象，格式 {"items":[{"zh":"中文描述","en":"English sound description"}]}，1 至 3 项。'),dict(role='user',content=q)])
  req=urllib.request.Request('https://api.deepseek.com/chat/completions',json.dumps(body).encode(),{'Content-Type':'application/json','Authorization':'Bearer '+(ROOT/'deepseek.key').read_text().strip()})
  try:
   with urllib.request.urlopen(req,timeout=25) as r:items=json.loads(json.load(r)['choices'][0]['message']['content'])['items']
   if not isinstance(items,list) or not 1<=len(items)<=3 or not all(isinstance(i,dict) and all(isinstance(i.get(k),str) and 0<len(i[k].strip())<=500 for k in ('zh','en')) for i in items):raise RuntimeError()
   return {'items':[{k:i[k] for k in ('zh','en')} for i in items]}
  except urllib.error.HTTPError as e:raise ValueError({401:'Key 未通过鉴权，请检查设置。',402:'DeepSeek 账户余额不足。',429:'DeepSeek 请求受限，请稍后再试。'}.get(e.code,'DeepSeek 暂时无法处理请求。')) from None
 finally:slots.release()
