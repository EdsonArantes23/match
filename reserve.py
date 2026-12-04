import json,re,hashlib
from html import unescape
def clean(t): return unescape(re.sub(r"<[^>]+>","",t)).strip()
from datetime import datetime
from urllib.parse import urlencode
FOT='https://www.fotmob.com/api/data/'
FLASH='https://224.flashscore.ninja/224/x/feed/'
def fot_rows(d):
 out=[]
 for x in d['fixtures']['allFixtures']['fixtures']:
  s=x['status']; h=x['home']; a=x['away']
  if 8455 not in (h['id'],a['id']) or s.get('finished'): continue
  ts=datetime.fromisoformat(s['utcTime'].replace('Z','+00:00')).timestamp() if not (s.get('matchDateTbd') or s.get('matchTimeTbd')) else None
  out.append(dict(id=str(x['id']),home=h['name'],away=a['name'],ts=ts,status='Cancelled' if s.get('cancelled') else 'Scheduled',competition=x['tournament']['name']))
 return out

def fot_parse(d,t):
 g=d['general']; c=d['content']; out=[]; teams=d['header']['teams']; score=f"{teams[0]['name']} {teams[0]['score']}–{teams[1]['score']} {teams[1]['name']}"
 def emit(k,m,l,b): out.append((str(k),m,l,'FACTS:\n'+b))
 l=c.get('lineup') or {}
 if l.get('lineupType')=='standard':
  for side in ('homeTeam','awayTeam'):
   v=l.get(side) or {}; starters=v.get('starters') or []
   if len(starters)!=11: continue
   def players(xs): return '\n'.join(f"{p.get('shirtNumber','')} {p.get('name','')}" for p in xs)
   emit('lineup-'+side,'PRE','📋 '+v['name']+' — LINEUP','Formation: '+str(v.get('formation',''))+'\nManager: '+str((v.get('coach') or {}).get('name',''))+'\nStarting XI:\n'+players(starters)+'\nSubstitutes:\n'+players(v.get('subs') or []))
 if g.get('started'): emit('kickoff',"0'",'▶️ KICK-OFF',f"{teams[0]['name']} 0–0 {teams[1]['name']}")
 facts=(c.get('matchFacts') or {}).get('events',{}).get('events',[])
 def stats(period):
  groups=(c.get('stats') or {}).get('Periods',{}).get(period,{}).get('stats',[])
  return '\n'.join(f"{v['title']}: {stat_value(v['title'],v['stats'][0])} – {stat_value(v['title'],v['stats'][1])}" for group in groups[:1] for v in group.get('stats',[]) if len(v.get('stats',[]))==2)
 def namescore(v): return f"{teams[0]['name']} {v[0]}–{v[1]} {teams[1]['name']}"
 post=None; running=[0,0]; lastgoal=None; ht=False; second=False; added=set()
 events=list(reversed(t.get('events',[])))
 for x in events:
  ty=x.get('type'); tm=x.get('time') or {}; txt=clean(x.get('text') or '')
  main=re.sub(r'[^0-9]','',str(tm.get('main',''))); extra=tm.get('added') or ''; m=main+str(extra)+"'" if main else 'PRE'
  ps=x.get('players') or []; side=x.get('teamEvent'); team=teams[0 if side=='home' else 1]['name'] if side in ('home','away') else ''
  if ps: team=next((v['name'] for v in teams if v['id']==ps[0].get('teamId')),team)
  ns=[v.get('name','') for v in ps]; k=x['messageId']; low=txt.lower()
  if ty=='AS':
   if lastgoal is not None and ns and out[lastgoal][1]==m:
    old=out[lastgoal]; out[lastgoal]=(*old[:3],re.sub(r'(Goalscorer: [^\n]+)',lambda z:z[0]+'\nAssist: '+ns[0],old[3],count=1))
   continue
  if ty=='G':
   candidates=[v for v in facts if v.get('type')=='Goal' and ps and v.get('playerId')==ps[0].get('id') and str(v.get('time'))==main and int(v.get('overloadTime') or 0)==int(str(extra).lstrip('+') or 0)]
   if len(candidates)==1 and candidates[0].get('newScore'): running=list(candidates[0]['newScore'])
   elif side in ('home','away'): running[0 if side=='home' else 1]+=1
   label='⚽️ GOAL FOR '+team.upper() if team else '⚽️ GOAL'; emit(k,m,label,namescore(running)+('\nGoalscorer: '+ns[0] if ns else '')+'\n'+txt); lastgoal=len(out)-1; continue
  if ty=='SI' and len(ns)>=2: emit(k,m,'🔄 Substitution',team+'\nON: '+ns[0]+'\nOFF: '+ns[1]+'\n'+txt); continue
  if ty in ('YC','RC'): emit(k,m,'🟨 Yellow card' if ty=='YC' else '🟥 Red card',(' — '.join([team,ns[0]])+'\n' if ns else '')+txt); continue
  if ty=='half_time summary':
   if ht: emit(k,'HT','📝 Half-time analysis',txt)
   continue
  if ty=='post_match summary':
   post=(k,'FT','📝 Post-match analysis','FACTS:\n'+txt); continue
  if re.match(r'^full.time:',low): continue
  if re.match(r'^half.time:',low):
   for v in facts:
    if v.get('type')=='AddedTime' and v.get('time')==45 and 45 not in added: emit('added-45',"45'",'⏱️ ADDED TIME',str(v.get('minutesAddedInput'))+' min'); added.add(45)
   emit(k,m,'⏸ HALF-TIME',namescore(running)+'\n'+stats('FirstHalf')); ht=True; continue
  if 'back underway' in low or 'second half begins' in low:
   if not second: emit(k,m,'▶️ SECOND HALF',namescore(running)); second=True
   continue
  if not txt: continue
  if re.match(r'^(?:CHELSEA|.+?) (?:XI|SUBS)\s*(?:\(|:)',txt,re.I) and l.get('lineupType')=='standard': continue
  if 'we\'re underway' in low: continue
  label=classify(txt) or ('💥 Woodwork' if re.search(r'hits? the (?:post|bar)|off the (?:post|bar)',low) else '🔥 Chance' if ty=='highlight' else '📝 Match commentary')
  if label in ('🏁 FULL-TIME','⏸ HALF-TIME'): label='📝 Match commentary'
  if label=='⏱️ ADDED TIME': added.add(int(main or 90))
  if not main: m='HT' if ht else 'PRE'; label='📝 Half-time analysis' if ht else '📝 Pre-match analysis'
  emit(k,m,label,txt)
 if g.get('finished'):
  emit('final','FT','🏁 FULL-TIME',score+'\n'+goal_summary(out)+'\n'+stats('All'))
 if g.get('finished') and post: out.append(post)
 return sorted(out,key=lambda v: 0 if v[1]=='PRE' else 1)

