"""Bounded, matchup-dependent editorial model, separate from the legacy audit engine.
Each side gets one viable trade route rather than the sum of all good traits.
No calibrated probabilities or population statistics are asserted here.
"""
from __future__ import annotations
from .engine import Engine, rounded

ROUTES = ('poke', 'engage', 'extended')
ROUTE_LABEL = {'poke': 'Pressione a distanza', 'engage': 'Ingaggio e burst', 'extended': 'Scambi prolungati'}


def _mean(*values):
    return sum(values) / len(values)


def _traits(champ):
    return {k:v/5 for k,v in champ['traits'].items()} if champ else None


def _lane(a, s):
    """Side capability in [0,1] from known roles only, full lane required."""
    # Engage reliability belongs to the initiator; carry follow-up is essential.
    # Buff, peel and sustain are alternative protective resources, not three bonuses.
    cover = max(s['peel'], s['buff'], s['sustain'])
    return {'poke': _mean(_mean(a['poke'],a['reach']), _mean(s['poke'],s['reach'])),
            'engage': max(s['engage'], a['engage']) * _mean(a['follow'], max(a['burst'],a['dps']), s['cc']),
            'extended': a['dps'] * (.55 + .45 * cover),
            'anti_poke': _mean(max(s['sustain'],s['peel']*.65), a['safety']),
            'anti_engage': _mean(max(a['mobility'],a['safety']), s['peel']),
            'anti_extended': _mean(max(a['burst'],a['dps']), max(s['peel'],s['sustain'])),
            'wave': _mean(a['wave'], max(s['wave'],s['poke']*.6))}


def _opportunities(us, them):
    # Defenses reduce the offensive channel they actually oppose. The floor
    # prevents any categorical 'hard counter' inferred from ordinal traits.
    return {route:us[route]*(1-.65*them['anti_'+route]) for route in ROUTES}


def _single(a, b):
    """For incomplete lanes compare only known champions; no imaginary partner."""
    def channels(x,y):
        return {'poke': _mean(x['poke'],x['reach'])*(1-.55*max(y['sustain'], y['safety'])),
                'engage': _mean(x['engage'],x['cc'])*(1-.55*max(y['mobility'],y['peel'],y['safety'])),
                'extended': max(x['dps'],x['burst'],x['buff'])*(1-.55*max(y['peel'],y['safety']))}
    return channels(a,b), channels(b,a)


def _best(routes):
    return max(ROUTES,key=lambda r:routes[r])


