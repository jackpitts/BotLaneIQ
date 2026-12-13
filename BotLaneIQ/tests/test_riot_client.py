"""Offline network fixtures only: no player data and no valid Riot credentials."""
import io
import json
import threading
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError, URLError

from botlane.riot_client import (NoRedirect, RateLimiter, RiotClient, RiotError,
                                 SyncCancelled, canonical_platform, sync_player)


class Clock:
    def __init__(self): self.t = 0.0
    def now(self): return self.t
    def sleep(self, seconds): self.t += seconds


class Response:
    def __init__(self, value, headers=None, raw=None):
        self.raw = raw if raw is not None else json.dumps(value).encode()
        self.headers = headers or {}
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def read(self, size): return self.raw[:size]


class Opener:
    def __init__(self, responses): self.responses=list(responses); self.requests=[]
    def open(self, request, timeout):
        self.requests.append(request)
        response = self.responses.pop(0)
        if isinstance(response, Exception): raise response
        return response


def make_client(responses, **kwargs):
    clock=Clock(); opener=Opener(responses)
    limiter=RateLimiter(clock=clock.now,sleeper=clock.sleep,spacing=0)
    client=RiotClient('TEST-NOT-A-VALID-KEY',opener=opener,limiter=limiter,sleeper=clock.sleep,**kwargs)
    return client,opener,clock


class RiotClientTests(unittest.TestCase):
    def test_account_quotes_unicode_and_slashes(self):
        api,opener,_=make_client([Response({'puuid':'fake'})])
        self.assertEqual(api.resolve_account('Nome / é','tag','EUW')['puuid'],'fake')
        url=opener.requests[0].full_url
        self.assertEqual(url,'https://europe.api.riotgames.com/riot/account/v1/accounts/by-riot-id/Nome%20%2F%20%C3%A9/tag')
        self.assertEqual(opener.requests[0].get_method(),'GET')

    def test_mastery_platform_and_match_region_are_distinct(self):
        api,opener,_=make_client([Response([]),Response({'metadata':{'matchId':'EUW1_12'}})])
        api.mastery('fake','EUW1');api.match('EUW1_12','EUW1')
        self.assertTrue(opener.requests[0].full_url.startswith('https://euw1.api.riotgames.com/'))
        self.assertTrue(opener.requests[1].full_url.startswith('https://europe.api.riotgames.com/'))

    def test_match_ids_encode_snapshot_and_page(self):
        api,opener,_=make_client([Response(['EUW1_1'])])
        self.assertEqual(api.match_ids('fake','EUW1',start=100,count=50,end_time=123),['EUW1_1'])
        self.assertIn('start=100&count=50&queue=420&endTime=123',opener.requests[0].full_url)

    def test_validation_prevents_untrusted_hosts_and_bad_ids(self):
        api,opener,_=make_client([])
        for platform in ('evil.example','https://EUW1','',None):
            with self.assertRaises(ValueError): canonical_platform(platform)
        with self.assertRaises(ValueError): api._get('evil.example','/path','test')
        with self.assertRaises(ValueError): api.match('../escape','EUW1')
        with self.assertRaises(ValueError): api.match_ids('fake','EUW1',count=101)
        with self.assertRaises(ValueError): api.match_ids('fake','EUW1',start_time=20,end_time=10)
        self.assertFalse(opener.requests)

    def test_unauthorized_not_retried_and_details_redacted(self):
        messages=[]
        for status in (401,403):
            with self.subTest(status=status):
                err=HTTPError('https://example.test/PRIVATE_PUUID',status,'TEST-NOT-A-VALID-KEY',
                              {'X-Private':'PRIVATE_HEADER'},io.BytesIO(b'PRIVATE_RESPONSE'))
                api,opener,_=make_client([err,Response([])])
                with self.assertRaises(RiotError) as caught: api.mastery('fake','EUW1')
                self.assertEqual(caught.exception.code,'authorization')
                self.assertEqual(caught.exception.status,status)
                self.assertIn(str(status),str(caught.exception))
                for private in ('TEST-NOT','PRIVATE_PUUID','PRIVATE_HEADER','PRIVATE_RESPONSE'):
                    self.assertNotIn(private,str(caught.exception))
                self.assertNotIn('TEST-NOT',repr(api))
                self.assertEqual(len(opener.requests),1)
                messages.append(str(caught.exception))
        self.assertNotEqual(*messages)

    def test_rate_limit_retry_after_is_honored(self):
        err=HTTPError('https://example.test',429,'rate',{'Retry-After':'2'},None)
        api,opener,clock=make_client([err,Response([])])
        self.assertEqual(api.mastery('fake','EUW1'),[])
        self.assertGreaterEqual(clock.t,2)
        self.assertEqual(len(opener.requests),2)

    def test_excessive_retry_after_stops_without_retry(self):
        err=HTTPError('https://example.test',429,'rate',{'Retry-After':'600'},None)
        api,opener,_=make_client([err])
        with self.assertRaises(RiotError) as caught: api.mastery('fake','EUW1')
        self.assertEqual(caught.exception.retry_after,600)
        self.assertEqual(len(opener.requests),1)

    def test_service_retry_is_bounded(self):
        errs=[HTTPError('https://example.test',503,'no',{},None) for _ in range(3)]
        api,opener,_=make_client(errs)
        with self.assertRaises(RiotError) as caught: api.mastery('fake','EUW1')
        self.assertEqual(caught.exception.code,'unavailable')
        self.assertEqual(len(opener.requests),3)

    def test_network_exception_does_not_echo_secret(self):
        api,_,_=make_client([URLError('TEST-NOT-A-VALID-KEY')],retries=0)
        with self.assertRaises(RiotError) as caught: api.mastery('fake','EUW1')
        self.assertNotIn('TEST-NOT',str(caught.exception))

    def test_invalid_json_and_wrong_match_rejected(self):
        api,_,_=make_client([Response(None,raw=b'<html>bad</html>')])
        with self.assertRaises(RiotError): api.mastery('fake','EUW1')
        api,_,_=make_client([Response({'metadata':{'matchId':'EUW1_2'}})])
        with self.assertRaises(RiotError): api.match('EUW1_1','EUW1')

    def test_redirect_handler_never_forwards_auth(self):
        with self.assertRaises(RiotError):
            NoRedirect().redirect_request(None,None,302,'',{},'https://evil.example')

    def test_rate_limiter_server_windows_and_cancel(self):
        clock=Clock();lim=RateLimiter(clock=clock.now,sleeper=clock.sleep,spacing=0)
        lim.observe({'X-Method-Rate-Limit':'1:2','X-Method-Rate-Limit-Count':'1:2'},'match')
        lim.before('match')
        self.assertGreaterEqual(clock.t,2)
        event=threading.Event();event.set()
        with self.assertRaises(SyncCancelled):lim.before('match',event)

    def test_rate_limiter_conservative_global_window(self):
        clock=Clock();lim=RateLimiter(clock=clock.now,sleeper=clock.sleep,spacing=0)
        for _ in range(21):lim.before('test')
        self.assertGreaterEqual(clock.t,1)