def stat_value(title,v):
 return str(v)+('%' if 'possession' in title.lower() and '%' not in str(v) else '')
def goal_summary(events):
 return '\n'.join(v[1]+' '+m.group(1) for v in events if 'GOAL FOR' in v[2] and (m:=re.search(r'Goalscorer: ([^\n]+)',v[3])))
def classify(t,keepers=()):
 s=t.lower()
 if re.search(r'^full.time:|game is over|final whistle|referee blows.*(?:end|full.time)',s): return '🏁 FULL-TIME'
 if re.search(r'^half.time:|end of the first half|half.time whistle|referee.*(?:ends|end of).*first half',s): return '⏸ HALF-TIME'
 if re.search(r'goal.*(?:ruled out|disallowed)',s): return '❌ GOAL DISALLOWED'
 if re.search(r'no penalty|no foul|penalty.*not awarded',s): return '📺 VAR DECISION — NO PENALTY' if 'var' in s else '🚫 NO PENALTY'
 if re.search(r'\bvar\b',s): return '📺 VAR REVIEW'
 if re.search(r'(?:minutes?|min\.) (?:of )?(?:added|injury|stoppage) time|(?:added|injury|stoppage) time.*(?:minutes?|min\.)',s): return '⏱️ ADDED TIME'
 if re.search(r'goal.line clearance|clear(?:s|ing|ed) (?:the ball )?off the line',s): return '🛡 Goal-line clearance'
 if re.search(r'woodwork|hits? the (?:\w+ )?(?:post|crossbar)|against the (?:near |far )?post|off the (?:post|bar)|onto the post',s): return '💥 Woodwork'
 if re.search(r'\binjur(?:y|ed|ies)\b|receive treatment|medical treatment|picking up a knock',re.sub(r'injury time','',s)): return '🤕 Injury'
 if re.search(r'\b(?:save|saved|saves)\b|keeper.*(?:stop|thwart)|couldn.t beat the keeper|comfortable for .*henderson|straight at (?:henderson|the keeper)|henderson.*(?:thwart|prepared|comfortable|make the stop)',s) or any(re.search(r'\b'+re.escape(k.lower())+r'\s+(?:blocks|denies|stops)',s) for k in keepers if k): return '🧤 Save'
 if re.search(r'shot.*(?:blocked|deflected|ready to block)|effort.*blocked|block.*(?:shot|effort)|shot.*defender.*(?:denies|body in the way)',s): return '🛡 Blocked shot'
 if re.search(r'wide of|shot wide|heads wide|over the (?:crossbar|bar)|off target|wrong side of the post|behind the goal|missing the top corner',s): return '🎯 Shot off target'
 if re.search(r'(?:caught|adjudged|flagged|given|called) offside|flag (?:for|is raised for) offside|signals? for offside|offside.*(?:whistle|flag)|offside!',s): return '🚫 Offside'
 if re.search(r'ball possession.*\d+\s*:\s*\d+',s): return '📊 Ball possession'
 if re.search(r'free kick',s): return '👟 Free kick'
 if re.search(r'\bfoul\b',s): return '⚠️ Foul'
 if re.search(r'corner (?:kick|flag)|(?:take|takes|awarded|win|wins|have|giving).*?\bcorner\b|corner for',s): return '🚩 Corner'
 return None

