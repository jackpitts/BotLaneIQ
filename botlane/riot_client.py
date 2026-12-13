"""Read-only Riot API client and resumable personal-history synchronizer.

Only Python's standard library is needed. Credentials stay in memory; no request
or raw network exception is logged. Execute synchronization on a worker,
not the GUI thread. Timeline frames use the nearest timestamp to 15 minutes
for each new import; incomplete legacy observations can be retried on rescan.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import math
import re
import ssl
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener


PLATFORM_REGIONS = {
    'BR1': 'americas', 'LA1': 'americas', 'LA2': 'americas', 'NA1': 'americas',
    'EUW1': 'europe', 'EUN1': 'europe', 'TR1': 'europe', 'RU': 'europe',
    'KR': 'asia', 'JP1': 'asia',
    'OC1': 'sea', 'PH2': 'sea', 'SG2': 'sea', 'TH2': 'sea', 'TW2': 'sea', 'VN2': 'sea',
}
PLATFORM_ALIASES = {'EUW': 'EUW1', 'EUNE': 'EUN1', 'NA': 'NA1', 'BR': 'BR1', 'OCE': 'OC1'}
MAX_BODY = 25_000_000


class RiotError(RuntimeError):
    def __init__(self, message, *, code='api_error', status=None, retry_after=None):
        super().__init__(message)
        self.code, self.status, self.retry_after = code, status, retry_after


class SyncCancelled(RiotError):
    def __init__(self):
        super().__init__('Sync canceled. Previously imported matches remain saved.', code='cancelled')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RiotError('API redirect rejected. Credentials were not forwarded.', code='redirect')


def canonical_platform(value):
    if not isinstance(value, str):
        raise ValueError('Invalid Riot server.')
    p = value.strip().upper()
    p = PLATFORM_ALIASES.get(p, p)
    if p not in PLATFORM_REGIONS:
        raise ValueError('Unsupported server. Choose a server listed in the configuration.')
    return p


def _cancelled(cancel):
    if cancel is None:
        return False
    return bool(cancel.is_set() if hasattr(cancel, 'is_set') else cancel())


def _check_cancel(cancel):
    if _cancelled(cancel):
        raise SyncCancelled()


def _interruptible_sleep(seconds, cancel=None, sleeper=time.sleep):
    remaining = max(0.0, seconds)
    while remaining > 0:
        _check_cancel(cancel)
        chunk = min(0.25, remaining)
        sleeper(chunk)
        remaining -= chunk
    _check_cancel(cancel)


def _header_pairs(text):
    result = {}
    if not isinstance(text, str):
        return result
    for pair in text.split(','):
        try:
            count, window = pair.strip().split(':')
            count, window = int(count), float(window)
            if count >= 0 and math.isfinite(window) and 0 < window <= 86_400:
                result[window] = count
        except (ValueError, TypeError):
            continue
    return result


class RateLimiter:
    """Conservative process-local limit shared by clients using the same key.

    Counts all regions together (stricter than Riot), plus server response
    windows. An injected clock/sleeper permits deterministic offline tests.
    """
    def __init__(self, *, clock=time.monotonic, sleeper=time.sleep, spacing=1.25):
        self.clock, self.sleeper = clock, sleeper
        self.spacing = max(0.0, float(spacing))
        self.events = deque()
        self.windows = {1.0: 20, 120.0: 100}
        self.blocked_until = 0.0
        self.method_blocked = {}
        self.lock = threading.Lock()

    def before(self, method, cancel=None):
        while True:
            _check_cancel(cancel)
            with self.lock:
                now = self.clock()
                horizon = max(self.windows)
                while self.events and self.events[0] <= now - horizon:
                    self.events.popleft()
                wait = max(0.0, self.blocked_until-now, self.method_blocked.get(method, 0)-now)
                if self.events:
                    wait = max(wait, self.events[-1] + self.spacing - now)
                for window, cap in self.windows.items():
                    recent = [t for t in self.events if t > now-window]
                    if len(recent) >= cap:
                        wait = max(wait, recent[-cap]+window-now+0.01)
                if wait <= 0:
                    self.events.append(now)
                    return
            _interruptible_sleep(min(wait, 0.5), cancel, self.sleeper)

    def observe(self, headers, method):
        h = {str(k).lower(): str(v) for k, v in (headers.items() if headers else [])}
        with self.lock:
            now = self.clock()
            app_limits = _header_pairs(h.get('x-app-rate-limit'))
            app_counts = _header_pairs(h.get('x-app-rate-limit-count'))
            for window, cap in app_limits.items():
                if cap < 1:
                    continue
                self.windows[window] = min(self.windows.get(window, cap), cap)
                if app_counts.get(window, -1) >= cap:
                    self.blocked_until = max(self.blocked_until, now+window)
            limits = _header_pairs(h.get('x-method-rate-limit'))
            counts = _header_pairs(h.get('x-method-rate-limit-count'))
            for window, cap in limits.items():
                if cap > 0 and counts.get(window, -1) >= cap:
                    self.method_blocked[method] = max(self.method_blocked.get(method, 0), now+window)

    def defer(self, seconds):
        with self.lock:
            self.blocked_until = max(self.blocked_until, self.clock()+seconds)


_LIMITERS = {}
_LIMITERS_LOCK = threading.Lock()


def _shared_limiter(api_key):
    digest = hashlib.sha256(api_key.encode()).hexdigest()
    with _LIMITERS_LOCK:
        if digest not in _LIMITERS:
            _LIMITERS[digest] = RateLimiter()
        return _LIMITERS[digest]


def _text_segment(value, label, max_length=512):
    if not isinstance(value, str) or not value.strip() or len(value) > max_length:
        raise ValueError(label+' is missing or invalid.')
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError(label+' contains invalid characters.')
    return quote(value.strip(), safe='')


def _retry_after(headers, default, wall_clock=time.time):
    value = headers.get('Retry-After') if headers else None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        try:
            dt = parsedate_to_datetime(value)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            seconds = dt.timestamp()-wall_clock()
        except (ValueError, TypeError, OverflowError):
            seconds = float(default)
    return max(0.0, seconds) if math.isfinite(seconds) else float(default)


class RiotClient:
    def __init__(self, api_key, timeout=20, *, opener=None, limiter=None,
                 cancel=None, retries=2, max_retry_wait=120, sleeper=time.sleep):
        if not isinstance(api_key, str) or not api_key.strip() or len(api_key) > 1024:
            raise ValueError('Riot API key missing or invalid.')
        if any(ord(c) < 33 or ord(c) > 126 for c in api_key.strip()):
            raise ValueError('Invalid Riot API key.')
        if not isinstance(timeout, (int, float)) or not 1 <= timeout <= 120:
            raise ValueError('Invalid timeout.')
        if type(retries) is not int or not 0 <= retries <= 5:
            raise ValueError('Invalid retry count.')
        self._api_key = api_key.strip()
        self.timeout, self.cancel, self.retries = timeout, cancel, retries
        self.max_retry_wait, self.sleeper = max_retry_wait, sleeper
        self.limiter = limiter or _shared_limiter(self._api_key)
        # Disable environment proxies so secrets go only to the selected HTTPS host.
        self.opener = opener or build_opener(ProxyHandler({}), NoRedirect(), HTTPSHandler(context=ssl.create_default_context()))

    def __repr__(self):
        return '<RiotClient credentials=redacted>'

    def _get(self, host, path, method):
        allowed = {p.lower()+'.api.riotgames.com' for p in PLATFORM_REGIONS}
        allowed.update(r+'.api.riotgames.com' for r in PLATFORM_REGIONS.values())
        if host not in allowed or not path.startswith('/') or '://' in path or '\\' in path:
            raise ValueError('API destination not allowed.')
        url = 'https://'+host+path
        for attempt in range(self.retries+1):
            self.limiter.before(method, self.cancel)
            req = Request(url, method='GET', headers={
                'X-Riot-Token': self._api_key, 'Accept': 'application/json',
                'User-Agent': 'BotLaneIQ-private/0.5.1',
            })
            try:
                with self.opener.open(req, timeout=self.timeout) as response:
                    final_url = response.geturl() if hasattr(response, 'geturl') else url
                    if final_url != url:
                        raise RiotError('API redirect rejected.', code='redirect')
                    self.limiter.observe(getattr(response, 'headers', {}), method)
                    raw = response.read(MAX_BODY+1)
                    if len(raw) > MAX_BODY:
                        raise RiotError('Riot response too large.', code='invalid_response')
                try:
                    value = json.loads(raw)
                except (ValueError, UnicodeError):
                    raise RiotError('Invalid Riot response.', code='invalid_response') from None
                _check_cancel(self.cancel)
                return value
            except HTTPError as exc:
                self.limiter.observe(exc.headers, method)
                status = exc.code
                if status == 401:
                    raise RiotError('HTTP 401: authentication failed. Verify the current key in the Developer Portal. The status code alone cannot identify the cause.', code='authorization', status=401) from None
                if status == 403:
                    raise RiotError('HTTP 403: access denied. The status code alone cannot distinguish key, permission or resource issues.', code='authorization', status=403) from None
                if status == 404:
                    raise RiotError('Riot resource not found. Check the account, server or history availability.', code='not_found', status=404) from None
                if 300 <= status < 400:
                    raise RiotError('API redirect rejected.', code='redirect', status=status) from None
                if status == 429:
                    wait = _retry_after(exc.headers, 5)
                    self.limiter.defer(wait)
                    if attempt >= self.retries or wait > self.max_retry_wait:
                        raise RiotError('Riot rate limit reached. Wait for the indicated interval before retrying.', code='rate_limited', status=status, retry_after=wait) from None
                    _interruptible_sleep(wait, self.cancel, self.sleeper)
                    continue
                if status >= 500:
                    if attempt < self.retries:
                        _interruptible_sleep(min(2**attempt*2, 8), self.cancel, self.sleeper)
                        continue
                    raise RiotError('Riot service temporarily unavailable.', code='unavailable', status=status) from None
                raise RiotError('Riot request rejected (HTTP '+str(status)+').', status=status) from None
            except (URLError, TimeoutError, OSError):
                if attempt < self.retries:
                    _interruptible_sleep(min(2**attempt, 4), self.cancel, self.sleeper)
                    continue
                raise RiotError('Unable to establish a secure connection to the Riot API.', code='network') from None
        raise RiotError('Riot request did not complete.')

    @staticmethod
    def _routing(platform):
        platform = canonical_platform(platform)
        return platform, PLATFORM_REGIONS[platform]+'.api.riotgames.com'

    def ranked_entries(self, platform, tier, division, page=1):
        """One public ladder page; identifiers used only for match history lookup."""
        platform=canonical_platform(platform)
        if tier not in ('IRON','BRONZE','SILVER','GOLD','PLATINUM','EMERALD','DIAMOND') or division not in ('I','II','III','IV') or type(page) is not int or not 1<=page<=1000:
            raise ValueError('Invalid ranked tier, division or page.')
        result=self._get(platform.lower()+'.api.riotgames.com', '/lol/league/v4/entries/RANKED_SOLO_5x5/'+tier+'/'+division+'?'+urlencode({'page':page}), 'ranked_entries')
        if not isinstance(result,list) or any(not isinstance(x,dict) for x in result):
            raise RiotError('Invalid ranked page.',code='invalid_response')
        return result

    def resolve_account(self, game_name, tag_line, platform):
        platform, host = self._routing(platform)
        # ACCOUNT-V1 is served on the three account clusters; SEA uses Asia.
        if PLATFORM_REGIONS[platform] == 'sea':
            host = 'asia.api.riotgames.com'
        name = _text_segment(game_name, 'Riot name', 100)
        tag = _text_segment(tag_line, 'Riot tag', 50)
        result = self._get(host, '/riot/account/v1/accounts/by-riot-id/'+name+'/'+tag, 'account')
        if not isinstance(result, dict) or not isinstance(result.get('puuid'), str) or not result['puuid']:
            raise RiotError('Riot response is missing the account identifier.', code='invalid_response')
        return result

    def match_ids(self, puuid, platform, start=0, count=100, queue=420, start_time=None, end_time=None):
        _, host = self._routing(platform)
        if type(start) is not int or start < 0 or type(count) is not int or not 1 <= count <= 100:
            raise ValueError('Invalid pagination. Start must be nonnegative and count must be between 1 and 100.')
        if type(queue) is not int or queue < 0:
            raise ValueError('Invalid queue.')
        params = {'start': start, 'count': count, 'queue': queue}
        for key, value in (('startTime', start_time), ('endTime', end_time)):
            if value is not None:
                if type(value) is not int or value < 0:
                    raise ValueError('Invalid time range.')
                params[key] = value
        if start_time is not None and end_time is not None and start_time > end_time:
            raise ValueError('The time range ends before it starts.')
        value = self._get(host, '/lol/match/v5/matches/by-puuid/'+_text_segment(puuid, 'PUUID')+'/ids?'+urlencode(params), 'match_ids')
        if not isinstance(value, list) or len(value) > count or any(not isinstance(v, str) or not re.fullmatch(r'[A-Z0-9]+_[0-9]+', v) for v in value):
            raise RiotError('Invalid Riot match list.', code='invalid_response')
        return value

    def _match_resource(self, match_id, platform, timeline=False):
        _, host = self._routing(platform)
        if not isinstance(match_id, str) or not re.fullmatch(r'[A-Z0-9]+_[0-9]+', match_id):
            raise ValueError('Invalid match ID.')
        result = self._get(host, '/lol/match/v5/matches/'+match_id+('/timeline' if timeline else ''), 'timeline' if timeline else 'match')
        if (not isinstance(result, dict) or not isinstance(result.get('metadata'), dict)
                or result['metadata'].get('matchId') != match_id):
            raise RiotError('Riot returned an incomplete or different match.', code='invalid_response')
        return result

    def match(self, match_id, platform):
        return self._match_resource(match_id, platform)

    def timeline(self, match_id, platform):
        return self._match_resource(match_id, platform, True)

    def mastery(self, puuid, platform):
        platform = canonical_platform(platform)
        result = self._get(platform.lower()+'.api.riotgames.com', '/lol/champion-mastery/v4/champion-masteries/by-puuid/'+_text_segment(puuid, 'PUUID'), 'mastery')
        if not isinstance(result, list) or any(not isinstance(v, dict) for v in result):
            raise RiotError('Invalid Riot mastery response.', code='invalid_response')
        return result


def sync_player(store, player_id, api_key, max_matches=100, with_timelines=True,
                progress=None, cancel=None, *, client=None, queue=420, start=0,
                end_time=None, matchup_archive=None):
    """Import a bounded snapshot; repeat with a higher bound or next_start.

    The returned end_time must accompany next_start to continue the same stable
    snapshot. Existing detailed matches are skipped when their timeline needs no
    enrichment. No claim is made that the service exposes lifetime history.
    """
    if type(max_matches) is not int or not 1 <= max_matches <= 10_000:
        raise ValueError('The batch must contain 1 to 10,000 matches.')
    if type(start) is not int or start < 0 or type(with_timelines) is not bool:
        raise ValueError('Invalid sync options.')
    anchor = int(time.time()) if end_time is None else end_time
    if type(anchor) is not int or anchor < 0:
        raise ValueError('Invalid time cutoff.')
    player = store.get_player(player_id)
    api = client or RiotClient(api_key, cancel=cancel)
    platform = canonical_platform(player.get('platform', 'EUW1'))
    report = {'status': 'running', 'account_resolved': False, 'scanned': 0,
              'imported': 0, 'duplicates': 0, 'updated_timeline': 0, 'updated_details': 0, 'skipped': 0,
              'timeline_failed': 0, 'mastery_updated': False, 'errors': [],
              'timelines_requested': with_timelines,
              'lane15_attempted': 0, 'lane15_available': 0,
              'lane15_complete': 0, 'lane15_missing': 0,
              'lane15_partial': 0, 'lane15_added': 0,
              'lane15_rechecked': 0, 'context_enriched': 0,
              'warnings': [], 'start': start, 'next_start': start,
              'end_time': anchor, 'more_possible': None, 'queue': queue,
              'source': 'Riot Match-V5', 'coverage': None, 'matchup_archive': {}}
    # These failures stop the batch and leave the current index available for
    # retry. Unavailable individual records (404) advance with an explicit skip.
    retryable_codes = {'authorization', 'rate_limited', 'network', 'unavailable'}
    current_stage, current_match_id = 'account', None
    reported_errors = []
    def emit(phase, message):
        if progress:
            progress({'phase': phase, 'message': message, 'scanned': report['scanned'],
                      'limit': max_matches, 'imported': report['imported']})
    def error(stage, exc, match_id=None):
        # A fatal timeline error can pass through several handlers. Preserve
        # the original diagnostic once instead of adding a generic duplicate.
        if any(exc is previous and stage == previous_stage and match_id == previous_match
               for previous_stage, previous, previous_match in reported_errors):
            return
        item = {'stage': stage, 'code': getattr(exc, 'code', 'invalid_data'),
                'message': str(exc) if isinstance(exc, RiotError) else 'Match data is invalid or incompatible with the profile.'}
        status = getattr(exc, 'status', None)
        if isinstance(exc, RiotError) and type(status) is int:
            item['http_status'] = status
        if match_id:
            item['match_id'] = match_id
        if getattr(exc, 'retry_after', None) is not None:
            item['retry_after'] = exc.retry_after
        report['errors'].append(item)
        reported_errors.append((stage, exc, match_id))
    def archive_record(value, old=False):
        if matchup_archive is None:return
        try:
            status=matchup_archive.record_observation(value) if old else matchup_archive.record(value)
        except Exception:
            # Keep archive failures distinct from already-committed personal data.
            status='archive_error'
        counts=report['matchup_archive'];counts[status]=counts.get(status,0)+1
    try:
        _check_cancel(cancel)
        emit('account', 'Verifying Riot account…')
        account = api.resolve_account(player['game_name'], player['tag_line'], platform)
        if player.get('puuid') and player['puuid'] != account['puuid']:
            raise RiotError('This Riot ID identifies another account. Create a separate profile to keep histories separate.', code='account_changed')
        updated = dict(player, puuid=account['puuid'], platform=platform,
                       game_name=account.get('gameName', player['game_name']),
                       tag_line=account.get('tagLine', player['tag_line']))
        player = store.save_player(updated)
        report['account_resolved'] = True
        existing = {r['match_id']: r for r in store.observations(player_id, queue=queue)}
        # Only for *normal sync* rechecks: a legacy row can have has_timeline
        # true yet no 15-minute metrics (old timestamp parsing bug).  Do not
        # re-download a permanently incomplete timeline on every refresh.
        # Kept distinct from the explicit backfill cursor, so a user can
        # still deliberately retry those records after a Riot/API change.
        auto_check_key = 'sync15_checked_v024:' + player_id
        auto_checked = set(store.get_setting(auto_check_key, [])) if hasattr(store, 'get_setting') else set()
        seen = set()
        cursor = start
        while report['scanned'] < max_matches:
            _check_cancel(cancel)
            count = min(100, max_matches-report['scanned'])
            current_stage, current_match_id = 'history', None
            emit('history', 'Reading available match history…')
            ids = api.match_ids(account['puuid'], platform, start=cursor, count=count,
                                queue=queue, end_time=anchor)
            # Until a history request succeeds, pagination coverage is unknown.
            report['more_possible'] = bool(ids)
            if not ids:
                report['more_possible'] = False
                break
            for match_id in ids:
                _check_cancel(cancel)
                pending_index = cursor
                cursor += 1
                report['scanned'] += 1
                report['next_start'] = cursor
                if match_id in seen:
                    report['duplicates'] += 1
                    continue
                seen.add(match_id)
                old = existing.get(match_id)
                # With timeline enabled, old records without a timeline and
                # those with a legacy/incomplete minute-15 observation are
                # automatically enriched when encountered again.  A separate
                # one-attempt marker prevents endless requests for genuinely
                # absent Riot frames.  Newly created profiles always take
                # the ordinary one-pass path below.
                recheck_lane = bool(
                    old and with_timelines and old.get('has_timeline')
                    and old.get('role') in ('adc', 'support')
                    and (old.get('duration_seconds') or 0) >= 900
                    and isinstance(old.get('metrics'), dict)
                    and any(old['metrics'].get(k) is None
                            for k in ('gold_diff_15', 'cs_diff_15', 'xp_diff_15'))
                    and match_id not in auto_checked)
                recheck_context = bool(old and not old.get('context', {}).get('version'))
                if old and not recheck_context and (not with_timelines or (old.get('has_timeline') is True and not recheck_lane)):
                    report['duplicates'] += 1
                    archive_record(old,old=True)
                    emit('import', 'Match already present. No duplicate was created.')
                    continue
                try:
                    current_stage, current_match_id = 'match', match_id
                    payload = api.match(match_id, platform)
                    timeline = None
                    needs_timeline = with_timelines and (not old or not old.get('has_timeline') or recheck_lane)
                    if needs_timeline:
                        try:
                            current_stage = 'timeline'
                            timeline = api.timeline(match_id, platform)
                        except SyncCancelled:
                            raise
                        except RiotError as exc:
                            report['timeline_failed'] += 1
                            error('timeline', exc, match_id)
                            if exc.code in retryable_codes:
                                # Preserve details already obtained, then stop requests.
                                result = store.import_match(player_id, payload, source='Riot Match-V5')
                                _count_import(report, result)
                                if result.get('status') in ('imported','updated_timeline','updated_details','duplicate') and not result.get('synthetic'):
                                    archive_record(payload)
                                raise
                    current_stage = 'import'
                    result = store.import_match(player_id, payload, timeline, source='Riot Match-V5')
                    _count_import(report, result)
                    if isinstance(result,dict) and result.get('status') in ('imported','updated_timeline','updated_details','duplicate') and not result.get('synthetic'):
                        archive_record(payload)
                    if timeline is not None and isinstance(result, dict) and result.get('lane15_eligible'):
                        # Track real 15-minute extraction on the same pass that
                        # saves the match. Missing metrics must be visible in
                        # the sync report, not mistaken for a successful lane
                        # observation merely because a timeline was downloaded.
                        report['lane15_attempted'] += 1
                        report['lane15_available'] += int(bool(result.get('lane15_available')))
                        report['lane15_complete'] += int(bool(result.get('lane15_complete')))
                        report['lane15_missing'] += int(not result.get('lane15_available'))
                        report['lane15_partial'] += int(bool(result.get('lane15_available'))
                                                        and not result.get('lane15_complete'))
                        report['lane15_added'] += int(bool(result.get('lane15_added')))
                        if recheck_lane:
                            report['lane15_rechecked'] += 1
                    if recheck_lane and timeline is not None:
                        # Only mark a completed retry; interrupted or rejected
                        # requests stay retryable on the next sync.
                        auto_checked.add(match_id)
                        if hasattr(store, 'set_setting'):
                            store.set_setting(auto_check_key, sorted(auto_checked))
                    emit('import', 'Processed match '+str(report['scanned'])+' of '+str(max_matches)+'.')
                except SyncCancelled:
                    # The request may have been cancelled after the offset was
                    # advanced but before the match was imported.
                    report['next_start'] = pending_index
                    raise
                except RiotError as exc:
                    if exc.code in retryable_codes:
                        report['next_start'] = pending_index
                        raise
                    error('match', exc, match_id)
                    report['skipped'] += 1
                except (ValueError, KeyError, TypeError):
                    error('import', ValueError(), match_id)
                    report['skipped'] += 1
            if len(ids) < count:
                report['more_possible'] = False
                break
        _check_cancel(cancel)
        current_stage, current_match_id = 'mastery', None
        emit('mastery', 'Updating historical experience…')
        try:
            store.save_mastery(player_id, api.mastery(account['puuid'], platform))
            report['mastery_updated'] = True
        except SyncCancelled:
            raise
        except RiotError as exc:
            error('mastery', exc)
        except (ValueError, KeyError, TypeError) as exc:
            # A malformed or mismatched mastery snapshot must not discard the
            # report for matches that have already been committed successfully.
            error('mastery', exc)
        report['status'] = 'partial' if report['errors'] else 'completed'
        if report['lane15_attempted'] and report['lane15_available'] == 0:
            # Completed network calls without any usable lane snapshots may
            # signal an upstream format change. Never silently call this a
            # fully successful metric import.
            report['status'] = 'partial'
    except SyncCancelled:
        report['status'] = 'cancelled'
    except RiotError as exc:
        error(current_stage, exc, current_match_id)
        report['status'] = 'partial' if report['scanned'] else 'error'
    report['coverage'] = store.coverage(player_id)
    if report['matchup_archive'].get('archive_error'):
        report['warnings'].append('Some personal matches were saved without their matchup archive context. See matchup_archive.')
    if report['lane15_missing'] or report['lane15_partial']:
        report['warnings'].append(
            f"Minute-15 lane metrics are missing in {report['lane15_missing']} and are partial in "
            f"{report['lane15_partial']} eligible games with downloaded timelines. "
            "Missing values were not estimated. Check coverage."
        )
    if report['more_possible']:
        report['warnings'].append('Batch limit reached. Older games may exist, so coverage may be incomplete.')
    elif report['more_possible'] is None:
        report['warnings'].append('History unverified. It is unclear whether older games are available.')
    emit('done', 'Sync '+report['status']+'.')
    return report


def _count_import(report, result):
    if isinstance(result, dict) and result.get('context_enriched'):
        report['context_enriched'] = report.get('context_enriched', 0) + 1
    status = result.get('status') if isinstance(result, dict) else result
    if status == 'imported':
        report['imported'] += 1
    elif status == 'updated_timeline':
        report['updated_timeline'] += 1
    elif status == 'updated_details':
        report['updated_details'] += 1
    elif status == 'duplicate':
        report['duplicates'] += 1
    else:
        report['skipped'] += 1


def backfill_timeline_15(store, player_id, api_key, max_matches=100,
                         progress=None, cancel=None, *, client=None):
    """Repair the minute-15 metrics of already archived ranked matches.

    This is distinct from historical pagination: no new match IDs are required.
    Raw timelines were deliberately not persisted, so this must re-fetch both
    match details (participant IDs) and timelines for affected matches.
    Success and no-data attempts are tracked per player, and can be resumed.
    """
    if type(max_matches) is not int or not 1 <= max_matches <= 1000:
        raise ValueError('The backfill batch must contain 1 to 1,000 games.')
    player = store.get_player(player_id)
    platform = canonical_platform(player['platform'])
    api = client or RiotClient(api_key, cancel=cancel)
    setting_name = 'timeline15_checked_v022:' + player_id
    checked = set(store.get_setting(setting_name, []))
    observations = store.observations(player_id, queue=420)
    outstanding = [r for r in observations
                   if r['match_id'] not in checked and r['role'] in ('adc', 'support')
                   and r['duration_seconds'] >= 900
                   and all(r['metrics'].get(k) is None for k in ('gold_diff_15', 'cs_diff_15', 'xp_diff_15'))]
    selected = outstanding[:max_matches]
    report = {'status': 'running', 'scanned': 0, 'updated_timeline': 0,
              'still_missing': 0, 'skipped': 0, 'errors': [],
              'candidates': len(outstanding), 'selected': len(selected),
              'remaining': len(outstanding), 'source': 'Riot Match-V5 · lane data backfill'}
    retryable = {'authorization', 'rate_limited', 'network', 'unavailable'}

    def emit(message):
        if progress:
            progress({'phase': 'repair15', 'message': message, 'scanned': report['scanned'],
                      'limit': len(selected), 'imported': report['updated_timeline']})

    def err(stage, exc, mid=None):
        item = {'stage': stage, 'code': getattr(exc, 'code', 'invalid_data'),
                'message': str(exc) if isinstance(exc, RiotError) else 'Invalid match data.'}
        if isinstance(exc, RiotError) and type(exc.status) is int:
            item['http_status'] = exc.status
        # Match IDs are not credentials; keep only for local error diagnostics.
        if mid:
            item['match_id'] = mid
        report['errors'].append(item)

    def mark_checked(mid):
        checked.add(mid)
        store.set_setting(setting_name, sorted(checked))

    try:
        for row in selected:
            _check_cancel(cancel)
            mid = row['match_id']
            emit('Backfilling lane metrics…')
            try:
                match = api.match(mid, platform)
                timeline = api.timeline(mid, platform)
                # _timeline_metrics and import_match validate the Riot identity and IDs.
                result = store.import_match(player_id, match, timeline)
                report['scanned'] += 1
                # The existing importer returns 'updated_timeline' when a
                # missing 15-minute value has been added to an old observation.
                if result['status'] == 'updated_timeline':
                    report['updated_timeline'] += 1
                else:
                    report['still_missing'] += 1
                mark_checked(mid)
            except SyncCancelled:
                raise
            except RiotError as exc:
                err('repair15', exc, mid)
                report['skipped'] += 1
                if exc.code in retryable:
                    raise
                mark_checked(mid)  # Not found or unavailable for this match.
            except (ValueError, KeyError, TypeError) as exc:
                err('repair15', exc, mid)
                report['skipped'] += 1
                mark_checked(mid)
        report['status'] = 'partial' if report['errors'] else 'completed'
    except SyncCancelled:
        report['status'] = 'cancelled'
    except RiotError:
        report['status'] = 'partial' if report['scanned'] else 'error'
    report['remaining'] = max(0, len(outstanding) - len(selected)) + sum(
        1 for row in selected if row['match_id'] not in checked)
    report['coverage'] = store.coverage(player_id)
    emit('Backfill complete: ' + report['status'] + '.')
    return report
