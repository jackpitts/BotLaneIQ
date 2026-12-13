"""Bounded private research collector for explicitly supplied, authorized seed IDs.
Uses official Riot API, never the champion select or hidden identity. It does not
make a representative rank sample: seed selection must be documented separately.
Run: python -m botlane.reference_collect --help (or runtime/python.exe on Windows).
"""
from pathlib import Path
import argparse, getpass, json, os, time
from collections import Counter
from botlane.app_service import AppService
from botlane.riot_client import RiotClient, RiotError, canonical_platform


def collect(app,api,seed_ids,platform,per_seed,max_matches,start_time,end_time):
    counts=Counter();seen=set();stop=False
    for seed in seed_ids:
        if stop or len(seen)>=max_matches:break
        name,tag=seed.rsplit('#',1)
        account=api.resolve_account(name,tag,platform)
        ids=api.match_ids(account['puuid'],platform,count=per_seed,queue=420,start_time=start_time,end_time=end_time)
        for mid in ids:
            if len(seen)>=max_matches:stop=True;break
            if mid in seen:continue
            seen.add(mid)
            if app.reference_matchups.has(mid):counts['duplicate']+=1;continue
            try:
                payload=api.match(mid,platform)
                counts[app.reference_matchups.record(payload)]+=1
            except RiotError as exc:
                if exc.code in ('authorization','rate_limited','network','unavailable'):raise
                counts['unavailable']+=1
            except (ValueError,TypeError,KeyError):counts['invalid']+=1
    return {'scanned_unique':len(seen),'counts':dict(counts),'coverage':app.reference_matchups.summary()}


def collect_ladder(app,api,platform,tier,division,page,*,offset=0,seeds=30,per_seed=20,max_matches=600,days=21,progress=None,cancel=None):
    """Bounded one-page sample. Rank is at seed selection, not match time.
    No account identity, ladder response or raw match payload is persisted.
    The chosen page/offset is explicit; repeated games are deduplicated.
    """
    from .riot_client import _check_cancel
    if not 0<=offset<=10000 or not 1<=seeds<=50 or not 1<=per_seed<=50 or not 1<=max_matches<=1000 or not 1<=days<=90:
        raise ValueError('Limiti del lotto non validi.')
    platform=canonical_platform(platform)
    counts=Counter();seen=set();end=int(time.time());next_offset=offset
    result={'status':'completed','selection':{'platform':platform,'tier_at_selection':tier,'division_at_selection':division,'page':page,'offset':offset,'seed_limit':seeds,'days':days},'seed_pages':1,'next_offset':offset,'next_page':page,'scanned_unique':0,'counts':{},'notice':'Rank dei giocatori selezionati al momento della raccolta, non rank storico delle partite. Campione non rappresentativo automaticamente.'}
    try:
        entries=api.ranked_entries(platform,tier,division,page)
        # Do not silently call deprecated identity endpoints if schema differs.
        puuids=list(dict.fromkeys(x['puuid'] for x in entries if isinstance(x.get('puuid'),str) and x['puuid'] and not x.get('inactive')))
        if entries and not puuids:
            result.update(status='schema_unavailable',notice='Nessun PUUID utilizzabile nella pagina; verifica la risposta League-V4 e i permessi. Nessun dato inventato.')
        selected=puuids[offset:offset+seeds]
        for i,puuid in enumerate(selected):
            if len(seen)>=max_matches:break
            _check_cancel(cancel)
            ids=api.match_ids(puuid,platform,count=per_seed,queue=420,start_time=end-days*86400,end_time=end)
            complete=True
            for mid in ids:
                _check_cancel(cancel)
                if mid in seen:continue
                if len(seen)>=max_matches:complete=False;break
                seen.add(mid)
                if not mid.startswith(platform+'_'):
                    counts['other_platform']+=1;continue
                if app.reference_matchups.has(mid):counts['duplicate']+=1;continue
                try:counts[app.reference_matchups.record(api.match(mid,platform))]+=1
                except RiotError as exc:
                    if exc.code in ('authorization','rate_limited','network','unavailable','cancelled'):raise
                    counts['unavailable']+=1
                except (ValueError,TypeError,KeyError):counts['invalid']+=1
                if progress:progress(len(seen),dict(counts))
            if not complete:break
            next_offset=offset+i+1
        if next_offset>=len(puuids):result['next_page']=page+1;next_offset=0
    except RiotError as exc:
        result.update(status=exc.code,http_status=exc.status)
    finally:
        result.update(next_offset=next_offset,scanned_unique=len(seen),counts=dict(counts),coverage=app.reference_matchups.summary())
        if counts.get('imported') and app.reference_path.exists():app.reference_path.unlink()
        log=app.data_dir/'reference-collection-log.jsonl'
        try:
            if not log.exists() or log.stat().st_size<5_000_000:
                with log.open('a',encoding='utf-8') as f:f.write(json.dumps({**result,'at_ms':int(time.time()*1000)},ensure_ascii=False)+'\n')
        except OSError:result['log_warning']='Rapporto del lotto non archiviato.'
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--data-dir',type=Path);p.add_argument('--seeds',type=Path,required=True,help='File locale di Riot ID noti e autorizzati, uno per riga');p.add_argument('--platform',default='EUW1');p.add_argument('--per-seed',type=int,default=30);p.add_argument('--max-matches',type=int,default=100);p.add_argument('--days',type=int,default=30);p.add_argument('--confirm-private-research',action='store_true')
    args=p.parse_args()
    if not args.confirm_private_research:p.error('Conferma ricerca privata autorizzata. Non usare dati di identità nascoste né servizi pubblici con chiavi di sviluppo.')
    if not 1<=args.per_seed<=100 or not 1<=args.max_matches<=1000 or not 1<=args.days<=365:p.error('Limiti del lotto non validi.')
    seeds=list(dict.fromkeys(x.strip() for x in args.seeds.read_text(encoding='utf-8-sig').splitlines() if x.strip()))
    if not 1<=len(seeds)<=50 or any('#' not in x or not all(x.rsplit('#',1)) for x in seeds):p.error('Servono 1–50 Riot ID espliciti Nome#TAG.')
    platform=canonical_platform(args.platform);app=AppService(args.data_dir)
    key=getpass.getpass('Chiave Riot (non viene salvata): ')
    end=int(time.time())
    # Existing application rate limiter honors method/application windows and retry-after.
    try:
        report=collect(app,RiotClient(key),seeds,platform,args.per_seed,args.max_matches,end-args.days*86400,end)
        print(json.dumps(report,ensure_ascii=False,indent=2))
    except (RiotError,KeyboardInterrupt) as exc:
        print('Raccolta interrotta; quanto già importato resta salvato. '+str(getattr(exc,'code','interrupted')))
        print(json.dumps(app.reference_matchups.summary(),ensure_ascii=False,indent=2))
    finally:
        # Refuse stale model after any reference changes. Even an interrupted
        # batch preserves rows; count guard in service also prevents stale use.
        if app.reference_path.exists():app.reference_path.unlink()
        app.shutdown()

if __name__=='__main__':main()
