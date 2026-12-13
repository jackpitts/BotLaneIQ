"""Synthetic offline fixtures. These tests do not establish live LCU support."""
import json
import ssl
from pathlib import Path
import tempfile
import unittest
from urllib.error import URLError
from urllib.request import HTTPSHandler

from botlane.lcu import LCUClient, LCUError, read_lockfile, sanitize_session


class Response:
    def __init__(self,value): self.body=json.dumps(value).encode()
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def read(self,size):return self.body[:size]


class Opener:
    def __init__(self,*values):self.values=list(values);self.requests=[]
    def open(self,request,timeout):
        self.requests.append(request)
        value=self.values.pop(0)
        if isinstance(value,Exception):raise value
        return Response(value)


def session_fixture():
    return {'myTeam':[{'cellId':0,'championId':51,'championPickIntent':0,'summonerId':123,
                       'puuid':'PRIVATE_ID','assignedPosition':'bottom'}],
            'theirTeam':[{'cellId':5,'championId':222,'championPickIntent':777,'summonerId':456,
                          'displayName':'HIDDEN_NAME','assignedPosition':'bottom'},
                         {'cellId':6,'championId':99,'championPickIntent':99}],
            'actions':[[{'type':'pick','actorCellId':0,'championId':51,'completed':True},
                        {'type':'pick','actorCellId':5,'championId':222,'completed':True},
                        {'type':'pick','actorCellId':6,'championId':99,'completed':False}],
                       [{'type':'ban','actorCellId':1,'championId':157,'completed':True},
                        {'type':'ban','actorCellId':2,'championId':555,'completed':False}]],
            'bans':{'myTeamBans':[157],'theirTeamBans':[555]}}


class LCUTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'lockfile'
        self.path.write_text('LeagueClient:123:54321:SYNTHETIC_SECRET:https')
    def tearDown(self):self.temp.cleanup()

    def test_explicit_lockfile_validated_without_secret_repr(self):
        result=read_lockfile(self.path)
        self.assertEqual(result.port,54321)
        self.assertNotIn('SYNTHETIC_SECRET',repr(result))

    def test_bad_process_port_protocol_and_format_rejected(self):
        for value in ('Other:1:123:s:https','LeagueClient:1:99999:s:https',
                      'LeagueClient:1:123:s:http','LeagueClient:1:123:s:extra:https'):
            self.path.write_text(value)
            with self.assertRaises(LCUError):read_lockfile(self.path)

    def test_unverified_queue_does_not_expose_champions(self):
        with self.assertRaises(LCUError):sanitize_session(session_fixture())

    def test_only_confirmed_enemy_picks_and_no_identities(self):
        result=sanitize_session(session_fixture(),ranked_verified=True)
        self.assertEqual(result['enemies'][0]['champion_id'],222)
        self.assertIsNone(result['enemies'][0]['role'])
        self.assertIsNone(result['enemies'][1]['champion_id'])
        self.assertTrue(all(x['hover_champion_id'] is None for x in result['enemies']))
        self.assertEqual(result['bans'],[157])
        text=json.dumps(result)
        for forbidden in ('PRIVATE_ID','HIDDEN_NAME','summonerId','puuid','777','555'):
            self.assertNotIn(forbidden,text)

    def test_visible_completed_swaps_use_current_champion(self):
        data=session_fixture()
        data['theirTeam'][1]['championId']=222
        data['theirTeam'][0]['championId']=99
        data['actions'][0][2]['completed']=True
        result=sanitize_session(data,ranked_verified=True)
        self.assertEqual([x['champion_id'] for x in result['enemies']],[99,222])

    def test_allied_completed_champion_does_not_confirm_hidden_enemy(self):
        data=session_fixture();data['theirTeam'][1]['championId']=51
        result=sanitize_session(data,ranked_verified=True)
        self.assertIsNone(result['enemies'][1]['champion_id'])
        self.assertFalse(result['enemies'][1]['locked'])

    def test_duplicate_or_cross_team_cells_rejected(self):
        data=session_fixture();data['theirTeam'][1]['cellId']=0
        with self.assertRaises(LCUError):sanitize_session(data,ranked_verified=True)
        data=session_fixture();data['theirTeam'][1]['cellId']=5
        with self.assertRaises(LCUError):sanitize_session(data,ranked_verified=True)

    def test_lobby_does_not_request_champion_select(self):
        opener=Opener('Lobby')
        result=LCUClient(self.path,opener=opener).snapshot()
        self.assertIsNone(result['session'])
        self.assertEqual(len(opener.requests),1)

    def test_unsupported_queue_does_not_request_champion_select(self):
        opener=Opener('ChampSelect',{'gameData':{'queue':{'id':450}}})
        result=LCUClient(self.path,opener=opener).snapshot()
        self.assertIsNone(result['session'])
        self.assertEqual(len(opener.requests),2)

    def test_normal_draft_400_reads_confirmed_picks_and_bans(self):
        opener=Opener('ChampSelect',{'gameData':{'queue':{'id':400}}},session_fixture())
        result=LCUClient(self.path,opener=opener).snapshot()
        self.assertEqual(result['queue_id'],400)
        self.assertEqual(result['session']['enemies'][0]['champion_id'],222)
        self.assertEqual(result['session']['bans'],[157])
        self.assertEqual(len(opener.requests),3)
        self.assertTrue(all(req.get_method()=='GET' for req in opener.requests))

    def test_queue_boolean_is_rejected(self):
        opener=Opener('ChampSelect',{'gameData':{'queue':{'id':True}}})
        result=LCUClient(self.path,opener=opener).snapshot()
        self.assertIsNone(result['session'])
        self.assertEqual(len(opener.requests),2)

    def test_draft_marker_is_stable_in_process_and_changes_between_sessions(self):
        def capture(game_id):
            opener=Opener('ChampSelect',{'gameData':{'queue':{'id':400},'gameId':game_id}},session_fixture())
            return LCUClient(self.path,opener=opener).snapshot()
        first=capture(990000001)
        same=capture(990000001)
        other=capture(990000002)
        self.assertEqual(first['draft_id'],same['draft_id'])
        self.assertNotEqual(first['draft_id'],other['draft_id'])
        self.assertEqual(len(first['draft_id']),24)
        self.assertNotIn('990000001',json.dumps(first))
        self.assertNotIn('SYNTHETIC_SECRET',json.dumps(first))

    def test_missing_or_unusable_game_id_cannot_be_a_draft_marker(self):
        for value in (0,-1,None,True,'990000001',2**65):
            opener=Opener('ChampSelect',{'gameData':{'queue':{'id':420},'gameId':value}},session_fixture())
            result=LCUClient(self.path,opener=opener).snapshot()
            self.assertIsNone(result['draft_id'])

    def test_non_draft_state_has_no_draft_marker(self):
        self.assertIsNone(LCUClient(self.path,opener=Opener('Lobby')).snapshot()['draft_id'])

    def test_ranked_snapshot_is_get_only_loopback(self):
        opener=Opener('ChampSelect',{'gameData':{'queue':{'id':420}}},session_fixture())
        api=LCUClient(self.path,opener=opener)
        result=api.snapshot()
        self.assertEqual(result['session']['allies'][0]['champion_id'],51)
        self.assertFalse(result['live_validated'])
        for req in opener.requests:
            self.assertEqual(req.get_method(),'GET')
            self.assertTrue(req.full_url.startswith('https://127.0.0.1:54321/'))
        self.assertNotIn('SYNTHETIC_SECRET',repr(api))

    def test_write_and_nonallowlisted_read_are_impossible(self):
        api=LCUClient(self.path,opener=Opener())
        with self.assertRaises(ValueError):api._get('/lol-champ-select/v1/session/actions/0')
        with self.assertRaises(ValueError):api._get('https://evil.example')

    def test_riot_ca_allows_legacy_certificate_profile_but_verifies_tls(self):
        ca = Path(__file__).resolve().parents[1]/'data'/'riotgames.pem'
        self.assertTrue(ca.is_file())
        client = LCUClient(self.path, ca_file=ca)
        handler = next(h for h in client.opener.handlers if isinstance(h, HTTPSHandler))
        context = handler._context
        self.assertFalse(context.verify_flags & ssl.VERIFY_X509_STRICT)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assertTrue(context.get_ca_certs(binary_form=True))

    def test_default_ca_does_not_change_tls_strictness(self):
        client = LCUClient(self.path)
        handler = next(h for h in client.opener.handlers if isinstance(h, HTTPSHandler))
        context = handler._context
        expected = ssl.create_default_context()
        self.assertEqual(bool(context.verify_flags & ssl.VERIFY_X509_STRICT),
                         bool(expected.verify_flags & ssl.VERIFY_X509_STRICT))
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    def test_invalid_ca_is_rejected_not_silently_ignored(self):
        bad_ca = Path(self.temp.name)/'bad-ca.pem'
        bad_ca.write_text('NOT A CERTIFICATE')
        with self.assertRaises(LCUError) as caught:
            LCUClient(self.path, ca_file=bad_ca)
        self.assertEqual(caught.exception.code, 'certificate')

    def test_tls_failure_is_explicit_and_never_relaxes_verification(self):
        opener=Opener(URLError('secret SYNTHETIC_SECRET cert error'))
        api=LCUClient(self.path,opener=opener)
        with self.assertRaises(LCUError) as caught:api.snapshot()
        self.assertIn('TLS resta attiva',str(caught.exception))
        self.assertNotIn('SYNTHETIC_SECRET',str(caught.exception))

    def test_certificate_verification_failure_has_terminal_safe_error_code(self):
        for error in (ssl.SSLCertVerificationError('private certificate detail'),
                      URLError(ssl.SSLCertVerificationError('private certificate detail'))):
            with self.subTest(wrapped=isinstance(error,URLError)):
                api=LCUClient(self.path,opener=Opener(error))
                with self.assertRaises(LCUError) as caught:
                    api.snapshot()
                self.assertEqual(caught.exception.code,'certificate')
                self.assertIn('TLS resta attiva',str(caught.exception))
                self.assertNotIn('private certificate detail',str(caught.exception))


if __name__=='__main__':unittest.main()
