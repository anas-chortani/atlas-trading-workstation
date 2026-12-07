"""Private loopback integration for manual reviews and durable alert history."""
import csv
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import test_service as _service
from trading_agent.outcomes import OpportunityJournal
from trading_agent.service import Workspace
from trading_agent.storage import Store


def opportunity(identifier, created_at=1, status='FAILURE'):
    return {'id':identifier,'symbol':'EURUSD','timeframe':'M15','side':'BUY',
            'strategy':'Offline API fixture','created_at':created_at,'issued_at':created_at,
            'entry':1.1,'stop_loss':1.09,'take_profit':1.12,'status':status,
            'review_at':created_at+3600,'outcome_note':'Offline hypothetical observation fixture.',
            'note':'Private test data, not a live market opportunity.'}


class PersonalTradeHTTPTests(unittest.TestCase):
    setUpClass=classmethod(_service.HTTPTests.setUpClass.__func__)
    request=_service.HTTPTests.request

    @classmethod
    def tearDownClass(cls):
        cls.workspace.research_jobs.stop()
        _service.HTTPTests.tearDownClass.__func__(cls)

    def setUp(self):
        self.records=[opportunity('api-'+str(index),index+1,status)
                      for index,status in enumerate(('FAILURE','SUCCESS','EXPIRED'))]
        with self.workspace.store.connect() as db:
            for table in ('opportunity_notification_reads','opportunity_trade_reviews',
                          'opportunity_notifications','opportunity_observations'):
                db.execute('DELETE FROM '+table)
            for row in self.records:
                db.execute('INSERT INTO opportunity_observations VALUES(?,?,?,?)',
                           (row['id'],row['created_at'],row['status'],json.dumps(row)))
                OpportunityJournal._event(db,row,'opportunity',row['created_at'])
        self.workspace.trade_journal._summary_cache=None
        self.workspace.observations._analytics_cache=None

    def test_post_manual_win_preserves_atlas_loss_and_is_attached_to_state(self):
        old_export=self.workspace.observations.export_csv()
        status,result,_=self.request('POST','/api/trade-journal/review',
            {'opportunity_id':'api-0','decision':'TAKEN','outcome':'WIN','pnl':25.5,
             'account_currency':'usd','entry_price':1.101,'exit_price':1.105,
             'size':.1,'size_unit':'lots','notes':'Exited manually before the later stop.'})
        self.assertEqual(status,200)
        self.assertEqual(result['review']['effective_outcome'],'WIN')
        self.assertEqual(result['review']['reported_by'],'user')
        self.assertEqual(result['review']['account_currency'],'USD')
        tracking=next(row for row in result['state']['tracking']['opportunities'] if row['id']=='api-0')
        self.assertEqual(tracking['status'],'FAILURE')
        self.assertEqual(tracking['personal_trade']['effective_outcome'],'WIN')
        self.assertEqual(result['state']['trade_journal']['summary']['win'],1)
        self.assertEqual(self.workspace.observations.export_csv(),old_export)
        self.assertEqual(result['state']['notifications']['summary']['unread'],3)

    def test_journal_page_and_single_opportunity_keep_undecided_records(self):
        status,result,_=self.request('GET','/api/trade-journal?limit=2&offset=1')
        self.assertEqual(status,200)
        page=result['journal']
        self.assertEqual(page['total'],3)
        self.assertEqual(page['summary']['undecided'],3)
        self.assertEqual([row['id'] for row in page['opportunities']],['api-1','api-0'])
        self.assertTrue(all(row['personal_trade']['effective_outcome'] is None for row in page['opportunities']))
        status,result,_=self.request('GET','/api/trade-journal/opportunity?opportunity_id=api-0')
        self.assertEqual(status,200)
        self.assertEqual(result['opportunity']['id'],'api-0')
        self.assertEqual(result['opportunity']['personal_trade']['decision'],'UNDECIDED')

    def test_review_invalid_inputs_return_400_without_partial_changes(self):
        self.workspace.trade_journal.update({'opportunity_id':'api-0','decision':'TAKEN','notes':'Keep'})
        before=self.workspace.trade_journal.get('api-0')
        cases=[{'opportunity_id':'unknown','decision':'TAKEN'},
               {'opportunity_id':'api-0','pnl':'not a number'},
               {'opportunity_id':'api-0','size':True},
               {'opportunity_id':'api-0','fees':-2},
               {'opportunity_id':'api-0','notes':'discard','entry_price':-1},
               {'opportunity_id':'api-0','status':'SUCCESS'},
               {'opportunity_id':'api-0','outcome':'Guaranteed win'},
               {'opportunity_id':'api-0','pnl':float('nan')}]
        for payload in cases:
            with self.subTest(payload=payload):
                status,result,_=self.request('POST','/api/trade-journal/review',payload)
                self.assertEqual(status,400)
                self.assertFalse(result['ok'])
                self.assertEqual(self.workspace.trade_journal.get('api-0'),before)

    def test_query_validation_is_bounded_and_does_not_create_records(self):
        paths=['/api/trade-journal?limit=0','/api/trade-journal?limit=1001',
               '/api/trade-journal?offset=-1','/api/trade-journal?limit=nan',
               '/api/trade-journal?offset=99999999999999999999',
               '/api/trade-journal/opportunity?opportunity_id=missing',
               '/api/notifications?after=-1','/api/notifications?limit=201',
               '/api/notifications/inbox?before=0']
        for path in paths:
            with self.subTest(path=path):
                status,result,_=self.request('GET',path)
                self.assertEqual(status,400)
        self.assertEqual(self.workspace.trade_journal.snapshot()['summary']['unrecorded'],3)

    def test_personal_csv_has_distinct_results_and_does_not_change_legacy_export(self):
        original=self.workspace.observations.export_csv()
        self.workspace.trade_journal.update({'opportunity_id':'api-0','decision':'TAKEN','outcome':'WIN',
                                             'pnl':20,'notes':'=SUM(1,2)'})
        status,payload,headers=self.request('GET','/api/trade-journal/export')
        self.assertEqual(status,200)
        self.assertIn('text/csv',headers['Content-Type'])
        rows=list(csv.DictReader(io.StringIO(payload.decode('utf-8'))))
        first=next(row for row in rows if row['opportunity_id']=='api-0')
        self.assertEqual(first['atlas_observation'],'FAILURE')
        self.assertEqual(first['outcome'],'WIN')
        self.assertTrue(first['notes'].startswith("'="))
        self.assertEqual(len(rows),3)
        status,legacy,_=self.request('GET','/api/opportunities/export')
        self.assertEqual(legacy.decode('utf-8'),original)

    def test_skip_retains_manual_details_without_counting_a_win(self):
        self.workspace.trade_journal.update({'opportunity_id':'api-0','decision':'TAKEN','outcome':'WIN','pnl':25})
        status,result,_=self.request('POST','/api/trade-journal/review',{'opportunity_id':'api-0','decision':'SKIPPED'})
        self.assertEqual(status,200)
        self.assertEqual(result['review']['outcome'],'WIN')
        self.assertIsNone(result['review']['effective_outcome'])
        self.assertEqual(result['review']['pnl'],25)
        self.assertEqual(result['state']['trade_journal']['summary']['win'],0)
        self.assertEqual(result['state']['trade_journal']['summary']['skipped'],1)

    def test_personal_details_and_notification_read_status_survive_restart(self):
        self.workspace.trade_journal.update({'opportunity_id':'api-0','decision':'TAKEN','outcome':'LOSS',
                                             'notes':'Restart fixture','pnl':-12,'fees':1})
        inbox=self.workspace.observations.notification_inbox()
        identifier=inbox['items'][0]['id']
        status,result,_=self.request('POST','/api/notifications/read',{'ids':[identifier]})
        self.assertEqual(status,200)
        self.assertEqual(result['notifications']['marked_read'],1)
        restarted=Workspace(self.directory.name)
        try:
            review=restarted.trade_journal.get('api-0')
            self.assertEqual(review['notes'],'Restart fixture')
            self.assertEqual(review['effective_outcome'],'LOSS')
            self.assertEqual(restarted.observations.notification_inbox()['summary']['unread'],2)
            self.assertEqual(restarted.observations.notification_stream_id,inbox['stream_id'])
        finally:restarted.research_jobs.stop()

    def test_notifications_page_without_gaps_and_read_acknowledgement_is_explicit(self):
        with self.workspace.store.connect() as db:
            for index in range(205):
                row=opportunity('older-batch-'+str(index),index+10,'SUCCESS')
                db.execute('INSERT INTO opportunity_observations VALUES(?,?,?,?)',
                           (row['id'],row['created_at'],row['status'],json.dumps(row)))
                OpportunityJournal._event(db,row,'opportunity',row['created_at'])
        cursor=0;received=[]
        while True:
            status,result,_=self.request('GET','/api/notifications?after='+str(cursor)+'&limit=100')
            self.assertEqual(status,200)
            page=result['notifications']
            received.extend(item['id'] for item in page['items'])
            cursor=page['next_after_id']
            if not page['has_more']:break
        self.assertEqual(len(received),208)
        self.assertEqual(len(set(received)),208)
        self.assertEqual(self.workspace.observations.notification_summary()['unread'],208)
        status,result,_=self.request('GET','/api/notifications/inbox?limit=2')
        self.assertEqual(status,200)
        self.assertEqual([row['id'] for row in result['notifications']['items']],list(reversed(received[-2:])))
        status,result,_=self.request('POST','/api/notifications/read',{'through_id':received[-1]})
        self.assertEqual(status,200)
        self.assertEqual(result['notifications']['summary']['unread'],0)
        self.assertEqual(result['notifications']['marked_read'],208)
        status,result,_=self.request('POST','/api/notifications/read',{'through_id':received[-1]})
        self.assertEqual(result['notifications']['marked_read'],0)
        self.assertEqual(self.workspace.trade_journal.snapshot(limit=1)['summary']['unrecorded'],208)


