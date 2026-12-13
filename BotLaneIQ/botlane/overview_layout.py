"""Pure overview placement and presentation. No access to League or its memory."""
from __future__ import annotations

import math


def active_draft(snapshot, managed, age, status):
    return bool(managed and isinstance(snapshot, dict) and snapshot.get('connected')
                and snapshot.get('phase') == 'ChampSelect' and status == 'ChampSelect'
                and snapshot.get('queue_id') in (400,420,440) and isinstance(snapshot.get('session'),dict)
                and 0 <= age <= 15)


def dock_panel(client, work, preferred=(270, 670), minimum_width=222, gap=8, *, previous_side=None, size_step=1):
    """All coordinates use the same units; rectangles are left, top, right, bottom.

    Prefer an unused left gutter; right is next. If neither fits, stay at the
    least intrusive monitor edge (never center over the champion grid). Support
    negative monitor coordinates and the available area excluding the taskbar.
    """
    cl, ct, cr, cb = map(int, client)
    wl, wt, wr, wb = map(int, work)
    if wr <= wl or wb <= wt or cr <= cl or cb <= ct:
        raise ValueError('Rettangolo della finestra non valido.')
    gap = max(0, min(int(gap), (wr-wl)//8, (wb-wt)//8))
    w = max(1, min(int(preferred[0]), wr-wl-2*gap))
    h = max(1, min(int(preferred[1]), wb-wt-2*gap))
    minimum = max(1, min(w, int(minimum_width)))
    left = max(0, min(cl, wr)-wl-2*gap)
    right = max(0, wr-max(cr, wl)-2*gap)
    overlap = False
    available = {'left': left, 'right': right}
    if previous_side in available and available[previous_side] >= minimum:
        # Avoid left/right oscillation while the client is dragged. Keep the
        # existing gutter until it no longer has usable space.
        side = previous_side
        w = min(w, available[side])
    elif left >= w:
        side = 'left'
    elif right >= w:
        side = 'right'
    elif max(left,right) >= minimum:
        side = 'left' if left >= right else 'right'
        w = min(w, left if side=='left' else right)
    else:
        side = previous_side if previous_side in available else 'left' if left >= right else 'right'
        overlap = True
    # When a narrow gutter is changing, only resize at small width steps.
    # A pure translation must not trigger a complete Qt layout every frame.
    step = max(1, int(size_step))
    if w < int(preferred[0]) and w >= minimum and not overlap:
        w = max(minimum, (w // step) * step)
    if side == 'left':
        x = wl+gap if overlap else cl-gap-w
    else:
        x = wr-gap-w if overlap else cr+gap
    x = max(wl+gap,min(x,wr-gap-w))
    y = max(wt+gap,min(ct,wb-gap-h))
    return {'x':x,'y':y,'width':w,'height':h,'side':side,'overlap':overlap}


def candidate_title(item, names, mode):
    roles = ('adc','support') if mode == 'duo' else (mode,)
    ids = tuple(item.get(role) for role in roles if item.get(role))
    return ids, ' + '.join(names.get(c,c) for c in ids) or '—'


def compact_profile(item, mode):
    """Short, observed experience; never present the editorial score as a win rate."""
    roles = ('adc','support') if mode=='duo' else (mode,)
    parts = []
    for role in roles:
        if not item.get(role):continue
        f = item.get('familiarity',{}).get(role)
        p = item.get('personal_profiles',{}).get(role)
        prefix = ('ADC ' if role=='adc' else 'SUP ') if mode=='duo' else ''
        if f:
            wins,outcomes=f.get('wins'),f.get('outcomes')
            result=(f'{wins}V–{outcomes-wins}S · ' if type(wins) is int and type(outcomes) is int and 0<=wins<=outcomes and outcomes>0 else '')
            parts.append(prefix+result+str(f.get('recent90',0))+' /90g')
        elif p:
            parts.append(prefix+str(p.get('matches',0))+' partite')
        else:
            parts.append(prefix+'Storico non disponibile')
    return '  ·  '.join(parts)


def overview_caption(has_enemy, known_roles):
    if not has_enemy:return 'Blind pick'
    return 'Bot lane avversaria' if known_roles>=2 else 'Draft parziale'


def profile_rows(item, mode):
    """Observed history only, with compact text and the full meaning in a tooltip."""
    roles=('adc','support') if mode=='duo' else (mode,)
    rows={}
    for role in roles:
        if not item.get(role):continue
        f=(item.get('familiarity') or {}).get(role)
        p=(item.get('personal_profiles') or {}).get(role)
        if f:
            wins,total=f.get('wins'),f.get('outcomes')
            valid=type(wins) is int and type(total) is int and 0<=wins<=total and total>0
            result=f'{wins}V · {total-wins}S' if valid else 'Esiti n.d.'
            count=f.get('recent90',0)
            recent=f'{count} / 90g' if type(count) is int and count>=0 else 'Recenza n.d.'
            rows[role]=(result,recent,'Vittorie e sconfitte osservate nello storico importato. '+recent+' = partite negli ultimi 90 giorni; non probabilità di vittoria.')
        elif p:
            rows[role]=(str(p.get('matches',0))+' partite','', 'Partite utilizzabili nello storico personale; rendimento non necessariamente stimabile.')
        else:
            rows[role]=('Storico n.d.','','Nessun dato personale utilizzabile per questo campione e ruolo.')
    return rows



def overview_breakdown(item):
    """Four disjoint displayed groups of actual additive terms, in index points.

    Positive/negative matchup and wave terms are split into opportunity and
    risk. Specific synergy terms are assigned only to synergy. The personal
    bar is unavailable unless a personal ranking term really exists. No win
    probability, invented champion baseline, or extra comfort bonus.
    """
    groups={'matchup': [], 'personal': [], 'risk': [], 'synergy': []}
    for t in item.get('terms', []):
        value=t.get('points')
        if type(value) not in (int,float) or not math.isfinite(value):continue
        g=t.get('group')
        if g=='personal': key='personal'
        elif g=='synergy' or (g=='mechanics' and str(t.get('rule_id','')).startswith('synergy:')):key='synergy'
        elif g in ('matchup','lane','mechanics'):key='matchup' if value>=0 else 'risk'
        else:continue
        groups[key].append(value)
    return tuple((label,round(sum(groups[k]),2) if groups[k] or k!='personal' else None,tip) for k,label,tip in (
        ('matchup','Matchup','Contributi favorevoli di matchup, wave e controinterazioni.'),
        ('personal','Rendimento','Contributo del rendimento personale al punteggio, solo se applicato.'),
        ('risk','Rischi','Contributi sfavorevoli di matchup, wave e controinterazioni.'),
        ('synergy','Sinergia','Contributi di sinergia alleata effettivamente conteggiati. Il piano 2v2 può già includere la sinergia.'),
    ))


def result_view_key(rows,names,mode,empty_message,advice_fn):
    """Only displayed information is compared. Details still use the latest rows.

    This is intentionally small even when the ranking contains 1000 candidates.
    """
    if not rows:return (mode,False,empty_message)
    first=rows[0];advice=advice_fn(first)
    top=tuple((candidate_title(r,names,mode),f"{r['score']:.1f}") for r in rows[:3])
    return (mode,len(rows)>3,top,first.get('known_slots',0),bool(first.get('reference_ranking_applied')),
            tuple(profile_rows(first,mode).items()),overview_breakdown(first),advice['strength'],advice['risk'])


def demo_overview_rows():
    """Synthetic visual fixture, never passed to the live engine or saved."""
    return [
        {'adc':'Draven','support':'Leona','score':63.4,'known_slots':4,
         'familiarity':{'adc':{'wins':9,'outcomes':16,'recent90':11},'support':{'wins':18,'outcomes':31,'recent90':24}},
         'rule_evidence':[{'applied_points':1.0,'text':'Ingaggio e danno immediato per punire gli avversari.','caution':'Evita di ingaggiare nella wave nemica senza spazio per seguire.'}], 'terms':[{'group':'matchup','points':8.0,'label':'Finestra di ingaggio'},{'group':'lane','points':3.5,'label':'Pressione corsia'},{'group':'mechanics','points':-1.2,'rule_id':'counter:demo','label':'Poke avversario'},{'group':'synergy','points':3.1,'label':'Sinergia in all-in'}]},
        {'adc':'Jhin','support':'Nautilus','score':61.2,'known_slots':4,'terms':[]},
        {'adc':'MissFortune','support':'Renata','score':59.8,'known_slots':4,'terms':[]},
        {'adc':'Jinx','support':'Thresh','score':58.1,'known_slots':4,'terms':[]},
    ]
