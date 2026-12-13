"""Reference scoring engine. Scores are heuristic indices, never win probabilities.

No network, no League process access, no hidden player information. knowledge.json
contains all editorial inputs. The desktop app and local web view both call this Python implementation.
"""
from __future__ import annotations
import json
import math
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

def load_knowledge(path: str | Path | None = None) -> dict:
    data = json.loads(Path(path or ROOT / 'data/knowledge.json').read_text(encoding='utf-8'))
    validate_knowledge(data)
    return data


def validate_knowledge(data: dict) -> None:
    """Reject corrupt editorial inputs before they can influence a ranking."""
    if data.get('schema_version') != 1:
        raise ValueError('Versione del database non supportata.')
    ids = set()
    for c in data['champions']:
        if c['id'] in ids:
            raise ValueError('ID campione duplicato.')
        ids.add(c['id'])
        if set(c['traits']) != set(data['traits']):
            raise ValueError('Tratti incompleti: ' + c['id'])
        for value in c['traits'].values():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 5:
                raise ValueError('Tratto fuori scala: ' + c['id'])
        if not c.get('roles') or any(role not in ('adc', 'apc', 'support') for role in c['roles']):
            raise ValueError('Ruolo strategico non valido: '+c['id'])
        if 'difficulty' in c:
            for key in ('mechanical', 'decision'):
                if type(c['difficulty'].get(key)) is not int or not 1 <= c['difficulty'][key] <= 5:
                    raise ValueError('Difficoltà fuori scala: '+c['id'])
    rule_ids, semantic_keys = set(), set()
    by_id = {c['id']: c for c in data['champions']}
    for kind in ('synergies', 'counters'):
        for r in data[kind]:
            if r['a'] not in ids or r['b'] not in ids or r['a'] == r['b']:
                raise ValueError('Regola riferita a campione sconosciuto o a se stesso.')
            if r['id'] in rule_ids:
                raise ValueError('ID regola duplicato.')
            rule_ids.add(r['id'])
            value = r['weight']
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 8:
                raise ValueError('Peso della regola non valido.')
            if kind == 'synergies' and (not set(by_id[r['a']]['roles']) & {'adc', 'apc'} or 'support' not in by_id[r['b']]['roles']):
                raise ValueError('La sinergia deve collegare carry e support.')
            if data.get('knowledge_version'):
                families = ('engage', 'poke', 'protect') if kind == 'synergies' else ('catch', 'poke')
                if r.get('family') not in families:
                    raise ValueError('Famiglia della regola non valida.')
                key = (kind, r['a'], r['b'], r['family'])
                if key in semantic_keys:
                    raise ValueError('Regola duplicata per coppia e famiglia.')
                semantic_keys.add(key)
                for field in ('text', 'caution', 'phase', 'reviewed_at', 'status'):
                    if not isinstance(r.get(field), str) or not r[field].strip():
                        raise ValueError('Regola senza '+field+'.')
                for field in ('conditions', 'abilities', 'sources'):
                    if not isinstance(r.get(field), list) or not r[field] or any(not isinstance(x, str) or not x.strip() for x in r[field]):
                        raise ValueError('Regola senza '+field+'.')
    for value in data['weights'].values():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError('Peso del motore non valido.')


def rounded(value: float) -> float:
    """Use the same rounding convention as JavaScript (including ties)."""
    return math.floor(value * 100 + 0.5) / 100


