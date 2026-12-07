"""Loopback-only HTTP app; safe JSON boundaries and a static, dependency-free UI."""
import argparse
import csv
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import logging
import mimetypes
import os
import socket
from pathlib import Path
import sys
import threading
import time
from urllib.parse import urlsplit, parse_qs
import webbrowser

from .service import Workspace

PROJECT_ROOT = Path(__file__).resolve().parents[2]
WEB_ROOT = Path(__file__).resolve().parent / "web"
APPLICATION_ID = "atlas-forex-workspace"


def workspace_identity(directory):
    normalized=os.path.normcase(str(Path(directory).resolve()))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]


def existing_workspace_url(port, data_directory):
    """Reuse this workspace only; never treat an arbitrary occupied port as Atlas."""
    connection=HTTPConnection("127.0.0.1",port,timeout=1)
    try:
        connection.request("GET","/api/health")
        response=connection.getresponse()
        server_name=response.getheader("Server","")
        health=json.loads(response.read(8192))
        if response.status!=200 or not isinstance(health,dict) or health.get("ok") is not True:
            return None
        if health.get("application")==APPLICATION_ID:
            if health.get("workspace_id")==workspace_identity(data_directory):
                return f"http://127.0.0.1:{port}"
            return None
        # Recognize the original running release without restarting its server.
        if ("application" not in health and server_name.startswith("ForexWorkspace/0.1")
                and Path(data_directory).resolve()==(PROJECT_ROOT/"data").resolve()):
            connection.close()
            connection=HTTPConnection("127.0.0.1",port,timeout=1)
            connection.request("GET","/api/state")
            state_response=connection.getresponse()
            state=json.loads(state_response.read(2_000_000))
            if (state_response.status==200 and isinstance(state,dict)
                    and state.get("app_name")=="ATLAS · Forex Research Assistant"
                    and state.get("mode")=="RESEARCH" and state.get("execution_enabled") is False):
                return f"http://127.0.0.1:{port}"
    except (OSError,ValueError,UnicodeError,HTTPException):
        pass
    finally:
        connection.close()
    return None