def factual(t,label):
 # Keep short factual extracts, not full commentary prose.
 names=re.findall(r"([\wÀ-ž’'-]+(?: [\wÀ-ž’'-]+){0,3}) \(([^()]+)\)",t)
 lines=['Players: '+', '.join(n+' ('+team+')' for n,team in names)] if names else []
 if not names and 'GOAL' in label:
  n=re.search(r'\b([A-Z][A-ZÀ-Ž]+) (?:LEVELS|SCORES|MAKES|PUTS)',t)
  if n: lines.append('Goalscorer: '+n[1].title())
 s=re.search(r'\b(\d+)\s*[-:]\s*(\d+)\b',t)
 if s and ('GOAL' in label or 'TIME' in label): lines.append('Score: '+s[1]+'–'+s[2])
 a=re.search(r'(\d+|five|four|three|six|seven|two|one)\s*(?:min\.|minutes?) of added time',t,re.I)
 if a: lines.append('Added time: '+a[1]+' min')
 return '\n'.join(lines) or label

def flash_name(v):
 raw=v.get('fullName') or v.get('listName') or v.get('name') or v.get('fieldName') or ''
 slug=(v.get('participant') or {}).get('url','')
 m=re.fullmatch(r'(.+) ([A-Z])\.',raw)
 if m:
  prefix=m[1].lower().replace(' ','-')+'-'
  if slug.startswith(prefix):
   given=slug[len(prefix):].split('-')
   if len(given)==1 and given[0].upper().startswith(m[2]): return given[0].title()+' '+m[1]
 return raw