class PersonalTradeMigrationTests(unittest.TestCase):
    def test_schema_two_to_three_preserves_workspace_opportunities_and_research(self):
        with tempfile.TemporaryDirectory(prefix='atlas-v3-migration-') as directory:
            path=Path(directory)/'fixture.sqlite3'
            store=Store(path)
            original=OpportunityJournal(store)
            row=opportunity('legacy-opportunity',1,'SUCCESS')
            store.put('legacy-settings',{'timeframe':'H4','custom':'Keep'})
            run_id=store.record_research_run({'seed':1729,'dataset_fingerprint':'a'*64},
                {'status':'insufficient_data','source':'Practice fixture'},
                {'fingerprint':'a'*64,'source':'Practice fixture','candles':[]})
            with store.connect() as db:
                db.execute('INSERT INTO opportunity_observations VALUES(?,?,?,?)',
                           (row['id'],row['created_at'],row['status'],json.dumps(row)))
                OpportunityJournal._event(db,row,'opportunity',1)
                old_schema=db.execute('PRAGMA table_info(opportunity_observations)').fetchall()
                old_payload=db.execute('SELECT payload FROM opportunity_observations').fetchone()[0]
                # Only empty additive v3 fixture tables are removed to model a
                # pre-upgrade v2 database; no active workspace file is touched.
                db.execute('DROP TABLE opportunity_trade_reviews')
                db.execute('DROP TABLE opportunity_notification_reads')
                db.execute('PRAGMA user_version=2')
            upgraded=Store(path)
            self.assertEqual(upgraded.get('legacy-settings'),{'timeframe':'H4','custom':'Keep'})
            self.assertEqual(upgraded.research_run(run_id)['record']['seed'],1729)
            with upgraded.connect() as db:
                self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],3)
                self.assertEqual(db.execute('PRAGMA table_info(opportunity_observations)').fetchall(),old_schema)
                self.assertEqual(db.execute('SELECT payload FROM opportunity_observations').fetchone()[0],old_payload)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM opportunity_notifications').fetchone()[0],1)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM opportunity_trade_reviews').fetchone()[0],0)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM opportunity_notification_reads').fetchone()[0],0)
            self.assertEqual(OpportunityJournal(upgraded).notification_stream_id,original.notification_stream_id)


if __name__=='__main__':unittest.main()
