"""Headless application commands; credentials come from getpass or environment."""
import argparse
import getpass
import json
import os
from pathlib import Path
from .app_service import AppService

def main():
    parser=argparse.ArgumentParser(description="BotLane IQ 0.5 · automatic profiles, shared games and draft")
    parser.add_argument("--data-dir",type=Path)
    sub=parser.add_subparsers(dest="command",required=True)
    sub.add_parser("players")
    profile=sub.add_parser("profile");profile.add_argument("player_id")
    evaluate=sub.add_parser("evaluate");evaluate.add_argument("player_id")
    duo=sub.add_parser("duo");duo.add_argument("adc_player");duo.add_argument("support_player")
    export=sub.add_parser("analysis-export");export.add_argument("path",type=Path)
    sub.add_parser("knowledge")
    sub.add_parser("matchup-status")
    sub.add_parser("matchup-context")
    reference=sub.add_parser("reference-import");reference.add_argument("files",nargs="+",type=Path)
    fit=sub.add_parser("reference-fit");fit.add_argument("platform");fit.add_argument("patch")
    sync=sub.add_parser("sync");sync.add_argument("player_id");sync.add_argument("--count",type=int,default=100)
    sync.add_argument("--start",type=int,default=0);sync.add_argument("--end-time",type=int)
    sync.add_argument("--without-timelines",action="store_true")
    imp=sub.add_parser("import");imp.add_argument("player_id");imp.add_argument("files",nargs="+",type=Path);imp.add_argument("--timeline",action="append",default=[],type=Path)
    rec=sub.add_parser("recommend");rec.add_argument("--mode",choices=["adc","support","duo"],default="duo")
    for name in ("enemy-adc","enemy-support","ally-adc","ally-support","adc-player","support-player"):rec.add_argument("--"+name)
    rec.add_argument("--ban",action="append",default=[]);rec.add_argument("--personalize",action="store_true")
    backup=sub.add_parser("backup");backup.add_argument("path",type=Path)
    args=parser.parse_args()
    service=AppService(args.data_dir)
    try:
        if args.command=="players":
            out=[{k:p[k] for k in ("id","display_name","game_name","tag_line","platform","coverage")} for p in service.state()["players"]]
        elif args.command=="profile":out=service.performance(args.player_id)
        elif args.command=="evaluate":out=service.evaluate_player(args.player_id)
        elif args.command=="duo":out=service.duo_analysis(args.adc_player,args.support_player)
        elif args.command=="analysis-export":out={"analysis":service.export_analysis(args.path)}
        elif args.command=="knowledge":out=service.engine.knowledge_report()
        elif args.command=="matchup-status":out=service.matchup_status()
        elif args.command=="matchup-context":out=service.collect_existing_context()
        elif args.command=="reference-import":out=service.import_reference(args.files)
        elif args.command=="reference-fit":out=service.train_reference(args.platform,args.patch)
        elif args.command=="sync":
            from .riot_client import sync_player
            key=os.environ.get("RIOT_API_KEY") or getpass.getpass("Riot API key (used for this operation only): ")
            with service.store() as db:
                cursor=db.get_setting("sync_cursor:"+args.player_id,{})
                end=args.end_time or (cursor.get("end_time") if args.start and cursor.get("next_start")==args.start else None)
                out=sync_player(db,args.player_id,key,max_matches=args.count,start=args.start,end_time=end,
                    with_timelines=not args.without_timelines,
                    progress=lambda item:print(item.get("message",""),flush=True),matchup_archive=service.personal_matchups)
                db.set_setting("sync_cursor:"+args.player_id,{"next_start":out["next_start"],"end_time":out["end_time"]})
        elif args.command=="import":out=service.import_files(args.player_id,args.files,args.timeline)
        elif args.command=="recommend":
            draft={key:getattr(args,key) for key in ("mode","enemy_adc","enemy_support","ally_adc","ally_support")}
            draft["bans"]=args.ban
            out=service.recommend(draft,args.adc_player,args.support_player,args.personalize)
        else:out={"backup":service.backup(args.path)}
        print(json.dumps(out,ensure_ascii=False,indent=2))
    except (ValueError,RuntimeError,OSError) as exc:
        parser.exit(2,str(exc)+"\n")
    finally:service.shutdown()

if __name__=="__main__":main()

