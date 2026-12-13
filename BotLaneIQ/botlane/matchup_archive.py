"""Deduplicated anonymous lane samples from complete ranked Match-V5 details.
Personal-history samples and explicitly imported reference cohorts are separate.
No PUUID, player name, token or raw payload is retained. The API does not provide
historic rank here: it stays unknown, not the player's present rank.
"""
from __future__ import annotations
from contextlib import contextmanager
from pathlib import Path
import hashlib, json, math, re, sqlite3, time
from collections import Counter, defaultdict
from .storage import wilson

SCHEMA='''CREATE TABLE IF NOT EXISTS lane_games(
 digest TEXT PRIMARY KEY, platform TEXT NOT NULL, patch TEXT NOT NULL, queue INTEGER NOT NULL,
 start_ms INTEGER NOT NULL, duration_seconds INTEGER NOT NULL,
 blue_adc TEXT NOT NULL, blue_support TEXT NOT NULL, red_adc TEXT NOT NULL, red_support TEXT NOT NULL,
 blue_win INTEGER NOT NULL CHECK(blue_win IN(0,1)), source TEXT NOT NULL,
 received_ms INTEGER NOT NULL);
 CREATE INDEX IF NOT EXISTS lane_context ON lane_games(platform,patch,start_ms);'''


def digest_id(match_id):
    if not isinstance(match_id,str) or not re.fullmatch(r'[A-Z0-9]+_[0-9]+',match_id):raise ValueError('Match ID non valido.')
    return hashlib.sha256(match_id.encode()).hexdigest()


class MatchupArchive:
    def __init__(self,path,source):
        if source not in ('personal_history','reference_import'):raise ValueError('Coorte non valida.')
        self.path=Path(path);self.source=source

    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=10);db.row_factory=sqlite3.Row
        try:
            db.executescript(SCHEMA)
            yield db
        finally:db.close()

    def has(self,match_id):
        with self.connect() as db:return bool(db.execute('SELECT 1 FROM lane_games WHERE digest=?',(digest_id(match_id),)).fetchone())

    def record(self,payload,timeline=None):
        if not isinstance(payload,dict):raise ValueError('Partita Match-V5 non valida.')
        metadata=payload.get('metadata',{});info=payload.get('info',{})
        if not isinstance(metadata,dict) or not isinstance(info,dict):raise ValueError('Oggetto Match-V5 incompleto.')
        if payload.get('_synthetic') or metadata.get('synthetic'):return 'skipped_synthetic'
        if info.get('queueId')!=420:return 'skipped_queue'
        mid=metadata.get('matchId');digest=digest_id(mid)
        duration=info.get('gameDuration');start=info.get('gameStartTimestamp')
        # Do not train on remakes / short games. Five-minute personal history
        # has a different purpose; the reference model requires a real lane.
        if type(duration) not in (int,float) or not math.isfinite(duration) or not 900<=duration<=86400:return 'skipped_duration'
        if type(start) is not int or start<=0 or start+duration*1000>int(time.time()*1000)+60000:return 'skipped_time'
        version=info.get('gameVersion')
        if not isinstance(version,str) or not re.match(r'^\d+\.\d+(?:\.|$)',version):return 'skipped_patch'
        patch='.'.join(version.split('.')[:2]);platform=mid.split('_')[0]
        if info.get('platformId') and str(info['platformId']).upper()!=platform:return 'skipped_platform'
        parts=info.get('participants')
        if not isinstance(parts,list) or len(parts)!=10 or any(not isinstance(p,dict) for p in parts):return 'skipped_roles'
        champs=[];wins=[]
        for side in (100,200):
            team=[p for p in parts if p.get('teamId')==side]
            if len(team)!=5 or any(type(p.get('win')) is not bool for p in team) or len({p['win'] for p in team})!=1:return 'skipped_outcome'
            wins.append(team[0]['win'])
            for role in ('BOTTOM','UTILITY'):
                rows=[p for p in team if p.get('teamPosition')==role]
                if len(rows)!=1:return 'skipped_roles'
                name=rows[0].get('championName')
                if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9_]{1,64}',name):return 'skipped_champion'
                champs.append(name)
        if len(set(champs))!=4 or wins[0]==wins[1]:return 'skipped_outcome'
        values=(digest,platform,patch,420,start,int(duration),*champs,int(wins[0]),self.source,int(time.time()*1000))
        return self._insert(values)

    def _insert(self,values):
        with self.connect() as db, db:
            previous=db.execute('SELECT * FROM lane_games WHERE digest=?',(values[0],)).fetchone()
            if previous:
                if tuple(previous)[:12]!=values[:12]:raise ValueError('Partita duplicata con dati discordanti.')
                return 'duplicate'
            db.execute('INSERT INTO lane_games VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',values)
        return 'imported'

    def record_observation(self,row):
        # Validated context from an older personal import; never use as a
        # supposedly independent reference cohort. Preserve blue orientation.
        if self.source!='personal_history':raise ValueError('Contesto personale fuori coorte.')
        if row.get('synthetic'):return 'skipped_synthetic'
        if row.get('queue')!=420:return 'skipped_queue'
        ctx=row.get('context') or {};side=ctx.get('team_id')
        if side not in (100,200) or ctx.get('version')!=1:return 'missing_context'
        if not 900<=row.get('duration_seconds',0)<=86400:return 'skipped_duration'
        champs=[ctx.get(k) for k in ('ally_adc','ally_support','enemy_adc','enemy_support')]
        if any(not isinstance(c,str) or not re.fullmatch(r'[A-Za-z0-9_]{1,64}',c) for c in champs) or len(set(champs))!=4:return 'skipped_roles'
        if type(row.get('win')) is not bool:return 'skipped_outcome'
        if side==200:champs=champs[2:]+champs[:2]
        start=row.get('start_ms');patch=row.get('patch');mid=row.get('match_id');digest=digest_id(mid)
        if type(start) is not int or start<=0 or start+row['duration_seconds']*1000>int(time.time()*1000)+60000:return 'skipped_time'
        if not isinstance(patch,str) or not re.fullmatch(r'\d+\.\d+',patch):return 'skipped_patch'
        return self._insert((digest,mid.split('_')[0],patch,420,start,int(row['duration_seconds']),*champs,int(row['win'] if side==100 else not row['win']),self.source,int(time.time()*1000)))

    def summary(self):
        with self.connect() as db:
            contexts=[dict(r) for r in db.execute('''SELECT platform,patch,queue,source,COUNT(*) AS matches,
                MIN(start_ms) AS first_ms,MAX(start_ms) AS last_ms FROM lane_games
                WHERE source=? GROUP BY platform,patch,queue,source ORDER BY last_ms DESC''',(self.source,))]
        for row in contexts:row['rank_band']='unknown'
        return {'source':self.source,'matches':sum(r['matches'] for r in contexts),'contexts':contexts,
                'notice':'Una riga per partita. Rango storico sconosciuto. Campione selezionato, non rappresentativo automaticamente del meta.'}

    def rows(self,platform,patch,*,limit=200000):
        with self.connect() as db:
            rows=[dict(r) for r in db.execute('''SELECT * FROM lane_games WHERE platform=? AND patch=? AND queue=420 AND source=?
                ORDER BY start_ms,digest LIMIT ?''',(platform,patch,self.source,limit+1))]
        if len(rows)>limit:raise ValueError('Campione oltre il limite di questa build: usa un estratto autorizzato più piccolo.')
        return rows

    def import_files(self,paths):
        if not 1<=len(paths)<=10000:raise ValueError('Seleziona da 1 a 10000 file Match-V5.')
        counts=Counter()
        for path in paths:
            try:
                path=Path(path)
                if path.stat().st_size>30_000_000:raise ValueError('File troppo grande.')
                payload=json.loads(path.read_text(encoding='utf-8-sig'))
                # One JSON object per match; no guessed CSV schema or aggregated provider numbers.
                counts[self.record(payload)]+=1
            except (OSError,ValueError,TypeError,AttributeError,sqlite3.Error):counts['invalid']+=1
        return {'counts':dict(counts),'coverage':self.summary()}


