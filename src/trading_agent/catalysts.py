"""Free, official publication metadata with honest three-second local review.

Only allowlisted public RSS/Atom feeds are requested. Publisher cache headers,
RSS TTL and retry delays override the desired three-second request interval.
Publication, first observation and last successful source check are distinct.
Titles/categories indicate possible event risk, never price direction or a
trained news feature. No network occurs on construction, state or context reads.

Primary source directories checked 2026-11-07:
https://www.federalreserve.gov/feeds/feeds.htm
https://www.ecb.europa.eu/home/html/rss.en.html
https://www.bls.gov/feed/
https://www.bankofengland.co.uk/rss
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
from html import unescape
from html.parser import HTMLParser
import json
import math
import queue
import re
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
import xml.etree.ElementTree as ET


INTERVAL_SECONDS = 3
MAX_BYTES = 1_200_000
MAX_ITEMS = 500
MAX_AGE_SECONDS = 30 * 86400
RECENT_SECONDS = 86400
MATERIAL_SECONDS = 15 * 60
ATOM = "{http://www.w3.org/2005/Atom}"
DC = "{http://purl.org/dc/elements/1.1/}"
COVERAGE_NOTE = ("Selected official central-bank, economic-release and company feeds only; not a complete economic calendar, "
                 "earnings calendar, geopolitical newswire or real-time news SLA. Local context is reviewed every three seconds; "
                 "individual source checks respect publisher caches and backoff. No directional news model has been trained.")


def _source(identifier, name, url, category, currencies=(), symbols=(), domains=()):
    return {"id":identifier,"name":name,"url":url,"category":category,
            "currencies":list(currencies),"symbols":list(symbols),
            "domains":list(domains or (urlsplit(url).hostname,))}


SOURCES = (
    _source("fed_policy","Federal Reserve — monetary policy","https://www.federalreserve.gov/feeds/press_monetary.xml","monetary_policy",("USD",),domains=("federalreserve.gov",)),
    _source("fed_speeches","Federal Reserve — speeches","https://www.federalreserve.gov/feeds/speeches.xml","central_bank_communication",("USD",),domains=("federalreserve.gov",)),
    _source("bls_cpi","BLS — Consumer Price Index","https://www.bls.gov/feed/cpi.rss","economic_release",("USD",),domains=("bls.gov",)),
    _source("bls_jobs","BLS — Employment Situation","https://www.bls.gov/feed/empsit.rss","economic_release",("USD",),domains=("bls.gov",)),
    _source("bea","BEA — economic releases","https://apps.bea.gov/rss/rss.xml","economic_release",("USD",),domains=("bea.gov",)),
    _source("ecb","European Central Bank — press","https://www.ecb.europa.eu/rss/press.html","central_bank_communication",("EUR",),domains=("ecb.europa.eu",)),
    _source("boe","Bank of England — news","https://www.bankofengland.co.uk/rss/news","central_bank_communication",("GBP",),domains=("bankofengland.co.uk",)),
    _source("apple","Apple Newsroom","https://www.apple.com/newsroom/rss-feed.rss","company_release",symbols=("AAPL",),domains=("apple.com",)),
    _source("microsoft","Microsoft — news","https://news.microsoft.com/feed/","company_release",symbols=("MSFT",),domains=("microsoft.com",)),
    _source("nvidia","NVIDIA — releases","https://nvidianews.nvidia.com/releases.xml","company_release",symbols=("NVDA",),domains=("nvidia.com",)),
    _source("amd","AMD — releases","https://ir.amd.com/news-events/press-releases/rss","company_release",symbols=("AMD",),domains=("amd.com",)),
)


class FeedError(ValueError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[]
        self.hidden=0
    def handle_starttag(self,tag,attrs):
        if tag.lower() in ("script","style"):self.hidden+=1
    def handle_endtag(self,tag):
        if tag.lower() in ("script","style"):self.hidden=max(0,self.hidden-1)
    def handle_data(self,value):
        if not self.hidden:self.parts.append(value)


def _plain(value, limit=300):
    parser=_Text()
    try:parser.feed(unescape(str(value or ""))[:12000])
    except Exception:return ""
    return re.sub(r"\s+"," "," ".join(parser.parts)).strip()[:limit]


def _finite(value):
    return not isinstance(value,bool) and isinstance(value,(int,float)) and math.isfinite(value)


def _date(value):
    if not isinstance(value,str) or not value.strip():return None
    value=value.strip()
    try:
        date=parsedate_to_datetime(value)
    except (TypeError,ValueError,OverflowError):
        try:date=datetime.fromisoformat(value.replace("Z","+00:00"))
        except (TypeError,ValueError,OverflowError):return None
    # A publication with no explicit offset must not be assigned our local TZ.
    if date.tzinfo is None or date.utcoffset() is None:return None
    try:result=date.timestamp()
    except (ValueError,OverflowError,OSError):return None
    return int(result) if math.isfinite(result) and result>0 else None


def _safe_link(value, source):
    try:
        if not value or len(str(value))>4096:return None
        parsed=urlsplit(urljoin(source["url"],str(value or "").strip()))
        host=(parsed.hostname or "").lower()
        if parsed.scheme not in ("https","http") or parsed.username or parsed.password or parsed.port not in (None,80,443):return None
        if not any(host==domain or host.endswith("."+domain) for domain in source["domains"]):return None
        # Feed links on official legacy HTTP pages may safely become HTTPS;
        # the article itself is never fetched by this module.
        return urlunsplit(("https",host,parsed.path or "/",parsed.query,""))
    except (ValueError,TypeError):return None


def _material(source,title):
    text=title.lower()
    if source["id"] in ("bls_cpi","bls_jobs"):return True
    if source["category"]=="company_release":
        return bool(re.search(r"\b(earnings|financial results|quarter(?:ly)? results|guidance|outlook|acquisition|merger|dividend|stock split)\b",text))
    return bool(re.search(r"\b(fomc|monetary policy|interest rates?|bank rate|rate decision|federal funds|inflation|consumer price|employment|gross domestic product|gdp|personal income|personal consumption|pce|international trade|economic projections)\b",text))


def parse_feed(raw, source, now):
    """Return only bounded metadata, with unavailable dates left unavailable."""
    if not isinstance(raw,bytes) or not raw or len(raw)>MAX_BYTES:raise FeedError("The official feed exceeded its supported size.")
    if re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b",raw,re.I):raise FeedError("The official feed used unsupported XML declarations.")
    try:root=ET.fromstring(raw)
    except (ET.ParseError,ValueError):raise FeedError("The official source did not return usable RSS or Atom.") from None
    if root.tag=="rss":
        entries=root.findall("./channel/item")
        ttl_raw=root.findtext("./channel/ttl")
    elif root.tag==ATOM+"feed":entries=root.findall(ATOM+"entry");ttl_raw=None
    else:raise FeedError("The official source did not return a supported RSS or Atom feed.")
    if len(entries)>1000:raise FeedError("The official feed contained too many entries.")
    try:ttl=max(0,min(86400,float(ttl_raw)*60)) if ttl_raw else 0
    except (TypeError,ValueError,OverflowError):ttl=0
    if not math.isfinite(ttl):ttl=0
    items=[]
    seen=set()
    for entry in entries[:250]:
        atom=root.tag==ATOM+"feed"
        title=_plain(entry.findtext(ATOM+"title" if atom else "title"),300)
        if not title:continue
        if atom:
            links=entry.findall(ATOM+"link")
            link=next((item.attrib.get("href") for item in links if item.attrib.get("rel","alternate")=="alternate"),None)
            date_value=entry.findtext(ATOM+"published")
            # Atom updated timestamps describe revisions, not initial publication.
            # Without published we keep the item explicitly undated.
            description=entry.findtext(ATOM+"summary") or entry.findtext(ATOM+"content") or ""
            updated=_date(entry.findtext(ATOM+"updated"))
        else:
            link=entry.findtext("link") or entry.findtext("guid")
            date_value=entry.findtext("pubDate") or entry.findtext(DC+"date")
            description=entry.findtext("description") or ""
            updated=None
        url=_safe_link(link,source)
        if not url:continue
        published=_date(date_value)
        date_status="missing" if published is None else "future" if published>now else "valid"
        if published is not None and published<now-MAX_AGE_SECONDS:continue
        identifier=hashlib.sha256((source["id"]+":"+url).encode()).hexdigest()[:28]
        if identifier in seen:continue
        seen.add(identifier)
        material=_material(source,title)
        items.append({"id":identifier,"title":title,"url":url,"source_id":source["id"],"source":source["name"],
            "publisher":source["name"],"published_at":published,"updated_at":updated,"date_status":date_status,
            "summary":_plain(description,240),"symbols":list(source["symbols"]),"currencies":list(source["currencies"]),
            "category":source["category"],"scope":"company" if source["symbols"] else "macro",
            "impact":"potential","material":material,"material_note":"Potential event-risk classification from official source/topic; no sentiment or price direction inferred.",
            "first_seen_at":int(now),"last_seen_at":int(now)})
    return items,ttl


def _header(headers,name):
    if not headers:return ""
    try:
        value=headers.get(name)
        if value is not None:return str(value)
        return next((str(value) for key,value in headers.items() if key.lower()==name.lower()),"")
    except (AttributeError,TypeError):return ""


def cache_delay(headers, now, rss_ttl=0):
    control=_header(headers,"Cache-Control").lower()
    age_raw=_header(headers,"Age")
    try:age=max(0,float(age_raw or 0))
    except (ValueError,OverflowError):age=0
    if not math.isfinite(age):age=0
    max_age=re.search(r"(?:^|,)\s*(?:s-maxage|max-age)\s*=\s*\"?(\d+)",control)
    header_delay=0
    if max_age:header_delay=max(0,min(86400,int(max_age.group(1)))-age)
    else:
        expires=_date(_header(headers,"Expires"))
        if expires is not None:header_delay=max(0,min(86400,expires-now))
    if re.search(r"(?:^|,)\s*(?:no-cache|no-store)\b",control):header_delay=0
    return max(INTERVAL_SECONDS,header_delay,rss_ttl or 0)


class CatalystMonitor:
    def __init__(self,store,clock=time.time,transport=None,source_ids=None):
        self.store=store
        self._clock=clock
        self._transport=transport or build_opener(ProxyHandler({}),_NoRedirect()).open
        requested=set(source_ids) if source_ids is not None else None
        if requested is not None and (not requested or not requested.issubset({item["id"] for item in SOURCES})):
            raise ValueError("Choose registered official catalyst sources.")
        self._catalog={item["id"]:deepcopy(item) for item in SOURCES if requested is None or item["id"] in requested}
        config=store.get("catalyst_config",{})
        self.enabled=config.get("enabled",True) is True
        saved=store.get("catalyst_cache",{})
        self._items={item["id"]:item for item in saved.get("items",[]) if isinstance(item,dict) and item.get("source_id") in self._catalog and isinstance(item.get("id"),str)}
        self._sources={identifier:{"id":identifier,"name":source["name"],"url":source["url"],"status":"pending",
            "last_checked_at":None,"last_success_at":None,"next_check_at":0,"error":"","cache_seconds":3,
            "rss_ttl_seconds":0,"etag":"","last_modified":"","failures":0,
            **saved.get("sources",{}).get(identifier,{})} for identifier,source in self._catalog.items()}
        self._revision=int(saved.get("revision",0))
        self._last_saved_at=0
        self._reviewed_at=None
        self._lock=threading.RLock()
        self._inflight=set()
        self._queue=queue.Queue(maxsize=len(self._catalog))
        self._stop=threading.Event()
        self._workers=[]
        self._coordinator=None
        self._running=False
        self._generation=0
        self._symbols=None

    def _save(self,force=False):
        now=float(self._clock())
        if not force and now-self._last_saved_at<30:return
        self.store.put("catalyst_cache",{"items":list(self._items.values()),"sources":self._sources,"revision":self._revision})
        self._last_saved_at=now

    def configure(self,payload):
        if not isinstance(payload,dict) or set(payload)!={"enabled"} or not isinstance(payload["enabled"],bool):
            raise ValueError("Catalyst settings accept an enabled on/off value only.")
        with self._lock:
            self.enabled=payload["enabled"]
            self._generation+=1
            self.store.put("catalyst_config",{"enabled":self.enabled})
        if self.enabled:self.tick()
        return self.state()

    @staticmethod
    def _assets(symbol):
        if not isinstance(symbol,str):return set(),set()
        symbol=symbol.upper().replace("/","").strip()
        currencies={symbol[:3],symbol[3:]} if re.fullmatch(r"(?:XAU|EUR|GBP|USD|JPY|AUD|NZD|CAD|CHF){2}",symbol) else {"USD"}
        # Bitcoin is priced in USD and reacts to Fed/CPI/payroll releases: macro USD scope.
        return currencies,{symbol}

    def _relevant_sources(self,symbols=None):
        if symbols is None:return list(self._catalog)
        if isinstance(symbols,str):symbols=[symbols]
        currencies,tickers=set(),set()
        for symbol in list(symbols)[:50]:
            c,t=self._assets(symbol);currencies.update(c);tickers.update(t)
        return [key for key,value in self._catalog.items() if currencies.intersection(value["currencies"]) or tickers.intersection(value["symbols"])]

    def _resolve_symbols(self,symbols=None):
        value=self._symbols if symbols is None else symbols
        try:return value() if callable(value) else value
        except Exception:return None

    def tick(self,symbols=None):
        """Review cached context and enqueue due sources; never wait for HTTP."""
        now=float(self._clock())
        if symbols is not None:self._symbols=symbols
        relevant=self._relevant_sources(self._resolve_symbols(symbols))
        with self._lock:
            if self._reviewed_at is None or now-self._reviewed_at>=INTERVAL_SECONDS:self._reviewed_at=now
            if not self.enabled or not self._running:return
            due=sorted((key for key in relevant if key not in self._inflight and self._sources[key]["next_check_at"]<=now),
                       key=lambda key:(self._sources[key]["last_checked_at"] or 0,self._sources[key]["next_check_at"],key))
            for key in due:
                try:self._queue.put_nowait((key,self._generation))
                except queue.Full:break
                self._inflight.add(key)

    def refresh_due(self,symbols=None):
        """Blocking test/explicit helper; source cache policies still apply."""
        now=float(self._clock())
        with self._lock:
            if not self.enabled:return self.state()
            self._reviewed_at=now
            due=[key for key in self._relevant_sources(symbols) if key not in self._inflight and self._sources[key]["next_check_at"]<=now]
            self._inflight.update(due)
            generation=self._generation
        for key in due:self._fetch_one(key,generation)
        return self.state()

    def _fetch_one(self,identifier,generation):
        source=self._catalog[identifier]
        with self._lock:
            if not self.enabled or generation!=self._generation:
                self._inflight.discard(identifier)
                return
            cache=deepcopy(self._sources[identifier])
        headers={"User-Agent":"AtlasResearch/0.5 public-official-feed-reader","Accept":"application/rss+xml, application/atom+xml, application/xml, text/xml"}
        if cache["etag"]:headers["If-None-Match"]=cache["etag"]
        if cache["last_modified"]:headers["If-Modified-Since"]=cache["last_modified"]
        request=Request(source["url"],headers=headers,method="GET")
        now=float(self._clock())
        try:
            status,response_headers,raw=0,{},b""
            try:
                response=self._transport(request,timeout=8)
                try:
                    status=getattr(response,"status",200)
                    response_headers=getattr(response,"headers",{})
                    actual=response.geturl() if hasattr(response,"geturl") else source["url"]
                    if actual!=source["url"]:raise FeedError("The official feed redirected away from its registered address.")
                    if status==200:raw=response.read(MAX_BYTES+1)
                finally:response.close()
            except HTTPError as exc:
                status,response_headers=exc.code,exc.headers or {}
                exc.close()
            now=float(self._clock())
            if status==304:
                items=None
                ttl=cache.get("rss_ttl_seconds",0)
                if cache["last_success_at"] is None:raise FeedError("The source returned an unchanged response without a saved feed.")
            elif status==200:
                items,ttl=parse_feed(raw,source,now)
            else:
                retry=_header(response_headers,"Retry-After")
                if retry:
                    try:retry_delay=max(0,float(retry))
                    except (ValueError,OverflowError):retry_delay=max(0,(_date(retry) or now)-now)
                else:retry_delay=0
                error=FeedError("The official source is rate-limited; Atlas will wait." if status==429 else
                                "The official feed is unavailable or declined this request. Cached headlines are not a new publication.")
                error.retry_after=retry_delay
                raise error
            delay=cache_delay(response_headers,now,ttl)
            if status==304 and not _header(response_headers,"Cache-Control") and not _header(response_headers,"Expires"):
                delay=max(delay,cache.get("cache_seconds",INTERVAL_SECONDS))
            with self._lock:
                if not self.enabled or generation!=self._generation:return
                changed=False
                if items is not None:
                    for item in items:
                        previous=self._items.get(item["id"])
                        if previous:
                            item["first_seen_at"]=previous["first_seen_at"]
                            if any(item.get(k)!=previous.get(k) for k in ("title","url","published_at","updated_at","summary","material")):changed=True
                        else:changed=True
                        self._items[item["id"]]=item
                retained=[item for item in self._items.values() if (item.get("published_at") or item.get("first_seen_at",0))>=now-MAX_AGE_SECONDS]
                retained.sort(key=lambda item:(item.get("published_at") or 0,item.get("first_seen_at") or 0),reverse=True)
                if len(retained)!=len(self._items):changed=True
                self._items={item["id"]:item for item in retained[:MAX_ITEMS]}
                if changed:self._revision+=1
                self._sources[identifier].update(status="healthy",last_checked_at=now,last_success_at=now,next_check_at=now+delay,
                    cache_seconds=delay,rss_ttl_seconds=ttl,error="",failures=0,
                    etag=_header(response_headers,"ETag") or cache["etag"],
                    last_modified=_header(response_headers,"Last-Modified") or cache["last_modified"])
                self._save(force=changed)
        except Exception as exc:
            now=float(self._clock())
            message=str(exc) if isinstance(exc,FeedError) else "The official feed could not be reached or parsed. Saved publication times were retained."
            with self._lock:
                if not self.enabled or generation!=self._generation:return
                failures=min(10,self._sources[identifier].get("failures",0)+1)
                retry=getattr(exc,"retry_after",0)
                retry=retry if _finite(retry) and retry>=0 else 0
                delay=max(30,min(3600,15*2**failures),min(86400,retry))
                self._sources[identifier].update(status="error",last_checked_at=now,next_check_at=now+delay,error=message,failures=failures)
                try:self._save(force=True)
                except Exception:pass
        finally:
            with self._lock:self._inflight.discard(identifier)

    def _worker(self):
        while not self._stop.is_set():
            try:identifier,generation=self._queue.get(timeout=.25)
            except queue.Empty:continue
            try:self._fetch_one(identifier,generation)
            except Exception:
                with self._lock:self._inflight.discard(identifier)
            finally:self._queue.task_done()

    def _coordinate(self):
        while not self._stop.wait(.25):
            try:self.tick()
            except Exception:pass

    def start(self,symbols=None):
        with self._lock:
            if symbols is not None:self._symbols=symbols
            if self._running:return
            self._running=True
            self._stop.clear()
            self._workers=[worker for worker in self._workers if worker.is_alive()]
            while len(self._workers)<3:
                worker=threading.Thread(target=self._worker,name="atlas-official-catalysts",daemon=True)
                self._workers.append(worker);worker.start()
            if self._coordinator is None or not self._coordinator.is_alive():
                self._coordinator=threading.Thread(target=self._coordinate,name="atlas-catalyst-review",daemon=True)
                self._coordinator.start()
        self.tick()

    def stop(self):
        with self._lock:
            self._running=False;self._generation+=1;self._stop.set()
            while True:
                try:identifier,_=self._queue.get_nowait()
                except queue.Empty:break
                self._inflight.discard(identifier);self._queue.task_done()
        deadline=time.monotonic()+1.5
        for thread in [self._coordinator,*self._workers]:
            if thread and thread is not threading.current_thread():thread.join(max(0,deadline-time.monotonic()))

    def state(self,symbol=None,now=None):
        current=float(self._clock()) if now is None else now
        if not _finite(current) or current<=0:raise ValueError("Catalyst state needs a positive UTC timestamp.")
        identifiers=self._relevant_sources([symbol]) if symbol else list(self._catalog)
        with self._lock:
            sources=[]
            for identifier in identifiers:
                value=deepcopy(self._sources[identifier])
                value.pop("etag",None);value.pop("last_modified",None)
                value["inflight"]=identifier in self._inflight
                value["poll_interval_seconds"]=value["cache_seconds"]
                if value["inflight"]:value["status"]="fetching" if value["status"]=="pending" else value["status"]
                success=value.get("last_success_at")
                value["stale"]=not _finite(success) or not 0<=current-success<=max(120,2*value.get("cache_seconds",3)+15)
                sources.append(value)
            items=[deepcopy(item) for item in self._items.values() if item["source_id"] in identifiers
                   and item.get("first_seen_at",current+1)<=current]
            for item in items:
                publication=item.get("published_at")
                item["date_status"]="missing" if not _finite(publication) else "future" if publication>current else "valid"
            items.sort(key=lambda item:(item.get("published_at") or 0,item.get("first_seen_at") or 0),reverse=True)
            status=("disabled" if not self.enabled else ("stale" if any(source["status"]=="error" for source in sources) else "pending") if not any(source.get("last_success_at") for source in sources)
                    else "stale" if all(source["stale"] for source in sources)
                    else "partial" if any(source["stale"] or source["status"]=="error" for source in sources) else "fresh")
            published=[item["published_at"] for item in items if item.get("date_status")=="valid" and item.get("published_at",current+1)<=current]
            return {"enabled":self.enabled,"items":items,"sources":sources,"as_of":max(published,default=None),
                "last_checked_at":max((source.get("last_checked_at") or 0 for source in sources),default=0) or None,
                "last_success_at":max((source.get("last_success_at") or 0 for source in sources),default=0) or None,
                "next_check_at":min((source.get("next_check_at") or 0 for source in sources),default=0) or None,
                "reviewed_at":self._reviewed_at,"status":status,"coverage_note":COVERAGE_NOTE,
                "revision":self._revision,"interval_seconds":INTERVAL_SECONDS,"coverage_complete":False,
                "clock_note":"published_at is the publisher's time; first_seen_at is when Atlas first observed it. Neither is a scheduled future event time."}

    def context(self,symbol,now=None):
        current=float(self._clock()) if now is None else now
        state=self.state(symbol,current)
        sources={source["id"]:source for source in state["sources"]}
        items=[]
        for item in state["items"]:
            if item.get("date_status")!="valid" or not _finite(item.get("published_at")) or item["published_at"]>current:continue
            source=sources[item["source_id"]]
            item["source_fresh"]=not source["stale"] and source["status"]!="error"
            items.append(item)
        recent=[item for item in items if 0<=current-item["published_at"]<=RECENT_SECONDS]
        active=[item for item in recent if state["enabled"] and item["material"]
                and 0<=current-item["published_at"]<=MATERIAL_SECONDS]
        uncertain=state["status"] in ("disabled","pending","partial","stale")
        level="recent_material" if active else "unknown" if uncertain else "context_only"
        return {"symbol":symbol,"scope":"macro" if re.fullmatch(r"(?:XAU|BTC|EUR|GBP|USD|JPY|AUD|NZD|CAD|CHF){2}",str(symbol).upper().replace("/","")) else "company",
            "items":items[:30],"recent_items":recent[:20],"sources":state["sources"],"status":state["status"],
            "coverage_complete":False,"coverage_note":COVERAGE_NOTE,"revision":state["revision"],
            "latest_published_at":max((item["published_at"] for item in items),default=None),
            "checked_at":state["last_checked_at"],"reviewed_at":state["reviewed_at"],
            "event_risk":{"level":level,"requires_review":bool(active),"window_minutes":15,"items":[item["id"] for item in active],
                "note":"A recent relevant material publication needs review; this does not infer bullish/bearish impact." if active else
                "Source coverage is unavailable or incomplete; absence of headlines is not evidence that there is no catalyst." if uncertain else
                "No material publication was detected inside this 15-minute window in these selected feeds. Coverage remains incomplete."},
            "note":"Current publication context is kept separate from the price-only model's trained features. Today's headlines must not be injected into historical training rows."}
