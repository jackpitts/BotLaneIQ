"""Application services. One Python engine, persistent profiles and background sync."""
from __future__ import annotations
import json
import os
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from .engine import rounded
from .strategy_v5 import StrategicEngine
from .familiarity import build_familiarity, apply_policy
from .matchup_archive import MatchupArchive, DescriptiveIndex
from .reference_model import fit_reference, prediction
from .personal_store import PersonalStore
from .personal_model import build_profiles
from . import __version__ as VERSION

def default_data_dir() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "BotLaneIQ"
    return Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "BotLaneIQ"

class AppService:
    def __init__(self, data_dir=None):
        self.data_dir = Path(data_dir) if data_dir else default_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "profiles.sqlite"
        self.engine = StrategicEngine()
        self.personal_matchups = MatchupArchive(self.data_dir / 'matchups-personal.sqlite', 'personal_history')
        self.reference_matchups = MatchupArchive(self.data_dir / 'matchups-reference.sqlite', 'reference_import')
        self.reference_path = self.data_dir / 'reference-model.json'
        self._matchup_cache={}
        self.jobs = {}
        self.job_lock = threading.RLock()
        with self.store() as db:
            self.migration_backup = getattr(db, "pre_migration_backup", None)
            if db.get_setting("app_version") != VERSION:
                db.set_setting("app_version", VERSION)

    @contextmanager
    def store(self):
        db = PersonalStore(self.db_path)
        try:
            yield db
        finally:
            db.close()

    def state(self):
        with self.store() as db:
            players = db.list_players()
            for p in players:
                p["coverage"] = db.coverage(p["id"])
                p["pools"] = {role: db.get_pool(p["id"], role) for role in ("adc", "support")}
                p["sync_cursor"] = db.get_setting("sync_cursor:" + p["id"], {})
            prefs = db.get_setting("preferences", {})
        return {"version": VERSION, "players": players, "preferences": prefs,
                "catalogue": self.engine.data["champions"], "official_catalogue": list(self.engine.official.values()),
                "knowledge": {"version": self.engine.data["app_version"],
                              "synergies": len(self.engine.data["synergies"]),
                              "counters": len(self.engine.data["counters"]),
                              "validated": False},
                "data_dir": str(self.data_dir), "migration_backup": self.migration_backup}

    def save_player(self, data):
        with self.store() as db:
            return db.save_player(data)

    def save_pool(self, player_id, role, champions, enabled=True):
        if type(enabled) is not bool:
            raise ValueError("Il filtro pool deve essere booleano.")
        if role not in ("adc", "support"):
            raise ValueError("Ruolo non valido.")
        if not isinstance(champions, list) or any(c not in self.engine.champs for c in champions):
            raise ValueError("Pool con campioni non presenti nel catalogo.")
        for c in champions:
            roles = self.engine.champs[c]["roles"]
            if role not in roles and not (role == "adc" and "apc" in roles):
                raise ValueError("Un campione del pool non ha una scheda per questo ruolo.")
        with self.store() as db:
            db.save_pool(player_id, role, list(dict.fromkeys(champions)), bool(enabled))
            return db.get_pool(player_id, role)

    def save_preferences(self, prefs):
        allowed = {"adc_player", "support_player", "mode", "goal", "include_apc", "personalization", "familiarity_priority", "reference_ranking", "reference_patch", "record_drafts", "overview_enabled"}
        clean = {k: v for k, v in prefs.items() if k in allowed}
        import re
        for key in ('familiarity_priority','reference_ranking','record_drafts','overview_enabled'):
            if key in clean and type(clean[key]) is not bool:raise ValueError('Preferenza non valida.')
        if 'reference_patch' in clean and not re.fullmatch(r'\d{1,2}\.\d{1,2}',str(clean['reference_patch'])):
            raise ValueError('Patch non valida; usa ad esempio 16.24.')
        if "personalization" in clean and type(clean["personalization"]) is not bool:
            raise ValueError("Preferenza non valida.")
        if "include_apc" in clean and type(clean["include_apc"]) is not bool:
            raise ValueError("Preferenza carry AP non valida.")
        if "mode" in clean and clean["mode"] not in ("adc", "support", "duo"):
            raise ValueError("Modalità non valida.")
        if "goal" in clean and clean["goal"] not in ("balanced", "lane", "safe", "scale"):
            raise ValueError("Obiettivo non valido.")
        with self.store() as db:
            for key in ("adc_player", "support_player"):
                if clean.get(key) and not db.get_player(clean[key]):
                    raise ValueError("Profilo selezionato non trovato.")
            clean = {**db.get_setting("preferences", {}), **clean}
            db.set_setting("preferences", clean)
        return clean

    def client_settings(self):
        """Connection preferences contain paths and a flag, never credentials."""
        from .client_connection import CLIENT_SETTING_KEY, load_client_settings
        with self.store() as db:
            return load_client_settings(db.get_setting(CLIENT_SETTING_KEY, {}))

    def save_client_settings(self, settings):
        from .client_connection import CLIENT_SETTING_KEY, validate_client_settings
        clean = validate_client_settings(settings, partial=True)
        with self.store() as db:
            from .client_connection import load_client_settings
            previous = load_client_settings(db.get_setting(CLIENT_SETTING_KEY, {}))
            clean = validate_client_settings({**previous, **clean})
            db.set_setting(CLIENT_SETTING_KEY, clean)
        return clean

    def performance(self, player_id, now_ms=None):
        with self.store() as db:
            player = db.get_player(player_id)
            if not player:
                raise ValueError("Profilo non trovato.")
            observations=db.observations(player_id, queue=420)
            result = build_profiles(observations, db.get_mastery(player_id), now_ms=now_ms, queue=420)
            familiar=build_familiarity(observations, now_ms=now_ms)
            for profile in result['profiles']:
                profile['familiarity']=familiar.get(profile['role'],{}).get(profile['champion'].casefold())
            result["coverage"] = db.coverage(player_id)
            result["coverage_scope"] = "Archivio completo; il cutoff temporale riguarda il calcolo del profilo."
            result["as_of_ms"] = now_ms
            result["player"] = player
        return result

    def evaluate_player(self, player_id, now_ms=None):
        """Historical holdout audit, never an estimate of future win chance."""
        from .evaluation import evaluate_history
        with self.store() as db:
            if not db.get_player(player_id):
                raise ValueError("Profilo non trovato.")
            return evaluate_history(db.observations(player_id, queue=420), now_ms=now_ms, queue=420)

    def duo_analysis(self, adc_player, support_player, now_ms=None):
        from .duo_model import analyze_duo
        if not adc_player or not support_player:
            raise ValueError("Seleziona entrambi i profili per analizzare la coppia.")
        if adc_player == support_player:
            raise ValueError("La coppia richiede due profili diversi.")
        with self.store() as db:
            adc = db.get_player(adc_player)
            support = db.get_player(support_player)
            if not adc or not support:
                raise ValueError("Profilo della coppia non trovato.")
            result = analyze_duo(db.observations(adc_player, queue=420),
                                 db.observations(support_player, queue=420), now_ms=now_ms, queue=420)
            result["players"] = {"adc": adc["display_name"], "support": support["display_name"]}
            return result

    def analysis_report(self, now_ms=None):
        """Aggregate-only local export. Never export credentials or match identifiers."""
        state = self.state()
        players = []
        for player in state["players"]:
            performance = self.performance(player["id"], now_ms=now_ms)
            players.append({"name": player["display_name"], "pools": player["pools"],
                            "coverage": performance["coverage"], "performance": performance,
                            "evaluation": self.evaluate_player(player["id"], now_ms=now_ms)})
        prefs = state["preferences"]
        duo = None
        if prefs.get("adc_player") and prefs.get("support_player") and prefs["adc_player"] != prefs["support_player"]:
            duo = self.duo_analysis(prefs["adc_player"], prefs["support_player"], now_ms=now_ms)
        private = {"puuid", "player_id", "match_id", "match_ids", "id", "game_name", "tag_line",
                   "api_key", "password", "authorization", "x-riot-token", "source_match_ids"}
        def aggregate(value):
            if isinstance(value, dict):
                return {k: aggregate(v) for k, v in value.items() if k.lower() not in private and k != "player"}
            if isinstance(value, list):
                return [aggregate(v) for v in value]
            return value
        return aggregate({"version": VERSION, "kind": "botlane-analysis", "generated_at_ms": now_ms or int(time.time()*1000),
                          "players": players, "duo": duo, "knowledge": self.engine.knowledge_report(), "matchup_archives": self.matchup_status(),
                          "notice": "Riepiloghi personali aggregati con nomi dei profili; nessun PUUID, ID partita o chiave API. Non è un backup ripristinabile."})

    def export_analysis(self, path):
        destination = Path(path)
        if destination.resolve() == self.db_path.resolve():
            raise ValueError("Scegli un file diverso dal database in uso.")
        content = json.dumps(self.analysis_report(), ensure_ascii=False, indent=2, allow_nan=False)
        import tempfile
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent,
                                             prefix=".botlane-analysis-", delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(content)
            temporary.replace(destination)
        finally:
            if temporary and temporary.exists():
                temporary.unlink()
        return str(destination)

    def matchup_status(self):
        model=self._load_reference()
        return {'personal':self.personal_matchups.summary(),'reference':self.reference_matchups.summary(),
                'model':{k:v for k,v in (model or {}).items() if k not in ('weights','counts')},
                'notice':'Gli archivi sono separati dai profili. OP.GG non qualificato: nessun dato esterno inventato.'}

    def _load_reference(self):
        try:
            if not self.reference_path.is_file() or self.reference_path.stat().st_size>30_000_000:return None
            obj=json.loads(self.reference_path.read_text(encoding='utf-8'))
            if obj.get('version')!='reference-v1':return None
            if obj.get('approved') is True:
                import math
                if not isinstance(obj.get('context'),dict) or not isinstance(obj.get('weights'),dict) or not isinstance(obj.get('counts'),dict):return None
                if any(type(v) not in (int,float) or not math.isfinite(v) for v in obj['weights'].values()):return None
                if any(type(v) is not int or v<0 for v in obj['counts'].values()):return None
            return obj
        except (OSError,ValueError,TypeError,AttributeError):return None

    def _index(self,archive,platform,patch):
        # Avoid rebuilding large descriptive tables on every champion-select tick.
        try:
            stamp=archive.path.stat().st_mtime_ns if archive.path.exists() else None
            key=(archive.source,platform,patch,stamp)
            if key not in self._matchup_cache:
                index=DescriptiveIndex(archive.rows(platform,patch,limit=50000),platform,patch,archive.source)
                self._matchup_cache={k:v for k,v in self._matchup_cache.items() if k[0]!=archive.source}
                self._matchup_cache[key]=index
            return self._matchup_cache[key]
        except Exception:
            index=DescriptiveIndex([],platform,patch,archive.source)
            index.context['error']='Archivio non leggibile o oltre il limite; consiglio strategico disponibile.'
            return index

    def import_reference(self, paths):
        report=self.reference_matchups.import_files(paths)
        # Importing additional data invalidates an older evaluation until the
        # user explicitly trains again. Do not silently use a stale fit.
        if report['counts'].get('imported') and self.reference_path.exists():self.reference_path.unlink()
        return report

    def collect_existing_context(self):
        from collections import Counter
        counts=Counter()
        with self.store() as db:
            for p in db.list_players():
                for row in db.observations(p['id'],queue=420):
                    try:counts[self.personal_matchups.record_observation(row)]+=1
                    except (ValueError,OSError):counts['invalid']+=1
        return {'counts':dict(counts),'coverage':self.personal_matchups.summary()}

    def train_reference(self,platform,patch):
        rows=self.reference_matchups.rows(platform,patch,limit=50000)
        model=fit_reference(rows,platform,patch)
        import tempfile
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=self.data_dir,prefix='.reference-',delete=False) as handle:
            temp=Path(handle.name);json.dump(model,handle,ensure_ascii=False,allow_nan=False)
        try:temp.replace(self.reference_path)
        finally:
            if temp.exists():temp.unlink()
        return {k:v for k,v in model.items() if k not in ('weights','counts')}

    def record_draft(self,result,queue,role_inference=None):
        # Opt-in minimal local snapshots, not player/session identities.
        with self.store() as db:prefs=db.get_setting('preferences',{})
        if not prefs.get('record_drafts') or queue not in (400,420,440):return
        event={'at_ms':int(time.time()*1000),'queue':queue,'version':VERSION,
               'draft':{k:result.get('draft',{}).get(k) for k in ('mode','ally_adc','ally_support','enemy_adc','enemy_support','bans','taken','goal')},
               'role_estimates':{k:{'champion':v.get('champion'),'confidence':v.get('confidence')} for k,v in (role_inference or {}).get('assignments',{}).items() if k in ('adc','support')},
               'ranking':[{'adc':r.get('adc'),'support':r.get('support'),'score':r.get('score'),'policy':r.get('selection_policy',{}).get('label')} for r in result.get('results',[])[:3]]}
        path=self.data_dir/'draft-snapshots.jsonl'
        if path.exists() and path.stat().st_size>5_000_000:return
        with path.open('a',encoding='utf-8') as f:f.write(json.dumps(event,ensure_ascii=False)+'\n')

    def recommend(self, draft, adc_player=None, support_player=None, personalization=False, limit=8, *, queue=420, now_ms=None):
        if type(personalization) is not bool:
            raise ValueError("La personalizzazione deve essere booleana.")
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("Numero di risultati non valido.")
        if adc_player and support_player and adc_player == support_player:
            raise ValueError("Seleziona due giocatori diversi oppure nessun profilo per il compagno.")
        allowed = {"mode", "enemy_adc", "enemy_support", "ally_adc", "ally_support", "bans",
                   "include_apc", "goal", "taken"}
        if draft.get("mastery_adc") or draft.get("mastery_support"):
            raise ValueError("La padronanza manuale è stata rimossa.")
        clean = {k: v for k, v in draft.items() if k in allowed}
        roles = ("adc", "support") if clean.get("mode", "duo") == "duo" else (clean["mode"],)
        personal = {}; familiarity={}; platform=None; platforms=set()
        duo = None
        profile_players = {"adc": adc_player, "support": support_player}
        with self.store() as db:
            prefs=db.get_setting('preferences',{})
            for role, player_id in profile_players.items():
                if not player_id:
                    continue
                player = db.get_player(player_id)
                if not player:
                    raise ValueError("Profilo selezionato non trovato.")
                pool = db.get_pool(player_id, role)
                is_fixed = bool(clean.get("ally_" + role)) and clean.get("mode", "duo") != role
                if pool["enabled"] and role in roles and not is_fixed:
                    if not pool["champions"]:
                        return {"evaluated": 0, "results": [], "draft": clean,
                                "notice": "Il filtro pool è attivo ma il pool è vuoto. Seleziona campioni o disattiva il filtro.",
                                "version": VERSION}
                    clean[role + "_pool"] = pool["champions"]
                observations=db.observations(player_id, queue=420)
                automatic = build_profiles(observations, db.get_mastery(player_id), now_ms=now_ms, queue=420)
                familiarity[role]=build_familiarity(observations,now_ms=now_ms).get(role,{})
                platforms.add(player['platform'])
                if role in roles and platform is None:platform=player['platform']
                canonical = {c.casefold(): c for c in self.engine.champs}
                personal[role] = {canonical.get(p["champion"].casefold(), p["champion"]): p for p in automatic["profiles"] if p["role"] == role}
        if adc_player and support_player and adc_player != support_player:
            duo = self.duo_analysis(adc_player, support_player)
        result = self.engine.recommend(clean, limit=10000)
        platform=platform or 'EUW1'; patch=prefs.get('reference_patch','16.24')
        # Strict patch/platform scope. The catalog patch is a user-adjustable
        # context, not a claim that the current live patch was detected.
        local_index=self._index(self.personal_matchups,platform,patch)
        ref_index=self._index(self.reference_matchups,platform,patch)
        model=self._load_reference() if prefs.get('reference_ranking',False) and queue==420 and len(platforms)<=1 else None
        if model and (model.get('context',{}).get('platform')!=platform or model.get('context',{}).get('patch')!=patch or model.get('total_n')!=ref_index.context['matches']):model=None
        for candidate in result["results"]:
            args=(candidate.get('adc'),candidate.get('support'),result['draft'].get('enemy_adc'),result['draft'].get('enemy_support'))
            candidate['observed_matchups']={'personal':local_index.describe(*args),'reference':ref_index.describe(*args)}
            candidate['reference_prediction']=prediction(model,*args)
            candidate["strategic_score"] = candidate["score"]
            candidate["personal_profiles"] = {}
            terms = [t for t in candidate["terms"] if t["group"] != "limit"]
            candidate["personal_adjustment"] = 0.0
            for role in ("adc", "support"):
                champion = candidate.get(role)
                if not champion:
                    continue
                profile = personal.get(role, {}).get(champion)
                candidate["personal_profiles"][role] = profile
                if not profile or profile.get("score") is None:
                    candidate["warnings"].append("Rendimento personale " + role + ": non stimabile con i dati disponibili.")
                    continue
                if profile.get("synthetic"):
                    candidate["warnings"].append("Rendimento personale " + role + ": dati sintetici di collaudo esclusi dal ranking.")
                    continue
                if personalization and role in roles:
                    # Provisional experimental contribution, bounded and disabled by default.
                    evidence = max(0.0, min(1.0, float(profile.get("confidence_value", 0))))
                    delta = rounded(max(-5, min(5, (profile["score"] - 50) / 10)) * evidence)
                    terms.append({"group": "personal", "label": "Profilo automatico · " + champion,
                                  "points": delta, "detail": "Contributo sperimentale, ridotto secondo l'affidabilità; non è elo né win rate.",
                                  "sources": []})
                    candidate["personal_adjustment"] = rounded(candidate["personal_adjustment"] + delta)
            raw = 50 + sum(t["points"] for t in terms)
            candidate["score"] = rounded(max(0, min(100, raw)))
            if rounded(raw) != candidate["score"]:
                terms.append({"group": "limit", "label": "Limite della scala",
                              "points": rounded(candidate["score"] - raw), "detail": "", "sources": []})
            candidate["terms"] = terms
            if duo:
                candidate["shared_history"] = {
                    "verified": next((p for p in duo.get("verified_pairs", [])
                                      if p.get("adc") == candidate.get("adc") and p.get("support") == candidate.get("support")), None),
                    "unverified": next((p for p in duo.get("unverified_pairs", [])
                                        if p.get("adc") == candidate.get("adc") and p.get("support") == candidate.get("support")), None),
                    "ranking_bonus": 0,
                    "notice": "Le partite condivise sono evidenza descrittiva; non misurano un vantaggio causale del premade."}
        active=apply_policy(result['results'],familiarity,roles,enabled=prefs.get('familiarity_priority',True))
        # Only use the statistical comparator when every eligible candidate can
        # be compared within the same validated cohort. Never mix incomparable
        # model contrasts with editorial points or claim counterfactual wins.
        use_reference=bool(result['results'] and model and clean.get('goal','balanced')=='balanced' and all(r['reference_prediction'] is not None for r in result['results']))
        if use_reference:
            result['results'].sort(key=lambda r:(-r['selection_policy']['priority'],-r['reference_prediction']['contrast'],-r['score'],r['adc'] or '',r['support'] or ''))
        for index,candidate in enumerate(result['results'],1):
            candidate['rank']=index;candidate['reference_ranking_applied']=use_reference
        result['familiarity_roles']=active;result['reference_ranking_applied']=use_reference
        result['reference_context']=ref_index.context;result['personal_context']=local_index.context
        result['results']=result['results'][:limit]
        result["version"] = VERSION
        result["personalization_enabled"] = bool(personalization)
        result['notice'] = ('Priorità ai campioni praticati. ' if active else 'Confronto libero. ')+('Modello statistico del campione validato applicato.' if use_reference else 'Strategia contestuale non calibrata.')+(' Rendimento sperimentale applicato.' if personalization else ' Rendimento descrittivo.')
        if prefs.get('reference_ranking') and not use_reference:result['notice']+=' Modello di riferimento non applicabile a tutti i candidati o non validato.'
        if 'error' in local_index.context or 'error' in ref_index.context:result['notice']+=' Archivio statistico non disponibile.'
        return result

    def import_files(self, player_id, match_paths, timeline_paths=()):
        if not 1 <= len(match_paths) <= 1000:
            raise ValueError("Seleziona da 1 a 1000 partite.")
        timelines = {}
        for path in timeline_paths:
            p = Path(path)
            if p.stat().st_size > 30_000_000:
                raise ValueError("Timeline troppo grande.")
            obj = json.loads(p.read_text(encoding="utf-8-sig"))
            match_id = obj.get("metadata", {}).get("matchId")
            if match_id:
                timelines[match_id] = obj
        report = {"imported": 0, "results": [], "errors": []}
        with self.store() as db:
            for path in match_paths:
                try:
                    p = Path(path)
                    if p.stat().st_size > 30_000_000:
                        raise ValueError("Partita troppo grande.")
                    obj = json.loads(p.read_text(encoding="utf-8-sig"))
                    match_id = obj.get("metadata", {}).get("matchId")
                    item = db.import_match(player_id, obj, timelines.get(match_id))
                    report["results"].append(item)
                    if item.get('status') in ('imported','updated_timeline','updated_details','duplicate') and not item.get('synthetic'):
                        try:item['matchup_archive']=self.personal_matchups.record(obj)
                        except Exception:item['matchup_archive']='archive_error'
                    if item.get("status") == "imported":
                        report["imported"] += 1
                except (ValueError, OSError, TypeError) as exc:
                    report["errors"].append({"file": Path(path).name, "error": str(exc)})
            report["coverage"] = db.coverage(player_id)
        return report

    def import_legacy_pool(self, player_id, payload):
        if payload.get("schema_version") != 1 or payload.get("kind") != "botlane-iq-profile":
            raise ValueError("Formato del profilo 0.1 non valido.")
        for role in ("adc", "support"):
            values = payload.get(role + "_pool", [])
            self.save_pool(player_id, role, values, enabled=bool(values))
        return {"notice": "Pool importati. I vecchi voti manuali non sono stati importati."}

    def backup(self, path):
        destination = Path(path)
        if destination.resolve() == self.db_path.resolve():
            raise ValueError("Scegli un file diverso dal database in uso.")
        with self.store() as db:
            db.backup(destination)
        return str(destination)

    def start_sync(self, player_id, api_key, max_matches=100, start=0, with_timelines=True, end_time=None):
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("Inserisci la chiave del Developer Portal nel campo locale.")
        api_key = api_key.strip()
        if type(with_timelines) is not bool:
            raise ValueError("La scelta delle timeline deve essere booleana.")
        if type(max_matches) is not int or not 1 <= max_matches <= 1000:
            raise ValueError("Il lotto deve contenere da 1 a 1000 partite.")
        if type(start) is not int or start < 0:
            raise ValueError("Posizione di partenza non valida.")
        with self.store() as db:
            db.get_player(player_id)
            cursor = db.get_setting("sync_cursor:" + player_id, {})
        if start > 0 and end_time is None and cursor.get("next_start") == start:
            end_time = cursor.get("end_time")
        with self.job_lock:
            if any(j["status"] in ("running", "cancelling") for j in self.jobs.values()):
                raise ValueError("È già in corso una sincronizzazione. Attendi oppure interrompila.")
            job_id = uuid.uuid4().hex
            cancel = threading.Event()
            self.jobs[job_id] = {"id": job_id, "player_id": player_id, "status": "running",
                                 "progress": "Connessione a Riot…", "result": None, "error": None,
                                 "_cancel": cancel}
        def update(*args, **kwargs):
            with self.job_lock:
                self.jobs[job_id]["progress"] = args[0] if len(args) == 1 else (kwargs or list(args))
        def work():
            try:
                from .riot_client import sync_player
                with self.store() as db:
                    report = sync_player(db, player_id, api_key.strip(), max_matches=max_matches,
                                         with_timelines=with_timelines, progress=update, cancel=cancel, start=start, end_time=end_time,
                                         matchup_archive=self.personal_matchups)
                    if report.get("next_start") is not None:
                        db.set_setting("sync_cursor:" + player_id, {"next_start": report["next_start"], "end_time": report.get("end_time")})
                with self.job_lock:
                    self.jobs[job_id]["result"] = report
                    self.jobs[job_id]["status"] = ("cancelled" if cancel.is_set() or report.get("status")=="cancelled" else "error" if report.get("status")=="error" else "done")
                    if report.get("status")=="error":
                        self.jobs[job_id]["error"] = "Sincronizzazione non riuscita: consulta il rapporto."
            except Exception as exc:
                # Do not expose a credential even if a transport error unexpectedly includes it.
                message = str(exc).replace(api_key, "[chiave rimossa]")
                with self.job_lock:
                    self.jobs[job_id]["error"] = message
                    self.jobs[job_id]["status"] = "cancelled" if cancel.is_set() else "error"
        threading.Thread(target=work, daemon=True, name="riot-sync").start()
        return job_id

    def start_backfill_15(self, player_id, api_key, max_matches=100):
        """Run backfill on stored observations; does not touch the history cursor."""
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("Inserisci la chiave del Developer Portal nel campo locale.")
        api_key = api_key.strip()
        if type(max_matches) is not int or not 1 <= max_matches <= 1000:
            raise ValueError("Lotto di recupero non valido.")
        with self.store() as db:
            db.get_player(player_id)
        with self.job_lock:
            if any(j['status'] in ('running', 'cancelling') for j in self.jobs.values()):
                raise ValueError("È già in corso una sincronizzazione o un recupero.")
            job_id = uuid.uuid4().hex
            cancel = threading.Event()
            self.jobs[job_id] = {'id': job_id, 'player_id': player_id,
                                 'status': 'running', 'progress': 'Recupero delle timeline…',
                                 'result': None, 'error': None, '_cancel': cancel}
        def update(item):
            with self.job_lock:
                self.jobs[job_id]['progress'] = item
        def work():
            try:
                from .riot_client import backfill_timeline_15
                with self.store() as db:
                    report = backfill_timeline_15(db, player_id, api_key,
                                                  max_matches=max_matches, progress=update,
                                                  cancel=cancel)
                with self.job_lock:
                    self.jobs[job_id]['result'] = report
                    self.jobs[job_id]['status'] = (
                        'cancelled' if cancel.is_set() or report['status'] == 'cancelled'
                        else 'error' if report['status'] == 'error' else 'done')
                    if report['status'] == 'error':
                        self.jobs[job_id]['error'] = 'Recupero non riuscito: consulta il rapporto.'
            except Exception as exc:
                with self.job_lock:
                    self.jobs[job_id]['status'] = 'cancelled' if cancel.is_set() else 'error'
                    self.jobs[job_id]['error'] = str(exc).replace(api_key, '[chiave rimossa]')
        threading.Thread(target=work, daemon=True, name='riot-backfill15').start()
        return job_id

    def job(self, job_id):
        with self.job_lock:
            if job_id not in self.jobs:
                raise ValueError("Operazione non trovata.")
            return {k: v for k, v in self.jobs[job_id].items() if not k.startswith("_")}

    def cancel_sync(self, job_id):
        with self.job_lock:
            job = self.jobs.get(job_id)
            if job and job["status"] == "running":
                job["_cancel"].set()
                job["status"] = "cancelling"

    def shutdown(self):
        with self.job_lock:
            for job in self.jobs.values():
                if job["status"] in ("running", "cancelling"):
                    job["_cancel"].set()

