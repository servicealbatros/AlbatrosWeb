"""Conservative, persistent controls for operator-run AutoTotal tests.

These are our own ceilings, not limits published or approved by the supplier.
Only endpoint paths, timestamps and opaque run IDs are stored; never payloads.
"""
import asyncio
from contextlib import asynccontextmanager, contextmanager
from email.utils import parsedate_to_datetime
import json
import hashlib
import os
from pathlib import Path
import sqlite3
import time
import uuid
from urllib.parse import urlsplit

MIN_REQUEST_GAP = 6
MIN_CASE_GAP = 120
MAX_PER_MINUTE = 10
MAX_PER_HOUR = 120
MAX_PER_CASE = 80
MAX_STATIC_PER_CASE = 150
MAX_ALL_PER_HOUR = 600
STOP_STATUSES = {401: 'provider_authentication_required',
                 403: 'read_forbidden_or_throttled', 429: 'read_throttled',
                 500: 'provider_unavailable', 502: 'provider_unavailable',
                 503: 'provider_unavailable', 504: 'provider_unavailable'}
SOURCE_STOPS = {'provider_access_blocked', 'provider_authentication_required',
                'authentication_required', 'read_forbidden_or_throttled',
                'read_throttled', 'provider_unavailable'}
SAFE_PATHS={'/', '/search/searchVin', '/search/doSearch', '/car/getModels', '/car/getTypes',
            '/car/getArticles', '/search/getArticles', '/getPrices', '/getEcoPrices', '/getLinks',
            '/uleiuri/getArticles', '/broadcasting/auth', '/maintenance/getAuthenticationVrid'}


