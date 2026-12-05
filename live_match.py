import reserve, espn, espn_page
from official_delivery import OfficialDelivery, media_map, minute_value, norm, format_html, cancellation
import os
import asyncio, json, hashlib, logging, re, time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from urllib.parse import urljoin
import httpx
from bs4 import BeautifulSoup
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import RetryAfter
BASE='https://www.chelseafc.com/'
CAL=BASE+'en/api/fixtures/upcoming?pageId=30EGwHPO9uwBCc75RQY6kg'
SOURCES=('Chelsea Official','FotMob','Flashscore','ESPN')
def fixtures(data):
    out=[]
    for month in data['items']:
        for x in month['items']:
            m=x['matchUp']; home=m['home']['clubName']; away=m['away']['clubName']
            if not any(n in ('Chelsea','Chelsea FC') for n in (home,away)): continue
            dt=None
            if not x.get('tbc') and not m.get('tbc'):
                try: dt=datetime.strptime(x['kickoffDate']+' '+x['kickoffTime'],'%a %d %b %Y %H:%M').replace(tzinfo=ZoneInfo('Europe/London')).timestamp()
                except (ValueError,KeyError): pass
            out.append(dict(id=x['id'],opta=x.get('optaId'),home=home,away=away,competition=x.get('competition',''),venue=x.get('venue',''),date=x.get('kickoffDate',''),clock=x.get('kickoffTime',''),ts=dt,status='Postponed' if x.get('postponed') or m.get('postponed') else x.get('status',m.get('status','')),url=urljoin(BASE,x.get('ctas',{}).get('matchCentreLink',{}).get('url',''))))
    return out

def legacy_events(d):
    out=[]
    for x in sorted(d['comments'],key=lambda x:(x.get('commentNumber') or 0,x.get('dateAdded',''))):
        icon=x.get('icon') or ''
        title=x.get('title') or icon or 'Match update'
        body=BeautifulSoup(x.get('content') or '', 'html.parser').get_text(' ',strip=True)
        minute=(x.get('matchTime') or '').replace("'+", "+")
        def player(prefix):
            name=' '.join((x.get(prefix+'Name') or '').split())
            number=x.get(prefix+'SquadNumber')
            return (f'{number}. ' if number is not None else '')+name if name else ''
        if icon=='Goal':
            scorer=player('goalScorer'); assist=player('goalAssistPlayer')
            shot=re.search(r'\. (.+?) (left footed|right footed|header) (?:shot )?(.*)',body,re.I)
            if not scorer and shot: scorer=shot[1]
            lines=[]
            if scorer: lines.append('Goalscorer: '+scorer)
            if assist: lines.append('🎯 Assist: '+assist)
            if shot: lines.append(f'{shot[1]} scores with '+({'left footed':'the left foot','right footed':'the right foot','header':'a header'}[shot[2].lower()])+' '+shot[3])
            if isinstance(x.get('homeScore'),int) and isinstance(x.get('awayScore'),int): lines.append(f"Score (home–away): {x['homeScore']}–{x['awayScore']}")
            title='⚽ GOAL'; body='\n'.join(lines)
        elif icon=='Sub':
            title='🔄 Substitution'+(' — Chelsea' if x.get('isForClient') is True else ' — Opposition' if x.get('isForClient') is False else '')
            body='🟢 ON: '+player('subOn')+'\n🔴 OFF: '+player('subOff')
        elif icon=='Corner':
            title='🚩 Corner'; m=re.search(r'Corner, (.+?)\. Conceded by (.+?)\.?$',body)
            body=f'{m[1]} win a corner. {m[2]} conceded it.' if m else ''
        elif icon in ('YellowCard','RedCard'):
            title='🟨 Yellow card' if icon=='YellowCard' else '🟥 Red card'
            m=re.match(r'(.+?) is shown the (?:yellow|red) card(.*)',body)
            body=f'{m[1]} receives a '+('yellow' if icon=='YellowCard' else 'red')+' card'+m[2] if m else ''
        elif icon in ('Save','Miss','AttemptBlocked'):
            title={'Save':'🧤 Save','Miss':'🎯 Shot off target','AttemptBlocked':'🛡 Blocked shot'}[icon]
            m=re.search(r'Attempt (?:saved|missed|blocked)\. (.+?) (left footed|right footed|header) (?:shot )?(.*)',body,re.I)
            if m:
                technique={'left footed':'left-footed shot','right footed':'right-footed shot','header':'header'}[m[2].lower()]
                body=f'{m[1]} attempts a {technique} '+m[3]
            else: body=''
        elif icon in ('Start','FirstHalfEnd','SecondHalfEnd','MatchEnd'):
            title={'Start':'Second half begins' if 'second' in body.lower() or minute.startswith('46') else 'Kick-off','FirstHalfEnd':'Half-time','SecondHalfEnd':'Second half ends','MatchEnd':'Full-time'}[icon]
            body=''
            if isinstance(x.get('homeScore'),int) and isinstance(x.get('awayScore'),int): body=f"Score (home–away): {x['homeScore']}–{x['awayScore']}"
        elif icon in ('Foul','FreeKickWon','Offside','StartDelay','EndDelay'):
            title={'Foul':'⚠️ Foul','FreeKickWon':'Free kick','Offside':'🚫 Offside','StartDelay':'Play delayed','EndDelay':'Play resumes'}[icon]
            m=re.match(r'Foul by (.+?)\.?$',body)
            if m: body=f'{m[1]} commits a foul.'
            elif icon=='FreeKickWon':
                m=re.match(r'(.+?) wins a free kick(.*)',body); body=f'Free kick awarded to {m[1]}{m[2]}' if m else ''
            elif icon=='Offside':
                m=re.match(r'Offside, (.+?)\. (.*)',body); body=f'{m[1]} caught offside. '+m[2] if m else ''
            else: body=''
        elif icon=='LineupsAnnouced' or re.match(r'^(Chelsea|Crystal Palace|Palace):',body):
            title='📋 Team news'; body=body.replace('Substitutes:', '\nSubstitutes:') if re.match(r'^(Chelsea|Crystal Palace|Palace):',body) else ''
        else: continue
        out.append((str(x['id']),minute,title,'FACTS:\n'+body))
    return out

def snapshot(html):
    p=json.loads(BeautifulSoup(html,'html.parser').select_one('[data-component=MatchCentre]')['data-props'])
    m=p['matchHeader']['componentProps']['match']; t=p['tabs'].get('matchStats',{})
    return {'match':m,'lineups':t.get('lineUps',{}).get('componentProps',{}),'stats':t.get('stats',{}).get('componentProps',{}),'endpoint':urljoin(BASE+'en/',t.get('commentary',{}).get('getInitialStateFromEndpoint',{}).get('url','')) if t.get('commentary') else ''}

