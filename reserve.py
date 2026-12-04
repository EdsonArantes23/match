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
  return '\n'.join(f"{v['title']}: {v['stats'][0]} – {v['stats'][1]}" for group in groups[:1] for v in group.get('stats',[]) if len(v.get('stats',[]))==2)
 def namescore(v): return f"{teams[0]['name']} {v[0]}–{v[1]} {teams[1]['name']}"
 running=[0,0]; lastgoal=None; ht=False; second=False; added=set()
 events=list(reversed(t.get('events',[])))
 for x in events:
  ty=x.get('type'); tm=x.get('time') or {}; txt=clean(x.get('text') or '')
  main=re.sub(r'[^0-9]','',str(tm.get('main',''))); extra=tm.get('added') or ''; m=main+str(extra)+"'" if main else 'PRE'
  ps=x.get('players') or []; side=x.get('teamEvent'); team=teams[0 if side=='home' else 1]['name'] if side in ('home','away') else ''
  if ps: team=next((v['name'] for v in teams if v['id']==ps[0].get('teamId')),team)
  ns=[v.get('name','') for v in ps]; k=x['messageId']; low=txt.lower()
  if ty=='AS':
   if lastgoal is not None and ns and out[lastgoal][1]==m:
    old=out[lastgoal]; out[lastgoal]=(*old[:3],old[3]+'\nAssist: '+ns[0])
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
  if ty=='post_match summary': continue
  if re.match(r'^full.time:',low): continue
  if re.match(r'^half.time:',low):
   for v in facts:
    if v.get('type')=='AddedTime' and v.get('time')==45 and 45 not in added: emit('added-45',"45'",'⏱️ ADDED TIME',str(v.get('minutesAddedInput'))+' min'); added.add(45)
   emit(k,m,'⏸ HALF-TIME',namescore(running)+'\n'+stats('FirstHalf')); ht=True; continue
  if 'back underway' in low or 'second half begins' in low:
   if not second: emit(k,m,'▶️ SECOND HALF',namescore(running)); second=True
   continue
  if not txt: continue
  label=classify(txt) or ('💥 Woodwork' if re.search(r'hits? the (?:post|bar)|off the (?:post|bar)',low) else '🔥 Chance' if ty=='highlight' else '📝 Match commentary')
  if label in ('🏁 FULL-TIME','⏸ HALF-TIME'): label='📝 Match commentary'
  if label=='⏱️ ADDED TIME': added.add(int(main or 90))
  if not main: m='HT' if ht else 'PRE'
  emit(k,m,label,txt)
 if g.get('finished'):
  emit('final','FT','🏁 FULL-TIME',score+'\n'+stats('All'))
 return out

def classify(t):
 s=t.lower()
 for pat,label in [(r'full.time|game is over','🏁 FULL-TIME'),(r'half.time|end of the first half','⏸ HALF-TIME'),(r'added time|injury time.*minutes','⏱️ ADDED TIME'),(r'goal.*(?:ruled out|disallowed)','❌ GOAL DISALLOWED'),(r'\bvar\b','📺 VAR REVIEW'),(r'blocked','🛡 Blocked shot'),(r'\bsav(?:e|ed|es)\b','🧤 Save'),(r'wide|over the crossbar|off target','🎯 Shot off target'),(r'\boffside\b','🚫 Offside'),(r'free kick','👟 Free kick'),(r'\bfoul\b','⚠️ Foul'),(r'corner','🚩 Corner')]:
  if re.search(pat,s): return label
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

def flash_parse(t):
 out=[]
 for r in reversed(t.split('~')):
  x=dict(v.split('÷',1) for v in r.split('¬') if '÷' in v); txt=x.get('MD',''); icon=x.get('MC','')
  if not txt: continue
  label={'soccer-ball':'⚽️ GOAL','y-card':'🟨 Yellow card','r-card':'🟥 Red card','substitution':'🔄 Substitution','corner':'🚩 Corner','injury':'🤕 Injury','time':'⏱️ ADDED TIME','lineup':'📋 Lineups'}.get(icon) or classify(txt)
  if not label: label='📝 Match commentary'
  body=clean(txt)
  if icon=='soccer-ball' and x.get('ML') is not None and x.get('MM') is not None: body+='\nScore: '+x['ML']+'–'+x['MM']
  k=hashlib.sha256((x.get('MK','')+'|'+icon+'|'+txt).encode()).hexdigest()[:24]; out.append((k,x.get('MB') or 'PRE',label,'FACTS:\n'+body))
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
 return flash_parse(r.text)