class TrafficStopped(RuntimeError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def control_root():
    return Path(os.getenv('ALBATROS_AUTOTOTAL_CONTROL_DIR') or
                os.getenv('ALBATROS_DATA_DIR') or Path(__file__).parent / 'data')


def retry_after(value, now):
    try:
        seconds = float(value)
    except (ValueError, TypeError):
        try:
            seconds = parsedate_to_datetime(value).timestamp() - now
        except (ValueError, TypeError, OverflowError):
            seconds = 1800
    # Never shorten a supplier's requested pause.
    return now + max(0, seconds)


class Traffic:
    def __init__(self, root=None, *, clock=time.time):
        self.root = Path(root) if root is not None else control_root()
        self.clock = clock
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / 'autototal_traffic.sqlite3'
        with self.db() as con:
            con.executescript('''
                CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS requests (
                    id TEXT PRIMARY KEY, at REAL NOT NULL, run_id TEXT NOT NULL,
                    endpoint TEXT NOT NULL, status INTEGER, kind TEXT NOT NULL DEFAULT 'dynamic');
                CREATE INDEX IF NOT EXISTS requests_at ON requests(at);
                CREATE INDEX IF NOT EXISTS requests_run ON requests(run_id);
            ''')
        # A deployment must not silently erase the last observed provider ban.
        try:
            prior = json.loads((self.root / 'quote_test_lab' / 'source_recovery.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            prior = {}
        if prior.get('status') in SOURCE_STOPS:
            self.trip(prior['status'], observed_at=prior.get('checked_at') or self.clock())

    @contextmanager
    def db(self):
        con = sqlite3.connect(self.path, timeout=5)
        try:
            with con:
                yield con
        finally:
            con.close()

    @staticmethod
    def get(con, key, default=None):
        row = con.execute('SELECT value FROM state WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else default

    @staticmethod
    def put(con, key, value):
        con.execute('INSERT OR REPLACE INTO state VALUES (?,?)', (key, json.dumps(value)))

    def status(self):
        now = self.clock()
        with self.db() as con:
            stopped = self.get(con, 'stopped')
            hour = con.execute("SELECT COUNT(*) FROM requests WHERE at>? AND kind='dynamic'", (now-3600,)).fetchone()[0]
            all_hour=con.execute('SELECT COUNT(*) FROM requests WHERE at>?', (now-3600,)).fetchone()[0]
        return dict(allowed=not stopped and hour < MAX_PER_HOUR and all_hour < MAX_ALL_PER_HOUR,
                    reason=stopped['reason'] if stopped else
                    'provider_request_budget_exhausted' if hour >= MAX_PER_HOUR or all_hour >= MAX_ALL_PER_HOUR else None,
                    requests_last_hour=hour, all_requests_last_hour=all_hour, stopped=stopped,
                    policy=dict(min_request_gap_seconds=MIN_REQUEST_GAP,
                                min_case_gap_seconds=MIN_CASE_GAP,
                                max_per_minute=MAX_PER_MINUTE, max_per_hour=MAX_PER_HOUR,
                                max_per_case=MAX_PER_CASE, max_static_per_case=MAX_STATIC_PER_CASE,
                                max_all_per_hour=MAX_ALL_PER_HOUR, supplier_approved=False))

    def assert_ready(self):
        state = self.status()
        if not state['allowed']:
            raise TrafficStopped(state['reason'])

    def trip(self, reason, *, observed_at=None, retry_at=0):
        if reason not in SOURCE_STOPS:
            return
        now = self.clock() if observed_at is None else float(observed_at)
        with self.db() as con:
            con.execute('BEGIN IMMEDIATE')
            old = self.get(con, 'stopped')
            cleared = self.get(con, 'cleared_at', 0)
            if now <= cleared:
                return
            if old and old['at'] > now:
                return
            self.put(con, 'stopped', dict(reason=reason, at=now,
                                         retry_at=max(retry_at, (old or {}).get('retry_at', 0))))

    def recovered(self, check_started_at):
        """Only a successful explicit session recheck can release the circuit."""
        with self.db() as con:
            con.execute('BEGIN IMMEDIATE')
            old = self.get(con, 'stopped')
            if old and (old['at'] > check_started_at or old.get('retry_at', 0) > self.clock()):
                return False
            con.execute("DELETE FROM state WHERE key='stopped'")
            self.put(con, 'cleared_at', check_started_at)
            return True

    def claim_case(self, run_id):
        now = self.clock()
        with self.db() as con:
            con.execute('BEGIN IMMEDIATE')
            stopped = self.get(con, 'stopped')
            if stopped:
                raise TrafficStopped(stopped['reason'])
            lease = self.get(con, 'case_lease')
            if lease and lease['until'] > now and lease['owner'] != run_id:
                raise TrafficStopped('provider_test_busy')
            last = self.get(con, 'last_case_at')
            delay = max(0, last + MIN_CASE_GAP - now) if last is not None else 0
            if delay:
                return delay
            self.put(con, 'case_lease', dict(owner=run_id, until=now+1800))
            self.put(con, 'last_case_at', now)
        return 0

    @asynccontextmanager
    async def case(self, run_id):
        while True:
            delay = self.claim_case(run_id)
            if not delay:
                break
            await asyncio.sleep(min(delay, 1))
        try:
            yield
        finally:
            with self.db() as con:
                con.execute('BEGIN IMMEDIATE')
                lease = self.get(con, 'case_lease')
                if lease and lease['owner'] == run_id:
                    con.execute("DELETE FROM state WHERE key='case_lease'")

    def claim_request(self, run_id, endpoint, *, static=False):
        now = self.clock()
        with self.db() as con:
            con.execute('BEGIN IMMEDIATE')
            stopped = self.get(con, 'stopped')
            if stopped:
                raise TrafficStopped(stopped['reason'])
            counts = con.execute("SELECT COUNT(*) FROM requests WHERE at>? AND kind='dynamic'", (now-3600,)).fetchone()[0]
            all_count=con.execute('SELECT COUNT(*) FROM requests WHERE at>?', (now-3600,)).fetchone()[0]
            if (not static and counts >= MAX_PER_HOUR) or all_count >= MAX_ALL_PER_HOUR:
                raise TrafficStopped('provider_request_budget_exhausted')
            kind='static' if static else 'dynamic'
            limit=MAX_STATIC_PER_CASE if static else MAX_PER_CASE
            if con.execute('SELECT COUNT(*) FROM requests WHERE run_id=? AND kind=?', (run_id,kind)).fetchone()[0] >= limit:
                raise TrafficStopped('provider_case_budget_exhausted')
            active = self.get(con, 'request_lease')
            if active and active['until'] > now:
                return min(1, active['until']-now), None
            last = con.execute("SELECT MAX(at) FROM requests WHERE kind='dynamic'").fetchone()[0]
            last_all=con.execute('SELECT MAX(at) FROM requests').fetchone()[0]
            recent = con.execute("SELECT COUNT(*),MIN(at) FROM requests WHERE at>? AND kind='dynamic'", (now-60,)).fetchone()
            delay = max(0, last+MIN_REQUEST_GAP-now) if last is not None and not static else 0
            delay=max(delay,max(0,last_all+1-now) if last_all is not None else 0)
            if not static and recent[0] >= MAX_PER_MINUTE:
                delay = max(delay, recent[1]+60-now)
            if delay:
                return delay, None
            ident = uuid.uuid4().hex
            # No VINs, query strings, account values or unbounded URL paths.
            from quote_test_native_cache import PATHS
            safe=endpoint if endpoint in SAFE_PATHS | PATHS else '[static]' if static else '[document]'
            con.execute('INSERT INTO requests VALUES (?,?,?,?,NULL,?)', (ident, now, run_id, safe,kind))
            self.put(con, 'request_lease', dict(owner=ident, until=now+45))
            con.execute('DELETE FROM requests WHERE at<?', (now-7*86400,))
        return 0, ident

    def finish_request(self, ident, status=None):
        with self.db() as con:
            con.execute('BEGIN IMMEDIATE')
            con.execute('UPDATE requests SET status=? WHERE id=?', (status, ident))
            lease = self.get(con, 'request_lease')
            if lease and lease['owner'] == ident:
                con.execute("DELETE FROM state WHERE key='request_lease'")


def dynamic_request(request):
    """Static assets have separate accounting; never label them catalogue reads."""
    return request.method not in {'GET', 'HEAD'} or request.resource_type not in {'script', 'stylesheet', 'image', 'font', 'media'}


class NetworkGuard:
    def __init__(self, traffic, run_id):
        self.traffic, self.run_id = traffic, run_id
        self.lock = asyncio.Lock()
        self.reason = None
        self.dynamic_attempts = self.static_attempts = 0
        self.cache={};self.cache_bytes=0;self.cache_hits=0

    def cache_key(self,request):
        from quote_test_native_cache import PATHS
        url=urlsplit(request.url)
        body=getattr(request,'post_data',None)
        if request.method!='POST' or url.path not in PATHS or not isinstance(body,str):return None
        # Full HTTP responses can be reused across different JS projections.
        # The cache lives only in this VIN-bound private context, for five minutes.
        return hashlib.sha256((request.url+'\n'+body).encode()).hexdigest()

    def summary(self):
        return dict(dynamic_attempts=self.dynamic_attempts, static_attempts=self.static_attempts,
                    native_response_cache_hits=self.cache_hits,
                    stopped_reason=self.reason, **self.traffic.status())

    async def forward(self, route):
        """Serialize real HTTP reads, including frontend-generated AJAX calls.

        fetch does not follow redirects or retry; redirected browser requests
        re-enter this guard. A failed request is still charged to the budget.
        """
        async with self.lock:
            req = route.request
            response = None
            ident = None
            status = None
            try:
                self.traffic.assert_ready()
                if self.reason:
                    raise TrafficStopped(self.reason)
                key=self.cache_key(req)
                cached=self.cache.get(key)
                if cached and self.traffic.clock()-cached['at']<300:
                    self.cache_hits+=1
                    await route.fulfill(status=200,headers=cached['headers'],body=cached['body'])
                    return
                static=not dynamic_request(req)
                while True:
                    delay, ident = self.traffic.claim_request(self.run_id, urlsplit(req.url).path,static=static)
                    if ident:
                        break
                    await asyncio.sleep(min(delay, 1))
                if not static:
                    self.dynamic_attempts += 1
                else:
                    self.static_attempts += 1
                response = await route.fetch(max_redirects=0, max_retries=0, timeout=30000)
                status = response.status
                reason = STOP_STATUSES.get(status)
                if not reason and req.resource_type == 'document':
                    from quote_test_source_guard import page_barrier
                    import re
                    body = await response.text()
                    reason = page_barrier(re.sub('<[^>]+>', ' ', body))
                if reason:
                    self.traffic.trip(reason, retry_at=retry_after(response.headers.get('retry-after'), self.traffic.clock()))
                    self.reason = reason
                elif key and status==200 and 'json' in response.headers.get('content-type',''):
                    body=await response.body()
                    if len(self.cache)<80 and self.cache_bytes+len(body)<=8_000_000:
                        self.cache[key]=dict(at=self.traffic.clock(),body=body,
                            headers={k:v for k,v in response.headers.items() if k.lower() not in {'set-cookie','content-length','content-encoding'}})
                        self.cache_bytes+=len(body)
                await route.fulfill(response=response)
            except TrafficStopped as exc:
                self.reason = exc.reason
                await route.abort()
            except Exception:
                self.reason='provider_unavailable'
                self.traffic.trip(self.reason)
                await route.abort()
            finally:
                if ident:
                    self.traffic.finish_request(ident, status)
                if response is not None:
                    await response.dispose()
