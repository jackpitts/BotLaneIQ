"""Regularized two-sided logistic effects trained on complete match observations.
Reference samples are intentionally distinct from the user's own history.
The model is never active from a data-less app; validation is chronological and
prediction is confined to the same patch/platform with support on all four roles.
"""
from __future__ import annotations
from collections import Counter,defaultdict
import math, json, hashlib
from pathlib import Path

MIN_TRAIN=1500
MIN_TEST=500
MIN_CHAMP=30
MIN_PAIR=10
VERSION='reference-v1'


def features(a,s,e,f,interactions=True):
    # Signed, side-neutral terms; training one blue-side row per match.
    result=defaultdict(float)
    def add(key,v):result['|'.join(key)]+=v
    for x,y,z in [('adc',a,e),('support',s,f)]:
        add(('base',x,y),1);add(('base',x,z),-1)
    if interactions:
        add(('pair',a,s),1);add(('pair',e,f),-1)
        for role,u,v in [('adc',a,e),('support',s,f)]:
            lo,hi=sorted((u,v));add(('versus',role,lo,hi),1 if u==lo else -1)
        add(('cross',a,f),1);add(('cross',e,s),-1)
    return {k:v for k,v in result.items() if v}


def _row_features(r,interactions):return features(r['blue_adc'],r['blue_support'],r['red_adc'],r['red_support'],interactions)


def _sigmoid(z):return 1/(1+math.exp(-max(-30.,min(30.,z))))


def _predict(weights,x):return _sigmoid(sum(weights.get(k,0.)*v for k,v in x.items()))


def _fit(rows,interactions):
    xs=[(_row_features(r,interactions),r['blue_win']) for r in rows]
    counts=Counter(k for x,_ in xs for k in x)
    # Exclude very sparse effects from the fit, not treat them as proven zero.
    xs=[({k:v for k,v in x.items() if counts[k]>=(MIN_CHAMP if k.startswith('base|') else MIN_PAIR)},y) for x,y in xs]
    weights=defaultdict(float)
    # Deterministic coordinate-wise gradient preconditioning and L2 shrinkage.
    # Objective is the penalized likelihood of one row per match.
    for _ in range(90):
        gradient=defaultdict(float)
        for x,y in xs:
            err=y-_predict(weights,x)
            for k,v in x.items():gradient[k]+=err*v
        for k,g in gradient.items():
            penalty=10. if k.startswith('base|') else 25.
            weights[k]+=0.15*(g-penalty*weights[k])/(counts[k]*.25+penalty)
    return dict(weights),dict(counts)


def _metrics(rows,weights,interactions):
    predictions=[(_predict(weights,_row_features(r,interactions)),r['blue_win']) for r in rows]
    if not predictions:return None
    n=len(predictions)
    bins=[]
    for lo in range(0,10):
        group=[(p,y) for p,y in predictions if lo/10<=p<(lo+1)/10]
        if group:bins.append({'n':len(group),'predicted':sum(p for p,y in group)/len(group),'observed':sum(y for p,y in group)/len(group)})
    return {'n':n,'brier':sum((p-y)**2 for p,y in predictions)/n,
            'logloss':-sum(y*math.log(p)+(1-y)*math.log(1-p) for p,y in predictions)/n,
            'calibration_bins':bins}


def fit_reference(rows,platform,patch):
    if any(r.get('platform')!=platform or r.get('patch')!=patch or r.get('queue')!=420 or r.get('source')!='reference_import' for r in rows):raise ValueError('Incompatible cohorts.')
    ordered=sorted(rows,key=lambda r:(r['start_ms'],r['digest']))
    if len({r['digest'] for r in ordered})!=len(ordered):raise ValueError('Duplicate games.')
    split=int(.75*len(ordered))
    # No same-timestamp partition; only time strictly preceding holdout.
    if split and split<len(ordered):
        cutoff=ordered[split]['start_ms'];split=next(i for i,r in enumerate(ordered) if r['start_ms']>=cutoff)
    train,test=ordered[:split],ordered[split:]
    base={'version':VERSION,'context':{'platform':platform,'patch':patch,'queue':420,'rank_band':'unknown','source':'reference_import'},
          'train_n':len(train),'test_n':len(test),'total_n':len(ordered),'approved':False,
          'notice':'Chronological validation within the selected sample. It cannot establish causal advantage or meta-wide calibration.'}
    if len(train)<MIN_TRAIN or len(test)<MIN_TEST:return {**base,'reason':'Insufficient data to activate the model. At least 1,500 training games and 500 test games are required.'}
    if not (0<sum(r['blue_win'] for r in train)<len(train) and 0<sum(r['blue_win'] for r in test)<len(test)):
        return {**base,'reason':'Outcomes show no variation.'}
    weights,counts=_fit(train,True);base_weights,_=_fit(train,False)
    full=_metrics(test,weights,True);baseline=_metrics(test,base_weights,False);neutral=_metrics(test,{},False)
    # Strictly improve both metrics vs both baselines by a small explicit
    # margin; this is a gate, not a significance test or certification.
    approved=all(full[k]+0.0005<min(baseline[k],neutral[k]) for k in ('brier','logloss'))
    # Never refit on the holdout while labelling it unseen.
    return {**base,'approved':approved,'reason':'Beats both baselines on the chronological holdout.' if approved else 'Fails to beat both baselines on the chronological holdout.',
            'metrics':{'full':full,'champion_only':baseline,'neutral':neutral},'weights':weights,'counts':counts,
            'train_last_ms':train[-1]['start_ms'],'test_first_ms':test[0]['start_ms'],'test_last_ms':test[-1]['start_ms']}


def prediction(model,a,s,e,f):
    if not model or model.get('approved') is not True or not all((a,s,e,f)):return None
    x=features(a,s,e,f)
    counts=model['counts'];base=[k for k in x if k.startswith('base|')]
    interactions=[k for k in x if not k.startswith('base|')]
    if any(counts.get(k,0)<MIN_CHAMP for k in base):return None
    if not interactions or sum(counts.get(k,0)>=MIN_PAIR for k in interactions)<max(1,len(interactions)//2):return None
    # A model contrast, centered at 0. No display as a win probability.
    z=sum(model['weights'].get(k,0.)*v for k,v in x.items())
    if not math.isfinite(z):return None
    return {'contrast':round(z,5),'supported_interactions':sum(counts.get(k,0)>=MIN_PAIR for k in interactions),'interactions':len(interactions)}
