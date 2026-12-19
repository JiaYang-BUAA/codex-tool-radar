"""Per-job GitHub rate windows shared by discovery and verification workers."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from threading import Lock, RLock
import time


class GitHubError(RuntimeError):
    def __init__(self, message, code='github_search'):
        super().__init__(message)
        self.code = code


def _counts(fields):
    try:
        limit, remaining, reset = (int(fields[k]) for k in ('limit', 'remaining', 'reset'))
        if 0 < limit <= 10_000_000 and 0 <= remaining <= limit and 0 < reset < 10_000_000_000:
            return dict(limit=limit, remaining=remaining, reset=reset)
    except (TypeError, ValueError, KeyError, OverflowError):
        pass
    return {}


def _retry_time(value, now):
    try:
        if value.isdecimal():
            return now + min(int(value), 86_400)
        return int(parsedate_to_datetime(value).timestamp())
    except (TypeError, ValueError, OverflowError, AttributeError, OSError):
        return 0


class Quota:
    def __init__(self, auth):
        self.auth = auth
        self.lock = RLock()
        self.gate = Lock()
        self.buckets = {'core': {}, 'search': {}}
        self.blocked = {}
        self.status = 'unavailable'
        self.checked_at = None
        self.cache_hits = 0
        self.wait_left = 65

    def _update(self, status):
        self.status = status
        self.checked_at = datetime.now(timezone.utc).isoformat()

    def unavailable(self, unauthorized=False):
        with self.lock:
            self._update('unauthorized' if unauthorized else 'unavailable')

    def snapshot(self):
        with self.lock:
            data = dict(auth=self.auth, status=self.status, checked_at=self.checked_at,
                        cache_hits=self.cache_hits, **{k: v.copy() for k,v in self.buckets.items()})
            if self.blocked and self.status != 'unauthorized':
                data.update(status='limited', retry_at=max(self.blocked.values()))
            return data

    def load(self, response):
        try:
            windows = {k: _counts(response['resources'][k]) for k in self.buckets}
        except (KeyError, TypeError):
            windows = {}
        if not windows or not all(windows.values()):
            self.unavailable()
            return
        with self.lock:
            self.buckets = windows
            if time.time() > self.blocked.get('all',0):
                self.blocked.pop('all',None)
            if self.auth == 'gh' and windows['core']['limit'] == 60 and windows['search']['limit'] == 10:
                self.auth = 'anonymous'
            self._update('ok')
            for k,v in windows.items():
                if not v['remaining']:
                    self.blocked[k] = v['reset']
                else:
                    self.blocked.pop(k, None)

    def observe(self, bucket, status, headers, body):
        """Record only public rate-limit headers. Never retain response bodies or error text."""
        with self.lock:
            now = int(time.time())
            if status == 401 or self.status == 'unauthorized':
                self.unavailable(unauthorized=True)
                raise GitHubError('GitHub authentication failed', 'github_auth')
            rates = {k.removeprefix('x-ratelimit-'):v for k,v in headers.items() if k.startswith('x-ratelimit-')}
            if bucket and (window := _counts(rates)):
                current = self.buckets[bucket]
                # Out-of-order responses must not release another worker's reserved requests.
                if current and current['reset'] > now:
                    window['remaining'] = min(window['remaining'],current['remaining'])
                self.buckets[bucket] = window
                self._update('ok')
                if not window['remaining']:
                    self.blocked[bucket] = window['reset']
            primary = headers.get('x-ratelimit-remaining') == '0'
            retry = _retry_time(headers.get('retry-after', ''), now)
            if status == 429 or (status == 403 and (retry or primary or 'rate limit' in body.lower())):
                until = retry
                if primary:
                    reset = headers.get('x-ratelimit-reset', '')
                    if reset.isdecimal() and len(reset) <= 10:
                        until = max(until, int(reset))
                if primary and bucket and self.buckets[bucket]:
                    self.buckets[bucket]['remaining'] = 0
                    until = max(until, self.buckets[bucket]['reset'])
                # Secondary throttling applies across endpoints, not just the current bucket.
                key = bucket if bucket and primary and not retry else 'all'
                self.blocked[key] = max(self.blocked.get(key,0), until if until > now else now+60)
                self._update('limited')
                raise GitHubError('GitHub rate limit reached', 'github_rate_limit')

    def reserve(self, bucket, deadline, *, consume=True):
        # Only one worker pays for each wait. Responses can still update the counters.
        with self.gate:
            while True:
                with self.lock:
                    if self.status == 'unauthorized':
                        raise GitHubError('GitHub authentication failed','github_auth')
                    now = int(time.time())
                    if now > self.blocked.get('all',0):
                        self.blocked.pop('all',None)
                    window = self.buckets[bucket]
                    if window and now > window['reset']:
                        window.update(remaining=window['limit'], reset=now+(60 if bucket=='search' else 3600))
                    if now > self.blocked.get(bucket,0):
                        self.blocked.pop(bucket,None)
                    until = max(self.blocked.get('all',0),self.blocked.get(bucket,0))
                    if not until:
                        if self.status == 'limited' and not self.blocked:
                            self._update('ok')
                        if window and consume:
                            window['remaining'] -= 1
                            if not window['remaining']:
                                self.blocked[bucket] = window['reset']
                        return
                    delay = until+1-now
                    if delay > self.wait_left or (deadline is not None and time.monotonic()+delay+1 >= deadline):
                        raise GitHubError('GitHub rate limit reached', 'github_rate_limit')
                    self.wait_left -= delay
                time.sleep(delay)
