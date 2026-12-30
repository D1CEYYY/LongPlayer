"""Раздача файлов на телефон по локальной сети (только чтение, секретный адрес)."""
import hashlib
import json
import mimetypes
import os
import re
import secrets
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

mimetypes.add_type("video/x-matroska", ".mkv")

PAGE = r"""<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>LongPlayer</title>
<style>*{box-sizing:border-box}body{margin:0 auto;max-width:720px;padding:0 14px 110px;background:#121214;color:#f5f5f7;font:16px system-ui}
header{position:sticky;top:0;z-index:2;background:#121214;padding:12px 0}
.tabs{display:flex;background:#1c1c1e;border-radius:12px;padding:4px}.tabs button{background:none;padding:11px 6px;color:#a1a1a8}
button,.b{flex:1;display:flex;align-items:center;justify-content:center;text-align:center;background:#2c2c2e;color:#f5f5f7;border:0;border-radius:10px;padding:12px 8px;font:inherit;
font-size:15px;text-decoration:none}.tabs .on,.p{background:#0a78ea;color:#fff;font-weight:600}
.f{background:#1c1c1e;border-radius:14px;padding:12px;margin-bottom:12px}.sel{outline:2px solid #ffd60a}
img,video{width:100%;border-radius:8px;display:block;background:#0b0c0f}
.top{display:grid;grid-template-columns:136px 1fr;gap:12px;align-items:center;margin-bottom:12px}.top video,.top .err{grid-column:1/-1}
.t{position:relative;aspect-ratio:16/9;border-radius:8px;overflow:hidden;background:#0b0c0f;padding:0}.t img{height:100%;object-fit:cover}
.t:after{content:'▶';position:absolute;inset:0;margin:auto;width:38px;height:38px;line-height:38px;text-align:center;font-size:15px;
background:#000b;border-radius:50%}.n{margin:0 0 4px;overflow-wrap:anywhere;font-weight:600;display:-webkit-box;-webkit-line-clamp:3;
-webkit-box-orient:vertical;overflow:hidden}.f>.n{margin-top:12px}.h{color:#a1a1a8;font-size:14px;margin:0 0 12px}.top .h{margin:0}
.empty{text-align:center;padding:48px 16px;color:#a1a1a8}.r{display:flex;gap:8px}
input[type=search],input[type=url],select{width:100%;min-width:0;padding:12px;margin-bottom:10px;border-radius:10px;border:1px solid #3a3a3c;
background:#1c1c1e;color:#f5f5f7;font:inherit}#bar{position:fixed;left:0;right:0;bottom:0;padding:12px 14px calc(12px + env(safe-area-inset-bottom));
background:#1c1c1e;display:none;gap:8px}#get{flex:2}:focus-visible{outline:2px solid #0a84ff}
.tabs button{font-size:14px;flex:auto;white-space:nowrap}input[type=range]{width:100%;height:32px;margin:0;accent-color:#0a78ea}
.r+.r,.r+.h,.f>.b,#rbox>*{margin-top:10px}.f>.b{width:100%}.big{font-size:18px;font-weight:600;min-height:56px}.tm{display:flex;justify-content:space-between;color:#a1a1a8;
font-size:14px;margin-bottom:12px;font-variant-numeric:tabular-nums}.vol{align-items:center}.vol button{flex:0 0 112px}
.d{border-top:1px solid #2c2c2e;padding-top:10px;margin-top:10px}.d .n{font-size:15px}.d .h{margin:0}
progress{width:100%;height:6px;accent-color:#0a78ea}#db{flex:0 0 40%;margin-bottom:10px}#dm{margin:0}
.f,.tabs{border:1px solid #2c2c2e}.f{border-radius:18px}.tabs,.tabs button,button,.b{border-radius:999px}.big{border-radius:18px}
.glass body{background:radial-gradient(90vw 60vh at 0 0,#0a5bd066,#0000),radial-gradient(90vw 60vh at 100% 35%,#8a3fd055,#0000),radial-gradient(90vw 60vh at 30% 100%,#d0407a40,#0000),#121214 fixed;background-attachment:fixed}
.glass header{background:none}.glass .f,.glass .tabs,.glass #bar{background:#ffffff14;border-color:#ffffff24;-webkit-backdrop-filter:blur(22px) saturate(1.6);backdrop-filter:blur(22px) saturate(1.6)}
.glass .tabs,.glass #bar{background:#1c1c24b8}.glass button:not(.p):not(.on),.glass .b:not(.p){background:#ffffff1f}.glass .tabs button:not(.on){background:none}
.glass input[type=search],.glass input[type=url],.glass select{background:#00000047;border-color:#ffffff24}.glass select option{background:#1c1c1e}.glass .h,.glass .empty{color:#b4b4bc}
[hidden]{display:none!important}</style>
<header><div class="tabs"><button id="t1">Снимки и клипы</button><button id="t2">Видео на ПК</button><button id="t3">Пульт</button></div></header>
<section id="s1"><form class="f" id="df"><p class="n">Скачать по ссылке</p><input id="du" type="url" required placeholder="Ссылка YouTube, Instagram или X" aria-label="Ссылка на видео">
<div class="r"><select id="dq" aria-label="Качество"><option value="best">Лучшее качество</option><option value="1080">До 1080p</option><option value="720">До 720p</option>
<option value="audio">Только звук</option></select><button class="p" id="db">Скачать</button></div><p class="h" id="dm" role="status">Видео скачает ПК, а потом оно появится здесь.</p><div id="dl"></div></form><p class="empty" id="none">Пока пусто.<br>Сделай в плеере скриншот, GIF или запись, и они сразу появятся здесь.</p><div id="l"></div></section>
<section id="s2" hidden><input id="q" type="search" placeholder="Найти видео" aria-label="Найти видео"><div class="r">
<select id="d" aria-label="Папка"></select><select id="o" aria-label="Порядок"><option value="new">Сначала новые</option>
<option value="name">По названию</option><option value="big">Сначала большие</option></select></div>
<p class="h" id="c"></p><div id="v"></div><button id="more" hidden>Показать ещё</button></section>
<section id="s3" hidden><p class="empty" id="rn">Связываюсь с ПК…</p><div id="ro" hidden>
<div class="f"><p class="n" id="rt"></p><input id="rs" type="range" min="0" max="1" value="0" aria-label="Место в видео">
<div class="tm"><span id="rp"></span><span id="rd"></span></div>
<div class="r"><button class="big" data-c="skip/-10">−10 с</button><button class="big p" id="rpl" data-c="toggle"></button><button class="big" data-c="skip/10">+10 с</button></div>
<div class="r"><button data-c="step/-1">Кадр назад</button><button data-c="step/1">Кадр вперёд</button></div>
<div class="r vol"><button id="rm" data-c="mute"></button><input id="rv" type="range" min="0" max="100" aria-label="Громкость на ПК"></div>
<div class="r"><button id="rf" data-c="full"></button><button data-c="shot">Скриншот</button></div><p class="h" id="rmsg" role="status" hidden></p></div>
<div class="f"><p class="n">Смотреть на телефоне</p><p class="h" id="rw"></p><button class="b p" id="rgo">Продолжить на телефоне</button>
<div id="rbox"></div><button class="b" id="rback" hidden>Вернуть на ПК с этого места</button></div></div></section>
<div id="bar"><button class="p" id="get"></button><button id="clr">Сбросить</button></div>
<script>
const base=location.pathname.replace(/\/$/,''),$=i=>document.getElementById(i),seen=new Set(),sel=new Map();
const el=(t,c,x)=>{const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e};
const link=(u,n)=>{const a=el('a','b p','Скачать');a.href=u+'?dl=1';a.download=n;return a};
let lib=[],shown=0;
function video(u,auto){const v=el('video');v.controls=v.playsInline=true;v.preload='metadata';v.autoplay=auto;
 v.onerror=()=>v.replaceWith(el('p','h err','Браузер телефона не умеет показывать этот формат. Скачай файл и открой его, например, в VLC, или включи на ПК.'));v.src=u;return v}
async function tick(){try{await downs()}catch(e){}try{
 for(const f of await (await fetch(base+'/list',{cache:'no-store'})).json()){
  if(seen.has(f.id))continue;seen.add(f.id);$('none').hidden=true;const u=base+'/f/'+f.id,d=el('div','f');
  if(f.type.startsWith('image/')){const i=new Image();i.src=u;d.append(i)}else d.append(video(u,false));
  d.append(el('p','n',f.name),el('p','h',f.size),link(u,f.name));$('l').prepend(d)}
}catch(e){}setTimeout(tick,2000)}
async function downs(){const a=await (await fetch(base+'/dl',{cache:'no-store'})).json(),out=[];
 for(const x of a){const d=el('div','d');d.append(el('p','n',x.title),el('p','h',x.status));
  if(x.state==='run'){const p=el('progress');p.max=100;if(x.percent)p.value=x.percent;d.append(p)}out.push(d)}$('dl').replaceChildren(...out)}
$('df').onsubmit=async e=>{e.preventDefault();$('db').disabled=true;let t='Нет связи с ПК.';
 try{const a=await fetch(base+'/dl',{method:'POST',body:JSON.stringify({url:$('du').value,quality:$('dq').value})});t=await a.text();if(a.ok)$('du').value='';else if(a.status!==400)t='Не получилось. Обнови страницу.'}catch(e){}
 $('dm').textContent=t;$('db').disabled=false};
function bar(){$('bar').style.display=sel.size?'flex':'none';$('get').textContent='Скачать выбранные ('+sel.size+')'}
function card(f){const u=base+'/v/'+f.id,d=el('div','f'+(sel.has(f.id)?' sel':'')),t=el('div','t'),i=new Image();
 i.loading='lazy';i.src=base+'/t/'+f.id;i.alt='';i.onerror=()=>i.remove();t.append(i);t.onclick=()=>t.replaceWith(video(u,true));
 const r=el('div','r'),p=el('button','',sel.has(f.id)?'✓ Выбрано':'Выбрать'),pc=el('button','','Включить на ПК'),top=el('div','top'),w=el('div');
 p.onclick=()=>{sel.has(f.id)?sel.delete(f.id):sel.set(f.id,f);const on=sel.has(f.id);d.classList.toggle('sel',on);p.textContent=on?'✓ Выбрано':'Выбрать';bar()};
 pc.onclick=async()=>{let ok=false;try{ok=(await fetch(base+'/play/'+f.id,{method:'POST'})).ok}catch(e){}
  pc.textContent=ok?'Открыто на ПК':'Не получилось';setTimeout(()=>pc.textContent='Включить на ПК',2000)};
 w.append(el('p','n',f.name),el('p','h',f.size+' · '+f.dir));top.append(t,w);r.append(p,pc,link(u,f.name));d.append(top,r);return d}
function found(){const q=$('q').value.trim().toLowerCase(),dir=$('d').value;
 const a=lib.filter(f=>(!dir||f.dir===dir)&&f.name.toLowerCase().includes(q));
 const by={new:(x,y)=>y.time-x.time,name:(x,y)=>x.name.localeCompare(y.name,'ru',{numeric:true}),big:(x,y)=>y.bytes-x.bytes};
 return a.sort(by[$('o').value])}
function draw(add){const a=found();if(!add){$('v').replaceChildren();shown=0}
 for(const f of a.slice(shown,shown+40))$('v').append(card(f));shown=Math.min(a.length,shown+40);
 $('more').hidden=shown>=a.length;$('c').textContent=lib.length?'Найдено: '+a.length:'Видео пока нет. На компьютере нажми «Телефон» → «Добавить папку».'}
async function load(){$('c').textContent='Загружаю список…';try{lib=await (await fetch(base+'/lib',{cache:'no-store'})).json()}
 catch(e){$('c').textContent='Нет связи с ПК';return}
 const old=$('d').value,all=el('option','','Все папки');all.value='';$('d').replaceChildren(all);
 for(const n of [...new Set(lib.map(f=>f.dir))].sort()){const o=el('option','',n);o.value=n;$('d').append(o)}
 $('d').value=old;if($('d').selectedIndex<0)$('d').value='';draw()}
// пульт: опрашивает ПК, только пока открыт
let st=null,cur=0,poll=0,hold=0,mine=null;
const tm=ms=>{const s=Math.max(0,Math.floor(ms/1000)),z=x=>String(x).padStart(2,'0');return Math.floor(s/3600)+':'+z(Math.floor(s/60)%60)+':'+z(s%60)};
function say(t){$('rmsg').textContent=t;$('rmsg').hidden=!t;clearTimeout(say.t);if(t)say.t=setTimeout(()=>say(''),4000)}
function lost(t){$('ro').hidden=!(mine&&mine.v.isConnected);$('rn').hidden=false;$('rn').textContent=t}
async function state(){clearTimeout(poll);if(cur!==3||document.hidden)return;const no=++state.n;let x;
 try{const a=await fetch(base+'/state',{cache:'no-store'});if(!a.ok)throw 0;x=await a.json()}catch(e){x=undefined}
 if(no!==state.n)return;poll=setTimeout(state,1000);
 if(x===undefined)return lost('Нет связи с ПК. Если телефон отключали в плеере, открой новую ссылку по коду.');
 if(!x.title){st=null;return lost('На ПК сейчас не открыто видео. Выбери его во вкладке «Видео на ПК».')}
 st=x;$('ro').hidden=false;$('rn').hidden=true;$('rt').textContent=x.title;$('rd').textContent=tm(x.duration);$('rs').max=Math.max(1,x.duration);
 if(Date.now()>hold){$('rs').value=x.position;$('rp').textContent=tm(x.position);$('rv').value=x.volume}
 $('rpl').textContent=x.playing?'Пауза':'Смотреть';$('rm').textContent=x.muted?'Включить звук':'Без звука';
 $('rf').textContent=x.fullscreen?'Выйти из полного экрана':'На весь экран';
 $('rgo').hidden=!x.url;$('rw').textContent=x.url?'Видео откроется здесь с того же места, а на ПК встанет на паузу.':
 'Это видео не открыто для телефона. На ПК нажми «Телефон», затем «Передать открытое видео» или добавь его папку.';
 $('rback').hidden=!(mine&&mine.v.isConnected&&mine.id===x.id)}
state.n=0;
async function cmd(c){let ok=false,code=0;try{const a=await fetch(base+'/cmd/'+c,{method:'POST'});ok=a.ok;code=a.status}catch(e){}
 if(!ok)say(code===409?'На ПК уже другое видео или оно закрыто':'Не получилось, проверь связь с ПК');setTimeout(state,300);return ok}
for(const b of document.querySelectorAll('[data-c]'))b.onclick=async()=>{if(await cmd(b.dataset.c)&&b.dataset.c==='shot')say('Скриншот появится во вкладке «Снимки и клипы»')};
$('rs').oninput=()=>{hold=Date.now()+4000;$('rp').textContent=tm($('rs').value)};
$('rs').onchange=()=>{hold=Date.now()+900;cmd('seek/'+Math.round($('rs').value))};
$('rv').oninput=()=>hold=Date.now()+4000;$('rv').onchange=()=>{hold=Date.now()+900;cmd('volume/'+$('rv').value)};
$('rgo').onclick=()=>{if(!st||!st.url)return;const at=st.position/1000,v=video(base+st.url,true);mine={id:st.id,v};
 v.addEventListener('loadedmetadata',()=>{v.currentTime=at;cmd('pause')},{once:true});$('rbox').replaceChildren(v);$('rback').hidden=false};
$('rback').onclick=async()=>{if(!mine)return;if(await cmd('resume/'+Math.round(mine.v.currentTime*1000)+'/'+mine.id)){mine.v.pause();say('На ПК включено с этого места')}};
document.onvisibilitychange=()=>state();
function tab(n){cur=n;state();if(n!==3&&mine)mine.v.pause();for(const i of [1,2,3]){$('s'+i).hidden=i!==n;$('t'+i).classList.toggle('on',i===n)}if(n===2)load()}
$('t1').onclick=()=>tab(1);$('t2').onclick=()=>tab(2);$('t3').onclick=()=>tab(3);$('more').onclick=()=>draw(true);
$('q').oninput=$('d').onchange=$('o').onchange=()=>draw();
$('clr').onclick=()=>{sel.clear();bar();draw()};
$('get').onclick=async()=>{for(const f of [...sel.values()]){const a=link(base+'/v/'+f.id,f.name);document.body.append(a);a.click();a.remove();await new Promise(r=>setTimeout(r,1500))}};
tab(1);tick();
</script></html>"""

