"""SQLite store for actual Match-V5 JSON. No personal IDs are stored.

Historical exact-lane observations are descriptive, not a causal counter score.
Statistics NEVER change the v0.1 strategic ranking. Patches/regions are explicit.
"""
from __future__ import annotations
import hashlib
import json
import math
import re
import sqlite3
from pathlib import Path
from .timeline_frames import frame_near_15
from typing import Any

SCHEMA = '''
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT OR IGNORE INTO metadata VALUES ('schema_version','1');
CREATE TABLE IF NOT EXISTS games (
 match_hash TEXT PRIMARY KEY,
 patch TEXT NOT NULL,
 platform TEXT NOT NULL,
 queue INTEGER NOT NULL,
 duration INTEGER NOT NULL,
 start_time INTEGER,
 rank_band TEXT NOT NULL DEFAULT 'unknown',
 source TEXT NOT NULL DEFAULT 'Riot Match-V5 import'
);
CREATE TABLE IF NOT EXISTS lanes (
 match_hash TEXT NOT NULL REFERENCES games(match_hash) ON DELETE CASCADE,
 side INTEGER NOT NULL CHECK(side IN (100,200)),
 adc TEXT NOT NULL,
 support TEXT NOT NULL,
 enemy_adc TEXT NOT NULL,
 enemy_support TEXT NOT NULL,
 win INTEGER NOT NULL CHECK(win IN (0,1)),
 gold_diff_15 REAL,
 cs_diff_15 REAL,
 xp_diff_15 REAL,
 PRIMARY KEY(match_hash, side)
);
CREATE INDEX IF NOT EXISTS idx_lanes_champs ON lanes(adc,support,enemy_adc,enemy_support);
CREATE INDEX IF NOT EXISTS idx_games_filters ON games(patch,platform,queue);
'''


def connect(path: str | Path) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def _get_frame(timeline: dict | None, match_id: str) -> dict | None:
    if not timeline:
        return None
    if timeline.get('metadata',{}).get('matchId') != match_id:
        raise ValueError('Timeline e partita hanno ID diversi.')
    frames = timeline.get('info',{}).get('frames',[])
    # Riot frame timestamps are not exactly on each minute, and may drift.
    # This is a nearby observed snapshot, not exactly at 15:00.
    return frame_near_15(frames)


def import_match(db: sqlite3.Connection, payload: dict[str, Any], timeline: dict | None = None) -> str:
    if not isinstance(payload,dict): raise ValueError('Il file deve contenere un oggetto Match-V5.')
    metadata, info = payload.get('metadata',{}), payload.get('info',{})
    match_id = metadata.get('matchId','')
    if not re.fullmatch(r'[A-Z0-9]+_[0-9]+',match_id):
        raise ValueError('Match ID assente o non valido.')
    if info.get('queueId') != 420: return 'skipped_queue'
    duration = info.get('gameDuration',0)
    if not isinstance(duration,(int,float)) or not math.isfinite(duration): raise ValueError('Durata non valida.')
    # This is an analytical threshold, not official remake identification.
    if duration < 300: return 'skipped_short'
    if duration > 86400: raise ValueError('Durata fuori scala; sono attesi secondi.')
    version = info.get('gameVersion','')
    pieces = version.split('.')
    if len(pieces)<2 or not all(p.isdigit() for p in pieces[:2]): raise ValueError('Patch mancante o non valida.')
    patch = '.'.join(pieces[:2])
    participants = info.get('participants',[])
    if len(participants)!=10: return 'skipped_participants'
    teams={}
    for side in (100,200):
        group=[p for p in participants if p.get('teamId')==side]
        if len(group)!=5: return 'skipped_participants'
        a=[p for p in group if p.get('teamPosition')=='BOTTOM']
        s=[p for p in group if p.get('teamPosition')=='UTILITY']
        if len(a)!=1 or len(s)!=1: return 'skipped_roles'
        if not isinstance(a[0].get('win'),bool) or not isinstance(s[0].get('win'),bool):
            raise ValueError('Esito della partita non valido.')
        if a[0]['win'] != s[0]['win']: raise ValueError('Esiti discordanti nella stessa squadra.')
        for p in (a[0],s[0]):
            if not isinstance(p.get('championName'),str) or not p['championName']:
                raise ValueError('Nome del campione mancante.')
            if not isinstance(p.get('participantId'),int): raise ValueError('Participant ID non valido.')
        teams[side]=(a[0],s[0])
    if teams[100][0]['win']==teams[200][0]['win']: raise ValueError('Esiti delle due squadre incoerenti.')
    frame=_get_frame(timeline,match_id)
    digest=hashlib.sha256(match_id.encode()).hexdigest()
    exists=db.execute('SELECT 1 FROM games WHERE match_hash=?',(digest,)).fetchone()
    if exists:
        # A later timeline may fill previously missing metrics, without double counting.
        status='updated_timeline' if frame else 'duplicate'
    else:
        status='imported'
    def difference(side: int):
        if not frame or duration<900: return (None,None,None)
        pf=frame.get('participantFrames',{})
        us=pf.get(str(teams[side][0]['participantId']))
        them=pf.get(str(teams[300-side][0]['participantId']))
        if not us or not them: return (None,None,None)
        def val(obj,key):
            v=obj.get(key)
            if not isinstance(v,(int,float)) or not math.isfinite(v): raise ValueError('Metrica timeline non valida: '+key)
            return v
        gold=val(us,'totalGold')-val(them,'totalGold')
        cs=val(us,'minionsKilled')+val(us,'jungleMinionsKilled')-val(them,'minionsKilled')-val(them,'jungleMinionsKilled')
        xp=val(us,'xp')-val(them,'xp')
        return (gold,cs,xp)
    rows=[]
    for side in (100,200):
        a,s=teams[side]; e,f=teams[300-side]; g,c,x=difference(side)
        rows.append((digest,side,a['championName'],s['championName'],e['championName'],f['championName'],int(a['win']),g,c,x))
    with db:
        if not exists:
            db.execute('INSERT INTO games(match_hash,patch,platform,queue,duration,start_time) VALUES(?,?,?,?,?,?)',
                       (digest,patch,match_id.split('_')[0],420,int(duration),info.get('gameStartTimestamp')))
            db.executemany('INSERT INTO lanes VALUES(?,?,?,?,?,?,?,?,?,?)',rows)
        elif frame:
            for row in rows:
                db.execute('UPDATE lanes SET gold_diff_15=?, cs_diff_15=?, xp_diff_15=? WHERE match_hash=? AND side=?',
                           (*row[7:],digest,row[1]))
    return status


