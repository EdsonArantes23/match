"""Persistent Chelsea-only outbox. No external source enrichment."""
import asyncio, hashlib, html, io, json, logging, os, re, time, unicodedata, zipfile
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit
from bs4 import BeautifulSoup
from telegram import InputMediaPhoto
from telegram.error import BadRequest, RetryAfter, NetworkError

def utc(): return datetime.now(timezone.utc).isoformat(timespec='milliseconds')
def norm(s): return ' '.join(''.join(c for c in unicodedata.normalize('NFKD',str(s)) if not unicodedata.combining(c)).casefold().split())
def minute_value(s):
    m=re.fullmatch(r"(\d{1,3})(?:['’])?(?:\+(\d{1,2}))?['’]",str(s).strip())
    return int(m[1])+int(m[2] or 0) if m else None

def cancellation(title,text):
    return bool(re.search(r'goal\s+(?:ruled out|disallowed|overturned|cancelled|canceled)|(?:equaliser|equalizer|goal).{0,60}(?:cancelled|canceled) out by var|var decision:\s*no goal',title+' '+text,re.I))

def media_allowed(): return os.getenv('CHELSEA_MEDIA_AUTHORIZED')=='1'
def image_url(v):
    if isinstance(v,dict): v=v.get('file',{}).get('url') or v.get('url')
    if not isinstance(v,str): return ''
    if v.startswith('//'): v='https:'+v
    p=urlsplit(v)
    if p.scheme not in ('http','https') or p.username or p.password or p.netloc.lower() not in ('lively-images.stadion.io','img.chelseafc.com','www.chelseafc.com','res.cloudinary.com'): return ''
    if p.netloc.lower()=='res.cloudinary.com' and not p.path.startswith('/chelsea/'): return ''
    return urlunsplit(('https',p.netloc,p.path,p.query,''))

def media_map(rows,events):
    """Use structured image, or unambiguous same-minute editorial goal artwork; otherwise headshot."""
    if not media_allowed(): return {}
    byid={str(x['id']):x for x in rows}; result={}
    for k,m,t,b in events:
        if not t.startswith('⚽') or 'GOAL' not in t: continue
        x=byid.get(k,{})
        direct=image_url(x.get('imageUrl')); scorer=norm(x.get('goalScorerName') or '')
        if not scorer:
            a=re.search(r'Goalscorer:\s*(?:\d+\s+)?([^\n]+)',b); scorer=norm(a[1]) if a else ''
        surname=scorer.split()[-1] if scorer else ''; mv=minute_value(m)
        candidates=set()
        for y in rows:
            if y.get('icon') or not surname or mv is None or minute_value(y.get('matchTime'))!=mv: continue
            title=y.get('title') or ''; text=BeautifulSoup(y.get('content') or '','html.parser').get_text(' ',strip=True); combined=norm(title+' '+text)
            if cancellation(title,text) or not re.search(r'\b'+re.escape(surname)+r'\b',combined) or not re.search(r'\b(goal|scores|scored|equaliser|equalizer|lead|finish|finishes)\b',combined): continue
            # If a score is supplied, it must agree with the structured goal.
            scores=re.findall(r'\b(\d+)\s*[-–:]\s*(\d+)\b',combined)
            if scores and (str(x.get('homeScore')),str(x.get('awayScore'))) not in scores: continue
            u=image_url(y.get('imageUrl'))
            if u: candidates.add(u)
        url=direct or (next(iter(candidates)) if len(candidates)==1 else '') or image_url(x.get('goalScorerHeadshot'))
        if url: result[k]=url
    return result

def format_html(text):
    lines=text.splitlines(); out=[]
    for i,line in enumerate(lines):
        v=html.escape(line,quote=False)
        if i==0 or re.match(r'^(?:Goalscorer:|Assist:|Own goal:|🟢 ON:|🔴 OFF:|[^:]+ \d+–\d+ [^:]+$)',line): v='<b>'+v+'</b>'
        out.append(v)
    return '\n'.join(out)

def clip(s,n): return s.encode('utf-16-le')[:n*2].decode('utf-16-le','ignore')

def priority(title):
    if 'FULL-TIME' in title: return 3
    if title.startswith(('⚽','❌ GOAL','🟥')) or 'VAR' in title: return 0
    if any(x in title for x in ('FULL-TIME','HALF-TIME','LINEUP','KICK-OFF','SECOND HALF')): return 1
    return 2

