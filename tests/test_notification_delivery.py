"""Durable opportunity inbox tests; isolated SQLite and no provider calls."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from trading_agent.outcomes import OpportunityJournal
from trading_agent.storage import Store
import test_outcomes as _fixtures


class NotificationDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory(prefix='atlas-notification-inbox-')
        self.addCleanup(self.directory.cleanup)
        self.path=Path(self.directory.name)/'workspace.sqlite3'
        self.store=Store(self.path)
        self.journal=OpportunityJournal(self.store)

    def add_events(self,count,start=0):
        with self.store.connect() as db:
            for index in range(start,start+count):
                item={'kind':'opportunity' if index%2==0 else 'outcome','opportunity_id':'fixture-'+str(index),
                      'symbol':'EURUSD','timeframe':'M15','side':'BUY','status':'OPEN',
                      'message':'Offline notification fixture '+str(index),'created_at':1_700_000_000+index}
                db.execute('INSERT INTO opportunity_notifications(created_at,payload) VALUES(?,?)',
                           (item['created_at'],json.dumps(item)))

    def test_more_than_200_notifications_page_without_loss_duplicates_or_auto_read(self):
        self.add_events(531)
        cursor,received,pages=0,[],0
        while True:
            result=self.journal.notifications(cursor,67)
            received.extend(result['items']);pages+=1
            cursor=result['next_after_id']
            self.assertEqual(result['summary']['unread'],531)
            if not result['has_more']:break
        self.assertEqual([item['id'] for item in received],list(range(1,532)))
        self.assertEqual(pages,8)
        self.assertTrue(all(item['opportunity_id'] and not item['read'] and item['read_at'] is None for item in received))
        self.assertEqual(self.journal.notifications(cursor)['items'],[])
        # The compatible legacy snapshot is still bounded and unchanged.
        legacy=self.journal.snapshot()['events']
        self.assertEqual(len(legacy),200)
        self.assertNotIn('read',legacy[0])

    def test_acknowledgement_is_explicit_idempotent_and_does_not_change_delivery(self):
        self.add_events(4)
        first=self.journal.mark_notifications_read({'ids':[1,3,1]},now=1_700_000_010)
        second=self.journal.mark_notifications_read({'ids':[1,3]},now=1_700_000_020)
        self.assertEqual(first['marked_read'],2)
        self.assertEqual(second['marked_read'],0)
        page=self.journal.notifications()
        self.assertEqual([item['id'] for item in page['items']],[1,2,3,4])
        self.assertEqual([item['read'] for item in page['items']],[True,False,True,False])
        self.assertEqual(page['items'][0]['read_at'],1_700_000_010)
        unread=self.journal.notifications(unread_only=True)
        self.assertEqual([item['id'] for item in unread['items']],[2,4])
        self.assertEqual(page['summary']['unread'],2)

    def test_mark_all_uses_frozen_ceiling_and_later_events_remain_unread(self):
        self.add_events(250)
        ceiling=self.journal.notification_summary()['last_id']
        self.add_events(2,start=250)
        ack=self.journal.mark_notifications_read({'through_id':ceiling},now=1_700_001_000)
        self.assertEqual(ack['marked_read'],250)
        self.assertEqual(ack['summary']['unread'],2)
        self.assertEqual([item['id'] for item in self.journal.notifications(unread_only=True)['items']],[251,252])
        self.assertEqual(self.journal.mark_notifications_read({'through_id':0})['marked_read'],0)

    def test_state_and_stream_identity_survive_restart(self):
        self.add_events(2)
        self.journal.mark_notifications_read({'ids':[1]},now=1_700_000_001)
        restored=OpportunityJournal(Store(self.path))
        self.assertEqual(restored.notifications(),self.journal.notifications())
        self.assertEqual(restored.notification_stream_id,self.journal.notification_stream_id)
        other=OpportunityJournal(Store(Path(self.directory.name)/'other.sqlite3'))
        self.assertNotEqual(other.notification_stream_id,self.journal.notification_stream_id)

    def test_out_of_range_browser_cursor_resets_without_losing_saved_events(self):
        self.add_events(3)
        page=self.journal.notifications(900)
        self.assertTrue(page['cursor_reset'])
        self.assertEqual([item['id'] for item in page['items']],[1,2,3])
        self.assertEqual(page['next_after_id'],3)

    def test_missing_and_invalid_ids_are_atomic_and_do_not_acknowledge_valid_ones(self):
        self.add_events(3)
        bad=({'ids':[1,99]},{'ids':[1,True]},{'ids':[1,-1]},{'ids':[]},
             {'ids':[1]*201},{'ids':'1'},{'through_id':True},{'through_id':-1},
             {'ids':[1],'through_id':2},{'through_id':3,'extra':1},{},[],
             {'ids':[2**63]},{'through_id':2**63})
        for payload in bad:
            with self.subTest(payload=payload),self.assertRaises(ValueError):
                self.journal.mark_notifications_read(payload)
            self.assertEqual(self.journal.notification_summary()['unread'],3)
        for invalid_time in (float('nan'),float('inf'),True,-1,0):
            with self.subTest(time=invalid_time),self.assertRaises(ValueError):
                self.journal.mark_notifications_read({'ids':[1]},now=invalid_time)
        self.assertEqual(self.journal.notification_summary()['unread'],3)

    def test_paging_input_is_bounded(self):
        for kwargs in ({'after_id':-1},{'after_id':True},{'after_id':2**63},
                       {'limit':0},{'limit':201},{'limit':True},{'limit':1.5},
                       {'unread_only':1}):
            with self.subTest(kwargs=kwargs),self.assertRaises(ValueError):
                self.journal.notifications(**kwargs)

    def test_repeated_capture_emits_one_opportunity_then_one_outcome(self):
        fixture=SimpleNamespace(boundary=1785715200)
        analysis,context,now=_fixtures.OpportunityJournalTests.setup(fixture)
        identifiers=self.journal.capture(analysis,context,now=now)
        self.assertEqual(len(identifiers),1)
        self.assertEqual(self.journal.capture(analysis,context,now=now+1),[])
        self.assertEqual(self.journal.notification_summary()['total'],1)
        self.journal.update({}, {},now=now+200)
        self.journal.update({}, {},now=now+210)
        items=self.journal.notifications()['items']
        self.assertEqual([item['kind'] for item in items],['opportunity','outcome'])
        self.assertTrue(all(item['opportunity_id']==identifiers[0] for item in items))
        self.assertEqual(self.journal.notification_summary()['total'],2)

    def test_inbox_older_pages_are_newest_first_and_complete(self):
        self.add_events(253)
        before,received=None,[]
        while True:
            page=self.journal.notification_inbox(before,50)
            received.extend(item['id'] for item in page['items'])
            before=page['next_before_id']
            if not page['has_more']:break
        self.assertEqual(received,list(range(253,0,-1)))
        self.assertEqual(self.journal.notification_inbox(1)['items'],[])
        for kwargs in ({'before_id':0},{'before_id':True},{'limit':201}):
            with self.subTest(kwargs=kwargs),self.assertRaises(ValueError):
                self.journal.notification_inbox(**kwargs)


if __name__=='__main__':unittest.main()
