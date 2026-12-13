"""Automatic evidence of practice, not a rating of skill or a win probability."""
from __future__ import annotations
from collections import defaultdict
from datetime import datetime, timezone
from .personal_model import _normalize, DAY_MS


def build_familiarity(observations, now_ms=None):
    now_ms=int(datetime.now(timezone.utc).timestamp()*1000) if now_ms is None else now_ms
    rows,_=_normalize(observations,420,now_ms)
    grouped=defaultdict(list)
    for r in rows:
        if not r.get('synthetic'):
            grouped[(r['role'],r['champion'].casefold())].append(r)
    result={}
    for (role,champ),games in grouped.items():
        n=len(games)
        n90=sum(now_ms-r['end_ms']<=90*DAY_MS for r in games)
        n180=sum(now_ms-r['end_ms']<=180*DAY_MS for r in games)
        days=(now_ms-max(r['end_ms'] for r in games))/DAY_MS
        # Explicit selectable choice policy, not fitted mastery. A small
        # number of games isn't evidence of lack of skill, simply sparse data.
        status='practiced' if n90>=5 or (n180>=10 and days<=90) else 'historical' if n>=10 else 'limited'
        result.setdefault(role,{})[champ]={'champion':games[0]['champion'],'matches':n,'recent90':n90,'recent180':n180,
          'last_days':round(days,1),'status':status,'wins':sum(r['win'] is True for r in games),
          'outcomes':sum(r['win'] is not None for r in games),'notice':'Familiarità documentata; non misura la bravura.'}
    return result


def apply_policy(candidates, familiarity, roles, enabled=True, band=1.0):
    """All candidates remain available. A role is prioritized only if at least
    one documented practiced option is actually eligible in this draft.
    A saved pool is respected. Prefer recent practice only inside a bounded
    editorial band; no numerical bonus and no claim of empirical advantage.
    """
    roles=set(roles)
    for r in candidates:
        r['familiarity']={role:familiarity.get(role,{}).get(str(r.get(role) or '').casefold())
                          for role in ('adc','support') if r.get(role)}
    best=max((r['score'] for r in candidates),default=0)
    near=[r for r in candidates if best-r['score']<=band+1e-8]
    active_roles={role for role in roles if enabled and any((r['familiarity'].get(role) or {}).get('status')=='practiced' for r in near)}
    for r in candidates:
        practiced=sum((r['familiarity'].get(role) or {}).get('status')=='practiced' for role in active_roles)
        gap=round(best-r['score'],2);in_band=gap<=band+1e-8
        priority=practiced if in_band else 0
        missing=sorted(role for role in active_roles if (r['familiarity'].get(role) or {}).get('status')!='practiced')
        r['selection_policy']={'active':bool(active_roles),'practiced_roles':practiced,'priority':priority,'relevant_roles':len(active_roles),
                              'lower_priority_roles':missing,'within_band':in_band,'gap_to_best':gap,'band_points':band,
                              'label':'Pool praticato' if active_roles and in_band and not missing else 'Fuori fascia strategica' if active_roles and not in_band else 'Alternativa da valutare' if missing else 'Matchup libero',
                              'notice':'Priorità comfort entro '+str(band)+' punti editoriali dalla migliore opzione. Soglia di scelta esplicita, non un effetto stimato sul win rate; disattivabile nelle impostazioni.'}
    candidates.sort(key=lambda r:(-r['selection_policy']['priority'],-r['score'],r['adc'] or '',r['support'] or ''))
    return sorted(active_roles)