class LocalHTTPServer(ThreadingHTTPServer):
    allow_reuse_address=False

    def server_bind(self):
        if hasattr(socket,"SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()


def load_environment(path):
    from .cot import ENV_SETTINGS

    allowed={"TWELVE_DATA_API_KEY"} | ENV_SETTINGS
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line=line.strip()
            if not line or line.startswith("#") or "=" not in line:continue
            key,value=line.split("=",1)
            if key.strip() in allowed:
                os.environ.setdefault(key.strip(),value.strip().strip("\"'"))


def make_handler(workspace):
    class Handler(BaseHTTPRequestHandler):
        server_version="ForexWorkspace/0.8"

        def log_message(self,format,*args):
            logging.getLogger("http").info(format,*args)

        def _host_allowed(self):
            host = self.headers.get("Host", "")
            return host in {f"127.0.0.1:{self.server.server_port}",f"localhost:{self.server.server_port}"}

        def _respond(self,data,status=200,content_type="application/json; charset=utf-8"):
            if not isinstance(data,bytes):data=json.dumps(data,allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type",content_type)
            self.send_header("Content-Length",str(len(data)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("X-Frame-Options","DENY")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if not self._host_allowed():
                self._respond({"ok":False,"error":"Local host only."},403);return
            path=urlsplit(self.path).path
            if path=="/api/stream":
                self._stream_events();return
            if path=="/api/health":
                self._respond({"ok":True,"application":APPLICATION_ID,
                               "workspace_id":workspace_identity(workspace.store.path.parent),
                               "mode":"RESEARCH","execution_enabled":False});return
            if path=="/api/state":
                self._respond(workspace.state());return
            if path.startswith('/api/research/jobs/') or path.startswith('/api/research/runs/') or path.startswith('/api/research/datasets/'):
                try:
                    identifier=path.rsplit('/',1)[-1]
                    if path.startswith('/api/research/jobs/'):
                        result=workspace.research_jobs.get(identifier);field='job'
                    elif path.startswith('/api/research/runs/'):
                        result=workspace.store.research_run(identifier);field='run'
                    else:
                        result=workspace.store.research_dataset(identifier);field='dataset'
                    if result is None:raise ValueError('Research evidence was not found.')
                    self._respond({'ok':True,field:result,'historical_archive':True,
                                   'note':'Saved hypothetical research, not a current forecast or P&L.'})
                except ValueError as exc:self._respond({'ok':False,'error':str(exc)},404)
                return
            if path=='/api/research/jobs':
                self._respond({'ok':True,**workspace.research_jobs.state()});return
            if path=="/api/journal/export":
                self._respond({"events":workspace.store.events(10000)});return
            if path=="/api/opportunities/export":
                self._respond(workspace.observations.export_csv().encode("utf-8"),content_type="text/csv; charset=utf-8");return
            if path in ('/api/notifications','/api/notifications/inbox','/api/trade-journal','/api/trade-journal/opportunity'):
                try:
                    query=parse_qs(urlsplit(self.path).query)
                    def integer(name,default):
                        raw=query.get(name,[str(default)])[0]
                        if len(raw)>12 or not raw.isascii() or not raw.isdecimal():raise ValueError('Use a nonnegative integer for '+name+'.')
                        return int(raw)
                    if path=='/api/notifications':
                        result=workspace.observations.notifications(integer('after',0),integer('limit',100))
                        self._respond({'ok':True,'notifications':result})
                    elif path=='/api/notifications/inbox':
                        before=integer('before',0) if 'before' in query else None
                        self._respond({'ok':True,'notifications':workspace.observations.notification_inbox(before_id=before,limit=integer('limit',50))})
                    elif path=='/api/trade-journal':
                        self._respond({'ok':True,'journal':workspace.trade_journal.snapshot(integer('limit',50),integer('offset',0))})
                    else:
                        identifier=query.get('opportunity_id',[''])[0]
                        self._respond({'ok':True,'opportunity':workspace.saved_opportunity(identifier)})
                except ValueError as exc:self._respond({'ok':False,'error':str(exc)},400)
                return
            if path=='/api/trade-journal/export':
                self._respond(workspace.trade_journal.export_csv().encode('utf-8'),content_type='text/csv; charset=utf-8');return
            if path=="/api/analytics/opportunities":
                self._respond({"ok":True,"analytics":workspace.observations.analytics()});return
            if path=="/api/analytics/context":
                try:
                    query=parse_qs(urlsplit(self.path).query)
                    symbol=query.get('symbol',[workspace.live.active_symbol])[0]
                    self._respond({"ok":True,"context":workspace.analytics_context(symbol)})
                except ValueError as exc:self._respond({"ok":False,"error":str(exc)},400)
                return
            if path=="/api/trades/export":
                rows=(workspace.last_replay or {}).get("trades",[])
                fields=sorted(set().union(*(r.keys() for r in rows))) if rows else ["symbol","side","pnl"]
                stream=io.StringIO(newline="");writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(rows)
                self._respond(stream.getvalue().encode(),content_type="text/csv; charset=utf-8");return
            files={"/":"index.html","/index.html":"index.html","/app.css":"app.css","/app.js":"app.js",
                   '/activity.js':'activity.js','/activity.css':'activity.css',
                   '/notifications.js':'notifications.js','/notifications.css':'notifications.css'}
            files['/indicator-chart.js']='indicator-chart.js'
            if path not in files:
                self._respond({"ok":False,"error":"Not found."},404);return
            file=WEB_ROOT/files[path]
            if not file.exists():
                self._respond({"ok":False,"error":"Frontend files are unavailable."},503);return
            mime=mimetypes.guess_type(str(file))[0] or "application/octet-stream"
            self._respond(file.read_bytes(),content_type=mime+"; charset=utf-8")

        def _stream_events(self):
            origin=self.headers.get("Origin")
            if origin and origin not in {f"http://127.0.0.1:{self.server.server_port}",f"http://localhost:{self.server.server_port}"}:
                self._respond({"ok":False,"error":"Local stream origin only."},403);return
            hub=workspace.market_events
            if not hub.acquire():
                self._respond({"ok":False,"error":"Too many open chart streams. Close an unused Atlas tab."},429);return
            try:
                raw=self.headers.get("Last-Event-ID", "0")
                try:cursor=max(0,int(raw)) if len(raw)<=20 else 0
                except ValueError:cursor=0
                # A browser reconnecting after a server restart must not wait
                # forever for the previous process's sequence number.
                current=hub.since(0,timeout=0)["sequence"]
                if cursor>current:cursor=0
                self.send_response(200)
                self.send_header("Content-Type","text/event-stream; charset=utf-8")
                self.send_header("Cache-Control","no-store")
                self.send_header("X-Content-Type-Options","nosniff")
                self.send_header("X-Frame-Options","DENY")
                self.send_header("X-Accel-Buffering","no")
                self.send_header("Connection","close")
                self.end_headers()
                self.connection.settimeout(10)
                def emit(kind,payload,identifier=None):
                    prefix=f"id: {identifier}\n" if identifier is not None else ""
                    self.wfile.write((prefix+f"event: {kind}\ndata: "+json.dumps(payload,allow_nan=False,separators=(",",":"))+"\n\n").encode("utf-8"))
                    self.wfile.flush()
                emit("ready",{"session":hub.session,"sequence":current,"server_time_ms":int(time.time()*1000)})
                # No historical ticks on a new page: its GET state establishes
                # the snapshot. Reconnects may replay a bounded missed suffix.
                if not cursor:cursor=current
                deadline=time.monotonic()+60
                while time.monotonic()<deadline:
                    batch=hub.since(cursor,timeout=5)
                    if batch["closed"]:break
                    if batch["reset"]:emit("reset",{"session":hub.session,"reason":"event_gap"})
                    if not batch["events"]:
                        self.wfile.write(b": heartbeat\n\n");self.wfile.flush()
                    for event in batch["events"]:
                        emit(event["type"],event,event["sequence"])
                        cursor=event["sequence"]
            except (BrokenPipeError,ConnectionResetError,TimeoutError,OSError):
                pass
            finally:
                hub.release()

        def do_POST(self):
            if not self._host_allowed():
                self._respond({"ok":False,"error":"Local host only."},403);return
            origin=self.headers.get("Origin")
            allowed={f"http://127.0.0.1:{self.server.server_port}",f"http://localhost:{self.server.server_port}"}
            if origin and origin not in allowed:
                self._respond({"ok":False,"error":"Cross-origin requests are not permitted."},403);return
            if self.headers.get("Content-Type","").split(";")[0]!="application/json":
                self._respond({"ok":False,"error":"Use application/json."},415);return
            try:
                length=int(self.headers.get("Content-Length",0))
                if not 0<length<=3_500_000:raise ValueError("Request must be 1 byte to 3.5 MB.")
                def reject_constant(value):raise ValueError("Non-finite JSON numbers are not accepted.")
                payload=json.loads(self.rfile.read(length),parse_constant=reject_constant)
                if not isinstance(payload,dict):raise ValueError("Request must be a JSON object.")
                path=urlsplit(self.path).path
                extra={}
                if path=="/api/scan":workspace.run_scan()
                elif path=="/api/preferences":workspace.set_preferences(payload)
                elif path=="/api/stocks/scan":workspace.stocks.scan(payload)
                elif path=="/api/stocks/import":workspace.stocks.import_csv(payload)
                elif path=="/api/research/run":extra={"report":workspace.research_jobs.run_legacy(payload)}
                elif path=="/api/research/jobs":
                    job=workspace.research_jobs.submit(payload)
                    self._respond({'ok':True,'job':job,'state':workspace.state()},202);return
                elif path=="/api/risk/position-size":
                    from .analytics import position_size
                    extra={"position_size":position_size(payload)}
                elif path=='/api/trade-journal/review':extra={'review':workspace.update_trade_review(payload)}
                elif path=='/api/notifications/read':
                    extra={'notifications':workspace.observations.mark_notifications_read(payload)}
                    workspace.market_events.publish('notification_read',extra['notifications']['summary'])
                elif path=="/api/catalysts/config":
                    workspace.catalysts.configure(payload)
                    workspace.analysis_runtime.review_once()
                elif path=="/api/catalysts/refresh":
                    workspace.catalysts.tick(workspace.analysis_runtime.symbols())
                    workspace.analysis_runtime.review_once()
                    extra={"scheduled":True}
                elif path=="/api/copilot/config":workspace.copilot.configure(payload)
                elif path=="/api/copilot/models":extra={"models":workspace.copilot.models()["models"]}
                elif path=="/api/replay":workspace.run_replay(payload)
                elif path=="/api/cot/replay":
                    if not payload.get("test_start"):raise ValueError("A COT test start is required.")
                    extra={"report":workspace.run_replay(payload.get("settings", {}), cot_test_start=payload["test_start"])}
                elif path=="/api/import":workspace.import_csv(payload)
                elif path=="/api/sample":workspace.load_sample()
                elif path=="/api/provider/config":workspace.live.configure(payload)
                elif path=="/api/provider/disconnect":workspace.live.disconnect()
                elif path=="/api/provider/refresh":
                    if payload.get("symbol"):workspace.live.set_active(payload["symbol"])
                    workspace.live.refresh(all_quotes=bool(payload.get("all_quotes",False)))
                elif path=="/api/provider/active":workspace.live.set_active(payload.get("symbol"))
                elif path=="/api/opportunities/scan":workspace.find_opportunities()
                elif path=="/api/plans":workspace.track_plan(payload.get("symbol"))
                elif path=="/api/plans/close":workspace.live.close_plan(payload.get("id"))
                elif path=="/api/kill-switch":workspace.halt(payload.get("enabled"))
                elif path in ("/api/news","/api/calendar"):
                    if "events" in payload:
                        if not isinstance(payload["events"],list) or len(payload["events"])>100:raise ValueError("Use at most 100 events per request.")
                        workspace.add_events(payload["events"])
                    else:workspace.add_event(payload)
                elif path=="/api/alerts":workspace.add_alert(payload)
                elif path=="/api/chat":extra=workspace.chat(payload.get("message",""),payload.get("symbol"))
                else:
                    self._respond({"ok":False,"error":"Unknown command. Broker order execution is unavailable."},404);return
                self._respond({"ok":True,**extra,"state":workspace.state()})
            except (ValueError,TypeError,KeyError,OverflowError) as exc:
                self._respond({"ok":False,"error":str(exc)},400)
            except RuntimeError as exc:
                logging.warning("Workspace command unavailable: %s",exc)
                try:workspace.store.event("error",str(exc),detail={"operation":locals().get("path","request")})
                except Exception:logging.exception("Could not journal command failure")
                self._respond({"ok":False,"error":str(exc)},409)
            except Exception:
                logging.exception("Workspace operation failed")
                self._respond({"ok":False,"error":"Operation failed; check the local server log. No broker writes are supported."},500)

    return Handler


def main():
    parser=argparse.ArgumentParser(description="Forex-first local research assistant. No broker order writes.")
    parser.add_argument("--port",type=int,default=8848)
    parser.add_argument("--open",action="store_true",help="Open the workspace in the default browser")
    parser.add_argument("--data-dir",type=Path,default=PROJECT_ROOT/"data")
    args=parser.parse_args()
    if not 1024<=args.port<=65535:parser.error("Port must be 1024-65535.")
    existing=existing_workspace_url(args.port,args.data_dir)
    if existing:
        print(f"Atlas is already running: {existing}",flush=True)
        if args.open:webbrowser.open(existing)
        return 0
    load_environment(PROJECT_ROOT/".env")
    args.data_dir.mkdir(parents=True,exist_ok=True)
    logging.basicConfig(filename=args.data_dir/"workspace.log",level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
    workspace=Workspace(args.data_dir)
    try:server=LocalHTTPServer(("127.0.0.1",args.port),make_handler(workspace))
    except OSError as exc:
        # Another launcher may have started Atlas between the probe and bind.
        existing=existing_workspace_url(args.port,args.data_dir)
        if existing:
            print(f"Atlas is already running: {existing}",flush=True)
            if args.open:webbrowser.open(existing)
            return 0
        print(f"Port {args.port} is unavailable. Another application may be using it. "
              "Start Atlas on a different port with: python run.py --port 8850 --open",file=sys.stderr)
        return 1
    server.daemon_threads=True
    workspace.live.start()
    workspace.analysis_runtime.start()
    workspace.cot.start()
    url=f"http://127.0.0.1:{args.port}"
    print(f"Forex Research Assistant: {url}\nLocal tools ready. No broker orders. Ctrl+C to stop.",flush=True)
    if args.open:threading.Timer(.7,lambda:webbrowser.open(url)).start()
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:
        workspace.research_jobs.stop()
        workspace.analysis_runtime.stop()
        workspace.cot.stop()
        workspace.market_events.close()
        workspace.live.stop()
        server.server_close()
    return 0


if __name__=="__main__":
    raise SystemExit(main())
