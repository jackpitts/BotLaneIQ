"""Experimental read-only LCU diagnostic; no automatic pick or player lookup.

Only a validated local League lockfile is read. TLS certificate validation is
mandatory. The caller may supply the official Riot CA file; verification is
never disabled. Automatic discovery lives in client_connection, not this module.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
import secrets
import ssl
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener


class LCUError(RuntimeError):
    def __init__(self, message, *, code='lcu_error'):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Connection:
    process_name: str
    pid: int
    port: int
    password: str = field(repr=False)
    protocol: str = 'https'


def read_lockfile(path):
    try:
        p = Path(path).expanduser()
        if not p.is_file() or p.stat().st_size > 8192:
            raise LCUError('Lockfile del client assente o non valido.', code='lockfile')
        text = p.read_text(encoding='utf-8').strip()
    except (OSError, UnicodeError, TypeError):
        raise LCUError('Impossibile leggere il lockfile selezionato.', code='lockfile') from None
    parts = text.split(':')
    if len(parts) != 5:
        raise LCUError('Formato del lockfile non riconosciuto.', code='lockfile')
    name, pid, port, password, protocol = parts
    if not re.fullmatch(r'LeagueClient(?:Ux)?', name) or not pid.isdigit() or not port.isdigit():
        raise LCUError('Lockfile non riconosciuto come client League.', code='lockfile')
    if not 1 <= int(pid) <= 2**31-1 or not 1 <= int(port) <= 65535:
        raise LCUError('Porta o processo del lockfile non valido.', code='lockfile')
    if protocol != 'https' or not password or len(password) > 1024 or any(ord(c) < 33 or ord(c) > 126 for c in password):
        raise LCUError('Parametri di connessione LCU non validi.', code='lockfile')
    return Connection(name, int(pid), int(port), password, protocol)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise LCUError('Redirect LCU rifiutato.', code='redirect')


def _positive_id(value):
    return value if type(value) is int and value > 0 else None


def sanitize_session(session, *, ranked_verified=False):
    """Return champion choices only; discard identity and unrelated session data.

    Enemy picks are exposed only if a completed visible pick action confirms the
    champion. Player IDs, names, encrypted identities and enemy intents never
    leave this function. Roles of the enemy team remain unknown by design.
    """
    if not ranked_verified:
        raise LCUError('Coda Draft/ranked non verificata: lettura dei pick disabilitata.', code='queue_unverified')
    if not isinstance(session, dict):
        raise LCUError('Sessione champion select non valida.', code='invalid_response')
    actions = session.get('actions', [])
    if not isinstance(actions, list):
        raise LCUError('Azioni della champion select non valide.', code='invalid_response')
    flat = [a for turn in actions if isinstance(turn, list) for a in turn if isinstance(a, dict)]
    completed_picks = {}
    bans = set()
    for action in flat:
        champion = _positive_id(action.get('championId'))
        if not champion or action.get('completed') is not True:
            continue
        if action.get('type') == 'pick' and type(action.get('actorCellId')) is int:
            completed_picks[action['actorCellId']] = champion
        elif action.get('type') == 'ban':
            bans.add(champion)
    team_cells = {}
    for key in ('myTeam', 'theirTeam'):
        rows = session.get(key, [])
        if not isinstance(rows, list):
            raise LCUError('Squadra della champion select non valida.', code='invalid_response')
        cells = [r['cellId'] for r in rows if isinstance(r, dict) and type(r.get('cellId')) is int]
        if len(set(cells)) != len(cells):
            raise LCUError('Celle duplicate nella champion select.', code='invalid_response')
        team_cells[key] = set(cells)
    if team_cells['myTeam'] & team_cells['theirTeam']:
        raise LCUError('Le squadre della champion select hanno celle sovrapposte.', code='invalid_response')
    teams = {}
    for key, output_key in (('myTeam', 'allies'), ('theirTeam', 'enemies')):
        visible_picks = {champion for cell, champion in completed_picks.items() if cell in team_cells[key]}
        rows = session.get(key, [])
        if not isinstance(rows, list):
            raise LCUError('Squadra della champion select non valida.', code='invalid_response')
        result = []
        for row in rows:
            if not isinstance(row, dict) or type(row.get('cellId')) is not int:
                continue
            cell = row['cellId']
            row_champion = _positive_id(row.get('championId'))
            # Completed champion IDs stay visible after team champion swaps.
            picked = row_champion if row_champion in visible_picks else completed_picks.get(cell)
            if key == 'myTeam':
                champion = picked or _positive_id(row.get('championId'))
                hover = None if champion else _positive_id(row.get('championPickIntent'))
                role = row.get('assignedPosition')
                role = role if role in ('top', 'jungle', 'middle', 'bottom', 'utility') else None
            else:
                # Do not expose internal enemy hovers or assigned roles.
                champion, hover, role = picked, None, None
            result.append({'cell_id': cell, 'champion_id': champion,
                           'hover_champion_id': hover, 'locked': bool(picked), 'role': role})
        teams[output_key] = result
    return {**teams, 'bans': sorted(bans), 'enemy_roles_confirmed': False,
            'notice': 'Lettura sperimentale: conferma manualmente i ruoli avversari. Nessuna selezione automatica.'}


SUPPORTED_DRAFT_QUEUES = frozenset((400, 420, 440))  # Normal Draft, Solo/Duo, Flex

# A process-local marker for draft lifecycle changes. It never contains an
# account, a credential, or a recoverable raw game identifier, and is not saved.
_DRAFT_ID_SALT = secrets.token_bytes(32)


def _draft_marker(gameflow):
    try:
        value = gameflow['gameData']['gameId']
    except (TypeError, KeyError):
        return None
    if type(value) is not int or not 0 < value <= 2**64 - 1:
        return None
    return hashlib.blake2b(str(value).encode('ascii'), key=_DRAFT_ID_SALT, digest_size=12).hexdigest()


class LCUClient:
    _PATHS = {'/lol-gameflow/v1/gameflow-phase', '/lol-gameflow/v1/session', '/lol-champ-select/v1/session'}

    def __init__(self, lockfile, ca_file=None, *, timeout=4, opener=None):
        self._connection = read_lockfile(lockfile)
        if not isinstance(timeout, (int, float)) or not 1 <= timeout <= 20:
            raise ValueError('Timeout LCU non valido.')
        self.timeout = timeout
        try:
            context = ssl.create_default_context(cafile=str(ca_file) if ca_file else None)
            if ca_file:
                # Python 3.13 enables X509_STRICT by default. Some certificates
                # used by the local League client omit the Authority Key Identifier.
                # For this loopback-only connection with an explicitly trusted
                # Riot CA, allow legacy X.509 profiles; CA-chain validation,
                # hostname verification and CERT_REQUIRED all remain enabled.
                context.verify_flags &= ~ssl.VERIFY_X509_STRICT
        except (OSError, ssl.SSLError):
            raise LCUError('Certificato CA non valido. Usa una fonte Riot ufficiale.', code='certificate') from None
        self.opener = opener or build_opener(ProxyHandler({}), _NoRedirect(), HTTPSHandler(context=context))

    def __repr__(self):
        return '<LCUClient credentials=redacted>'

    def _get(self, path):
        if path not in self._PATHS:
            raise ValueError('Operazione LCU non consentita.')
        conn = self._connection
        url = 'https://127.0.0.1:'+str(conn.port)+path
        auth = base64.b64encode(('riot:'+conn.password).encode()).decode('ascii')
        req = Request(url, method='GET', headers={'Authorization': 'Basic '+auth, 'Accept': 'application/json'})
        try:
            with self.opener.open(req, timeout=self.timeout) as response:
                if hasattr(response, 'geturl') and response.geturl() != url:
                    raise LCUError('Redirect LCU rifiutato.', code='redirect')
                body = response.read(2_000_001)
                if len(body) > 2_000_000:
                    raise LCUError('Risposta LCU troppo grande.', code='invalid_response')
            return json.loads(body)
        except HTTPError as exc:
            if exc.code == 404:
                raise LCUError('La champion select non è disponibile in questo momento.', code='not_ready') from None
            if exc.code in (401, 403):
                raise LCUError('Sessione LCU scaduta: rileggi il lockfile del client avviato.', code='authorization') from None
            raise LCUError('Il client League ha rifiutato la lettura.', code='http_error') from None
        except (ssl.SSLError, URLError, TimeoutError, OSError) as exc:
            if isinstance(exc, ssl.SSLCertVerificationError) or isinstance(getattr(exc, 'reason', None), ssl.SSLCertVerificationError):
                raise LCUError('Certificato del client non verificabile. Controlla la CA Riot; la verifica TLS resta attiva.', code='certificate') from None
            raise LCUError('Connessione LCU non riuscita. Verifica client avviato e certificato CA Riot; la verifica TLS resta attiva.', code='connection') from None
        except (ValueError, UnicodeError):
            raise LCUError('Risposta LCU non valida.', code='invalid_response') from None

    def snapshot(self):
        phase = self._get('/lol-gameflow/v1/gameflow-phase')
        allowed_phases = {'None', 'Lobby', 'Matchmaking', 'ReadyCheck', 'ChampSelect',
                          'GameStart', 'InProgress', 'WaitingForStats', 'PreEndOfGame', 'EndOfGame',
                          'Reconnect', 'WatchInProgress', 'CheckedIntoTournament'}
        if not isinstance(phase, str) or phase not in allowed_phases:
            phase = 'Unknown'
        result = {'phase': phase, 'connected': True, 'session': None, 'draft_id': None,
                  'experimental': True, 'live_validated': False}
        if phase == 'ChampSelect':
            gameflow = self._get('/lol-gameflow/v1/session')
            result['draft_id'] = _draft_marker(gameflow)
            try:
                queue_id = gameflow['gameData']['queue']['id']
            except (KeyError, TypeError):
                queue_id = None
            result['queue_id'] = queue_id if type(queue_id) is int else None
            if type(queue_id) is not int or queue_id not in SUPPORTED_DRAFT_QUEUES:
                result['notice'] = 'Lettura dei pick disponibile per Normal Draft (400), ranked Solo/Duo (420) e Flex (440).'
                return result
            result['session'] = sanitize_session(self._get('/lol-champ-select/v1/session'), ranked_verified=True)
        return result