VIDEO_EXT = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v", ".ts", ".m2ts", ".mts", ".wmv", ".flv",
             ".mpg", ".mpeg", ".3gp", ".vob"}
MAX_VIDEOS = 5000
PORTS = range(47810, 47820)
# команды пульта: имя -> границы числа, None — без числа
COMMANDS = {"toggle": None, "pause": None, "mute": None, "full": None, "shot": None, "skip": (-600, 600), "step": (-1, 1),
            "volume": (0, 100), "seek": (0, 10 ** 9), "resume": (0, 10 ** 9)}


# загрузка по ссылке: качество -> подпись
QUALITIES = {"best": "Лучшее качество", "1080": "До 1080p", "720": "До 720p", "audio": "Только звук"}


def find_links(text):
    """Ссылки из любого текста, по порядку и без повторов."""
    found = re.findall(r"(?:https?://|(?<![\w./@])(?:www\.|m\.|mobile\.)?(?:youtube\.com|youtu\.be|instagram\.com|twitter\.com|x\.com)/)[^\s<>\"']+", text or "", re.I)
    links = [f if f.lower().startswith("http") else "https://" + f for f in (f.rstrip(".,;)") for f in found)]
    return list(dict.fromkeys(links))[:30]


def known_site(url):
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    for domain, site in (("youtube.com", "youtube"), ("youtu.be", "youtube"), ("instagram.com", "instagram"), ("twitter.com", "x"), ("x.com", "x")):
        if host == domain or host.endswith("." + domain):
            return site
    return ""