class OfficialDelivery:
    def __init__(self,live):
        self.live=live; self.e=live.e; self.wake=asyncio.Event()
        self.e.db.executescript('''CREATE TABLE IF NOT EXISTS official_matches(mid TEXT PRIMARY KEY,post_at REAL,closed INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS official_queue(mid TEXT,event TEXT,topic INTEGER,body TEXT,media TEXT,revision TEXT,priority INTEGER,state TEXT,msg_id INTEGER,kind TEXT,sent_revision TEXT,observed TEXT,sent_at TEXT,PRIMARY KEY(mid,event,topic));
        CREATE TABLE IF NOT EXISTS official_journal(id INTEGER PRIMARY KEY AUTOINCREMENT,utc TEXT,kind TEXT,mid TEXT,detail TEXT);'''); self.e.db.commit()
        self.e.run("UPDATE official_queue SET state=CASE WHEN msg_id IS NULL THEN 'uncertain' ELSE 'pending' END WHERE state='sending'")
        # Do not replay completed matches from previous version after deployment.
        self.e.run("INSERT OR IGNORE INTO official_matches(mid,post_at,closed) SELECT match_id,?,1 FROM live_sent WHERE source='Chelsea Official' AND event_id='final'",(time.time(),))
    def log(self,kind,mid,detail):
        self.e.run('INSERT INTO official_journal(utc,kind,mid,detail) VALUES(?,?,?,?)',(utc(),kind,mid,str(detail)[:1000])); logging.info('Chelsea %s %s %s',kind,mid,str(detail)[:180])
    def known(self,mid): return bool(self.e.db.execute('SELECT 1 FROM official_matches WHERE mid=?',(mid,)).fetchone() or self.e.db.execute("SELECT 1 FROM live_sent WHERE match_id=? AND source='Chelsea Official'",(mid,)).fetchone())
    def closed(self,mid):
        r=self.e.db.execute('SELECT post_at,closed FROM official_matches WHERE mid=?',(mid,)).fetchone()
        if r and r[0] and time.time()-r[0]>=1800 and not r[1]:
            self.e.run('UPDATE official_matches SET closed=1 WHERE mid=?',(mid,)); self.log('CLOSED',mid,'30 min after final')
            return True
        return bool(r and r[1])
    def has_open(self):
        now=time.time()
        return any(x.get('ts') and -21600<x['ts']-now<7200 and self.known(x['id']) and not self.closed(x['id']) for x in self.live.rows())
    def status(self): return 'Очередь: '+str(dict(self.e.db.execute('SELECT state,count(*) FROM official_queue GROUP BY state')))+'\nМедиа: '+('разрешены' if media_allowed() else 'выключены (CHELSEA_MEDIA_AUTHORIZED)')
    def half_stats(self,snap):
        st=snap.get('stats') or {}; stats=[]
        if st.get('possession'):
            q=st['possession']; a,b=q.get('homePercentage'),q.get('awayPercentage')
            if a is not None and b is not None: stats.append(f'Possession: {a}% – {b}%')
        def walk(v):
            if isinstance(v,dict):
                if all(k in v for k in ('title','home','away')) and v['home'] is not None and v['away'] is not None: stats.append(f"{v['title']}: {v['home']} – {v['away']}")
                for z in v.values(): walk(z)
            elif isinstance(v,list):
                for z in v: walk(z)
        walk(st); return '\n'.join(dict.fromkeys(stats))
    def ingest(self,x,events,media,post,render,allowed):
        mid=x['id']; topic=int(self.live.get('thread')); now=time.time()
        if self.closed(mid): return
        known=self.known(mid); r=self.e.db.execute('SELECT post_at FROM official_matches WHERE mid=?',(mid,)).fetchone(); was_post=bool(r and r[0])
        if post and not known:
            self.e.run('INSERT OR IGNORE INTO official_matches VALUES(?,?,1)',(mid,now)); self.log('SKIP_ARCHIVE',mid,'already finished at first observation'); return
        self.e.run('INSERT OR IGNORE INTO official_matches(mid) VALUES(?)',(mid,))
        if post: self.e.run('UPDATE official_matches SET post_at=COALESCE(post_at,?) WHERE mid=?',(now,mid))
        if was_post and not post: self.log('STALE_STATE',mid,'post -> live ignored'); return
        for ev in events:
            k,m,t,b=ev
            if not allowed(ev,self.live.get('detail','full')): continue
            text=render(ev,'Chelsea Official',x['home']+' vs '+x['away']);
            if not text: continue
            text=clip(text,3900); image=media.get(k,''); key=(mid,k,topic)
            old=self.e.db.execute('SELECT revision,state,msg_id,kind,media,body FROM official_queue WHERE mid=? AND event=? AND topic=?',key).fetchone()
            if was_post and not old and k!='final': continue
            # After final, only update known messages/final, no fresh VAR or normal events.
            if was_post and old and t.startswith(('❌','📺')) and not old[5].split('\n',1)[0].startswith(m+' — '+t):
                # A late cancellation must not contradict a final score; log for review.
                self.log('POST_REVIEW',mid,k+' '+t); continue
            if old and old[4] and not image and not t.startswith('❌') and media_allowed(): image=old[4]
            rev=hashlib.sha256((text+'\nMEDIA:'+image).encode()).hexdigest()
            if old:
                if old[0]==rev: continue
                state=old[1] if old[1] in ('sending','uncertain') else 'pending'
                self.e.run('UPDATE official_queue SET body=?,media=?,revision=?,priority=?,state=?,observed=? WHERE mid=? AND event=? AND topic=?',(text,image,rev,priority(t),state,utc(),*key)); self.log('UPDATED',mid,k)
            else:
                legacy=self.e.db.execute('SELECT message_id FROM live_message_ids WHERE match_id=? AND event_id=?',(mid,k)).fetchone()
                sent=self.e.db.execute("SELECT revision FROM live_sent WHERE match_id=? AND source='Chelsea Official' AND event_id=?",(mid,k)).fetchone()
                if sent and not legacy: continue
                self.e.run('INSERT INTO official_queue VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(mid,k,topic,text,image,rev,priority(t),'pending',legacy[0] if legacy else None,'text' if legacy else '',None,utc(),None)); self.log('OBSERVED',mid,k)
        self.wake.set()
    async def deliver(self,bot):
        if self.live.get('enabled')!='1' or not self.live.get('thread'): return False
        async with self.live.send_lock:
            await asyncio.sleep(max(0,self.live.next_send-time.monotonic()))
            if self.live.get('enabled')!='1': return False
            r=self.e.db.execute("SELECT mid,event,topic,body,media,revision,msg_id,kind FROM official_queue WHERE state='pending' AND topic=? ORDER BY priority,rowid LIMIT 1",(int(self.live.get('thread')),)).fetchone()
            if not r: return False
            mid,k,topic,body,image,rev,msg_id,kind=r; key=(mid,k,topic)
            self.e.run("UPDATE official_queue SET state='sending' WHERE mid=? AND event=? AND topic=?",key)
            image=image if media_allowed() else ''; caption=format_html(clip(body,1000)); text=format_html(body)
            try:
                if msg_id:
                    if image:
                        try:
                            await bot.edit_message_media(chat_id=self.e.chat,message_id=msg_id,media=InputMediaPhoto(media=image,caption=caption,parse_mode='HTML')); kind='photo'
                        except BadRequest as exc:
                            if 'message is not modified' in str(exc).lower(): kind='photo'
                            else: self.log('MEDIA_EDIT_FAILED',mid,k); image=''
                    if not image:
                        try:
                            if kind=='photo': await bot.edit_message_caption(chat_id=self.e.chat,message_id=msg_id,caption=caption,parse_mode='HTML')
                            else: await bot.edit_message_text(chat_id=self.e.chat,message_id=msg_id,text=text,parse_mode='HTML',disable_web_page_preview=True)
                        except BadRequest as exc:
                            if 'message is not modified' not in str(exc).lower(): raise
                else:
                    # Never wait for the media fetch before announcing a goal.
                    msg=await bot.send_message(chat_id=self.e.chat,message_thread_id=topic,text=text,parse_mode='HTML',disable_web_page_preview=True); kind='text'; msg_id=msg.message_id
                    if image:
                        self.e.run("UPDATE official_queue SET msg_id=?,kind='text',sent_at=?,state='pending',priority=CASE WHEN revision=? THEN 4 ELSE priority END WHERE mid=? AND event=? AND topic=?",(msg_id,utc(),rev,*key))
                        self.log('SENT_TEXT',mid,f'{k} telegram={msg_id}; media edit queued'); self.live.next_send=time.monotonic()+3.5; return True
                self.e.run("UPDATE official_queue SET msg_id=?,kind=?,sent_revision=?,sent_at=?,state=CASE WHEN revision=? THEN 'sent' ELSE 'pending' END WHERE mid=? AND event=? AND topic=?",(msg_id,kind,rev,utc(),rev,*key)); self.log('DELIVERED',mid,f'{k} telegram={msg_id} {kind}')
            except RetryAfter as exc:
                self.e.run("UPDATE official_queue SET state='pending' WHERE mid=? AND event=? AND topic=?",key)
                wait=exc.retry_after.total_seconds() if hasattr(exc.retry_after,'total_seconds') else float(exc.retry_after); self.live.next_send=time.monotonic()+wait+1; self.log('FLOOD_WAIT',mid,wait); return True
            except asyncio.CancelledError: raise
            except Exception as exc:
                self.e.run('UPDATE official_queue SET state=? WHERE mid=? AND event=? AND topic=?',('pending' if msg_id and isinstance(exc,NetworkError) else 'uncertain',*key)); self.log('DELIVERY_ERROR',mid,k+' '+type(exc).__name__); self.live.next_send=time.monotonic()+10; return True
            self.live.next_send=time.monotonic()+3.5; return True
    async def sender(self,bot):
        while True:
            if not await self.deliver(bot):
                try: await asyncio.wait_for(self.wake.wait(),timeout=2)
                except asyncio.TimeoutError: pass
                self.wake.clear()
    def export(self):
        data=io.BytesIO()
        with zipfile.ZipFile(data,'w',zipfile.ZIP_DEFLATED) as z:
            for table in ('official_matches','official_queue','official_journal'):
                cur=self.e.db.execute('SELECT * FROM '+table); cols=[x[0] for x in cur.description]
                z.writestr(table+'.jsonl','\n'.join(json.dumps(dict(zip(cols,r)),ensure_ascii=False) for r in cur))
            z.writestr('report.txt',self.status()+'\nUTC '+utc()+'\nObserved = local detection time; uncertain = delivery not confirmed.')
        data.seek(0); return data