class StrategicEngine(Engine):
    """v0.5.0. Legacy Engine is retained unchanged for comparisons and regression."""
    def score(self, adc_id, support_id, d):
        old = super().score(adc_id, support_id, d)
        a,s,e,f = [_traits(self.champs.get(c)) for c in (adc_id,support_id,d['enemy_adc'],d['enemy_support'])]
        terms=[]
        def add(group,label,points,detail,**extra):
            terms.append(dict(group=group,label=label,points=rounded(points),detail=detail,sources=[],**extra))
        full=all(x is not None for x in (a,s,e,f))
        ally=_lane(a,s) if a and s else None
        enemy=_lane(e,f) if e and f else None
        evidence=old['rule_evidence']
        our_rules=[r for r in evidence if r['direction']=='synergy']
        counters=[r for r in evidence if r['direction']!='synergy']
        plan=None
        # When both sides are known, matchup contains the allied synergy and
        # the enemy's defense in the same comparison. No second generic synergy
        # score, nor additive four one-v-one duels.
        if full:
            own,opp=_opportunities(ally,enemy),_opportunities(enemy,ally)
            primary,threat=_best(own),_best(opp)
            base=10*(own[primary]-opp[threat])
            add('matchup','Piano di corsia · '+ROUTE_LABEL[primary],base,
                'Confronto fra il miglior tipo di scambio disponibile per ciascuna coppia. '
                'Il vantaggio di ingaggio, poke o scambio prolungato è ridotto dalle difese avversarie. '
                'Non si sommano i tre piani come tre bonus indipendenti.',
                family='poke' if primary=='poke' else 'catch' if primary=='engage' else 'extended')
            add('lane','Controllo della wave',2*(ally['wave']-enemy['wave']),
                'Pressione della coppia sulla wave: dipende anche da livelli, mana e gestione reale.')
            plan={'own_route':primary,'enemy_route':threat,'own':{k:rounded(v) for k,v in own.items()},
                  'enemy':{k:rounded(v) for k,v in opp.items()},'complete':True}
        else:
            # Equal per-role-pair budget, not four additive duel bonuses.
            comparisons=[]
            for x in (a,s):
                for y in (e,f):
                    if x and y:
                        own,opp=_single(x,y)
                        comparisons.append((own[_best(own)]-opp[_best(opp)],_best(own)))
            if comparisons:
                base=6*sum(x[0] for x in comparisons)/len(comparisons)
                add('matchup','Confronti parziali',base,'Solo i campioni noti sono confrontati, con budget medio. Nessun vantaggio attribuito a un alleato ipotetico.')
            if ally:
                primary=_best(ally)
                add('synergy','Piano comune · '+ROUTE_LABEL[primary],4*(ally[primary]-.5),
                    'Si considera il piano più coerente della coppia, non la somma di poke, ingaggio e protezione.',
                    family='engage' if primary=='engage' else 'poke' if primary=='poke' else 'protect')
                plan={'own_route':primary,'own':{k:rounded(ally[k]) for k in ROUTES},'complete':False}
        # Narrow interactions retain their original conditions, but one budget
        # per family/direction. Opposite-sign evidence is not erased. If a
        # positive generic channel and a specific rule overlap, replace the
        # matching generic contribution instead of adding it twice.
        by_group={}
        for r in evidence:
            direction=r['direction']; family=r.get('family','other')
            k=(direction,family)
            if k not in by_group or abs(r['applied_points'])>abs(by_group[k]['applied_points']):
                by_group[k]=r
        chosen=list(by_group.values())
        mass=sum(abs(r['applied_points']) for r in chosen)
        factor=min(1.,4.5/mass) if mass else 1.
        active={r['id']:rounded(r['applied_points']*factor) for r in chosen}
        for r in evidence:
            r['applied_points']=active.get(r['id'],0.)
        for term in terms:
            val=term['points']; family=term.get('family')
            if not family or not val:continue
            applicable=[]
            for r in chosen:
                q=active[r['id']]
                # Synergy and counter can both support the same route. A
                # favorable exact interaction is not credited twice.
                fam=r.get('family')
                compatible=(fam==family or (family=='catch' and fam=='engage') or
                            (family=='engage' and fam=='catch') or
                            (family=='extended' and fam=='protect'))
                if compatible and q*val>0:
                    applicable.append(q)
            if applicable:
                term['points']=rounded(val-(1 if val>0 else -1)*min(abs(val),sum(abs(q) for q in applicable)))
                term['detail']+=' Parte sovrapposta alle interazioni specifiche non conteggiata due volte.'
        for r in chosen:
            p=active[r['id']]
            original=next(t for t in old['terms'] if t.get('rule_id')==r['id'])
            terms.append({**original,'points':p,'detail':original['detail']+' Budget per famiglia limitato nel modello 0.5.'})
        # Goal preference remains small and explicit; it is not lane evidence.
        terms.extend(t for t in old['terms'] if t['group']=='goal')
        raw=rounded(50+sum(t['points'] for t in terms))
        old.update(score=raw,terms=terms,model_version='balanced-0.5',
                   lane_plan=plan,legacy_score=old['score'],evidence='euristica contestuale non validata')
        return old

    def knowledge_report(self):
        return {**super().knowledge_report(),'scoring_model':'balanced-0.5',
                'scoring_notice':'Budget per piano di corsia e interazioni, confronto simmetrico; non calibrato su dati di popolazione.'}
