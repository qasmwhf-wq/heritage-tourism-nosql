"""Focused acceptance checks for option 9, using isolated Redis namespaces.

Run against the existing local databases. MongoDB is read-only; Neo4j is not
modified or re-tested. Writes are confined to UUID-specific test keys.
"""
import time
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import cli
from integration import IntegrationError, open_service
from setup_redis import SitePageCache


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def namespace_empty(client, prefix):
    return not list(client.scan_iter(match=f"{prefix}:*"))


def wait_for_expiry(client, key, timeout=10):
    stop = time.monotonic() + timeout
    while client.exists(key) and time.monotonic() < stop:
        time.sleep(0.05)
    require(not client.exists(key), f"Key did not expire: {key}")


def run_acceptance(service, token):
    cache = service.cache
    client = cache.r
    pages = cli.source_popular_pages(cache.sites)
    ids = [page["site_id"] for page in pages]
    owned = [cache.key(sid) for sid in ids] + [cache.index_key]
    sentinel = f"heritage:option9-sentinel:{token}"
    sentinel_value = "unrelated protected test key"
    require(namespace_empty(client, cache.prefix), "Acceptance namespace collision")
    require(not client.exists(sentinel), "Sentinel key collision")

    # This separate temporary sentinel detects accidental broad deletion.
    original_sentinel_deadline = None

    def protected():
        require(client.get(sentinel) == sentinel_value, "Unrelated sentinel modified")
        require(client.execute_command("PEXPIRETIME", sentinel)
                == original_sentinel_deadline, "Unrelated sentinel TTL changed")

    def clear_owned():
        client.delete(*owned)
        require(namespace_empty(client, cache.prefix), "Owned namespace cleanup failed")

    def require_controlled(result):
        require(result["mode"] == "controlled", "Expected isolated controlled mode")
        require(result["examined"] == 10 and result["candidates"] == 2,
                "Expected 10 scanned pages and 2 candidates")
        require(result["reference_ids"] == result["indexed_ids"] == ids[:2],
                "Expected identical matching site IDs")
        require(namespace_empty(client, result["namespace"]), "Fixture keys remain")

    try:
        client.set(sentinel, sentinel_value, ex=120)
        original_sentinel_deadline = client.execute_command("PEXPIRETIME", sentinel)
        print("=== OPTION 9 ACCEPTANCE | REAL REDIS, READ-ONLY MONGODB ===")
        print("All application-cache scenarios below use a separate test namespace.")

        # 1. Empty namespace and repeated independent runs.
        first = cli.compare_redis_index(service)
        require_controlled(first)
        protected()
        require(namespace_empty(client, cache.prefix), "Empty app cache was populated")
        print("EMPTY CACHE FALLBACK: PASS")
        second = cli.compare_redis_index(service)
        require_controlled(second)
        require(first["namespace"] != second["namespace"], "Reused temporary namespace")
        protected()
        print("REPEATED RUN AND FIXTURE CLEANUP: PASS")

        # 2. Suitable populated application-cache scenario.
        for page, ttl in zip(pages, cli.CONTROLLED_TTLS):
            cache.store(page, ttl=ttl, temporary_index_ttl=cli.CONTROLLED_INDEX_TTL)
        before = [(client.get(cache.key(sid)),
                   client.execute_command("PEXPIRETIME", cache.key(sid)),
                   client.zscore(cache.index_key, sid)) for sid in ids]
        result = cli.compare_redis_index(service)
        require(result["mode"] == "application", "Expected current-cache path")
        require(result["reference_ids"] == result["indexed_ids"] == ids[:2],
                "Populated-cache result mismatch")
        after = [(client.get(cache.key(sid)),
                  client.execute_command("PEXPIRETIME", cache.key(sid)),
                  client.zscore(cache.index_key, sid)) for sid in ids]
        require(before == after, "Application page, absolute TTL or ZSET score changed")
        protected()
        print("POPULATED CACHE AND UNCHANGED APPLICATION KEYS: PASS")
        clear_owned()

        # 3. Expired before selection: stale ZSET member must not become a result.
        cache.store(pages[0], ttl=1, temporary_index_ttl=cli.CONTROLLED_INDEX_TTL)
        wait_for_expiry(client, cache.key(ids[0]))
        stale_score = client.zscore(cache.index_key, ids[0])
        require(stale_score is not None, "Expected a stale score in the test index")
        metrics = cli.compare_cache_snapshot(cache)
        require(not metrics["rows"], "Expired page was returned")
        require(client.zscore(cache.index_key, ids[0]) == stale_score,
                "Read-only comparison modified existing index")
        result = cli.compare_redis_index(service)
        require_controlled(result)
        require(client.zscore(cache.index_key, ids[0]) == stale_score,
                "Fallback modified the application index")
        protected()
        print("EXPIRATION BEFORE QUERY / STALE ZSET SCORE: PASS")
        clear_owned()

        # 4. Deterministically let actual Redis TTL expire between the two reads.
        cache.store(pages[0], ttl=3, temporary_index_ttl=cli.CONTROLLED_INDEX_TTL)
        original_scan = cache.scan_reference
        first_scan = True

        def expire_between_reads(window, now_ms):
            nonlocal first_scan
            rows, count = original_scan(window, now_ms)
            if first_scan:
                first_scan = False
                require([row[0] for row in rows] == [ids[0]],
                        "Expected the page to be present before waiting")
                wait_for_expiry(client, cache.key(ids[0]))
            return rows, count

        with patch.object(cache, "scan_reference", side_effect=expire_between_reads):
            metrics = cli.compare_cache_snapshot(cache)
        require(metrics["attempt"] > 1 and not metrics["rows"],
                "Expected a retry and no expired page in the result")
        protected()
        print("EXPIRATION DURING QUERY / BOUNDED RETRY: PASS")
        clear_owned()

        # 5. An actual stable mismatch must fail rather than silently fall back.
        cache.store(pages[0], ttl=60, temporary_index_ttl=cli.CONTROLLED_INDEX_TTL)
        client.zrem(cache.index_key, ids[0])  # deliberate defect in test namespace only
        try:
            cli.compare_redis_index(service)
        except IntegrationError as exc:
            require("Stable Redis scan and ZSET results differ" in str(exc),
                    f"Wrong failure: {exc}")
        else:
            raise AssertionError("Stable missing-index entry was not detected")
        print("STABLE INDEX MISMATCH DETECTION: PASS")
        clear_owned()

        # 6. Inject an exception after an actual isolated write; finally must clean.
        failure_uuid = uuid4().hex
        failure_prefix = cli.COMPARISON_PREFIX + failure_uuid
        original_store = SitePageCache.store

        def fail_after_write(self, *args, **kwargs):
            original_store(self, *args, **kwargs)
            raise RuntimeError("TEST ONLY: injected exception after Redis store")

        with patch.object(cli, "uuid4", return_value=SimpleNamespace(hex=failure_uuid)), \
                patch.object(SitePageCache, "store", new=fail_after_write):
            try:
                cli.run_controlled_redis_comparison(cache)
            except RuntimeError as exc:
                require(str(exc) == "TEST ONLY: injected exception after Redis store",
                        f"Unexpected error: {exc}")
            else:
                raise AssertionError("Expected injected exception")
        require(namespace_empty(client, failure_prefix), "Exception left fixture keys")
        protected()
        print("EXCEPTION CLEANUP AND UNRELATED KEY PROTECTION: PASS")
    finally:
        # Only exact keys this acceptance invocation created.
        client.delete(*owned, sentinel)
        require(namespace_empty(client, cache.prefix), "Acceptance namespace remains")
        require(not client.exists(sentinel), "Acceptance sentinel remains")
        print("ACCEPTANCE TEST KEYS REMOVED: PASS")

    print("ALL OPTION 9 ACCEPTANCE TESTS: PASS")


def main():
    token = uuid4().hex
    with open_service(f"heritage:option9-acceptance:{token}") as service:
        run_acceptance(service, token)


if __name__ == "__main__":
    main()