def official_events(d, snap=None):
    snap=snap or {}; m=snap.get('match',{}); mu=m.get('matchUp',{}); home=mu.get('home',{}).get('clubName','Home'); away=mu.get('away',{}).get('clubName','Away')
    score=[0,0]; pens=[0,0]; shoot=False; extra=False; out=[]; goals=[]; reviews=[]; cancelled=set()
    def emit(k,minute,title,body): out.append((str(k),minute,title,'FACTS:\n'+body))
    def scoreboard(): return f'{home} {score[0]}–{score[1]} {away}'
    def name(x): return ' '.join(' '.join(str(x.get(k) or '').split()) for k in ('firstName','secondName')).strip()
    for side in ('home','away'):
        l=snap.get('lineups',{}).get(side,{})
        if not l.get('starting'): continue
        det=l.get('details',{}); lines=[f"Manager: {det.get('manager','—')}", 'Formation: '+(str(det.get('formation','')) if '-' in str(det.get('formation','')) else '-'.join(str(det.get('formation','')))),'Starting XI:']
        for group in ('starting','subs'):
            if group=='subs': lines.append('\nSubstitutes:')
            lines.extend(f"{x.get('shirtNumber','')}. {name(x)}" for x in l.get(group,[]))
        emit('lineup-'+side,'PRE','📋 '+(home if side=='home' else away)+' — LINEUP','\n'.join(lines))
    for x in sorted(d.get('comments',[]),key=lambda x:(x.get('commentNumber') or 0,x.get('dateAdded',''))):
        k=str(x['id']); icon=x.get('icon') or ''; title=x.get('title') or ''; text=BeautifulSoup(x.get('content') or '', 'html.parser').get_text(' ',strip=True); low=text.lower(); minute=(x.get('matchTime') or '').replace("'+",'+'); team='Chelsea' if x.get('isForClient') is True else (away if home=='Chelsea' else home) if x.get('isForClient') is False else ''
        if icon=='Start':
            if 'penalty shootout' in low: shoot=True; emit(k,'PENS','🎯 PENALTY SHOOTOUT',scoreboard()); continue
            if 'extra time' in low: extra=True; label='EXTRA TIME — SECOND HALF' if 'second' in low else 'EXTRA TIME — FIRST HALF'
            else: label='SECOND HALF UNDERWAY' if 'second' in low or minute.startswith(('45','46')) else 'KICK-OFF'
            emit(k,minute,'▶️ '+label,scoreboard()); continue
        if icon in ('Goal','OwnGoal','PenaltyGoal') and not cancellation(title,text):
            if shoot or re.search(r'\d+\(\d+\)',text):
                shoot=True
                if team: pens[0 if team==home else 1]+=1
                emit(k,'PENS','⚽️ PENALTY SCORED — '+team.upper(),text.split('. ',1)[-1].replace('converts the penalty','converts the spot-kick')+f'\nPenalty shootout: {pens[0]}–{pens[1]}'); continue
            before=tuple(score)
            if isinstance(x.get('homeScore'),int) and isinstance(x.get('awayScore'),int): score[:]=[x['homeScore'],x['awayScore']]
            else:
                sm=re.search(r'Goal!\s*'+re.escape(home)+r'\s+(\d+),\s*'+re.escape(away)+r'\s+(\d+)',text,re.I)
                if sm: score[:]=[int(sm[1]),int(sm[2])]
            scorer=x.get('goalScorerName') or ''; assist=x.get('goalAssistPlayerName') or ''
            shot=re.search(r'\. (.+?) (left footed|right footed|header|converts the penalty) (.*)',text,re.I)
            if not scorer and shot: scorer=shot[1]
            if icon=='OwnGoal': scorer=text.split('. ',1)[0].replace('Own Goal by ','')
            if not assist:
                a=re.search(r'Assisted by (.+?)(?: with | following |\.|$)',text); assist=a[1] if a else ''
            scorer=' '.join(scorer.split()); assist=' '.join(assist.split())
            if not team and tuple(score)!=before:
                if score[0]==before[0]+1 and score[1]==before[1]: team=home
                elif score[1]==before[1]+1 and score[0]==before[0]: team=away
            lines=[scoreboard()]
            if scorer: lines.append(('Own goal: ' if icon=='OwnGoal' else 'Goalscorer: ')+(str(x.get('goalScorerSquadNumber') or '')+' '+scorer).strip())
            if assist: lines.append('Assist: '+(str(x.get('goalAssistPlayerSquadNumber') or '')+' '+assist).strip())
            if text: lines.append(text)
            # An explicit provider event ID, or the same scorer/minute/score, is required to merge goals.
            duplicate=next((g for g in goals if g['key'] not in cancelled and ((x.get('optaMessageId') and g['opta']==x.get('optaMessageId')) or (scorer and norm(scorer)==norm(g['scorer']) and minute==g['minute'] and tuple(score)==g['score']))),None)
            if duplicate:
                continue
            emit(k,minute,'⚽️ GOAL'+(' — '+team.upper() if team else ''), '\n'.join(lines))
            goals.append(dict(key=k,idx=len(out)-1,minute=minute,scorer=scorer,team=team,score=tuple(score),before=before,opta=x.get('optaMessageId')))
            continue
        if cancellation(title,text):
            # Editorial clock stamps are not match minutes; never use them to cancel a goal.
            mv=minute_value(minute)
            if mv is None: continue
            combined=norm(title+' '+text)
            candidates=[]
            for g in goals:
                gm=minute_value(g['minute']); who=norm(g['scorer']); surname=who.split()[-1] if who else ''
                if g['key'] in cancelled or gm is None or not 0<=mv-gm<=3: continue
                named=bool(surname and re.search(r'\b'+re.escape(surname)+r'\b',combined))
                reviewed=any(r['key']==g['key'] and 0<=mv-r['minute']<=2 for r in reviews)
                # A named scorer, or an explicit preceding VAR review tied to that scorer.
                if named or reviewed: candidates.append(g)
            if len(candidates)==1:
                g=candidates[0]; cancelled.add(g['key']); old=out[g['idx']]
                if tuple(score)==g['score']: score[:]=g['before']
                out[g['idx']]=(old[0],old[1],'❌ GOAL DISALLOWED','FACTS:\n'+('Goalscorer: '+g['scorer']+'\n' if g['scorer'] else '')+text)
            else:
                # No invented score or cancellation of another goal.
                emit(k,minute,'📺 VAR — GOAL DISALLOWED',text or title)
            continue
        if icon=='ContentiousRefereeDecisions':
            mv=minute_value(minute); combined=norm(text)
            if mv is not None:
                for g in goals:
                    gm=minute_value(g['minute']); who=norm(g['scorer']); surname=who.split()[-1] if who else ''
                    # Some provider goal records omit structured scorer; raw goal text supplied above.
                    if gm is not None and 0<=mv-gm<=3 and surname and re.search(r'\b'+re.escape(surname)+r'\b',combined): reviews.append(dict(key=g['key'],minute=mv))
                emit(k,minute,'📺 VAR REVIEW',text)
            continue
        if icon.lower().replace(' ','') in ('secondyellowcard','secondyellow','yellowredcard','secondyellowredcard','redcard') or re.search(r'\bsecond yellow(?: card)?\b|\bsecond bookable offence\b',low):
            if minute_value(minute) is not None and text: emit(k,minute,'🟥 RED CARD'+(' — SECOND YELLOW' if 'second' in low or 'second' in icon.lower() or 'yellowred' in icon.lower() else ''),text)
            continue
        if icon in ('PenaltyMiss','PenaltySaved','PenaltyWon','PenaltyLost','HitPost'):
            if icon=='PenaltyLost': continue
            emit(k,'PENS' if shoot else minute,{'PenaltyMiss':'❌ Penalty missed','PenaltySaved':'🧤 Penalty saved','PenaltyWon':'🚨 Penalty awarded','HitPost':'💥 Woodwork'}[icon],text+(f'\nPenalty shootout: {pens[0]}–{pens[1]}' if shoot else '')); continue
        if icon in ('Unknown',''):
            a=re.search(r'(\d+) minutes? of added time',text,re.I)
            if a: emit(k,minute,'⏱️ ADDED TIME',f'A minimum of {a[1]} additional minute(s).')
            continue
        if icon in ('FirstHalfEnd','SecondHalfEnd','ExtraTimeFirstHalfEnd','ExtraTimeSecondHalfEnd','PenaltiesOver','MatchEnd'):
            if icon in ('MatchEnd','PenaltiesOver'): continue
            emit(k,minute,{'FirstHalfEnd':'⏸ HALF-TIME','SecondHalfEnd':'END OF REGULATION TIME','ExtraTimeFirstHalfEnd':'⏸ EXTRA TIME — HALF-TIME','ExtraTimeSecondHalfEnd':'END OF EXTRA TIME'}[icon],scoreboard()); continue
        if icon=='LineupsAnnouced' or not icon: continue
        if icon in ('Save','Miss','AttemptBlocked','StartDelay','EndDelay'):
            if text: emit(k,minute,{'Save':'🧤 Save','Miss':'🎯 Shot off target','AttemptBlocked':'🛡 Blocked shot','StartDelay':'⏳ Play delayed','EndDelay':'▶️ Play resumes'}[icon],text)
            continue
        if icon=='Sub':
            emit(k,minute,'🔄 Substitution — '+team,'🟢 ON: '+str(x.get('subOnSquadNumber') or '')+' '+str(x.get('subOnName') or '')+'\n🔴 OFF: '+str(x.get('subOffSquadNumber') or '')+' '+str(x.get('subOffName') or '')); continue
        for ev in legacy_events({'comments':[x]}):
            if ev[3]!='FACTS:\n': out.append(ev)
            elif text and minute_value(minute) is not None: emit(k,minute,ev[2],text)
    if m.get('isResult') or m.get('status')=='PostMatch':
        h=mu.get('home',{}); a=mu.get('away',{}); lines=[f"{home} {h.get('score','?')}–{a.get('score','?')} {away}"]
        if h.get('penaltyScore') is not None and a.get('penaltyScore') is not None: lines.append(f"Penalties: {h['penaltyScore']}–{a['penaltyScore']}")
        st=snap.get('stats',{}); stats=[]
        def walk(v):
            if isinstance(v,dict):
                if 'title' in v and 'home' in v and 'away' in v: stats.append(f"{v['title']}: {v['home']} – {v['away']}")
                for z in v.values(): walk(z)
            elif isinstance(v,list):
                for z in v: walk(z)
        if st.get('possession'): q=st['possession']; stats.append(f"Possession: {q.get('homePercentage')}% – {q.get('awayPercentage')}%")
        walk(st); emit('final','FT','🏁 FULL-TIME'+(' (AET)' if extra else ''),'\n'.join(lines+(['','📊 Match statistics']+stats if stats else [])))
    return out

