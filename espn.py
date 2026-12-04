"""ESPN experimental adapter. Public read-only requests; no credentials or bypass."""
import re
from datetime import datetime, timezone
from urllib.parse import urlencode
BASE='https://site.api.espn.com/apis/site/v2/sports/soccer/'
HISTORY='401879222'
LEAGUES={'Premier League':'eng.1','English Premier League':'eng.1','FA Cup':'eng.fa','English FA Cup':'eng.fa','League Cup':'eng.league_cup','English League Cup':'eng.league_cup','UEFA Champions League':'uefa.champions','UEFA Europa League':'uefa.europa','UEFA Conference League':'uefa.europa.conf'}
def norm(s):
    s=re.sub(r'[^a-z0-9 ]','',str(s).lower()).strip()
    return {'chelsea fc':'chelsea','liverpool fc':'liverpool','manchester utd':'manchester united','tottenham':'tottenham hotspur','brighton':'brighton hove albion','brighton and hove albion':'brighton hove albion','wolverhampton':'wolverhampton wanderers','wolves':'wolverhampton wanderers'}.get(s,s)
def name(t): return t.get('displayName') or t.get('name') or ''
def sides(competitors): return {c.get('homeAway'):c for c in competitors}
def event_url(league,mid): return BASE+league+'/summary?'+urlencode({'event':mid})
def map_match(d,x):
    ids=[]
    for ev in d.get('events',[]):
        c=sides((ev.get('competitions') or [{}])[0].get('competitors',[]))
        try: ts=datetime.fromisoformat(ev['date'].replace('Z','+00:00')).timestamp()
        except (ValueError,KeyError): continue
        if abs(ts-x['ts'])<=3600 and all(norm(name(c.get(k,{}).get('team',{})))==norm(x[k]) for k in ('home','away')): ids.append(str(ev['id']))
    if len(set(ids))!=1: raise ValueError('ESPN: no unique matching fixture')
    return ids[0]
async def fetch_match(client,x,mid=None,league=None):
    league=league or LEAGUES.get(x['competition'])
    if not league: raise ValueError('ESPN: competition mapping unavailable')
    if not mid:
        date=datetime.fromtimestamp(x['ts'],timezone.utc).strftime('%Y%m%d')
        r=await client.get(BASE+league+'/scoreboard',params={'dates':date,'limit':100}); r.raise_for_status(); mid=map_match(r.json(),x)
    r=await client.get(event_url(league,mid)); r.raise_for_status(); d=r.json()
    h=(d.get('header',{}).get('competitions') or [{}])[0]; c=sides(h.get('competitors',[]))
    if str(h.get('id'))!=str(mid) or not all(norm(name(c.get(k,{}).get('team',{})))==norm(x[k]) for k in ('home','away')): raise ValueError('ESPN: match identity mismatch')
    return d,mid,league