def wilson(wins: int, n: int, z: float = 1.96) -> tuple[float,float] | None:
    if not n: return None
    p=wins/n; divisor=1+z*z/n
    center=(p+z*z/(2*n))/divisor
    width=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/divisor
    return max(0,center-width), min(1,center+width)


def exact_stats(db: sqlite3.Connection, adc: str, support: str, enemy_adc: str, enemy_support: str,
                patch: str, platform: str, queue: int = 420, side: int | None = None) -> dict:
    """One fixed orientation per match. Never treat mirrored lanes as independent games."""
    if side not in (None,100,200): raise ValueError('Lato non valido.')
    query='''SELECT COUNT(*) n, COALESCE(SUM(l.win),0) wins,
             COUNT(l.gold_diff_15) timeline_n, AVG(l.gold_diff_15) gold_diff_15,
             AVG(l.cs_diff_15) cs_diff_15, AVG(l.xp_diff_15) xp_diff_15
             FROM lanes l JOIN games g USING(match_hash)
             WHERE l.adc=? AND l.support=? AND l.enemy_adc=? AND l.enemy_support=?
             AND g.patch=? AND g.platform=? AND g.queue=?'''
    args=[adc,support,enemy_adc,enemy_support,patch,platform,queue]
    if side is not None: query+=' AND l.side=?';args.append(side)
    row=dict(db.execute(query,args).fetchone())
    n,w=row['n'],row['wins']
    row.update({'adc':adc,'support':support,'enemy_adc':enemy_adc,'enemy_support':enemy_support,
                'patch':patch,'platform':platform,'queue':queue,'side':side,'rank_band':'unknown',
                'raw_win_rate':w/n if n else None,
                # Beta(1,1) smoothing is illustrative, not calibrated or adjusted for baseline.
                'smoothed_win_rate':(w+1)/(n+2) if n else None,
                'wilson95':wilson(w,n),
                'interpretation':'Descrittivo e non aggiustato per forza dei campioni, giocatori o altri ruoli. Non entra nel punteggio.'})
    return row


def export_aggregates(db: sqlite3.Connection, patch: str, platform: str) -> dict:
    groups=db.execute('''SELECT DISTINCT adc,support,enemy_adc,enemy_support FROM lanes
      JOIN games USING(match_hash) WHERE patch=? AND platform=? AND queue=420''',(patch,platform)).fetchall()
    rows=[exact_stats(db,*tuple(g),patch,platform) for g in groups]
    distinct=db.execute('SELECT COUNT(*) FROM games WHERE patch=? AND platform=? AND queue=420',(patch,platform)).fetchone()[0]
    return {'schema_version':1,'kind':'botlane-iq-descriptive-stats','source':'Riot Match-V5 local import',
            'patch':patch,'platform':platform,'queue':420,'rank_band':'unknown',
            'unique_matches':distinct,'rows':rows,
            'notice':'Le due prospettive della stessa partita non sono osservazioni indipendenti. Nessuna correzione causale o per livello.'}