def fot_minute(x):
    t=x.get('time') or {}
    if isinstance(t,dict): return (str(t.get('main') or '').replace('\u200e','').replace('’',"'").rstrip("'")+str(t.get('added') or '')+"'") if t.get('main') else (x.get('clockIconType') or 'PRE')
    return str(t)

def fot_events(d):
    return [(str(x['messageId']),fot_minute(x),x.get('type','Match update'),x.get('text') or '') for x in d['events']]

def flash_events(t):
    out=[]
    for r in t.split('~'):
        x=dict(v.split('÷',1) for v in r.split('¬') if '÷' in v)
        if not x.get('MD'): continue
        k=hashlib.sha256((x.get('MK','')+'|'+x.get('MC','')+'|'+x['MD']).encode()).hexdigest()[:24]
        out.append((k,x.get('MB',''),x.get('MC') or 'Match update',x['MD']))
    return out

def centre(html):
    node=BeautifulSoup(html,'html.parser').select_one('[data-component=MatchCentre]')
    p=json.loads(node['data-props']); m=p['matchHeader']['componentProps']['match']; ep=p['tabs']['matchStats']['commentary']['getInitialStateFromEndpoint']['url']; return m,urljoin(BASE+'en/',ep)

LABELS={'AttemptBlocked':'🛡 Blocked shot','Miss!':'🎯 Shot off target','Save!':'🧤 Save','Yellow Card':'🟨 Yellow card','Red Card':'🟥 Red card','Foul':'⚠️ Foul','Free kick':'👟 Free kick','Corner':'🚩 Corner','Offside!':'🚫 Offside','Substitution':'🔄 Substitution','G':'⚽ Goal','YC':'🟨 Yellow card','RC':'🟥 Red card','SI':'🔄 Substitution','AS':'Assist','soccer-ball':'⚽ Goal','y-card':'🟨 Yellow card','r-card':'🟥 Red card','substitution':'🔄 Substitution','corner':'🚩 Corner','injury':'🤕 Injury','whistle':'Match phase','time':'Added time','comment':'Match update','highlight':'Key moment','post_match summary':'Full-time summary'}
def details(title,body):
    # Extract factual entities and event attributes, not the original editorial prose.
    text=' '.join(body.split()); label=LABELS.get(title,title)
    if body.startswith("FACTS:\n"): return LABELS.get(title,title) if title.lower()!="unknown" else "Match update",body[7:]
    if title.lower()=='unknown': label='Match update'
    names=list(dict.fromkeys(re.findall(r"([A-ZÀ-ÖØ-Þ][\wÀ-ž’'–-]*(?: [A-ZÀ-ÖØ-Þ][\wÀ-ž’'–-]*){0,4}) \((Chelsea|Crystal Palace|[^()]{2,40})\)",text)))
    lines=[]
    if text.startswith('ON:'): lines.append(text.replace(' | ','\n'))
    elif re.match(r'^(Chelsea|Crystal Palace|Palace):',text): lines.append(text.replace('Substitutes:', '\nSubstitutes:'))
    else:
        if names: lines.append('Players: '+ '; '.join(f'{n} ({t})' for n,t in names))
        for pattern,tag in [(r'left footed|left-footed|right footed|right-footed|header','Technique'),(r'outside the box|centre of the box|center of the box|six yard box|close range|close-range|inside the box','Position'),(r'bottom left corner|bottom right corner|top left corner|top right corner|high and wide to the left|high and wide to the right','Direction'),(r'attacking half|defensive half','Area')]:
            m=re.search(pattern,text,re.I)
            if m: lines.append(tag+': '+m.group())
        m=re.search(r'(?:Assisted by|assist by) ([^.,;]+)',text,re.I)
        if m: lines.append('Assist: '+m.group(1))
        m=re.search(r'(?:Chelsea|Crystal Palace) [0-9]+, (?:Chelsea|Crystal Palace) [0-9]+|[0-9]+\s*[:–-]\s*[0-9]+',text)
        if m: lines.append('Score: '+m.group())
        m=re.search(r'([0-9]+) min\. of added time',text)
        if m: lines.append('Added time: '+m.group(1)+' min')
    return label, '\n'.join(lines)