def facts(*lines): return 'FACTS:\n'+'\n'.join(str(s) for s in lines if s)
def minute(s): return re.sub(r"(\d)'\+",r'\1+',s or '')
def events(d):
    h=(d.get('header',{}).get('competitions') or [{}])[0]; c=sides(h.get('competitors',[])); home=name(c.get('home',{}).get('team',{})); away=name(c.get('away',{}).get('team',{})); out=[]
    def add(k,m,t,*lines): out.append([str(k),m,t,facts(*lines)])
    for roster in d.get('rosters',[]):
        starters=[r for r in roster.get('roster',[]) if r.get('starter') is True]; bench=[r for r in roster.get('roster',[]) if r.get('starter') is False]
        if len(starters)!=11: continue
        def player(r): return ('#'+str(r['jersey'])+' ' if r.get('jersey') else '')+name(r.get('athlete',{}))
        add('lineup-'+roster.get('homeAway',''), 'PRE','📋 STARTING LINEUP',name(roster.get('team',{})), 'Formation: '+str(roster.get('formation','—')), '\n'.join(map(player,starters)), 'Substitutes: '+', '.join(map(player,bench)))
    seen=set(); goals=[]
    for item in sorted(d.get('commentary',[]),key=lambda q:q.get('sequence',0)):
        p=item.get('play') or {}; raw=item.get('text',''); low=raw.lower(); typ=p.get('type',{}).get('text',''); k='comment-'+str(item.get('sequence')) if not p.get('id') else str(p['id'])+'-'+str(item.get('sequence')); m=minute(item.get('time',{}).get('displayValue','')) or 'LIVE'; team=name(p.get('team',{})); players=[name(q.get('athlete',{})) for q in p.get('participants',[])]; players=[n for n in players if n]
        if k in seen: continue
        seen.add(k)
        score=re.search(r'(?:Goal!\s*|ends,?\s*|begins\s*)?'+re.escape(home)+r'\s+(\d+),\s*'+re.escape(away)+r'\s+(\d+)',raw,re.I) if home and away else None
        sl=f'{home} {score[1]}–{score[2]} {away}' if score else ''
        if typ=='Goal' or low.startswith('goal!'):
            if not players: continue
            assist=re.search(r'Assisted by ([^.]+)',raw,re.I)
            line=f'Scorer: {players[0]}'
            add(k,m,'⚽ GOAL — '+team,line,'Assist: '+assist[1] if assist else ('Assist: '+players[1] if len(players)>1 else ''),sl); goals.append(f'{m} {players[0]} ({team})'); continue
        if typ=='Substitution' and len(players)>=2:
            add(k,m,'🔄 SUBSTITUTION',team,'ON: '+players[0],'OFF: '+players[1]); continue
        if 'first half begins' in low: add(k,"0'",'Kick-off',home+' vs '+away); continue
        if 'first half ends' in low: add(k,'HT','Half-time',sl); continue
        if 'second half begins' in low: add(k,"46'",'Second half begins',sl); continue
        if 'match ends' in low or 'second half ends' in low or typ=='End Regular Time': continue
        if 'added time' in low:
            n=re.search(r'(\d+) minutes?',low)
            if n: add(k,m,'⏱️ ADDED TIME','Minutes: '+n[1])
            continue
        if 'var' in low and re.search(r'\bvar\b',low):
            decision=next((v for pattern,v in [('no penalty','No penalty'),('no goal','No goal'),('goal disallowed','Goal disallowed'),('goal confirmed','Goal confirmed'),('penalty confirmed','Penalty confirmed')] if pattern in low),'Review / decision not identified')
            add(k,m,'📺 VAR',decision,team,', '.join(players)); continue
        labels={'Corner Awarded':'🚩 CORNER','Foul':'⚠️ FOUL','Shot Blocked':'🛡️ BLOCKED SHOT','Shot Off Target':'🎯 SHOT OFF TARGET','Shot On Target':'🥅 SHOT ON TARGET','Offside':'🚫 OFFSIDE','Yellow Card':'🟨 YELLOW CARD','Red Card':'🟥 RED CARD','Start Delay':'Play delayed','End Delay':'Play resumes'}
        if typ not in labels: continue
        label=labels[typ]; pl=', '.join(players)
        if typ=='Foul' and 'wins a free kick' in low: label='👟 FREE KICK'; team=''; pl=raw.split(' wins a free kick',1)[0]
        if typ=='Shot On Target' and 'saved' in low: label='🧤 SAVE'
        if re.search(r'hits the (?:bar|post|crossbar)|hits the woodwork',low): label='💥 WOODWORK'
        add(k,m,label,team,pl)
    if h.get('status',{}).get('type',{}).get('completed') and home and away and all(c.get(s,{}).get('score') is not None for s in ('home','away')):
        stats={r.get('homeAway'):{q['name']:q.get('displayValue') for q in r.get('statistics',[]) if 'name' in q} for r in d.get('boxscore',{}).get('teams',[])}; lines=[]
        for key,label in [('possessionPct','Possession'),('totalShots','Shots'),('shotsOnTarget','Shots on target'),('wonCorners','Corners'),('foulsCommitted','Fouls'),('yellowCards','Yellow cards'),('redCards','Red cards'),('saves','Saves'),('accuratePasses','Accurate passes')]:
            a,b=(stats.get(s,{}).get(key) for s in ('home','away'))
            if a is not None and b is not None: lines.append(f'{label}: {a}–{b}'+('%' if key=='possessionPct' else ''))
        add('final','FT','🏁 FULL-TIME',f"{home} {c['home']['score']}–{c['away']['score']} {away}",'Scorers: '+ '; '.join(goals) if goals else '', '\n'.join(lines))
    return out