class Store:
    def __init__(self):
        self.player={'id':'p','game_name':'Synthetic','tag_line':'TEST','platform':'EUW1','puuid':None}
        self.rows={}; self.import_calls=[];self.mastery=None
    def get_player(self,pid):return dict(self.player)
    def save_player(self,data):self.player=dict(data);return dict(data)
    def observations(self,pid,queue=420):return list(self.rows.values())
    def import_match(self,pid,payload,timeline=None,source=None):
        mid=payload['metadata']['matchId'];old=self.rows.get(mid)
        status='updated_timeline' if old and timeline else 'duplicate' if old else 'imported'
        self.rows[mid]={'match_id':mid,'has_timeline':bool(timeline) or bool(old and old['has_timeline']),
                        'context': {'version': 1}}
        self.import_calls.append((mid,bool(timeline)))
        return {'status':status}
    def save_mastery(self,pid,payload):self.mastery=payload
    def coverage(self,pid):return {'matches':len(self.rows)}


class API:
    def __init__(self,n=3):
        self.ids=['EUW1_'+str(i) for i in range(1,n+1)]
        self.calls=[];self.timeline_error=None;self.mastery_error=None;self.puuid='FAKE_PUUID'
    def resolve_account(self,name,tag,platform):self.calls.append('account');return {'puuid':self.puuid}
    def match_ids(self,puuid,platform,**kwargs):
        self.calls.append(('ids',kwargs));return self.ids[kwargs['start']:kwargs['start']+kwargs['count']]
    def match(self,mid,platform):self.calls.append(('match',mid));return {'metadata':{'matchId':mid}}
    def timeline(self,mid,platform):
        self.calls.append(('timeline',mid))
        if self.timeline_error:raise self.timeline_error
        return {'metadata':{'matchId':mid}}
    def mastery(self,puuid,platform):
        self.calls.append('mastery')
        if self.mastery_error:raise self.mastery_error
        return []