def order_key(event):
    minute=event[1]; m=re.search(r"(\d+)(?:\+(\d+))?['’]",minute)
    if m: return int(m.group(1))*100+int(m.group(2) or 0)
    if minute.lower() in ('ht','halftime'): return 4599
    if minute.lower() in ('ft','fulltime'): return 13000
    if re.match(r'^\d\d:\d\d$',minute): return -10000+int(minute.replace(':','')) if minute<'19:30' else 14000+int(minute.replace(':',''))
    return -1

def render(event,source,match,test=False):
    _,minute,title,body=event; label,info=details(title,body)
    if not info and body.startswith('FACTS:\n') and title not in ('Kick-off','Second half begins','Half-time','Second half ends','Full-time','Play resumes','Play delayed'): return None
    if not info and title.lower() in ('unknown','comment','match update','highlight'): return None
    if not re.match(r'^⚽️? (?:GOAL|PENALTY SCORED)\b',label,re.I):
        label=label.replace('⚽️','👟').replace('⚽','👟')
        info=info.replace('⚽️','').replace('⚽','')
    return ('🧪 HISTORICAL TEST\n' if test else '')+f'{minute} — {label}'+('\n'+match if source=='Chelsea Official' or 'LINEUP' in label else '')+('\n\n'+info if info else '')+f'\n\n📡 Source: {source}'

MODES={'full':'Полная','main':'Основные события','key':'Только ключевые'}
def allowed_event(event,mode,source=None):
    if mode=='full': return True
    if mode=='main' and source=='ESPN' and event[2] in ('⚠️ FOUL','👟 FREE KICK','Play delayed','Play resumes'): return False
    title=event[2].lower()
    if mode=='main' and title=='🚩 corner' and re.search(r'will take the corner|heading toward the corner flag|opportunity for .* to deliver the ball.*from a corner',event[3],re.I): return False
    key=('goal','penalty','red card','lineup','team news','kick-off','half-time','half time','full-time','full time','second half','extra time','shootout','var','added time','match ends','first half','final')
    if any(v in title for v in key): return True
    return mode=='main' and any(v in title for v in ('shot','attempt','save','corner','substitution','yellow','offside','free kick','foul','woodwork','injury','blocked','delay','resume','chance','clearance'))