class Engine:
    def __init__(self, data: dict | None = None) -> None:
        self.data = data or load_knowledge()
        validate_knowledge(self.data)
        self.champs = {c['id']: c for c in self.data['champions']}
        self.w = self.data['weights']
        self.official = dict(self.champs)
        try:
            for c in json.loads((ROOT/'data/champions_official.json').read_text(encoding='utf-8'))['champions']:
                # Strategic profiles do not carry the numeric Riot champion ID.
                # Preserve their richer fields while importing the official key,
                # required by champion-select snapshots and history matching.
                self.official[c['id']] = {**c, **self.champs.get(c['id'], {}), 'key': c['key']}
        except (OSError, ValueError, KeyError):
            pass

    def knowledge_report(self) -> dict:
        """Coverage and provenance, without pretending every pairing was reviewed."""
        carries = [c for c in self.champs.values() if set(c['roles']) & {'adc', 'apc'}]
        supports = [c for c in self.champs.values() if 'support' in c['roles']]
        combinations = sum(a['id'] != s['id'] for a in carries for s in supports)
        reviewed = {(r['a'], r['b']) for r in self.data['synergies']}
        return {'version': self.data.get('knowledge_version', self.data['app_version']),
                'champion_profiles': len(self.champs), 'official_champions': len(self.official),
                'carry_profiles': len(carries), 'support_profiles': len(supports),
                'specific_synergies': len(self.data['synergies']),
                'directed_counter_interactions': len(self.data['counters']),
                'possible_carry_support_pairs': combinations,
                'reviewed_synergy_pairs': len(reviewed),
                'synergy_pairs_without_specific_review': combinations-len(reviewed),
                'difficulty_profiles': sum('difficulty' in c for c in self.champs.values()),
                'metadata': self.data['metadata'],
                'notice': 'Le regole sono interpretazioni condizionate del kit. Assenza di regola specifica significa confronto non revisionato, non parità. Nessun win rate globale incluso.'}

    def normalize(self, draft: dict[str, Any]) -> dict:
        d = {'mode':'duo', 'enemy_adc':None, 'enemy_support':None,
             'ally_adc':None, 'ally_support':None, 'bans':[], 'taken':[],
             'adc_pool':[], 'support_pool':[], 'include_apc':False, 'goal':'balanced'}
        if draft.get('mastery_adc') or draft.get('mastery_support'):
            raise ValueError('I voti manuali di padronanza non sono supportati. Usa il profilo automatico.')
        d.update({k:v for k,v in draft.items() if k not in ('mastery_adc','mastery_support')})
        if d['mode'] not in ('adc','support','duo'):
            raise ValueError('Modalità non valida.')
        if type(d['include_apc']) is not bool:
            raise ValueError('include_apc deve essere booleano.')
        if d['goal'] not in ('balanced','lane','safe','scale'):
            raise ValueError('Obiettivo non valido.')
        # The role being recommended cannot also be fixed.
        if d['mode'] == 'adc': d['ally_adc'] = None
        if d['mode'] == 'support': d['ally_support'] = None
        for key in ('enemy_adc','enemy_support','ally_adc','ally_support'):
            d[key] = d[key] or None
            if d[key] and d[key] not in self.official:
                raise ValueError('Campione non presente nel catalogo: ' + str(d[key]))
        fixed = [d[k] for k in ('enemy_adc','enemy_support','ally_adc','ally_support') if d[k]]
        if len(set(fixed)) != len(fixed):
            raise ValueError('Lo stesso campione occupa più di uno slot.')
        for key in ('bans','taken','adc_pool','support_pool'):
            if not isinstance(d[key], list): raise ValueError('Lista non valida: ' + key)
            if any(x not in (self.official if key in ('bans','taken') else self.champs) for x in d[key]): raise ValueError('Campione sconosciuto in ' + key)
            d[key] = list(dict.fromkeys(d[key]))
        if set(fixed) & set(d['bans']):
            raise ValueError('Un campione selezionato è anche bannato.')
        for key in ('ally_adc','ally_support'):
            if d[key] and d[key] not in self.champs:
                raise ValueError('Scheda strategica alleata non disponibile: '+d[key])
        if d['ally_adc'] and not any(r in self.champs[d['ally_adc']]['roles'] for r in ('adc','apc')):
            raise ValueError('Il carry bloccato non ha un profilo carry nel catalogo.')
        if d['ally_support'] and 'support' not in self.champs[d['ally_support']]['roles']:
            raise ValueError('Il support bloccato non ha un profilo support nel catalogo.')
        return d

    def _duel(self, x: dict, y: dict, weight: float) -> tuple[float, float]:
        a, b = x['traits'], y['traits']
        def poke(p: dict, q: dict) -> float:
            return p['poke'] * (5-q['sustain']) / 25 + max(0,p['reach']-q['reach']) / 10
        def catch(p: dict, q: dict) -> float:
            return p['engage'] * (5-q['mobility']) / 25 + p['cc'] * (5-q['safety']) / 50
        return (weight*self.w['duel_poke']*(poke(a,b)-poke(b,a)),
                weight*self.w['duel_catch']*(catch(a,b)-catch(b,a)))

    def _difficulty(self, A: dict | None, S: dict | None, E: dict | None, F: dict | None,
                    rules: list[dict]) -> dict:
        """Describe execution requirements; never convert difficulty into skill."""
        champions = {}
        for role, champion in (('adc', A), ('support', S)):
            champions[role] = ({'champion': champion['id'], **champion.get('difficulty', {})}
                               if champion else None)
        factors = []
        enemies = [x for x in (E,F) if x]
        if A:
            for enemy in enemies:
                t = enemy['traits']
                if max(t['engage'],t['cc']) >= 4 and max(A['traits']['mobility'],A['traits']['safety']) <= 2:
                    factors.append({'kind':'positioning','demand':'alta','against':enemy['id'],
                                    'detail':'Carry con poche vie di fuga contro i controlli di '+enemy['name']+': serve conservare distanza e protezione.'})
            if enemies and max(x['traits']['poke'] for x in enemies) >= 4 and A['traits']['reach'] <= 2:
                factors.append({'kind':'lane_access','demand':'alta',
                                'detail':'Portata ridotta contro pressione a distanza: farm e ingresso richiedono gestione di wave e risorse.'})
        for r in rules:
            if r['direction']=='adverse':
                factors.append({'kind':'counter_timing','demand':'alta' if r.get('execution',3)>=4 else 'media',
                                'rule_id':r['id'],'detail':r['text']+' '+r['caution'],
                                'conditions':r.get('conditions',[])})
        complete = all(x is not None for x in (A,S,E,F))
        if not enemies:
            label = 'non valutabile'
        elif any(x['demand']=='alta' for x in factors):
            label = 'richieste elevate'
        elif factors:
            label = 'richieste specifiche'
        else:
            label = 'nessuna criticità specifica rilevata'
        synergies = [r for r in rules if r['direction']=='synergy']
        coordination = max((r.get('coordination',3) for r in synergies), default=None)
        return {'champions':champions,
                'coordination':{'level':coordination,'scale':'1–5 editoriale',
                                'status':'reviewed_conditionally' if coordination is not None else 'not_reviewed'},
                'matchup':{'label':label,'draft_complete':complete,'factors':factors,
                           'notice':'Richieste del matchup inferite dai kit; non misurano probabilità di vittoria o abilità personale. Draft incompleto: possono mancare altre minacce.' if not complete else
                                    'Richieste del matchup inferite dai kit; nessuna criticità rilevata non significa corsia facile.'},
                'changes_score':False}

    def score(self, adc_id: str | None, support_id: str | None, d: dict) -> dict:
        A, S, E, F = [self.champs.get(x) for x in (adc_id,support_id,d['enemy_adc'],d['enemy_support'])]
        a,s,e,f = [x['traits'] if x else None for x in (A,S,E,F)]
        terms: list[dict] = []
        def add(group: str, label: str, points: float, detail: str = '', source: list | None = None, **extra) -> None:
            terms.append({'group':group,'label':label,'points':rounded(points),'detail':detail,'sources':source or [], **extra})
        mechanic_terms = []
        pair_rules = [r for r in self.data['synergies'] if adc_id == r['a'] and support_id == r['b']]
        for r in pair_rules:
            mechanic_terms.append((r, r['weight'], 'Sinergia specifica', 'synergy'))
        ours_ids = {x for x in (adc_id,support_id) if x}
        enemy_ids = {x for x in (d['enemy_adc'],d['enemy_support']) if x}
        counter_rules = []
        for r in self.data['counters']:
            if r['a'] in ours_ids and r['b'] in enemy_ids:
                mechanic_terms.append((r,r['weight'],'Interazione favorevole','favorable'))
                counter_rules.append(r)
            if r['b'] in ours_ids and r['a'] in enemy_ids:
                mechanic_terms.append((r,-r['weight'],'Interazione avversaria','adverse'))
                counter_rules.append(r)
        def generic_synergy(family: str, label: str, points: float, detail: str) -> None:
            replaced = [r['id'] for r in pair_rules if r.get('family') == family]
            add('synergy', label, points,detail,
                family=family, overlap_with=replaced, replaced_by=[], generic_points=rounded(points))
        if A and S:
            generic_synergy('engage','Ingaggio e seguito',self.w['synergy_engage']*s['engage']*a['follow']/25-2,
                'Ipotesi: un ingresso è più sfruttabile se il carry può seguirlo.')
            generic_synergy('poke','Poke coordinato',self.w['synergy_poke']*a['poke']*s['poke']/25-1,
                'Ipotesi: pressione a distanza coerente; ignora precisione e risorse reali.')
            generic_synergy('protect','Protezione del carry',self.w['synergy_protect']*a['scale']*(s['peel']+s['buff']+s['sustain'])/75-1.5,
                'Ipotesi: protezione e potenziamenti aiutano a realizzare lo scaling.')
        for our_slot, ours in (('carry',A),('support',S)):
            for their_slot, theirs in (('carry',E),('support',F)):
                if not ours or not theirs: continue
                weight = 1 if our_slot == their_slot else self.w['duel_cross']
                pressure, catch = self._duel(ours,theirs,weight)
                tag = ours['name']+' / '+theirs['name']
                for family, label, points, detail in (
                    ('poke','Distanza e pressione · '+tag,pressure,'Confronto euristico di poke, portata e sustain; non misura il win rate.'),
                    ('catch','Accesso e difesa · '+tag,catch,'Confronto euristico di ingaggio, controlli, mobilità e autonomia difensiva.')):
                    replaced = [r['id'] for r in counter_rules
                                if {r['a'],r['b']} == {ours['id'],theirs['id']} and r.get('family') == family]
                    add('matchup',label,points,detail,
                        family=family, champions=[ours['id'],theirs['id']], overlap_with=replaced, replaced_by=[],
                        generic_points=rounded(points))
        if A and E:
            add('lane','Gestione wave', self.w['wave']*(a['wave']-e['wave'])/5,
                'Solo profilo del carry: non include mana, livello, support e stato della wave.')
        if A and S and E and F:
            own = s['engage']*a['burst']/25*(1-f['peel']/10)
            opp = f['engage']*e['burst']/25*(1-s['peel']/10)
            add('lane','Finestra di all-in della coppia',self.w['pair_allin']*(own-opp),
                'Valuta insieme i quattro profili, senza assumere che la combo venga eseguita.')
            sustain = (s['sustain']*(e['poke']+f['poke'])-f['sustain']*(a['poke']+s['poke']))/50
            add('lane','Sustain contro il poke',self.w['sustain_vs_poke']*sustain,
                'Le cure non sono infinite e non risolvono automaticamente il controllo della wave.')
        # Limit the total ABSOLUTE budget so large rule coverage cannot dominate.
        absolute = sum(abs(p) for _,p,_,_ in mechanic_terms)
        factor = min(1,self.w['mechanics_cap']/absolute) if absolute else 1
        # Allocate hundredths once, so rounding cannot exceed the absolute cap.
        shares = [abs(p)*factor*100 for _,p,_,_ in mechanic_terms]
        cents = [math.floor(x+1e-9) for x in shares]
        total_cents = min(math.floor(self.w['mechanics_cap']*100+1e-9), math.floor(sum(shares)+0.5))
        residual = max(0,total_cents-sum(cents))
        order = sorted(range(len(shares)), key=lambda i: (-(shares[i]-cents[i]),mechanic_terms[i][0]['id']))
        for i in order[:residual]: cents[i] += 1
        rule_evidence = []
        for i,(r,points,label,direction) in enumerate(mechanic_terms):
            applied = (1 if points >= 0 else -1)*cents[i]/100
            detail = r['text']+' Condizioni: '+'; '.join(r.get('conditions', []))+'. '+r['caution']
            add('mechanics',label,applied,detail,r['sources'],rule_id=r['id'],family=r.get('family'),
                phase=r.get('phase'),conditions=r.get('conditions',[]),requested_points=points,
                evidence=r.get('evidence'),validated_patch=r.get('validated_patch'))
            rule_evidence.append({**r,'direction':direction,'applied_points':applied,
                                  'conditions_observed':False})
        # A narrow opportunity does not erase the opposite strategic pressure:
        # Braum intercepting Caitlyn's R does not remove her range advantage.
        # Deduplicate only overlapping points of the SAME sign, using the
        # actually allocated (capped) rule contribution. Any remainder survives.
        specific_points = {r['id']:r['applied_points'] for r in rule_evidence}
        for term in terms:
            generic = term.get('generic_points')
            if generic is None or generic == 0:
                continue
            overlapping = [rid for rid in term.get('overlap_with', [])
                           if specific_points.get(rid,0)*generic > 0]
            overlap = min(abs(generic),sum(abs(specific_points[rid]) for rid in overlapping))
            if overlap:
                term['points'] = rounded(generic - math.copysign(overlap,generic))
                term['overlap_points'] = rounded(math.copysign(overlap,generic))
                term['replaced_by'] = overlapping
                term['detail'] += ' La quota dello stesso segno già rappresentata dalle regole specifiche è conteggiata una sola volta.'
        own = [x['traits'] for x in (A,S) if x]
        enemy = [x['traits'] for x in (E,F) if x]
        def mean(items: list, key: str) -> float:
            return sum(x[key] for x in items)/len(items)
        if d['goal']=='lane':
            add('goal','Priorità: pressione in corsia',2*(mean(own,'poke')+mean(own,'burst')+mean(own,'wave'))/15-1,
                'Preferenza impostata, non probabilità di vincere la lane.')
        elif d['goal']=='safe':
            add('goal','Priorità: autonomia difensiva',3*mean(own,'safety')/5-1.5,
                'Preferenza impostata; non equivale a sicurezza contro ogni matchup.')
        elif d['goal']=='scale':
            add('goal','Priorità: crescita nel tempo',3*(mean(own,'scale')-2.5)/2.5,
                'Preferenza impostata; la fase iniziale rimane valutata negli altri termini.')
        raw = 50 + sum(t['points'] for t in terms)
        score = rounded(max(0,min(100,raw)))
        if score != rounded(raw): add('limit','Limite della scala',score-raw)
        warnings = []
        if not A or not S: warnings.append('Alleato non noto: sinergia e all-in di coppia non valutati.')
        if not E or not F: warnings.append('Draft avversario incompleto: non è un counter definitivo.')
        if not d['enemy_adc'] and not d['enemy_support']: warnings.append('Blind pick: nessun matchup avversario è stato valutato.')
        for key in ('enemy_adc','enemy_support'):
            if d[key] and d[key] not in self.champs:
                warnings.append('Scheda strategica non disponibile per '+self.official[d[key]]['name']+': quel confronto è omesso.')
        if any(x and ('apc' in x['roles']) and 'adc' not in x['roles'] for x in (A,)):
            warnings.append('Carry AP/off-meta: profilo iniziale; frequenza e risultati non verificati.')
        if A and S and a['safety']<=2 and s['peel']<=2:
            warnings.append('Protezione limitata per un carry vulnerabile: attenzione agli ingressi.')
        if A and enemy and a['reach']<=2 and mean(enemy,'poke')>=3.5:
            warnings.append('Carry a portata ridotta contro molto poke: raggiungere la distanza utile può essere difficile.')
        if A and S and not pair_rules:
            warnings.append('Coppia senza regola di sinergia specifica revisionata: sono usati solo i tratti generici.')
        comparisons = []
        for ours in (A,S):
            if not ours: continue
            for enemy_id in (d['enemy_adc'],d['enemy_support']):
                if not enemy_id: continue
                ids = [r['id'] for r in counter_rules if {r['a'],r['b']} == {ours['id'],enemy_id}]
                comparisons.append({'ally':ours['id'],'enemy':enemy_id,'rules':ids,
                                    'strategic_profile_available':enemy_id in self.champs,
                                    'specific_review':bool(ids)})
        coverage = {'champion_profiles_available':sum(x is not None for x in (A,S,E,F)),
                    'champions_selected':sum(x is not None for x in (adc_id,support_id,d['enemy_adc'],d['enemy_support'])),
                    'specific_synergy':'reviewed' if pair_rules else ('not_reviewed' if A and S else 'ally_unknown'),
                    'reviewed_counter_pairs':sum(x['specific_review'] for x in comparisons),
                    'total_counter_pairs':len(comparisons),'counter_pairs':comparisons,
                    'notice':'Nessuna regola specifica non significa matchup neutro; i contributi generici restano ipotesi editoriali.'}
        return {'adc':adc_id,'support':support_id,'score':score,'terms':terms,'warnings':warnings,
                'known_slots':sum(x is not None for x in (adc_id,support_id,d['enemy_adc'],d['enemy_support'])),
                'evidence':'euristica non validata','match_samples':0,
                'difficulty':self._difficulty(A,S,E,F,rule_evidence),
                'knowledge_coverage':coverage,'rule_evidence':rule_evidence,
                'knowledge_version':self.data.get('knowledge_version',self.data['app_version'])}

    def recommend(self, draft: dict, limit: int = 8) -> dict:
        if type(limit) is not int or limit < 1: raise ValueError('Il limite deve essere positivo.')
        d = self.normalize(draft)
        unavailable = set(d['bans']+d['taken']+[x for x in (d['enemy_adc'],d['enemy_support']) if x])
        def pool(role: str) -> list[str]:
            enabled = set(d[role+'_pool'])
            result = []
            for c in self.data['champions']:
                eligible = role in c['roles'] or (role=='adc' and d['include_apc'] and 'apc' in c['roles'])
                if eligible and c['id'] not in unavailable and (not enabled or c['id'] in enabled):
                    result.append(c['id'])
            return result
        ac = [d['ally_adc']] if d['ally_adc'] else ([None] if d['mode']=='support' else pool('adc'))
        sc = [d['ally_support']] if d['ally_support'] else ([None] if d['mode']=='adc' else pool('support'))
        results=[]
        for ai in ac:
            for si in sc:
                if ai and ai==si: continue
                results.append(self.score(ai,si,d))
        results.sort(key=lambda r:(-r['score'],r['adc'] or '',r['support'] or ''))
        return {'evaluated':len(results),'results':results[:limit],
                'notice':'Indice strategico euristico: non è win rate. I dati personali, se disponibili, sono elaborati separatamente.',
                'draft':d,'version':self.data['app_version']}