def link_problem(url):
    """Почему по ссылке нечего качать, или пустая строка."""
    try:
        u = urlsplit(url)
        if u.scheme not in ("http", "https") or not u.hostname or len(url) > 2000:
            return "Это не похоже на ссылку."
    except ValueError:
        return "Это не похоже на ссылку."
    site, path = known_site(url), u.path.strip("/")
    if site == "youtube" and not (u.hostname.lower().endswith("youtu.be") and path) and "v" not in parse_qs(u.query) \
            and not re.match(r"(shorts|live|embed|clip|v)/.", path):
        return "Это ссылка на канал или плейлист. Открой само видео и скопируй его ссылку."
    if site == "instagram" and not re.search(r"(^|/)(p|reel|reels|tv|stories|share)/.", path):
        return "Это ссылка на профиль. Открой сам ролик и скопируй его ссылку."
    if site == "x" and not re.search(r"(^|/)(status(es)?/\d|i/(videos|broadcasts)/.)", path):
        return "Это не ссылка на пост. Открой сам пост с видео и скопируй его ссылку."
    return ""


def video_key(path):
    return hashlib.sha256(path.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def human_size(n):
    for unit in ("Б", "КБ", "МБ"):
        if n < 1024:
            return f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} ГБ"


class ShareServer:
    def __init__(self, ffmpeg="ffmpeg", on_play=None, on_command=None, on_download=None):
        self.ffmpeg = ffmpeg
        self.on_command = on_command  # (команда, число, путь видео, к которому она относится)
        self.now = {}  # снимок состояния плеера; окно кладёт сюда каждый раз новый словарь
        self.looked = None
        self.on_download = on_download  # (ссылка, качество)
        self.glass = True
        self.downloads = []  # что показать на телефоне; окно каждый раз кладёт новый список
        self.on_play = on_play
        self.folders = []
        self.videos = {}  # id -> путь; открыть по сети можно только то, что есть здесь
        self.scanned = 0.0
        self.scan_lock = threading.Lock()
        self.thumb_slots = threading.Semaphore(2)
        self.thumb_dir = os.path.join(tempfile.gettempdir(), "LongPlayer-thumbs")
        self.token = secrets.token_urlsafe(9)
        self.files = []
        self.lock = threading.Lock()
        self.httpd = None
        self.want_port = PORTS[0]

    def restore(self, saved):
        """Адрес и список файлов с прошлого запуска."""
        if re.fullmatch(r"[\w-]{12,64}", str(saved.get("token"))):
            self.token = saved["token"]
        if type(saved.get("port")) is int and 1024 <= saved["port"] <= 65535:
            self.want_port = saved["port"]
        with self.lock:
            self.files = [f for f in saved.get("files") or [] if isinstance(f, str)]

    @property
    def running(self):
        return self.httpd is not None

    @property
    def port(self):
        return self.httpd.server_address[1]

    def start(self, host="0.0.0.0"):
        if self.httpd:
            return
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 60

            def log_message(self, *args):
                pass

            def do_GET(self):
                try:
                    owner.handle(self)
                except (ConnectionError, TimeoutError):
                    self.close_connection = True

            do_HEAD = do_POST = do_GET

        class Server(ThreadingHTTPServer):
            allow_reuse_address = False  # в Windows иначе тот же порт могла бы занять и другая программа

        for port in dict.fromkeys((self.want_port, *PORTS, 0)):  # тот же порт, чтобы старая ссылка открывалась
            try:
                self.httpd = Server((host, port), Handler)
                break
            except OSError:
                if not port:
                    raise
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        # старая ссылка больше не должна открываться
        self.token = secrets.token_urlsafe(9)
        self.now = {}
        with self.lock:
            self.files.clear()

    def set_folders(self, folders):
        with self.scan_lock:
            self.folders = [os.path.abspath(f) for f in folders]
            self.videos = {}
            self.scanned = 0.0

    def library(self):
        """Список видео из разрешённых папок."""
        with self.scan_lock:
            if not self.scanned or time.monotonic() - self.scanned > 10:
                found = {}
                for folder in self.folders:
                    for where, dirs, names in os.walk(folder):
                        dirs[:] = [d for d in dirs if not d.startswith((".", "$"))]
                        for name in names:
                            stem, ext = os.path.splitext(name)
                            if ext.lower() in VIDEO_EXT and not stem.endswith(".part") and len(found) < MAX_VIDEOS:
                                path = os.path.join(where, name)
                                # ярлыки-ссылки не должны выводить за пределы папки
                                if not os.path.islink(path):
                                    found[video_key(path)] = path
                self.videos = found
                self.scanned = time.monotonic()
            videos, folders = dict(self.videos), list(self.folders)
        result = []
        for key, path in videos.items():
            try:
                info = os.stat(path)
            except OSError:
                continue
            root = next((f for f in folders if path.startswith(os.path.join(f, ""))), "")
            shown = os.path.relpath(os.path.dirname(path), os.path.dirname(root) or root)
            result.append({"id": key, "name": os.path.basename(path), "dir": shown.replace(os.sep, " › "), "size": human_size(info.st_size),
                           "bytes": info.st_size, "time": info.st_mtime})
        return result

    def find(self, key):
        with self.scan_lock:
            path = self.videos.get(key)
        return path if path and os.path.isfile(path) else None

    def shared_url(self, path):
        """Адрес открытого на ПК видео, если его уже разрешили телефону, иначе None. Сам доступ не даёт."""
        same = os.path.normcase(os.path.abspath(path))
        with self.lock:
            i = next((i for i, f in enumerate(self.files) if os.path.normcase(f) == same), None)
        if i is not None and os.path.isfile(path):
            return f"/f/{i}"
        with self.scan_lock:
            fresh = (same, self.scanned) == self.looked and self.scanned
        if not fresh:
            self.library()
        with self.scan_lock:
            self.looked = (same, self.scanned)
            key = next((k for k, p in self.videos.items() if os.path.normcase(p) == same), None)
        return f"/v/{key}" if key and self.find(key) else None

    def state(self):
        now = self.now
        if not now.get("path"):
            return {"title": ""}
        data = {k: now[k] for k in ("position", "duration", "playing", "volume", "muted", "fullscreen")}
        data["title"] = os.path.splitext(os.path.basename(now["path"]))[0]
        data["url"] = self.shared_url(now["path"])
        data["id"] = video_key(now["path"]) if data["url"] else None
        return data

    def command(self, args):
        """Проверяет команду пульта и передаёт её окну. Возвращает код ответа."""
        name, now = args[0] if args else "", self.now
        if name not in COMMANDS or not self.on_command:
            return 404
        limits, value = COMMANDS[name], 0
        if len(args) != 1 + (limits is not None) + (name == "resume"):
            return 400
        if limits:
            if not re.fullmatch(r"-?[0-9]{1,12}", args[1]):
                return 400
            value = min(limits[1], max(limits[0], int(args[1])))
        if not now.get("path"):
            return 409
        if name == "resume" and (args[2] != video_key(now["path"]) or not self.shared_url(now["path"])):
            return 409
        if name in ("seek", "resume"):
            value = min(value, max(0, now["duration"] - 1))
        self.on_command(name, value, now["path"])
        return 200

    def download(self, h):
        """Ссылка с телефона: качает ПК. С телефона разрешены только YouTube, Instagram и X."""
        length = h.headers.get("Content-Length", "")
        if not self.on_download or not re.fullmatch(r"[0-9]{1,4}", length):
            return 400, "Ссылка слишком длинная."
        try:
            data = json.loads(h.rfile.read(int(length)))
            links, quality = find_links(str(data["url"])), data["quality"]
        except (ValueError, KeyError, TypeError):
            return 400, "Не получилось прочитать ссылку."
        if quality not in list(QUALITIES) or len(links) != 1 or not known_site(links[0]):
            return 400, "Нужна одна ссылка на видео с YouTube, Instagram или X."
        problem = link_problem(links[0])
        if problem:
            return 400, problem
        self.on_download(links[0], quality)
        return 200, "ПК начал загрузку."

    @staticmethod
    def same_site(h):
        """Команду может прислать только сама страница плеера, а не чужой сайт, открытый на телефоне."""
        ip, port = h.connection.getsockname()[:2]
        host = h.headers.get("Host", "")
        return host in (f"{ip}:{port}", f"localhost:{port}") and h.headers.get("Origin", f"http://{host}") == f"http://{host}"

    def thumbnail(self, key, path):
        out = os.path.join(self.thumb_dir, f"{key}-{int(os.path.getmtime(path))}-800.jpg")
        with self.thumb_slots:
            if not os.path.isfile(out):
                os.makedirs(self.thumb_dir, exist_ok=True)
                for at in ("60", "3", "0"):
                    tmp = f"{out}.{threading.get_ident()}.jpg"
                    try:
                        subprocess.run([self.ffmpeg, "-loglevel", "error", "-nostdin", "-y", "-ss", at, "-i", path, "-map", "0:v:0",
                                        "-frames:v", "1", "-vf", "scale=800:-2", "-q:v", "5", tmp], timeout=20,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    except (OSError, subprocess.TimeoutExpired):
                        break
                    if os.path.isfile(tmp) and os.path.getsize(tmp):
                        os.replace(tmp, out)
                        break
        return out if os.path.isfile(out) else None

    def add(self, path):
        path = os.path.abspath(path)
        with self.lock:
            if path not in self.files:
                self.files.append(path)

    def url(self, ip):
        return f"http://{ip}:{self.port}/{self.token}"

    @staticmethod
    def reply(h, code, body, ctype):
        h.send_response(code)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        if h.command != "HEAD":
            h.wfile.write(body)

    def handle(self, h):
        path, _, query = h.path.partition("?")
        parts = path.strip("/").split("/")
        if not secrets.compare_digest(parts[0].encode(), self.token.encode()):
            return self.reply(h, 404, b"404", "text/plain")
        if h.command == "POST":
            h.close_connection = True
            if not self.same_site(h):
                return self.reply(h, 403, b"403", "text/plain")
            if parts[1:2] == ["cmd"]:
                code = self.command(parts[2:])
                return self.reply(h, code, str(code).encode(), "text/plain")
            if parts[1:] == ["dl"]:
                code, text = self.download(h)
                return self.reply(h, code, text.encode(), "text/plain; charset=utf-8")
            path = self.find(parts[2]) if len(parts) == 3 and parts[1] == "play" else None
            if path and self.on_play:
                self.on_play(path)
                return self.reply(h, 200, b"ok", "text/plain")
            return self.reply(h, 404, b"404", "text/plain")
        with self.lock:
            files = list(self.files)
        if len(parts) == 1:
            return self.reply(h, 200, (PAGE.replace("<html ", '<html class="glass" ', 1) if self.glass else PAGE).encode(), "text/html; charset=utf-8")
        if parts[1:] == ["list"]:
            data = [
                {"id": i, "name": os.path.basename(f), "size": human_size(os.path.getsize(f)),
                 "type": mimetypes.guess_type(f)[0] or "video/mp4"}
                for i, f in enumerate(files) if os.path.isfile(f)
            ]
            return self.reply(h, 200, json.dumps(data).encode(), "application/json")
        if parts[1:] == ["dl"]:
            return self.reply(h, 200, json.dumps(self.downloads).encode(), "application/json")
        if parts[1:] == ["state"]:
            return self.reply(h, 200, json.dumps(self.state()).encode(), "application/json")
        if parts[1:] == ["lib"]:
            return self.reply(h, 200, json.dumps(self.library()).encode(), "application/json")
        if len(parts) == 3 and parts[1] in ("v", "t"):
            path = self.find(parts[2])
            if path and parts[1] == "t":
                path = self.thumbnail(parts[2], path)
            if path:
                return self.send_file(h, path, "dl=1" in query)
        if len(parts) == 3 and parts[1] == "f" and re.fullmatch(r"[0-9]{1,6}", parts[2]):
            i = int(parts[2])
            if i < len(files) and os.path.isfile(files[i]):
                return self.send_file(h, files[i], "dl=1" in query)
        self.reply(h, 404, b"404", "text/plain")

    @staticmethod
    def send_file(h, path, download):
        size = os.path.getsize(path)
        start, end, code = 0, size - 1, 200
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", h.headers.get("Range", ""))
        if m and (m[1] or m[2]):
            if m[1]:
                start = int(m[1])
                end = min(int(m[2]), size - 1) if m[2] else size - 1
            else:
                start = max(0, size - int(m[2]))
            if start > end:
                h.send_response(416)
                h.send_header("Content-Range", f"bytes */{size}")
                h.send_header("Content-Length", "0")
                h.end_headers()
                return
            code = 206
        h.send_response(code)
        h.send_header("Content-Type", mimetypes.guess_type(path)[0] or "video/mp4")
        h.send_header("Accept-Ranges", "bytes")
        h.send_header("Content-Length", str(end - start + 1))
        if code == 206:
            h.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if download:
            h.send_header("Content-Disposition",
                          "attachment; filename*=UTF-8''" + quote(os.path.basename(path), safe=""))
        h.end_headers()
        if h.command == "HEAD":
            return
        left = end - start + 1
        with open(path, "rb") as f:
            f.seek(start)
            while left > 0:
                chunk = f.read(min(1 << 20, left))
                if not chunk:
                    h.close_connection = True
                    break
                h.wfile.write(chunk)
                left -= len(chunk)
