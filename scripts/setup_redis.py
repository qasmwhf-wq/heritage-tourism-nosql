"""Heritage Tourism Platform: Redis cache-aside and isolated validation."""
import json
import os
import time
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TTL = 300  # seconds; prototype cache lifetime


class SitePageCache:
    """Cache only popular MongoDB site pages; Redis owns no primary records."""

    def __init__(self, client, sites_collection, prefix="heritage:site"):
        self.r = client
        self.sites = sites_collection
        self.prefix = prefix
        self.index_key = f"{prefix}:expiry_index"
        self.mongo_reads = 0

    def key(self, site_id):
        return f"{self.prefix}:page:{site_id}"

    def now_ms(self):
        seconds, microseconds = self.r.time()
        return seconds * 1000 + microseconds // 1000

    def prune_expired(self, now_ms=None):
        now_ms = self.now_ms() if now_ms is None else now_ms
        return self.r.zremrangebyscore(self.index_key, "-inf", now_ms)

    def store(self, page, ttl=DEFAULT_TTL, *, temporary_index_ttl=None):
        """Store a popular page and its expiration deadline atomically."""
        if page.get("popular") is not True:
            raise ValueError("Only popular site pages may be cached")
        if type(ttl) is not int or ttl <= 0:
            raise ValueError("TTL must be a positive integer number of seconds")
        if temporary_index_ttl is not None:
            if type(temporary_index_ttl) is not int or temporary_index_ttl <= ttl:
                raise ValueError("Temporary index TTL must exceed the page TTL")
        self.prune_expired()
        site_id = page["site_id"]
        expires_at = self.now_ms() + ttl * 1000
        with self.r.pipeline(transaction=True) as pipe:
            pipe.set(self.key(site_id), json.dumps(page, ensure_ascii=False),
                     pxat=expires_at)
            pipe.zadd(self.index_key, {site_id: expires_at})
            # Only isolated comparison namespaces request this safety TTL.
            # The real application's existing index behavior stays unchanged.
            if temporary_index_ttl is not None:
                pipe.expire(self.index_key, temporary_index_ttl)
            pipe.execute()

    def get_page(self, site_id, ttl=DEFAULT_TTL):
        """Read Redis first; fetch MongoDB only when the page is not cached."""
        raw = self.r.get(self.key(site_id))
        if raw is not None:
            return json.loads(raw), "CACHE HIT"

        self.mongo_reads += 1
        page = self.sites.find_one({"site_id": site_id}, {"_id": 0})
        if page is None:
            return None, "NOT FOUND"
        if page.get("popular") is True:
            self.store(page, ttl)
            return page, "CACHE MISS"
        return page, "MONGO ONLY"

    def invalidate(self, site_id):
        """Remove only this site's cached page and its index entry."""
        with self.r.pipeline(transaction=True) as pipe:
            pipe.delete(self.key(site_id))
            pipe.zrem(self.index_key, site_id)
            pipe.execute()

    def expiring_pages(self, within_seconds, now_ms=None, *, read_only=False):
        """Complex query: range lookup on ZSET, then fetch matching pages."""
        if within_seconds <= 0:
            raise ValueError("Expiration window must be positive")
        now_ms = self.now_ms() if now_ms is None else now_ms
        # Comparison mode never changes the application's ZSET, even if stale
        # entries exist. Normal application calls keep the existing pruning behavior.
        if not read_only:
            self.prune_expired(now_ms)
        deadline = now_ms + within_seconds * 1000
        candidates = self.r.zrangebyscore(
            self.index_key, f"({now_ms}", deadline, withscores=True
        )
        if not candidates:
            return [], 0
        # Batch access to the candidate JSON values and deadlines.
        with self.r.pipeline(transaction=False) as pipe:
            for sid, _ in candidates:
                pipe.get(self.key(sid))
                pipe.execute_command("PEXPIRETIME", self.key(sid))
            values = pipe.execute()
        rows = []
        for i, (sid, score) in enumerate(candidates):
            raw, actual_expiry = values[2*i:2*i+2]
            if raw is None or actual_expiry < 0:
                # E.g. a key expired or was evicted before the fetch.
                if not read_only:
                    self.r.zrem(self.index_key, sid)
                continue
            if actual_expiry != int(score):
                raise RuntimeError(f"Expiration index mismatch for {sid}")
            page = json.loads(raw)
            assert page["popular"] is True and page["site_id"] == sid
            if now_ms < actual_expiry <= deadline:
                rows.append((sid, page["name"], actual_expiry))
        return sorted(rows, key=lambda row: (row[2], row[0])), len(candidates)

    def scan_reference(self, within_seconds, now_ms):
        """Unindexed baseline: inspect all page keys in this namespace."""
        keys = sorted(set(self.r.scan_iter(match=f"{self.prefix}:page:*")))
        deadline = now_ms + within_seconds * 1000
        rows = []
        for key in keys:
            raw = self.r.get(key)
            expires_at = self.r.execute_command("PEXPIRETIME", key)
            if raw is not None and now_ms < expires_at <= deadline:
                page = json.loads(raw)
                assert page["popular"] is True
                rows.append((page["site_id"], page["name"], expires_at))
        return sorted(rows, key=lambda row: (row[2], row[0])), len(keys)