class SyncTests(unittest.TestCase):
    def test_account_authorization_report_keeps_status_and_unknown_history(self):
        for status in (401,403):
            with self.subTest(status=status):
                store=Store()
                err=HTTPError('https://example.test/PRIVATE_PUUID',status,'TEST-NOT-A-VALID-KEY',
                              {'X-Private':'PRIVATE_HEADER'},io.BytesIO(b'PRIVATE_RESPONSE'))
                api,opener,_=make_client([err,Response([])])
                report=sync_player(store,'p','not-used',client=api)
                self.assertEqual(report['status'],'error')
                self.assertFalse(report['account_resolved'])
                self.assertEqual(report['scanned'],0)
                self.assertEqual(report['imported'],0)
                self.assertEqual(report['next_start'],0)
                self.assertIsNone(report['more_possible'])
                self.assertFalse(any('Lotto limitato' in w for w in report['warnings']))
                self.assertEqual(len(report['errors']),1)
                error=report['errors'][0]
                self.assertEqual(error['stage'],'account')
                self.assertEqual(error['http_status'],status)
                self.assertEqual(error['code'],'authorization')
                self.assertEqual(len(opener.requests),1)
                self.assertIn('/riot/account/v1/',opener.requests[0].full_url)
                self.assertFalse(store.import_calls)
                self.assertIsNone(store.mastery)
                rendered=json.dumps(report)
                for private in ('TEST-NOT','PRIVATE_PUUID','PRIVATE_HEADER','PRIVATE_RESPONSE'):
                    self.assertNotIn(private,rendered)

    def test_history_authorization_has_precise_phase_without_false_coverage(self):
        store=Store()
        err=HTTPError('https://example.test/PRIVATE_PUUID',403,'TEST-NOT-A-VALID-KEY',{},None)
        api,opener,_=make_client([Response({'puuid':'PRIVATE_PUUID'}),err,Response([])])
        report=sync_player(store,'p','not-used',client=api,start=20)
        self.assertTrue(report['account_resolved'])
        self.assertEqual(report['status'],'error')
        self.assertEqual(report['errors'][0]['stage'],'history')
        self.assertEqual(report['errors'][0]['http_status'],403)
        self.assertEqual(report['next_start'],20)
        self.assertIsNone(report['more_possible'])
        self.assertFalse(any('Lotto limitato' in w for w in report['warnings']))
        self.assertEqual(len(opener.requests),2)
        self.assertNotIn('PRIVATE_PUUID',json.dumps(report))
        self.assertFalse(store.import_calls)
        self.assertIsNone(store.mastery)

    def test_fatal_match_error_preserves_phase_status_and_resume_position(self):
        store=Store()
        err=HTTPError('https://example.test/PRIVATE_PUUID',403,'TEST-NOT-A-VALID-KEY',{},None)
        api,opener,_=make_client([Response({'puuid':'PRIVATE_PUUID'}),Response(['EUW1_1']),err,Response([])])
        report=sync_player(store,'p','not-used',client=api,max_matches=1)
        self.assertEqual(report['status'],'partial')
        self.assertEqual(report['errors'][0]['stage'],'match')
        self.assertEqual(report['errors'][0]['match_id'],'EUW1_1')
        self.assertEqual(report['errors'][0]['http_status'],403)
        self.assertEqual(report['next_start'],0)
        self.assertTrue(report['more_possible'])
        self.assertEqual(len(opener.requests),3)
        self.assertFalse(store.import_calls)
        self.assertIsNone(store.mastery)

    def test_mastery_authorization_keeps_phase_and_known_empty_history(self):
        store=Store()
        err=HTTPError('https://example.test/PRIVATE_PUUID',401,'TEST-NOT-A-VALID-KEY',{},None)
        api,opener,_=make_client([Response({'puuid':'PRIVATE_PUUID'}),Response([]),err,Response([])])
        report=sync_player(store,'p','not-used',client=api)
        self.assertEqual(report['status'],'partial')
        self.assertEqual(report['errors'][0]['stage'],'mastery')
        self.assertEqual(report['errors'][0]['http_status'],401)
        self.assertFalse(report['more_possible'])
        self.assertEqual(len(opener.requests),3)

    def test_real_store_contract_keeps_synthetic_evidence_label(self):
        from botlane.personal_store import PersonalStore
        from fixtures_personal import PUUID_ADC, sample_match, sample_timeline
        with tempfile.TemporaryDirectory() as directory:
            store=PersonalStore(Path(directory)/'profiles.sqlite')
            player=store.save_player({'display_name':'Fixture','game_name':'Synthetic','tag_line':'TEST','platform':'EUW1'})
            api=API(1);api.puuid=PUUID_ADC
            api.match=lambda mid,platform:sample_match(mid)
            api.timeline=lambda mid,platform:sample_timeline(mid)
            report=sync_player(store,player['id'],'unused',client=api)
            self.assertEqual(report['imported'],1)
            rows=store.observations(player['id'])
            self.assertEqual(len(rows),1)
            self.assertTrue(rows[0]['has_timeline'])
            self.assertTrue(rows[0]['synthetic'])
            self.assertEqual(store.get_player(player['id'])['puuid'],PUUID_ADC)
            store.close()

    def test_import_pagination_and_snapshot_are_deterministic(self):
        store=Store();api=API(103);progress=[]
        report=sync_player(store,'p','not-used',max_matches=103,client=api,end_time=1000,progress=progress.append)
        pages=[c[1] for c in api.calls if isinstance(c,tuple) and c[0]=='ids']
        self.assertEqual([p['count'] for p in pages],[100,3])
        self.assertTrue(all(p['end_time']==1000 for p in pages))
        self.assertEqual(report['imported'],103)
        self.assertTrue(report['more_possible'])
        self.assertEqual(report['next_start'],103)
        self.assertEqual(progress[-1]['phase'],'done')

    def test_known_complete_matches_do_not_download_again(self):
        store=Store();api=API(2)
        sync_player(store,'p','unused',client=api)
        api.calls=[]
        report=sync_player(store,'p','unused',client=api)
        self.assertEqual(report['duplicates'],2)
        self.assertFalse(any(isinstance(c,tuple) and c[0]=='match' for c in api.calls))

    def test_missing_timeline_can_be_enriched_on_later_sync(self):
        store=Store();api=API(1)
        sync_player(store,'p','unused',client=api,with_timelines=False)
        report=sync_player(store,'p','unused',client=api,with_timelines=True)
        self.assertEqual(report['updated_timeline'],1)
        self.assertEqual(len(store.rows),1)

    def test_missing_timeline_is_partial_not_zero_or_lost_match(self):
        store=Store();api=API(1);api.timeline_error=RiotError('Non trovata',code='not_found',status=404)
        report=sync_player(store,'p','unused',client=api)
        self.assertEqual(report['status'],'partial')
        self.assertEqual(report['imported'],1)
        self.assertFalse(store.rows['EUW1_1']['has_timeline'])
        self.assertEqual(report['errors'][0]['stage'],'timeline')
        self.assertEqual(report['errors'][0]['http_status'],404)

    def test_separate_missing_timelines_keep_each_match_diagnostic(self):
        store=Store();api=API(2);api.timeline_error=RiotError('Non trovata',code='not_found',status=404)
        report=sync_player(store,'p','unused',client=api)
        self.assertEqual(report['timeline_failed'],2)
        self.assertEqual([e['match_id'] for e in report['errors']],['EUW1_1','EUW1_2'])

    def test_authorization_failure_during_timeline_stops_requests(self):
        store=Store();api=API(3);api.timeline_error=RiotError('Negato',code='authorization',status=403)
        report=sync_player(store,'p','unused',client=api)
        self.assertEqual(report['imported'],1)
        self.assertEqual(report['scanned'],1)
        self.assertNotIn('mastery',api.calls)
        self.assertEqual(report['next_start'],0)
        self.assertEqual(len(report['errors']),1)
        self.assertEqual(report['errors'][0]['stage'],'timeline')
        self.assertEqual(report['errors'][0]['http_status'],403)
        self.assertEqual(report['errors'][0]['match_id'],'EUW1_1')
        self.assertNotIn(('match','EUW1_2'),api.calls)

    def test_mastery_failure_is_nonfatal(self):
        store=Store();api=API(1);api.mastery_error=RiotError('Non disponibile',code='not_found')
        report=sync_player(store,'p','unused',client=api)
        self.assertEqual(report['status'],'partial')
        self.assertEqual(report['imported'],1)

    def test_account_change_cannot_mix_histories(self):
        store=Store();store.player['puuid']='OLD';api=API()
        report=sync_player(store,'p','unused',client=api)
        self.assertEqual(report['status'],'error')
        self.assertEqual(report['errors'][0]['code'],'account_changed')
        self.assertFalse(store.import_calls)

    def test_cancel_before_network_returns_saved_coverage(self):
        store=Store();api=API();event=threading.Event();event.set()
        report=sync_player(store,'p','unused',client=api,cancel=event)
        self.assertEqual(report['status'],'cancelled')
        self.assertFalse(api.calls)

    def test_older_batch_uses_explicit_offset(self):
        store=Store();api=API(6)
        report=sync_player(store,'p','unused',client=api,start=4,max_matches=3,end_time=100)
        self.assertEqual(set(store.rows),{'EUW1_5','EUW1_6'})
        self.assertEqual(report['next_start'],6)
        self.assertFalse(report['more_possible'])


if __name__=='__main__':unittest.main()
