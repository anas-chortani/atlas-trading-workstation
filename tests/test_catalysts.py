"""Offline official-feed fixtures: no external traffic or active workspace."""
from datetime import datetime, timezone
from email.utils import format_datetime
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from trading_agent.catalysts import CatalystMonitor, SOURCES, parse_feed, cache_delay, FeedError
from trading_agent.storage import Store

NOW=1793974800
FED=next(source for source in SOURCES if source["id"]=="fed_policy")


def rss(published=NOW-10,title="FOMC monetary policy statement",ttl=None,link=None):
    date=format_datetime(datetime.fromtimestamp(published,timezone.utc)) if published is not None else ""
    return (f'<rss version="2.0"><channel>{"<ttl>"+str(ttl)+"</ttl>" if ttl else ""}<item>'
            f'<title>{title}</title><link>{link or "https://www.federalreserve.gov/newsevents/pressreleases/monetary-fixture.htm"}</link>'
            f'<pubDate>{date}</pubDate><description>Official publication metadata only.</description></item></channel></rss>').encode()


class Response(BytesIO):
    def __init__(self,raw=b"",status=200,headers=None):
        super().__init__(raw);self.status=status;self.headers=headers or {}


class CatalystTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory(prefix="atlas-official-feed-")
        self.addCleanup(directory.cleanup)
        self.store=Store(Path(directory.name)/"test.sqlite3")
        self.now=[NOW];self.calls=[];self.responses=[]
        def transport(request,timeout):
            self.calls.append(request)
            reply=self.responses.pop(0)
            if isinstance(reply,Exception):raise reply
            return reply
        self.monitor=CatalystMonitor(self.store,clock=lambda:self.now[0],transport=transport,source_ids=["fed_policy"])

    def test_construction_and_reads_never_fetch(self):
        self.assertEqual(self.monitor.state()["status"],"pending")
        self.assertEqual(self.monitor.context("XAUUSD")["status"],"pending")
        self.assertEqual(self.calls,[])

    def test_conditional_304_keeps_publication_first_seen_and_revision(self):
        self.responses=[Response(rss(),headers={"ETag":"fixture-version","Cache-Control":"max-age=3"}),Response(status=304)]
        first=self.monitor.refresh_due()
        self.now[0]+=3
        second=self.monitor.refresh_due()
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.calls[1].get_header("If-none-match"),"fixture-version")
        self.assertEqual(first["revision"],second["revision"])
        self.assertEqual(first["items"][0]["published_at"],second["items"][0]["published_at"])
        self.assertEqual(first["items"][0]["first_seen_at"],second["items"][0]["first_seen_at"])
        self.assertEqual(second["last_checked_at"],NOW+3)
        self.assertTrue(self.monitor.context("EURUSD")["event_risk"]["requires_review"])

    def test_publisher_cache_ttl_and_age_prevent_premature_requests(self):
        self.responses=[Response(rss(ttl=17),headers={"Cache-Control":"max-age=600","Age":"20"})]
        self.monitor.refresh_due()
        self.now[0]+=3
        self.monitor.refresh_due()
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.monitor.state()["next_check_at"],NOW+17*60)
        self.assertEqual(cache_delay({"Cache-Control":"max-age=60","Age":"30"},NOW),30)

    def test_retry_after_backoff_retains_known_material_risk(self):
        self.responses=[Response(rss()),Response(status=429,headers={"Retry-After":"120"})]
        self.monitor.refresh_due();self.now[0]+=3
        result=self.monitor.refresh_due()
        self.assertEqual(result["sources"][0]["next_check_at"],NOW+123)
        self.assertEqual(result["status"],"partial")
        self.assertTrue(self.monitor.context("EURUSD")["event_risk"]["requires_review"])
        self.now[0]+=3;self.monitor.refresh_due()
        self.assertEqual(len(self.calls),2)

    def test_future_item_becomes_current_only_after_its_real_publication_time(self):
        self.responses=[Response(rss(published=NOW+20),headers={"Cache-Control":"max-age=300"})]
        self.monitor.refresh_due()
        self.assertEqual(self.monitor.context("EURUSD")["items"],[])
        self.assertEqual(self.monitor.state()["items"][0]["date_status"],"future")
        self.now[0]+=21
        self.assertEqual(self.monitor.context("EURUSD")["items"][0]["date_status"],"valid")
        self.assertEqual(len(self.calls),1)

    def test_date_missing_bad_links_and_xml_entities_are_not_invented(self):
        entries,_=parse_feed(rss(published=None),FED,NOW)
        self.assertIsNone(entries[0]["published_at"])
        self.assertEqual(entries[0]["date_status"],"missing")
        for link in ("javascript:alert(1)","https://foreign.invalid/news","https://federalreserve.gov@foreign.invalid/news"):
            self.assertEqual(parse_feed(rss(link=link),FED,NOW)[0],[])
        with self.assertRaises(FeedError):parse_feed(b'<!DOCTYPE rss [<!ENTITY x "fixture">]><rss/>',FED,NOW)

    def test_atom_updated_is_not_assumed_to_be_publication(self):
        data=b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Publication</title><link href="https://www.federalreserve.gov/news"/><updated>2026-11-06T12:00:00Z</updated></entry></feed>'
        rows,_=parse_feed(data,FED,NOW)
        self.assertEqual(rows[0]["date_status"],"missing")
        self.assertIsNone(rows[0]["published_at"])
        self.assertIsNotNone(rows[0]["updated_at"])

    def test_disabled_monitor_and_configuration_do_not_allow_custom_urls(self):
        self.monitor.configure({"enabled":False})
        self.monitor.refresh_due();self.monitor.tick(["EURUSD"])
        self.assertEqual(self.monitor.state()["status"],"disabled")
        self.assertEqual(self.calls,[])
        for value in ({"enabled":True,"url":"http://127.0.0.1/private"},{"enabled":1},{}):
            with self.assertRaises(ValueError):self.monitor.configure(value)

    def test_inflight_disable_discards_late_content(self):
        def transport(request,timeout):
            self.monitor.configure({"enabled":False})
            return Response(rss())
        self.monitor._transport=transport
        self.monitor.refresh_due()
        self.assertEqual(self.monitor.state()["items"],[])
        self.assertFalse(self.monitor.state()["enabled"])

    def test_persistence_and_html_metadata_do_not_change_original_times(self):
        self.responses=[Response(rss(title='&lt;b&gt;FOMC statement&lt;/b&gt;'))]
        first=self.monitor.refresh_due()
        restored=CatalystMonitor(self.store,clock=lambda:NOW+1,source_ids=["fed_policy"])
        self.assertEqual(restored.state()["items"][0]["title"],"FOMC statement")
        self.assertEqual(restored.state()["items"][0]["first_seen_at"],first["items"][0]["first_seen_at"])
        self.assertFalse(restored.context("EURUSD")["coverage_complete"])


if __name__=="__main__":unittest.main()