def validate_cache(cache, popular_ids, nonpopular_id):
    r = cache.r
    sid = popular_ids[0]

    print("\n--- CACHE-ASIDE: MISS AND HIT ---")
    reads_before = cache.mongo_reads
    page, source = cache.get_page(sid)
    assert source == "CACHE MISS" and page["popular"] is True
    assert 0 < r.pttl(cache.key(sid)) <= DEFAULT_TTL * 1000
    print(f"{sid} | {page['name']}")
    print(f"{source}: PASS | Source: MongoDB")
    hit, source = cache.get_page(sid)
    assert source == "CACHE HIT" and hit == page
    assert cache.mongo_reads - reads_before == 1
    print(f"{source}: PASS | Source: Redis")
    print("MongoDB reads for two requests: 1 - PASS")
    print(f"Default TTL: {DEFAULT_TTL} seconds")

    print("\n--- REDIS CRUD OPERATIONS ---")
    # The page created above is in the unique test namespace.
    assert r.exists(cache.key(sid)) == 1
    print("CREATE: PASS")
    assert json.loads(r.get(cache.key(sid))) == page
    print("READ: PASS")
    changed = dict(page)
    changed["description"] = page["description"] + " [TEMPORARY CACHE TEST]"
    cache.store(changed)
    assert json.loads(r.get(cache.key(sid))) == changed
    print("UPDATE: PASS (temporary cached copy only)")
    cache.invalidate(sid)
    assert r.exists(cache.key(sid)) == 0
    assert r.zscore(cache.index_key, sid) is None
    print("DELETE / CACHE INVALIDATION: PASS")
    restored, source = cache.get_page(sid)
    assert source == "CACHE MISS" and restored == page
    print("Reload from unchanged MongoDB record: PASS")

    print("\n--- POPULAR SITES ONLY ---")
    reads_before = cache.mongo_reads
    for _ in range(2):
        other, source = cache.get_page(nonpopular_id)
        assert source == "MONGO ONLY" and other["popular"] is False
    assert cache.mongo_reads - reads_before == 2
    assert r.exists(cache.key(nonpopular_id)) == 0
    assert r.zscore(cache.index_key, nonpopular_id) is None
    print(f"{nonpopular_id} | {other['name']} | MONGO ONLY")
    print("Non-popular page not cached: PASS")

    print("\n--- TTL AND AUTOMATIC EXPIRATION ---")
    ttl_id = popular_ids[1]
    cache.invalidate(ttl_id)
    original, source = cache.get_page(ttl_id, ttl=2)
    assert source == "CACHE MISS"
    initial_ms = r.pttl(cache.key(ttl_id))
    assert 0 < initial_ms <= 2000
    print(f"{ttl_id} | {original['name']} | Test TTL: 2 seconds")
    print(f"Initial remaining TTL: {initial_ms} ms")
    timeout = time.monotonic() + 10
    while r.exists(cache.key(ttl_id)) and time.monotonic() < timeout:
        time.sleep(0.1)
    assert r.pttl(cache.key(ttl_id)) == -2
    print("Automatic expiration: PASS | PTTL = -2 (key absent)")
    cache.prune_expired()
    assert r.zscore(cache.index_key, ttl_id) is None
    print("Expired index entry removed: PASS")
    reads_before = cache.mongo_reads
    reloaded, source = cache.get_page(ttl_id)
    assert reloaded == original and source == "CACHE MISS"
    assert cache.mongo_reads - reads_before == 1
    print("Cache miss and MongoDB reload after expiration: PASS")
    print("TTL TEST: PASS")

    print("\n--- COMPLEX REDIS QUERY / SECONDARY INDEX ---")
    # Fill actual popular pages on demand within the isolated demo namespace.
    # Distinct TTLs create a reproducible expiration range query.
    for i, popular_id in enumerate(popular_ids):
        cache.invalidate(popular_id)
        ttl = (60, 120)[i] if i < 2 else DEFAULT_TTL
        _, source = cache.get_page(popular_id, ttl=ttl)
        assert source == "CACHE MISS"
    snapshot = cache.now_ms()
    rows, candidates = cache.expiring_pages(180, snapshot)
    reference, scanned = cache.scan_reference(180, snapshot)
    assert rows == reference
    assert len(rows) == 2
    assert [row[0] for row in rows] == popular_ids[:2]
    assert scanned == len(popular_ids)
    assert candidates == len(rows) < scanned
    print("Popular cached pages expiring within the next 180 seconds:")
    for site_id, name, deadline in rows:
        remaining = (deadline - snapshot) / 1000
        print(f"{site_id} | {name} | remaining TTL: {remaining:.1f} s")
    print("Complex query versus scan reference: PASS")
    print("Index: expiration deadline sorted set (ZSET)")
    print(f"Without index - page keys examined: {scanned}")
    print(f"With index - candidate pages fetched: {candidates}")
    print(f"Matching pages: {len(rows)}")
    print("INDEXING: PASS")
    print("COMPLEX QUERY: PASS")