class LiveMatch:
    def __init__(self,engine):
        self.e=engine; self.lock=asyncio.Lock(); self.last='Нет проверок'; self.job=None; self.wake=asyncio.Event(); self.nextcal=0; self.espn_block_until=0; self.send_lock=asyncio.Lock(); self.next_send=0
        self.e.run('CREATE TABLE IF NOT EXISTS test_reports(id INTEGER PRIMARY KEY, source TEXT, match TEXT, mode TEXT, started TEXT, status TEXT)')
        self.e.run('CREATE TABLE IF NOT EXISTS test_report_messages(report_id INTEGER, seq INTEGER, body TEXT, PRIMARY KEY(report_id,seq))')
        self.e.run("UPDATE test_reports SET status='interrupted' WHERE status='running'")
        self.e.run('CREATE TABLE IF NOT EXISTS live_fixtures(id TEXT PRIMARY KEY,payload TEXT NOT NULL)')
        self.e.run('CREATE TABLE IF NOT EXISTS espn_fixtures(id TEXT PRIMARY KEY,payload TEXT NOT NULL)')
        self.e.run('CREATE TABLE IF NOT EXISTS live_sent(match_id TEXT,source TEXT,event_id TEXT,revision TEXT,PRIMARY KEY(match_id,source,event_id))')
        self.e.run('CREATE TABLE IF NOT EXISTS live_message_ids(match_id TEXT,event_id TEXT,message_id INTEGER,PRIMARY KEY(match_id,event_id))')
        self.delivery=OfficialDelivery(self); self.comment_cache={}
        # Keep this bot on its own source; legacy archive tests remain available.
        self.set('source','Chelsea Official')
    def get(self,k,default=''):
        r=self.e.db.execute('SELECT value FROM settings WHERE key=?',('live_'+k,)).fetchone(); return r[0] if r else default
    def set(self,k,v): self.e.run('INSERT OR REPLACE INTO settings VALUES(?,?)',('live_'+k,str(v)))
    def calendar_table(self): return 'espn_fixtures' if self.get('source')=='ESPN' else 'live_fixtures'
    def rows(self): return [json.loads(r[0]) for r in self.e.db.execute('SELECT payload FROM '+self.calendar_table())]
    def menu(self):
        pairs=[('📥 LIVE журнал ZIP','live_journal'),('📥 Экспорт тестов TXT','live_exports'),('Детализация: '+MODES.get(self.get('detail','full'),MODES['full']),'live_detail'),('Источник LIVE: '+self.get('source','Chelsea Official'),'live_pick'),('ESPN Commentary: '+('Manual' if self.get('espn_feed','manual')=='manual' else 'Play-by-Play'),'live_espnfeed'),('Тест ESPN — Palace','live_testespn'),('Диагностика ESPN и Chelsea','live_deep_probe'),('Тест FotMob — Palace','live_testfot'),('Тест Flashscore — Palace','live_testflash'),('Проверка доступа к источникам','live_probe'),('Привязать Flashscore к ближайшему матчу','live_flashid'),(('🟢 LIVE включён — выключить' if self.get('enabled')=='1' else '🔴 LIVE выключен — включить'),'live_toggle'),('Тема LIVE','live_thread'),('Тема тестов','live_testthread'),('Обновить календарь','live_refresh'),('Ближайшие матчи','live_calendar'),('Тест Chelsea — Palace','live_test0'),('Тест Forest — Chelsea','live_test1'),('Тест Liverpool — Chelsea (пен.)','live_test2'),('Тест Wrexham — Chelsea (ДВ)','live_test3'),('Проверить ближайший матч','live_next'),('Остановить тест','live_stop'),('Интервал LIVE','live_interval')]
        return InlineKeyboardMarkup([[InlineKeyboardButton(a,callback_data=b)] for a,b in pairs if b not in ('live_pick','live_espnfeed','live_flashid','live_deep_probe','live_probe')])
    def status(self): return f'🔵 BLUECORE Match Centre v1.8 Official Stability\nLIVE: {self.get("enabled","0")} | {self.get("source","Chelsea Official")}\nДетализация: {MODES.get(self.get("detail","full"),MODES["full"])}\nТема LIVE: {self.get("thread","не задана")}\nТема тестов: {self.get("testthread","не задана")}\n{self.last}\n{self.delivery.status()}'
    async def send(self,bot,thread,text):
        if not thread: raise ValueError('Не назначена тема')
        async with self.send_lock:
            while True:
                await asyncio.sleep(max(0,self.next_send-time.monotonic()))
                try:
                    msg=await bot.send_message(chat_id=self.e.chat,message_thread_id=int(thread),text=format_html(text[:3900]),parse_mode='HTML',disable_web_page_preview=True); self.next_send=time.monotonic()+3.5; return msg.message_id
                except RetryAfter as ex:
                    delay=ex.retry_after.total_seconds() if hasattr(ex.retry_after,'total_seconds') else float(ex.retry_after)
                    self.next_send=time.monotonic()+delay+1
                    logging.warning('Telegram flood control: waiting %.1f seconds',delay+1)
    async def fetch(self,client,url):
        r=await client.get(url); r.raise_for_status()
        if r.status_code!=200: raise httpx.HTTPStatusError('Expected HTTP 200',request=r.request,response=r)
        return r
    async def sync(self,client,bot):
        is_espn=self.get('source')=='ESPN'; table=self.calendar_table()
        if is_espn:
            if os.getenv('ESPN_COMMENTARY_AUTHORIZED')!='1':
                self.last='ESPN: для сетевого доступа и публикации требуется разрешение (см. README)'; return
            rows=espn_page.fixtures(await espn_page.get_page(client,espn_page.FIXTURES))
        else: rows=fixtures((await self.fetch(client,CAL)).json())
        if not rows: raise ValueError('Пустой календарь; сохранён предыдущий')
        old={x['id']:x for x in self.rows()}; first=not old
        for x in rows:
            prev=old.get(x['id']); fields=('date','clock','venue','home','away','competition')
            changes=[f'{k}: {prev[k]} → {x[k]}' for k in fields if prev and prev.get(k)!=x.get(k)]
            if not first and (not prev or changes) and (not x['ts'] or x['ts']>time.time()+7200) and self.get('enabled')=='1' and self.get('thread'):
                await self.send(bot,self.get('thread'),('📅 FIXTURE UPDATED' if prev else '📅 NEW FIXTURE')+'\n'+x['home']+' vs '+x['away']+'\n'+x['competition']+'\n'+x['date']+' '+x['clock']+' (UK)\n'+'\n'.join(changes)+'\nSource: '+('ESPN' if is_espn else 'Chelsea Official'))
            self.e.run('INSERT OR REPLACE INTO '+table+' VALUES(?,?)',(x['id'],json.dumps(x)))
        self.last=f'Календарь: {len(rows)} матчей; '+datetime.now(timezone.utc).strftime('%H:%M:%S UTC')
    async def reserve_live(self,client,bot,x,source):
        if source=='ESPN':
            if os.getenv('ESPN_COMMENTARY_AUTHORIZED')!='1':
                self.last='ESPN: нет подтверждения разрешения на использование'; return
            feed=self.get('espn_feed','manual'); mid=x['espn_id']
            page=await espn_page.get_page(client,espn_page.commentary_url(mid))
            events,state=espn_page.events(page,mid,feed,x)
            if not events and state=='in': raise ValueError('ESPN selected commentary feed empty; no automatic switching')
        elif source=='FotMob':
            rows=reserve.fot_rows((await self.fetch(client,reserve.FOT+'teams?id=8455&ccode3=GBR')).json()) if not hasattr(self,'fot_cache') else self.fot_cache
            matches=[r for r in rows if r['home'].lower()==x['home'].lower() and r['away'].lower()==x['away'].lower() and r['ts'] and x['ts'] and abs(r['ts']-x['ts'])<10800]
            if len(matches)!=1: raise ValueError('FotMob: match mapping unavailable')
            events=await reserve.fot_fetch(client,matches[0]['id'])
        else:
            mid=self.get('flash_'+x['id'])
            if not mid: raise ValueError('Flashscore: match ID not configured')
            events=await reserve.flash_fetch(client,mid)
        for event in events:
            if self.get('source','Chelsea Official')!=source or self.get('enabled')!='1': break
            if not allowed_event(event,self.get('detail','full'),source): continue
            k=event[0]; msg=render(event,source,x['home']+' vs '+x['away'])
            if not msg: continue
            rev=hashlib.sha256(msg.encode()).hexdigest()
            old=self.e.db.execute('SELECT revision FROM live_sent WHERE match_id=? AND source=? AND event_id=?',(x['id'],source,k)).fetchone()
            if old and old[0]==rev: continue
            key=source+':'+k
            r=self.e.db.execute('SELECT message_id FROM live_message_ids WHERE match_id=? AND event_id=?',(x['id'],key)).fetchone()
            if r: await bot.edit_message_text(chat_id=self.e.chat,message_id=r[0],text=msg[:3900])
            else:
                mid=await self.send(bot,self.get('thread'),msg); self.e.run('INSERT OR REPLACE INTO live_message_ids VALUES(?,?,?)',(x['id'],key,mid))
            self.e.run('INSERT OR REPLACE INTO live_sent VALUES(?,?,?,?)',(x['id'],source,k,rev))
        self.last=source+': '+str(len(events))+' events'
    async def live(self,client,bot,x):
        if x['url']==BASE or self.delivery.closed(x['id']): return
        if x['status'].lower()=='postmatch' and not self.delivery.known(x['id']): return
        snap=snapshot((await self.fetch(client,x['url'])).text); ep=snap['endpoint']
        if not ep: return
        d=(await self.fetch(client,ep)).json(); latest={str(v['id']):v for v in d.get('comments',[])}
        cached,last_full=self.comment_cache.get(x['id'],({},0))
        # Most updates are on the newest page. Re-read older pages every 60s for late revisions.
        if not cached or time.monotonic()-last_full>=60 or (cached and latest and not set(cached)&set(latest)):
            comments=dict(latest); complete=False
            for _ in range(20):
                page=d.get('comments',[])
                if not page: complete=True; break
                cursor=page[-1]['id']; d=(await self.fetch(client,ep+('&' if '?' in ep else '?')+'lastCommentId='+str(cursor))).json()
                new={str(v['id']):v for v in d.get('comments',[])}
                if not set(new)-set(comments): complete=True; break
                comments.update(new)
            if not complete: comments={**cached,**comments}
            last_full=time.monotonic()
        else: comments={**cached,**latest}
        self.comment_cache[x['id']]=(comments,last_full)
        rows=list(comments.values()); events=official_events({'comments':rows},snap)
        m=snap['match']; post=bool(m.get('isResult') or m.get('status')=='PostMatch')
        # Only use a contemporaneous halftime snapshot, never final statistics as HT.
        ht=next((e for e in events if 'HALF-TIME' in e[2] and 'EXTRA' not in e[2]),None)
        if ht and not post and not any('SECOND HALF UNDERWAY' in e[2] for e in events):
            stats=self.delivery.half_stats(snap)
            if stats: events.append(('ht-stats','HT','📊 HALF-TIME STATISTICS','FACTS:\n'+ht[3][7:]+'\n'+stats))
        self.delivery.ingest(x,events,media_map(rows,events),post,render,allowed_event)
        self.last=f"Chelsea Official: {len(events)} событий | {'FT' if post else 'LIVE'} | "+datetime.now(timezone.utc).strftime('%H:%M:%S UTC')
    async def loop(self,bot):
        async with httpx.AsyncClient(timeout=20,follow_redirects=False,headers={'User-Agent':'BLUECORE/1.8'}) as client:
            while True:
                try:
                    now=time.time()
                    if self.get('source')=='ESPN' and now<self.espn_block_until:
                        await asyncio.sleep(min(30,self.espn_block_until-now)); continue
                    active=[x for x in self.rows() if x['ts'] and -21600< x['ts']-now<7200 and x['status'].lower() not in ('postponed','cancelled','canceled','abandoned')]
                    if now>=self.nextcal:
                        await self.sync(client,bot); self.nextcal=now+(60 if active else 900)
                        if self.get('source')=='FotMob':
                            self.fot_cache=reserve.fot_rows((await self.fetch(client,reserve.FOT+'teams?id=8455&ccode3=GBR')).json())
                    if self.get('enabled')=='1' and self.get('thread'):
                        active=[x for x in self.rows() if x['ts'] and -21600<x['ts']-time.time()<7200 and x['status'].lower() not in ('postponed','cancelled','canceled','abandoned')]
                        for x in active: await self.live(client,bot,x)
                except asyncio.CancelledError: raise
                except Exception as exc:
                    self.last='Ошибка: '+type(exc).__name__
                    if self.get('source')=='ESPN' and isinstance(exc,httpx.HTTPStatusError):
                        code=exc.response.status_code; self.last='ESPN: HTTP '+str(code)
                        if code in (401,403,429) or 300<=code<400:
                            retry=exc.response.headers.get('Retry-After',''); self.espn_block_until=time.time()+max(900,int(retry) if retry.isdigit() else 0); self.last+='; пауза запросов минимум 15 мин.'
                    logging.warning('Live match check failed: %s',type(exc).__name__); self.delivery.log('POLL_ERROR','',type(exc).__name__)
                    delay=30
                    if isinstance(exc,httpx.HTTPStatusError):
                        code=exc.response.status_code
                        self.last=f'Chelsea HTTP {code}'
                        if code in (202,401,403,429) or 300<=code<400:
                            from email.utils import parsedate_to_datetime
                            retry=exc.response.headers.get('Retry-After','')
                            try: seconds=int(retry) if retry.isdigit() else parsedate_to_datetime(retry).timestamp()-time.time()
                            except (ValueError,TypeError,OverflowError): seconds=0
                            delay=max(900,seconds)
                    self.nextcal=max(self.nextcal,time.time()+60); await asyncio.sleep(delay)
                try: await asyncio.wait_for(self.wake.wait(),timeout=int(self.get('interval','15')))
                except asyncio.TimeoutError: pass
                self.wake.clear()
    async def test(self,bot,reply,index=0):
        from pathlib import Path
        source=SOURCES[0]
        if isinstance(index,str):
            source=index; key='ESPN_'+self.get('espn_feed','manual') if source=='ESPN' else source; archive={'name':'Chelsea vs Crystal Palace','events':json.loads(Path(__file__).with_name('reserve_archive.json').read_text())[key]}
        else: archive=json.loads(Path(__file__).with_name('archive12.json').read_text())[index]
        if source=='ESPN': archive['name']+=' | '+self.get('espn_feed','manual')
        events=archive['events']; sent=0; mode=self.get('detail','full')
        rid=self.e.run('INSERT INTO test_reports(source,match,mode,started,status) VALUES(?,?,?,?,?)',(source,archive['name'],mode,datetime.now(timezone.utc).isoformat(),'running')).lastrowid
        status='completed'
        try:
            for event in events:
                if not allowed_event(event,mode,source): continue
                msg=render(event,source,archive['name'],True)
                if msg:
                    await self.send(bot,self.get('testthread'),msg); sent+=1
                    self.e.run('INSERT INTO test_report_messages VALUES(?,?,?)',(rid,sent,msg[:3900]))
        except asyncio.CancelledError:
            status='cancelled'; raise
        except Exception as exc:
            status='error'; await reply('Ошибка теста: '+type(exc).__name__)
        finally:
            self.e.run('UPDATE test_reports SET status=? WHERE id=?',(status,rid))
        await reply(f'Тест завершён: {sent} сообщений. TXT доступен в меню экспорта.' if status=='completed' else f'Сохранено сообщений: {sent}')
    def report_bytes(self,rid):
        row=self.e.db.execute('SELECT source,match,mode,started,status FROM test_reports WHERE id=?',(rid,)).fetchone()
        messages=[r[0] for r in self.e.db.execute('SELECT body FROM test_report_messages WHERE report_id=? ORDER BY seq',(rid,))]
        source,match,mode,started,status=row
        text=f'BLUECORE Match Centre v1.8 Official Stability\nSource: {source}\nMatch: {match}\nMode: {mode}\nStarted (UTC): {started}\nStatus: {status}\nMessages: {len(messages)}\n\n'+'\n\n'+('\n\n'+'-'*50+'\n\n').join(messages)
        return text.encode('utf-8-sig')
    async def export_reports(self,q,c,a):
        import io,zipfile
        if a=='live_exports':
            buttons=[[InlineKeyboardButton('📄 '+name,callback_data='live_report_'+str(i))] for i,name in enumerate(SOURCES)]
            buttons += [[InlineKeyboardButton('📦 Все последние тесты ZIP',callback_data='live_report_all')],[InlineKeyboardButton('🔙 Назад',callback_data='live_back')]]
            await q.message.reply_text('Последний тест каждого источника (включая частичный).',reply_markup=InlineKeyboardMarkup(buttons)); return
        suffix=a.removeprefix('live_report_'); sources=SOURCES if suffix=='all' else [SOURCES[int(suffix)]] if suffix in ('0','1','2','3') else []
        reports=[]
        for source in sources:
            row=self.e.db.execute('SELECT id FROM test_reports WHERE source=? ORDER BY id DESC LIMIT 1',(source,)).fetchone()
            if row: reports.append((source.replace(' ','_')+'_'+str(row[0])+'.txt',self.report_bytes(row[0])))
        if not reports: await q.message.reply_text('Нет сохранённых тестов. Запустите новый тест.'); return
        if suffix=='all':
            buf=io.BytesIO()
            with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
                for name,data in reports: z.writestr(name,data)
            data=buf.getvalue(); name='BLUECORE_tests.zip'
        else: name,data=reports[0]
        await c.bot.send_document(chat_id=self.e.admin,document=io.BytesIO(data),filename=name)
    async def panel(self,q,c):
        a=q.data
        if a=='live_journal':
            from telegram import InputFile
            await q.message.reply_document(InputFile(self.delivery.export(),filename='Chelsea_LIVE_report.zip')); return
        if a in ('live_pick','live_espnfeed','live_flashid','live_deep_probe','live_probe') or a.startswith('live_choose'):
            await q.message.reply_text('Этот бот работает только с Chelsea Official. ESPN — отдельный бот.'); return
        if a=='live_exports' or a.startswith('live_report_'): return await self.export_reports(q,c,a)
        if a=='live_detail':
            await q.message.reply_text('Выберите детализацию LIVE и новых тестов:',reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(('✓ ' if self.get('detail','full')==k else '')+v,callback_data='live_mode_'+k)] for k,v in MODES.items()])); return
        if a.startswith('live_mode_') and a[10:] in MODES:
            if self.get('enabled')=='1': await q.message.reply_text('Выключите LIVE перед сменой детализации. Меняйте режим между матчами.'); return
            self.set('detail',a[10:])
        if a=='live_espnfeed':
            if self.get('enabled')=='1' or any(x['ts'] and -21600<x['ts']-time.time()<0 for x in self.rows()):
                await q.message.reply_text('Меняйте поток ESPN только между матчами при выключенном LIVE.'); return
            self.set('espn_feed','plays' if self.get('espn_feed','manual')=='manual' else 'manual')
            await q.message.reply_text('ESPN Commentary: '+self.get('espn_feed')); return
        if a=='live_pick':
            await q.message.reply_text('Выберите источник LIVE. Переключение во время матча заблокировано для защиты от дублей.',reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(n,callback_data='live_choose'+str(i))] for i,n in enumerate(SOURCES)])); return
        if a.startswith('live_choose'):
            if self.get('enabled')=='1': await q.message.reply_text('Сначала выключите LIVE. Не переключайте источник в ходе матча.'); return
            if any(x['ts'] and -21600<x['ts']-time.time()<0 for x in self.rows()): await q.message.reply_text('Переключение заблокировано в игровом окне (6 часов после начала).'); return
            self.set('source',SOURCES[int(a[-1])]); self.nextcal=0; self.wake.set()
        if a=='live_flashid':
            rows=sorted((x for x in self.rows() if x['ts'] and x['ts']>time.time()),key=lambda x:x['ts'])
            if not rows: await q.message.reply_text('Нет будущего матча'); return
            c.user_data['panel_action']='flash:'+rows[0]['id']; await q.message.reply_text('Введите 8 символов mid для '+rows[0]['home']+' vs '+rows[0]['away']); return
        if a=='live_deep_probe':
            lines=['Диагностика с Bothost (без публикации в группу)']
            async with httpx.AsyncClient(timeout=20,follow_redirects=False,headers={'User-Agent':'BLUECORE/1.0'}) as client:
                async def check(label,url):
                    try:
                        r=await client.get(url); lines.append(label+': HTTP '+str(r.status_code))
                        if r.is_redirect:
                            from urllib.parse import urlsplit
                            lines.append('Redirect path: '+urlsplit(r.headers.get('location','')).path)
                        return r
                    except Exception as e: lines.append(label+': '+type(e).__name__); return None
                await check('Chelsea calendar',CAL)
                if os.getenv('ESPN_COMMENTARY_AUTHORIZED')=='1':
                    try:
                        erows=espn_page.fixtures(await espn_page.get_page(client,espn_page.FIXTURES)); lines.append('ESPN website calendar: '+str(len(erows))+' matches')
                        hpage=await espn_page.get_page(client,espn_page.commentary_url(espn_page.HISTORY))
                        for feed in ('manual','plays'): lines.append('ESPN website '+feed+': '+str(len(espn_page.events(hpage,espn_page.HISTORY,feed)[0]))+' comments')
                    except Exception as e: lines.append('ESPN website: '+str(e)[:200])
                else: lines.append('ESPN website check skipped: authorization not confirmed')
                rows=sorted((x for x in self.rows() if x['ts'] and x['ts']>time.time()),key=lambda x:x['ts'])
                if rows:
                    x=rows[0]; lines.append(x['home']+' vs '+x['away'])
                    r=await check('Chelsea upcoming match page',x['url'])
                    if r is not None and r.status_code==200:
                        try: lines.append('Chelsea commentary endpoint: '+('found' if snapshot(r.text)['endpoint'] else 'not announced'))
                        except Exception as e: lines.append('Chelsea page parser: '+type(e).__name__)
                    try:
                        d,mid,league=await espn.fetch_match(client,x); lines.append('ESPN upcoming: HTTP 200 | ID '+mid+' | parsed events '+str(len(espn.events(d))))
                    except Exception as e: lines.append('ESPN upcoming: '+str(e)[:250])
                else: lines.append('No upcoming fixture in local calendar')
                r=await check('ESPN historical summary',espn.event_url('eng.1',espn.HISTORY))
                if r is not None and r.status_code==200:
                    try: lines.append('ESPN historical parsed events: '+str(len(espn.events(r.json()))))
                    except Exception as e: lines.append('ESPN parser: '+type(e).__name__)
            await q.message.reply_text('\n'.join(lines)[:3900]); return
        if a=='live_probe':
            async with httpx.AsyncClient(timeout=15,follow_redirects=True) as client:
                async def probe(name,url):
                    try:
                        r=await client.get(url); return name+': HTTP '+str(r.status_code)
                    except Exception as e: return name+': '+type(e).__name__
                results=await asyncio.gather(probe('Chelsea Official',CAL),probe('FotMob',reserve.FOT+'matchDetails?matchId=5795538'),probe('Flashscore',reserve.FLASH+'df_lc_1_WQYaD8uH'),probe('ESPN',espn.event_url('eng.1',espn.HISTORY)))
            await q.message.reply_text('Проверка HTTP (не гарантия LIVE):\n'+'\n'.join(results)); return
        if a in ('live_testfot','live_testflash','live_testespn'):
            if not self.get('testthread'): await q.message.reply_text('Назначьте тему тестов'); return
            if self.job and not self.job.done(): await q.message.reply_text('Тест уже идёт'); return
            self.job=asyncio.create_task(self.test(c.bot,q.message.reply_text,{'live_testfot':'FotMob','live_testflash':'Flashscore','live_testespn':'ESPN'}[a])); await q.message.reply_text('Запущен архивный тест'); return
        if a in ('live_thread','live_testthread','live_interval'):
            c.user_data['panel_action']=a; await q.message.reply_text('Введите ID темы' if a!='live_interval' else 'Введите интервал 10–300 секунд'); return
        if a=='live_toggle':
            if self.get('source')=='ESPN' and self.get('enabled')!='1' and os.getenv('ESPN_COMMENTARY_AUTHORIZED')!='1':
                await q.message.reply_text('ESPN LIVE требует разрешения на автоматический доступ и публикацию. См. README.'); return
            if not self.get('thread'): await q.message.reply_text('Сначала назначьте тему LIVE'); return
            self.set('enabled','0' if self.get('enabled')=='1' else '1'); self.wake.set()
            await q.message.reply_text('🟢 LIVE включён' if self.get('enabled')=='1' else '🔴 LIVE выключен')
        if a.startswith('live_src'): k=a[5:]; self.set(k,'0' if self.get(k,'1' if k=='src0' else '0')=='1' else '1')
        if a=='live_refresh': self.nextcal=0; self.wake.set()
        if a=='live_next':
            rows=sorted((x for x in self.rows() if x['ts'] and x['ts']>time.time()),key=lambda x:x['ts'])
            if not rows: await q.message.reply_text('Нет ближайшего матча. Обновите календарь.'); return
            x=rows[0]
            await q.message.reply_text(f"NEXT MATCH | {x['home']} vs {x['away']}\n{x['competition']}\n{x['date']} {x['clock']} (UK)\n{x['status']}\n{x['url']}"); return
        if a=='live_calendar':
            rows=sorted(self.rows(),key=lambda x:x['ts'] or float('inf')); await q.message.reply_text(('\n'.join(f"{x['date']} {x['clock']} | {x['home']} – {x['away']} | {x['competition']} | {x['status']}" for x in rows if not x['ts'] or x['ts']>time.time()) or 'Нет данных')[:3900]); return
        if a in ('live_test','live_test0','live_test1','live_test2','live_test3'):
            if not self.get('testthread'): await q.message.reply_text('Назначьте тему тестов'); return
            if self.job and not self.job.done(): await q.message.reply_text('Тест уже идёт'); return
            self.job=asyncio.create_task(self.test(c.bot,q.message.reply_text,int(a[-1]) if a[-1].isdigit() else 0)); await q.message.reply_text('Запущен тест сохранённых событий.'); return
        if a=='live_stop' and self.job: self.job.cancel()
        await q.message.reply_text(self.status(),reply_markup=self.menu())
    async def input(self,a,u):
        if a.startswith('flash:'):
            v=u.message.text.strip()
            if not re.fullmatch(r'[A-Za-z0-9]{8}',v): await u.message.reply_text('Нужен ID из 8 символов'); return
            self.set('flash_'+a[6:],v); await u.message.reply_text('ID сохранён. Проверьте соответствие матча перед LIVE.'); return
        try:
            v=int(u.message.text); assert v>0 and (a!='live_interval' or 10<=v<=300)
        except (ValueError,AssertionError): await u.message.reply_text('Некорректное число. Откройте настройку снова.'); return
        if a=='live_thread' and str(v)!=self.get('thread') and (self.get('enabled')=='1' or self.delivery.has_open()):
            await u.message.reply_text('Меняйте тему LIVE только между матчами при выключенном LIVE.'); return
        if a in ('live_thread','live_testthread') and str(v)==self.get('testthread' if a=='live_thread' else 'thread'):
            await u.message.reply_text('Темы LIVE и тестов должны различаться.'); return
        self.set(a[5:],v); await u.message.reply_text(self.status(),reply_markup=self.menu())