def flash_parse(t,lineup=None,statistics=None,summary=''):
 out=[]; names={}; teams=[]; teamids=[]; running=[0,0]; goals=[]
 def emit(k,m,l,b): out.append((k,m,l,'FACTS:\n'+b))
 participants=(lineup or {}).get('eventParticipants',[])
 keepers=[]
 participants=sorted(participants,key=lambda p:p.get('type',{}).get('side')!='HOME')
 for p in participants:
  team=p['name']; teams.append(team); l=p.get('lineup') or {}; players={v['id']:v for v in l.get('players',[])}
  for k,v in players.items(): names[k]=flash_name(v) or k
  groups={v['groupType']:v['playerIds'] for v in l.get('groups',[]) if 'groupType' in v and 'playerIds' in v}
  for v in players.values():
   if any(r.get('title')=='Goalkeeper' for r in v.get('playerRoles',[])): keepers.append(flash_name(v))
  def listing(ids): return '\n'.join(str(players[k].get('number',''))+' '+names[k] for k in ids if k in players)
  if len(groups.get('STARTERS',[]))==11:
   emit('lineup-'+p['type']['side'].lower(),'PRE','📋 '+team+' — LINEUP','Formation: '+str((l.get('formation') or {}).get('name',''))+'\nManager: '+', '.join(flash_name(v) for v in (l.get('coaches') or {}).get('players',[]))+'\nStarting XI:\n'+listing(groups['STARTERS'])+'\nSubstitutes:\n'+listing(groups.get('SUBSTITUTES',[])))
 incidents={}
 for r in summary.split('~'):
  fields=[v.split('÷',1) for v in r.split('¬') if '÷' in v]; x=dict(fields); people=[]; cur=None
  for k,v in fields:
   if k=='IE': cur={'type':v}; people.append(cur)
   elif cur is not None: cur[k]=v
  if x.get('IB') and x.get('IA'):
   for kind in ('3','6','1','2'):
    if any(v['type']==kind for v in people): incidents.setdefault((x['IB'],kind),[]).append((x,people))
 def score(): return f'{teams[0]} {running[0]}–{running[1]} {teams[1]}' if len(teams)==2 else f'Score: {running[0]}–{running[1]}'
 entries=(statistics or {}).get('teamStats',{}).get('entries',[])
 # Team order comes from the response's ordered home/away entries, not alphabetical names.
 teamids=list(dict.fromkeys(v['teamId'] for v in entries if v.get('teamId')))
 # Do not publish ambiguous statistics if team order cannot be verified.
 if len(teams)!=2: teamids=[]
 def stats(stage):
  vals={(v['typeId'],v['teamId']):v['value'] for v in entries if v.get('eventStageId')==stage}
  labels={'ball_possession':'Ball possession','expected_goals':'Expected goals (xG)','goal_attempts':'Total shots','shots_on_goal':'Shots on target','shots_off_goal':'Shots off target','big_chances':'Big chances','corner_kicks':'Corners','yellow_cards':'Yellow cards','red_cards':'Red cards','touches_in_opposition_box':'Touches in opposition box'}
  return '\n'.join(label+': '+' – '.join(vals[k,i] for i in teamids) for k,label in labels.items() if len(teamids)==2 and all((k,i) in vals for i in teamids))
 for r in reversed(t.split('~')):
  x=dict(v.split('÷',1) for v in r.split('¬') if '÷' in v); txt=clean(x.get('MD','')); icon=x.get('MC',''); m=x.get('MB') or 'PRE'; low=txt.lower()
  if not txt: continue
  label={'soccer-ball':'⚽️ GOAL','y-card':'🟨 Yellow card','r-card':'🟥 Red card','substitution':'🔄 Substitution','injury':'🤕 Injury','time':'⏱️ ADDED TIME','lineup':'📋 Lineups'}.get(icon) or classify(txt,keepers) or ('🚩 Corner' if icon=='corner' else '📝 Match commentary')
  body=txt
  if label=='📊 Ball possession' and len(teams)==2:
   z=re.search(r'(\d+)\s*:\s*(\d+)',txt); body=f'{teams[0]} {z[1]}% – {z[2]}% {teams[1]}' if z else txt
  k=hashlib.sha256((x.get('MK','')+'|'+icon+'|'+txt).encode()).hexdigest()[:24]
  if 'match has just started' in low: label='▶️ KICK-OFF'; body=score()
  elif 'start of the second half' in low: label='▶️ SECOND HALF'; body=score()
  elif label=='⏸ HALF-TIME': body=score()+'\n'+stats(12)
  elif label=='🏁 FULL-TIME': body=score()+'\n'+'\n'.join(goals)+'\n'+stats(74)
  elif icon in ('soccer-ball','substitution'):
   kind='3' if icon=='soccer-ball' else '6'; candidates=incidents.get((m,kind),[]); hit=next(((v,ps) for v,ps in candidates if any(z.get('ICT')==txt for z in ps)),None)
   if hit is None and len(candidates)==1: hit=candidates[0]
   if hit:
    v,ps=hit; team=teams[int(v['IA'])-1] if len(teams)==2 else ''; by={z['type']:z for z in ps}
    def name(i):
     z=by.get(i,{}); return names.get(z.get('IM'),z.get('IF',''))
    if kind=='3':
     scorer=re.search(r'Goal!\s+(.+?) \(',txt,re.I); scorer=scorer[1] if scorer else name('3'); running=[int(v['INX']),int(v['IOX'])] if v.get('INX','').isdigit() and v.get('IOX','').isdigit() else running
     label='⚽️ GOAL FOR '+team.upper() if team else label; body=score()+'\nGoalscorer: '+scorer+('\nAssist: '+name('8') if name('8') else '')+'\n'+txt; goals.append(m+' '+scorer)
    else: body=team+'\nON: '+name('7')+'\nOFF: '+name('6')+'\n'+txt
   elif kind=='3' and x.get('ML','').isdigit() and x.get('MM','').isdigit():
    running=[int(x['ML']),int(x['MM'])]; body=score()+'\n'+txt
  emit(k,m,label,body.strip())
 return out