class DescriptiveIndex:
    """One context; oriented counts from each side, never sum them as samples.
    Exact four-champion counts and lane pair counts are different measures.
    """
    def __init__(self,rows,platform,patch,source):
        self.context={'platform':platform,'patch':patch,'queue':420,'rank_band':'unknown','source':source,'matches':len(rows)}
        self.counts=defaultdict(lambda:[0,0])
        for r in rows:
            a,s,e,f=r['blue_adc'],r['blue_support'],r['red_adc'],r['red_support']
            for lane,win in (((a,s,e,f),r['blue_win']),((e,f,a,s),1-r['blue_win'])):
                a1,s1,e1,f1=lane
                for key in (('exact',*lane),('pair',a1,s1),('adc_vs_adc',a1,e1),('support_vs_support',s1,f1),
                            ('adc_vs_support',a1,f1),('support_vs_adc',s1,e1)):
                    counter=self.counts[key];counter[0]+=1;counter[1]+=win
    def stats(self,key):
        n,w=self.counts.get(key,(0,0))
        if not n:return None
        return {'n':n,'wins':w,'rate':round(w/n,4),'wilson95':list(wilson(w,n))}
    def describe(self,a,s,e,f):
        data={}
        for label,key in [('exact',('exact',a,s,e,f)),('pair',('pair',a,s)),('adc_vs_adc',('adc_vs_adc',a,e)),
                          ('support_vs_support',('support_vs_support',s,f)),('adc_vs_support',('adc_vs_support',a,f)),('support_vs_adc',('support_vs_adc',s,e))]:
            if all(key[1:]):data[label]=self.stats(key)
        return {'context':self.context,'stats':data,'notice':'Risultati osservati, non aggiustati per forza, elo o giocatori; conteggi correlati, non sommabili.'}
