import json, os, threading, time
import urllib.error, urllib.request
from urllib.parse import urlsplit

UA = os.environ.get("WIKI_CONTACT_UA", "confab-research-bot/1.0")

API_HOSTS = ("wikipedia.org", "wiktionary.org")
REST_HOSTS = ("wikimedia.org",)


def _env_rate(name, default):
    try:
        v = float(os.environ.get(name, ""))
        return v if v > 0 else default
    except ValueError:
        return default


_rates = {"api": _env_rate("WIKI_RATE_API", 1.0),
          "rest": _env_rate("WIKI_RATE_REST", 2.0)}


def kind_of(url):
    host = (urlsplit(url).hostname or "").lower()
    if any(host == h or host.endswith("." + h) for h in REST_HOSTS):
        return "rest"
    if any(host == h or host.endswith("." + h) for h in API_HOSTS):
        return "api"
    return "api"


class _Bucket:

    def __init__(self, rate):
        self.rate = rate
        self._lock = threading.Lock()
        self._next_free = 0.0

    def acquire(self):
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next_free)
            self._next_free = slot + 1.0 / self.rate
        wait = slot - time.monotonic()
        if wait > 0:
            time.sleep(wait)


_buckets = {}
_buckets_lock = threading.Lock()


def _bucket(kind):
    with _buckets_lock:
        b = _buckets.get(kind)
        if b is None or b.rate != _rates[kind]:
            b = _Bucket(_rates[kind])
            _buckets[kind] = b
        return b


def configure(api=None, rest=None):
    if api:
        _rates["api"] = float(api)
    if rest:
        _rates["rest"] = float(rest)
    with _buckets_lock:
        _buckets.clear()
    return dict(_rates)


class _Stats:
    def __init__(self):
        self._lock = threading.Lock()
        self.requests = 0
        self.retries = 0
        self.n_429 = 0
        self.n_maxlag = 0
        self.n_error = 0
        self.backoff_seconds = 0.0

    def _add(self, field, n=1):
        with self._lock:
            setattr(self, field, getattr(self, field) + n)

    def snapshot(self):
        with self._lock:
            return {"requests": self.requests, "retries": self.retries,
                    "n_429": self.n_429, "n_maxlag": self.n_maxlag,
                    "n_error": self.n_error,
                    "backoff_seconds": round(self.backoff_seconds, 1)}


_stats = _Stats()


def stats():
    return _stats.snapshot()


def brief():
    s = _stats.snapshot()
    if not (s["n_429"] or s["n_maxlag"] or s["retries"]):
        return ""
    parts = []
    if s["n_429"]:
        parts.append(f"429:{s['n_429']}")
    if s["n_maxlag"]:
        parts.append(f"maxlag:{s['n_maxlag']}")
    if s["retries"]:
        parts.append(f"retry:{s['retries']}")
    if s["backoff_seconds"] >= 60:
        parts.append(f"backoff:{s['backoff_seconds']/60:.1f}min")
    elif s["backoff_seconds"]:
        parts.append(f"backoff:{s['backoff_seconds']:.0f}s")
    return " ".join(parts)


def _retry_after(headers, attempt):
    raw = headers.get("Retry-After", "") if headers else ""
    try:
        return min(int(raw), 60)
    except (TypeError, ValueError):
        return min(2 ** (attempt + 1), 60)


def _sleep(seconds, retry=True):
    _stats._add("backoff_seconds", seconds)
    if retry:
        _stats._add("retries")
    time.sleep(seconds)


def get_json(url, tries=5, maxlag=5):
    if "api.php" in url and "maxlag=" not in url:
        url += f"&maxlag={maxlag}"
    kind = kind_of(url)
    for i in range(tries):
        _bucket(kind).acquire()
        _stats._add("requests")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.load(r)
            if isinstance(d, dict) and "error" in d:
                code = d["error"].get("code", "unknown")
                if code == "maxlag":
                    _stats._add("n_maxlag")
                    _sleep(5 * (i + 1))
                    continue
                _stats._add("n_error")
                return None, f"api:{code}"
            return d, None
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None, "404"
            if e.code == 429:
                _stats._add("n_429")
                _sleep(_retry_after(e.headers, i))
                continue
            if i == tries - 1:
                _stats._add("n_error")
                return None, f"http_{e.code}"
            _sleep(2 ** i)
        except Exception as e:
            if i == tries - 1:
                _stats._add("n_error")
                return None, type(e).__name__
            _sleep(2 ** i)
    _stats._add("n_error")
    return None, "exhausted"