async def fot_fetch(client,mid):
 r=await client.get(FOT+'matchDetails',params={'matchId':mid}); r.raise_for_status(); d=r.json(); t={}
 g=d['general']; ticker=d['content'].get('liveticker') or {}
 if g.get('started') and 'en' in ticker.get('langs','').split(','):
  r=await client.get(FOT+'ltc',params={'ltcUrl':f'http://data.fotmob.com/webcl/ltc/gsm/{mid}_en.json.gz','teams':json.dumps(ticker['teams'],separators=(',',':'))}); r.raise_for_status(); t=r.json()
 return fot_parse(d,t)
async def flash_fetch(client,mid):
 if not re.fullmatch(r'[A-Za-z0-9]{8}',mid): raise ValueError('Invalid Flashscore ID')
 r=await client.get(FLASH+'df_lc_1_'+mid); r.raise_for_status()
 if 'MD÷' not in r.text: raise ValueError('No Flashscore commentary')
 text=r.text
 async def optional(url,as_json=False):
  try:
   q=await client.get(url); q.raise_for_status(); return q.json().get('data',{}).get('findEventById',{}) if as_json else q.text
  except Exception: return {} if as_json else ''
 base='https://224.ds.lsapp.eu/pq_graphql?'
 import asyncio
 l,st,su=await asyncio.gather(optional(base+urlencode({'_hash':'dlie2','eventId':mid,'projectId':224}),True),optional(base+urlencode({'_hash':'dts','eventId':mid,'providerId':101}),True),optional(FLASH+'df_sui_1_'+mid))
 return flash_parse(text,l,st,su)
