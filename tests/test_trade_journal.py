"""Personal results use private SQLite fixtures, never broker/account data."""
from copy import deepcopy
import csv
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from trading_agent.outcomes import OpportunityJournal
from trading_agent.storage import Store
from trading_agent.trade_journal import TradeJournal


class TradeJournalTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory(prefix='atlas-personal-journal-')
        self.addCleanup(directory.cleanup)
        self.store=Store(Path(directory.name)/'private.sqlite3')
        self.automatic=OpportunityJournal(self.store)
        self.journal=TradeJournal(self.store)
        self.insert('older',status='SUCCESS',created_at=1)
        self.insert('newer',status='FAILURE',created_at=2)

    def insert(self,identifier,*,status='OPEN',created_at=3):
        record={'id':identifier,'symbol':'EURUSD','timeframe':'M15','side':'BUY',
                'strategy':'Fixture','created_at':created_at,'status':status,'entry':1.1,
                'stop_loss':1.09,'take_profit':1.12,'note':'Hypothetical fixture'}
        with self.store.connect() as db:
            db.execute('INSERT INTO opportunity_observations(id,created_at,status,payload) VALUES(?,?,?,?)',
                       (identifier,created_at,status,json.dumps(record)))

    def test_every_existing_opportunity_starts_undecided_without_writing_reviews(self):
        snapshot=self.journal.snapshot()
        self.assertEqual([row['id'] for row in snapshot['opportunities']],['newer','older'])
        self.assertEqual(snapshot['summary']['undecided'],2)
        self.assertEqual(snapshot['summary']['unrecorded'],2)
        self.assertIsNone(self.journal.get('older')['effective_outcome'])
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM opportunity_trade_reviews').fetchone()[0],0)

    def test_taken_reported_loss_never_rewrites_automatic_success_or_export(self):
        original=self.automatic.snapshot()
        old_csv=self.automatic.export_csv()
        result=self.journal.update({'opportunity_id':'older','decision':'TAKEN','outcome':'LOSS',
            'entry_price':1.101,'exit_price':1.095,'stop_loss':1.094,'take_profit':1.12,
            'size':.1,'size_unit':'lots','fees':1.5,'pnl':-61.5,'account_currency':'usd',
            'opened_at':'2026-11-10T10:00:00+01:00','closed_at':'2026-11-10T11:00:00+01:00',
            'reason':'Took the pullback','notes':'Closed early myself.'})
        self.assertEqual(result['effective_outcome'],'LOSS')
        self.assertEqual(result['account_currency'],'USD')
        self.assertEqual(result['closed_at']-result['opened_at'],3600)
        self.assertEqual(self.automatic.snapshot(),original)
        self.assertEqual(self.automatic.export_csv(),old_csv)
        self.assertEqual(self.journal.snapshot()['summary']['loss'],1)
        self.assertEqual(self.journal.snapshot()['opportunities'][1]['status'],'SUCCESS')

    def test_partial_edits_merge_and_survive_restart(self):
        first=self.journal.update({'opportunity_id':'older','decision':'TAKEN','notes':'First note','size':.2})
        result=TradeJournal(self.store).update({'opportunity_id':'older','outcome':'WIN','pnl':18})
        self.assertEqual(result['decision'],'TAKEN')
        self.assertEqual(result['notes'],'First note')
        self.assertEqual(result['size'],.2)
        self.assertEqual(result['created_at'],first['created_at'])
        self.assertEqual(TradeJournal(self.store).get('older'),result)

    def test_skipped_and_undecided_preserve_trade_details_but_do_not_count_results(self):
        self.journal.update({'opportunity_id':'older','decision':'TAKEN','outcome':'WIN','pnl':50,'notes':'Saved'})
        skipped=self.journal.update({'opportunity_id':'older','decision':'SKIPPED'})
        self.assertIsNone(skipped['effective_outcome'])
        self.assertEqual(skipped['outcome'],'WIN')
        self.assertEqual(skipped['pnl'],50)
        summary=self.journal.snapshot()['summary']
        self.assertEqual((summary['skipped'],summary['win'],summary['taken']),(1,0,0))
        undecided=self.journal.update({'opportunity_id':'older','decision':'UNDECIDED'})
        self.assertIsNone(undecided['effective_outcome'])
        self.assertEqual(undecided['notes'],'Saved')
        restored=self.journal.update({'opportunity_id':'older','decision':'TAKEN'})
        self.assertEqual(restored['effective_outcome'],'WIN')

    def test_closed_result_explicitly_requires_taken(self):
        for outcome in ('WIN','LOSS','BREAKEVEN'):
            with self.subTest(outcome=outcome),self.assertRaisesRegex(ValueError,'Taken'):
                self.journal.update({'opportunity_id':'older','outcome':outcome})
        with self.assertRaises(ValueError):
            self.journal.update({'opportunity_id':'older','decision':'SKIPPED','outcome':'WIN'})
        self.assertEqual(self.journal.get('older')['decision'],'UNDECIDED')

    def test_invalid_inputs_are_atomic_and_cannot_change_frozen_fields(self):
        self.journal.update({'opportunity_id':'older','decision':'TAKEN','notes':'Keep'})
        before=self.journal.get('older')
        cases=[None,[],{'opportunity_id':'older'}, {'opportunity_id':'older','decision':'yes'},
            {'opportunity_id':'older','status':'SUCCESS'}, {'opportunity_id':'older','entry':1.2},
            {'opportunity_id':'older','notes':['not text']}, {'opportunity_id':'older','size':True},
            {'opportunity_id':'older','size':0}, {'opportunity_id':'older','fees':-1},
            {'opportunity_id':'older','pnl':float('nan')}, {'opportunity_id':'older','pnl':float('inf')},
            {'opportunity_id':'older','entry_price':-1}, {'opportunity_id':'older','notes':'a'*6001},
            {'opportunity_id':'older','account_currency':'USD<script>'},
            {'opportunity_id':'older','opened_at':'2026-11-10T11:00:00'},
            {'opportunity_id':'older','opened_at':False}, {'opportunity_id':'older','closed_at':float('inf')},
            {'opportunity_id':'older','opened_at':2000,'closed_at':1000},
            {'opportunity_id':'older','reason':'bad\x00string'}]
        for payload in cases:
            with self.subTest(payload=payload),self.assertRaises(ValueError):self.journal.update(payload)
            self.assertEqual(self.journal.get('older'),before)

    def test_missing_opportunity_does_not_create_orphan_review(self):
        for identifier in ('missing',None,'',123,'bad id'):
            with self.subTest(identifier=identifier),self.assertRaises(ValueError):self.journal.get(identifier)
            with self.subTest(identifier=identifier),self.assertRaises(ValueError):
                self.journal.update({'opportunity_id':identifier,'decision':'TAKEN'})
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM opportunity_trade_reviews').fetchone()[0],0)

    def test_clear_optional_fields_with_null_without_erasing_decision(self):
        self.journal.update({'opportunity_id':'older','decision':'TAKEN','entry_price':1.1,'fees':2,'notes':'First'})
        result=self.journal.update({'opportunity_id':'older','entry_price':None,'fees':0,'notes':None})
        self.assertIsNone(result['entry_price'])
        self.assertEqual(result['fees'],0)
        self.assertEqual(result['notes'],'')
        self.assertEqual(result['decision'],'TAKEN')

    def test_summary_includes_all_records_and_new_opportunities_after_cached_read(self):
        self.journal.update({'opportunity_id':'older','decision':'TAKEN','outcome':'BREAKEVEN'})
        self.journal.update({'opportunity_id':'newer','decision':'SKIPPED'})
        for index in range(260):self.insert('later-'+str(index),created_at=index+10)
        result=self.journal.snapshot(limit=10,offset=0)
        self.assertEqual(len(result['opportunities']),10)
        self.assertEqual(result['summary']['total'],262)
        self.assertEqual(result['summary']['breakeven'],1)
        self.assertEqual(result['summary']['skipped'],1)
        self.assertEqual(result['summary']['undecided'],260)
        self.assertTrue(result['has_more'])
        self.assertEqual(len(self.journal.snapshot(limit=10,offset=260)['opportunities']),2)
        self.insert('newest',created_at=1000)
        self.assertEqual(self.journal.snapshot()['summary']['total'],263)

    def test_pagination_validation_and_detached_snapshot(self):
        for limit,offset in ((0,0),(True,0),(1001,0),(10,-1),(10,True)):
            with self.subTest(limit=limit,offset=offset),self.assertRaises(ValueError):self.journal.snapshot(limit,offset)
        first=self.journal.snapshot()
        first['summary']['total']=-1
        first['opportunities'][0]['personal_trade']['decision']='TAKEN'
        second=self.journal.snapshot()
        self.assertEqual(second['summary']['total'],2)
        self.assertEqual(second['opportunities'][0]['personal_trade']['decision'],'UNDECIDED')

    def test_attach_reviews_preserves_input_and_supports_more_than_sqlite_legacy_parameter_limit(self):
        self.journal.update({'opportunity_id':'older','decision':'TAKEN','outcome':'WIN'})
        records=[{'id':'older','status':'FAILURE','nested':{'unchanged':True}} for _ in range(1000)]
        before=deepcopy(records)
        attached=self.journal.attach_reviews(records)
        self.assertEqual(records,before)
        self.assertEqual(len(attached),1000)
        self.assertEqual(attached[0]['personal_trade']['effective_outcome'],'WIN')
        attached[0]['nested']['unchanged']=False
        self.assertTrue(records[0]['nested']['unchanged'])
        self.assertEqual(self.journal.attach_reviews([]),[])

    def test_csv_keeps_personal_and_atlas_outcomes_separate_and_escapes_formulas(self):
        self.journal.update({'opportunity_id':'older','decision':'TAKEN','outcome':'LOSS',
                             'pnl':-12,'notes':'=HYPERLINK("https://example.invalid")','reason':'@SUM(1)'})
        self.journal.update({'opportunity_id':'newer','decision':'SKIPPED'})
        rows=list(csv.DictReader(io.StringIO(self.journal.export_csv())))
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0]['atlas_observation'],'SUCCESS')
        self.assertEqual(rows[0]['outcome'],'LOSS')
        self.assertEqual(rows[0]['pnl'],'-12')
        self.assertTrue(rows[0]['notes'].startswith("'="))
        self.assertTrue(rows[0]['reason'].startswith("'@"))
        self.assertEqual(rows[1]['outcome'],'')

    def test_concurrent_partial_edits_merge_without_lost_fields(self):
        errors=[]
        def save(change):
            try:self.journal.update({'opportunity_id':'older',**change})
            except Exception as error:errors.append(error)
        workers=[threading.Thread(target=save,args=(change,)) for change in ({'notes':'Both survive'},{'reason':'Independent'})]
        for worker in workers:worker.start()
        for worker in workers:worker.join(3)
        self.assertFalse(errors)
        result=self.journal.get('older')
        self.assertEqual(result['notes'],'Both survive')
        self.assertEqual(result['reason'],'Independent')


if __name__=='__main__':unittest.main()