def main():
    # Imports here keep the cache class reusable without connecting on import.
    import redis
    from dotenv import load_dotenv
    from pymongo import MongoClient

    load_dotenv(ROOT / ".env")
    print("=== REDIS IMPLEMENTATION ===")

    with redis.Redis(host="localhost", port=6379, db=0,
                     decode_responses=True, socket_connect_timeout=5,
                     socket_timeout=5) as client:
        assert client.ping()
        server = client.info("server")
        persistence = client.info("persistence")
        print(f"Redis version: {server['redis_version']}")
        print("Connection: localhost:6379 - PASS")
        assert int(persistence["aof_enabled"]) == 1, "AOF is not enabled"
        print("AOF persistence enabled: PASS")

        # MongoDB is read only in this script. No Neo4j connection is required.
        with MongoClient(host="localhost", port=27017,
                         username=os.getenv("MONGO_USER"),
                         password=os.getenv("MONGO_PASSWORD"),
                         authSource="admin",
                         serverSelectionTimeoutMS=5000) as mongo:
            sites = mongo["heritage_tourism"]["sites"]
            popular_ids = sorted(
                d["site_id"] for d in sites.find({"popular": True}, {"site_id": 1, "_id": 0})
            )
            nonpopular = sites.find_one({"popular": False}, {"site_id": 1, "_id": 0})
            assert len(popular_ids) >= 3 and nonpopular is not None, (
                "Expected at least 3 popular sites and one non-popular site"
            )
            print(f"Popular MongoDB source pages: {len(popular_ids)}")
            print("MongoDB access: read-only")
            prefix = f"heritage:redis-test:{uuid4().hex}"
            cache = SitePageCache(client, sites, prefix)
            print("Test namespace: isolated per run")

            try:
                validate_cache(cache, popular_ids, nonpopular["site_id"])
            finally:
                # Delete only keys in this run's unique namespace.
                # Never use FLUSHDB, FLUSHALL or remove existing application keys.
                keys = list(client.scan_iter(match=f"{prefix}:*"))
                if keys:
                    client.delete(*keys)
                assert not list(client.scan_iter(match=f"{prefix}:*"))
                print("\nTemporary test keys removed: PASS")

    print("\nALL REDIS TESTS: PASS")


if __name__ == "__main__":
    main()
