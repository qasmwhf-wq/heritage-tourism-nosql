"""Interactive command-line prototype for the Heritage Tourism Platform."""
import argparse
import re
import sys
from uuid import uuid4

from integration import (
    DEMO_SITE_ID, IntegrationError, open_service,
    create_fixture, clean_test_fixture,
)
from setup_redis import DEFAULT_TTL, SitePageCache
from recommendations import show_recommendations


MENU = """
==========================================================
        HERITAGE TOURISM PLATFORM | NoSQL CLI
==========================================================
  1. Search heritage sites (city / category)
  2. Site overview + synthetic reviews (all three databases)
  3. Nearby heritage sites (Neo4j)
  4. Guides covering nearby sites (Neo4j)
  5. Top 5 sites by synthetic rating (MongoDB)
  6. View visitor tour bookings (MongoDB)
  7. Cached pages by remaining TTL (Redis)
  8. Safe cross-database update demonstration
  9. Compare query execution with and without indexes
 10. Recommended heritage sites based on similar visitors (BONUS)
  0. Exit
==========================================================
"""

# Use the same aggregation semantics as the verified MongoDB implementation.
TOP_FIVE_PIPELINE = [
    {"$group": {"_id": "$site_id", "average_rating": {"$avg": "$rating"},
                "review_count": {"$sum": 1}}},
    {"$match": {"review_count": {"$gte": 3}}},
    {"$lookup": {"from": "sites", "localField": "_id",
                 "foreignField": "site_id", "as": "site"}},
    {"$unwind": "$site"},
    {"$sort": {"average_rating": -1, "review_count": -1, "_id": 1}},
    {"$limit": 5},
    {"$project": {"_id": 0, "site_id": "$_id", "name": "$site.name",
                  "city": "$site.city", "average_rating": {"$round": ["$average_rating", 2]},
                  "review_count": 1}},
]


def heading(text):
    print(f"\n--- {text} ---")


def read_identifier(prompt, pattern):
    value = input(prompt).strip().upper()
    if not re.fullmatch(pattern, value):
        raise ValueError("Invalid identifier format. Use S001 or V001, as appropriate.")
    return value


def canonical_filter(value, options, field):
    if not value.strip():
        return None
    for item in options:
        if item.casefold() == value.strip().casefold():
            return item
    raise ValueError(f"Unknown {field}. Choose one of the displayed values.")


def search_sites(service, city=None, category=None):
    """MongoDB exact-match filters, using the existing compound index if applicable."""
    query = {}
    if city:
        query["city"] = city
    if category:
        query["category"] = category
    rows = list(service.sites.find(
        query, {"_id": 0, "site_id": 1, "name": 1, "city": 1,
                "category": 1, "popular": 1}
    ).sort("site_id", 1))
    heading("MONGODB | HERITAGE SITE SEARCH")
    print(f"City: {city or 'All'} | Category: {category or 'All'}")
    print(f"Matching sites: {len(rows)}")
    for row in rows:
        marker = " | Popular (demo flag)" if row["popular"] else ""
        print(f"{row['site_id']} | {row['name']} | {row['city']} | {row['category']}{marker}")
    if not rows:
        print("No matching sites.")
    return rows


def print_nearby(rows):
    heading("NEO4J | NEARBY HERITAGE SITES")
    print("Calculated geographic distances (km); not road distances.")
    if not rows:
        print("No heritage sites within the configured proximity radius.")
    for row in rows:
        print(f"{row['site_id']} | {row['name']} | {row['distance_km']:.3f} km")
    print(f"Nearby sites: {len(rows)}")


def print_guides(rows):
    heading("NEO4J | GUIDES COVERING NEARBY SITES")
    print("Synthetic guide coverage; not live guide availability.")
    if not rows:
        print("No guides covering nearby sites.")
    for row in rows:
        print(f"{row['guide_id']} | {row['guide_name']} | "
              f"{row['covered_sites']} site(s) | {', '.join(sorted(row['site_ids']))}")
    print(f"Matching guides: {len(rows)}")


def print_reviews(service, sid):
    heading("MONGODB | SYNTHETIC DEMO REVIEWS")
    reviews = list(service.db["reviews"].find(
        {"site_id": sid}, {"_id": 0, "review_id": 1, "visitor_id": 1,
                           "rating": 1, "comment": 1, "data_origin": 1}
    ).sort("review_id", 1))
    if not reviews:
        print("No reviews for this site.")
        return reviews
    avg = sum(row["rating"] for row in reviews) / len(reviews)
    print(f"Demo rating: {avg:.2f}/5 | Synthetic reviews: {len(reviews)}")
    print("Example reviews (up to 3; generated test data, not real visitor opinions):")
    for row in reviews[:3]:
        print(f"  {row['visitor_id']} | {row['rating']}/5 stars")
        print(f"  {row['comment']}")
    return reviews


def show_overview(service, sid):
    result = service.get_site_overview(sid)
    heading("INTEGRATED SITE OVERVIEW | MONGODB + NEO4J + REDIS")
    if result is None:
        print(f"Site {sid} not found.")
        return None
    page = result["page"]
    print(f"{page['site_id']} | {page['name']}")
    print(f"City group: {page['city']} | Category: {page['category']}")
    print(f"Locality: {page.get('locality', page['city'])}")
    print(f"Description: {page['description']}")
    if "latitude" in page and "longitude" in page:
        print(f"Coordinates: {page['latitude']:.6f}, {page['longitude']:.6f}")
        print(f"Coordinate source: {page.get('coordinate_source', 'Not specified')}")
    print(f"Popular (demo flag): {'Yes' if page['popular'] else 'No'}")
    print(f"Site page source: {result['source']}")
    if result["source"] in ("CACHE MISS", "CACHE HIT"):
        ttl = service.cache.r.pttl(service.cache.key(sid))
        print(f"Cache TTL remaining: {max(0, ttl) / 1000:.1f} seconds")
    else:
        print("No Redis page stored; non-popular sites use MongoDB directly.")
    print("Shared site properties match Neo4j.")
    print_nearby(result["nearby"])
    print_guides(result["guides"])
    print_reviews(service, sid)
    return result


def graph_site_exists(service, sid):
    return bool(service.graph_rows("""
        MATCH (s:HeritageSite {site_id:$sid})
        RETURN s.site_id AS site_id
    """, sid=sid))


def show_nearby(service, sid):
    if not graph_site_exists(service, sid):
        print(f"Site {sid} not found in Neo4j.")
        return []
    rows = service.graph_rows("""
        MATCH (s:HeritageSite {site_id:$sid})-[r:NEARBY]-(n:HeritageSite)
        RETURN n.site_id AS site_id, n.name AS name, r.distance_km AS distance_km
        ORDER BY distance_km, site_id
    """, sid=sid)
    print_nearby(rows)
    return rows


def show_guides(service, sid):
    if not graph_site_exists(service, sid):
        print(f"Site {sid} not found in Neo4j.")
        return []
    rows = service.graph_rows("""
        MATCH (s:HeritageSite {site_id:$sid})-[:NEARBY]-(n:HeritageSite)
              <-[:COVERS]-(g:TourGuide)
        WITH DISTINCT g, n
        ORDER BY n.site_id
        RETURN g.guide_id AS guide_id, g.name AS guide_name,
               count(n) AS covered_sites, collect(n.site_id) AS site_ids
        ORDER BY covered_sites DESC, guide_id ASC
    """, sid=sid)
    print_guides(rows)
    return rows


def show_top_five(service):
    heading("MONGODB | TOP 5 SITES BY SYNTHETIC DEMO RATING")
    print("Eligible sites: at least 3 synthetic reviews; not actual public ratings.")
    rows = list(service.db["reviews"].aggregate(TOP_FIVE_PIPELINE))
    for number, row in enumerate(rows, 1):
        print(f"{number}. {row['site_id']} | {row['name']} | "
              f"{row['average_rating']:.2f}/5 | {row['review_count']} reviews")
    if not rows:
        print("No eligible sites.")
    return rows


def show_bookings(service, visitor_id):
    heading("MONGODB | VISITOR TOUR BOOKINGS")
    visitor = service.db["visitors"].find_one({"visitor_id": visitor_id}, {"_id": 0})
    if visitor is None:
        print(f"Visitor {visitor_id} not found.")
        return []
    print(f"Visitor: {visitor['visitor_id']} | {visitor['name']} | Synthetic visitor")
    rows = list(service.db["bookings"].find(
        {"visitor_id": visitor_id}, {"_id": 0}
    ).sort([("tour_date", 1), ("booking_id", 1)]))
    site_ids = sorted({row["site_id"] for row in rows})
    guide_ids = sorted({row["guide_id"] for row in rows})
    sites = {
        row["site_id"]: row["name"] for row in service.sites.find(
            {"site_id": {"$in": site_ids}}, {"_id": 0, "site_id": 1, "name": 1})
    }
    guides = {
        row["guide_id"]: row["name"] for row in service.db["guides"].find(
            {"guide_id": {"$in": guide_ids}}, {"_id": 0, "guide_id": 1, "name": 1})
    }
    for row in rows:
        print(f"{row['booking_id']} | {row['tour_date']} | {row['status'].upper()}")
        print(f"  Site: {sites.get(row['site_id'], row['site_id'])} | "
              f"Guide: {guides.get(row['guide_id'], row['guide_id'])}")
    print(f"Demo tour bookings: {len(rows)}")
    return rows


def show_cache(service, within_seconds=DEFAULT_TTL):
    if not 1 <= within_seconds <= 3600:
        raise ValueError("Expiration window must be between 1 and 3600 seconds.")
    now = service.cache.now_ms()
    rows, candidates = service.cache.expiring_pages(within_seconds, now)
    heading("REDIS | EXPIRING POPULAR SITE PAGES")
    print(f"Expiration window: {within_seconds} seconds")
    print("Secondary index: expiration deadline (Sorted Set)")
    for sid, name, deadline in rows:
        print(f"{sid} | {name} | remaining TTL: {(deadline-now)/1000:.1f} s")
    if not rows:
        print("No active cached pages within the selected window. View a popular site first.")
    print(f"Index candidates fetched: {candidates} | Matching pages: {len(rows)}")
    return rows


def show_recorded_index_evidence(database="all"):
    """Display evidence from the previously successful local setup runs."""
    heading("INDEX COMPARISON | RECORDED LOCAL TEST RESULTS")
    print("Previous verified runs, not new measurements or general benchmarks.")
    if database in ("all", "mongodb"):
        print("\n[MongoDB] setup_mongodb.py")
        print('Query: sites.find({"city": "Nablus", "category": "Historical"})')
        print("Index: city_category_idx (city, category)")
        print("Full collection scan: 50 documents examined")
        print("Compound index: 2 documents examined")
        print("Matching document count: 2 in both plans (previous test)")
        print("Previous test: equal result counts; live mode also compares exact site IDs.")
    if database in ("all", "neo4j"):
        print("\n[Neo4j] setup_neo4j.py")
        print("Query: MATCH (s:HeritageSite) WHERE s.city = 'Nablus' RETURN s.site_id")
        print("Index: heritage_site_city (HeritageSite.city)")
        print("Without index: NodeByLabelScan")
        print("With index: NodeIndexSeek")
        print("Returned site IDs: identical and matched Python reference (previous test)")
        print("A comparable nodes-examined count was not recorded.")
    if database in ("all", "redis"):
        print("\n[Redis] setup_redis.py")
        print("Query: popular cached pages expiring within 180 seconds")
        print("Secondary index: expiration deadline Sorted Set (ZSET)")
        print("Without index: 10 cached page keys examined")
        print("With index: 2 candidate pages fetched")
        print("Matching pages: 2; exact results matched scan reference (previous test)")
    print("\nRecorded comparison complete. No indexes or data changed.")
    print("Counts describe these specific workloads, not elapsed time or scalability.")


INDEX_WINDOW = 180
CONTROLLED_TTLS = (60, 120, 240, 245, 250, 260, 270, 280, 290, 300)
CONTROLLED_INDEX_TTL = 360
MIN_LIVE_PAGES = len(CONTROLLED_TTLS)
COMPARISON_PREFIX = "heritage:index-comparison:"


def plan_operators(plan):
    if not plan:
        return []
    operator = plan.get("operatorType", plan.get("operator_type", ""))
    return [operator] + [
        value for child in plan.get("children", []) for value in plan_operators(child)
    ]


def compare_mongodb_index(service):
    heading("MONGODB | FULL SCAN VS COMPOUND INDEX")
    query = {"city": "Nablus", "category": "Historical"}
    index_name = "city_category_idx"
    scan_hint = [("$natural", 1)]
    before = service.sites.find(query).hint(scan_hint).explain()["executionStats"]
    after = service.sites.find(query).hint(index_name).explain()["executionStats"]
    before_ids = sorted(row["site_id"] for row in service.sites.find(query).hint(scan_hint))
    after_ids = sorted(row["site_id"] for row in service.sites.find(query).hint(index_name))
    if before_ids != after_ids or before["nReturned"] != after["nReturned"]:
        raise IntegrationError("MongoDB scan and indexed results differ")
    print(f"Query: {query}")
    print(f"Index: {index_name}")
    print(f"Without index - documents examined: {before['totalDocsExamined']}")
    print(f"With index - documents examined: {after['totalDocsExamined']}")
    print(f"Identical site IDs: {', '.join(after_ids)}")
    print("MongoDB result equivalence: PASS")


def compare_neo4j_index(service):
    heading("NEO4J | LABEL SCAN VS INDEX SEEK")

    def profile_query(hint):
        query = (
            "PROFILE MATCH (s:HeritageSite) " + hint +
            " WHERE s.city = $city RETURN s.site_id AS site_id ORDER BY site_id"
        )
        records, summary, _ = service.graph.execute_query(
            query, parameters_={"city": "Nablus"}, database_="neo4j"
        )
        return [row.data()["site_id"] for row in records], plan_operators(summary.profile)

    scan_ids, scan_ops = profile_query("USING SCAN s:HeritageSite")
    index_ids, index_ops = profile_query("USING INDEX s:HeritageSite(city)")
    if scan_ids != index_ids:
        raise IntegrationError("Neo4j scan and indexed results differ")
    if not any("LabelScan" in op for op in scan_ops):
        raise IntegrationError("Neo4j did not report the expected label scan")
    if not any("IndexSeek" in op for op in index_ops):
        raise IntegrationError("Neo4j did not report the expected index seek")
    print("Query: HeritageSite by city = 'Nablus'")
    print("Index: heritage_site_city")
    print("Scan plan: " + " -> ".join(scan_ops))
    print("Index plan: " + " -> ".join(index_ops))
    print(f"Identical site IDs ({len(index_ids)}): {', '.join(index_ids)}")
    print("Comparing plan operators, not an unmeasured nodes-examined count.")
    print("Neo4j result equivalence: PASS")


class VolatileCacheError(IntegrationError):
    """The cache changed during repeated comparisons; no stable result claimed."""


def compare_cache_snapshot(cache, window=INDEX_WINDOW, attempts=3):
    """Use the existing scan and ZSET query, at one Redis-clock time per attempt.

    Recheck the reference after the indexed read to detect expiry/changes
    between commands. This is a bounded stability check, not an atomic snapshot
    or a timing benchmark. The application namespace is read-only here.
    """
    for attempt in range(1, attempts + 1):
        snapshot = cache.now_ms()
        reference, examined = cache.scan_reference(window, snapshot)
        index_error = None
        try:
            indexed, candidates = cache.expiring_pages(window, snapshot, read_only=True)
        except RuntimeError as exc:
            index_error = exc
            indexed, candidates = [], 0

        verified_reference, verified_count = cache.scan_reference(window, snapshot)
        if reference != verified_reference or examined != verified_count:
            print(f"Cache changed or expired during comparison; retry {attempt}/{attempts}.")
            continue

        if index_error is not None:
            raise IntegrationError(f"Stable cache index inconsistency: {index_error}") from index_error
        ref_ids = [row[0] for row in reference]
        idx_ids = [row[0] for row in indexed]
        if ref_ids != idx_ids or reference != indexed:
            # Do not hide a stable index correctness failure behind a new fixture.
            raise IntegrationError(
                "Stable Redis scan and ZSET results differ. "
                f"Scan IDs: {ref_ids}; ZSET IDs: {idx_ids}"
            )
        if len(ref_ids) != len(set(ref_ids)):
            raise IntegrationError("Duplicate matching site IDs")
        return {"examined": examined, "candidates": candidates,
                "rows": indexed, "reference_ids": ref_ids, "indexed_ids": idx_ids,
                "attempt": attempt}
    raise VolatileCacheError("Application cache changed during all comparison attempts.")


def print_redis_measurement(metrics, mode):
    print(f"Data mode: {mode}")
    print(f"Query: popular cached pages expiring within {INDEX_WINDOW} seconds")
    print("Index: expiration deadline Sorted Set (ZSET)")
    print(f"Without index - page keys examined: {metrics['examined']}")
    print(f"With index - candidate pages fetched: {metrics['candidates']}")
    print(f"Matching pages: {len(metrics['rows'])}")
    print("Scan result IDs: " + (", ".join(metrics["reference_ids"]) or "(none)"))
    print("ZSET result IDs: " + (", ".join(metrics["indexed_ids"]) or "(none)"))
    print("Redis exact result equivalence: PASS")
    print("Counts are for each comparison path, not execution time or a general benchmark.")


def source_popular_pages(sites):
    """Read ten unique existing popular sites from the authoritative collection."""
    pages = list(sites.find({"popular": True}, {"_id": 0})
                 .sort("site_id", 1).limit(MIN_LIVE_PAGES))
    if len(pages) != MIN_LIVE_PAGES or len({p["site_id"] for p in pages}) != MIN_LIVE_PAGES:
        raise IntegrationError(
            f"Need {MIN_LIVE_PAGES} unique existing popular MongoDB sites; "
            f"found {len(pages)}. No fixture was written."
        )
    if not all(p.get("popular") is True for p in pages):
        raise IntegrationError("Source includes a non-popular page")
    return pages


def run_controlled_redis_comparison(app_cache):
    """Isolated, deterministic TTL workload; only keys owned by this run are deleted."""
    pages = source_popular_pages(app_cache.sites)
    prefix = COMPARISON_PREFIX + uuid4().hex
    cache = SitePageCache(app_cache.r, app_cache.sites, prefix)
    owned_keys = [cache.key(page["site_id"]) for page in pages] + [cache.index_key]
    # No writes or cleanup if an unexpected namespace collision is found.
    if list(cache.r.scan_iter(match=f"{prefix}:*")):
        raise IntegrationError("Temporary namespace collision; nothing changed")
    print("Application cache is not used for this measurement.")
    print("Creating an isolated CONTROLLED TEST FIXTURE from MongoDB (read-only).")
    print("10 popular pages | TTLs: " + ", ".join(map(str, CONTROLLED_TTLS)) + " seconds")
    print(f"Temporary namespace: {prefix}")

    try:
        for page, ttl in zip(pages, CONTROLLED_TTLS):
            cache.store(page, ttl=ttl, temporary_index_ttl=CONTROLLED_INDEX_TTL)
        metrics = compare_cache_snapshot(cache)
        expected_ids = [page["site_id"] for page in pages[:2]]
        if (metrics["examined"] != MIN_LIVE_PAGES or metrics["candidates"] != 2
                or metrics["reference_ids"] != expected_ids
                or metrics["indexed_ids"] != expected_ids):
            raise IntegrationError(
                "Controlled fixture did not produce exactly 10 scanned pages "
                "and the two expected matching site IDs. No PASS claimed."
            )
        print_redis_measurement(metrics, "CONTROLLED TEMPORARY FIXTURE (not production cache)")
        print("Controlled Redis comparison: PASS")
        return {"mode": "controlled", "namespace": prefix, **metrics}
    finally:
        # These exact page keys and index belong only to the UUID namespace of
        # this invocation. No broad deletion or FLUSH command.
        try:
            cache.r.delete(*owned_keys)
            if list(cache.r.scan_iter(match=f"{prefix}:*")):
                raise IntegrationError("Temporary keys still present")
        except Exception as exc:
            raise IntegrationError(
                f"Temporary fixture cleanup could not be verified: {prefix}. "
                "Safety TTLs remain enabled; no final PASS claimed."
            ) from exc
        print("Temporary Redis comparison keys removed: PASS")


def compare_redis_index(service):
    heading("REDIS | SCAN VS SORTED SET RANGE QUERY")
    cache = service.cache
    print(f"Inspecting current application cache: {cache.prefix}")
    try:
        metrics = compare_cache_snapshot(cache)
    except VolatileCacheError as exc:
        print(f"{exc} Switching to an isolated controlled fixture.")
        return run_controlled_redis_comparison(cache)

    matched = len(metrics["rows"])
    print(f"Current cache: {metrics['examined']} page keys examined; {matched} matching.")
    if (metrics["examined"] >= MIN_LIVE_PAGES and 0 < matched < metrics["examined"]
            and metrics["candidates"] < metrics["examined"]):
        print_redis_measurement(metrics, "CURRENT APPLICATION CACHE")
        print("Live application-cache comparison: PASS")
        return {"mode": "application", **metrics}

    print("Current cache is empty or insufficient for a meaningful comparison.")
    print(f"Need at least {MIN_LIVE_PAGES} pages, with matches inside and outside the window.")
    print("No application page or index will be modified; starting temporary fixture.")
    return run_controlled_redis_comparison(cache)


def compare_indexes_live(service, database="all"):
    heading("INDEX COMPARISON | NEW LIVE MEASUREMENTS")
    print("MongoDB/Neo4j: existing indexes only. Redis: read-only application cache,")
    print("with an isolated temporary fixture when necessary. No DROP/CREATE INDEX.")
    if database in ("all", "mongodb"):
        compare_mongodb_index(service)
    if database in ("all", "neo4j"):
        compare_neo4j_index(service)
    if database in ("all", "redis"):
        compare_redis_index(service)
    print("\nLIVE INDEX COMPARISON: COMPLETED (same results; original data preserved)")


def index_comparison_menu(service):
    print("\n--- INDEX COMPARISON ---")
    print("1. Recorded Results (previous documented evidence)")
    print("2. Live Comparison (fresh measurements)")
    print("0. Back")
    mode = input("Choose comparison mode: ").strip()
    if mode == "0":
        return
    if mode not in ("1", "2"):
        print("Invalid comparison mode.")
        return
    print("\n1. All databases\n2. MongoDB\n3. Neo4j\n4. Redis\n0. Back")
    selected = input("Choose database: ").strip()
    if selected == "0":
        return
    database = {"1": "all", "2": "mongodb", "3": "neo4j", "4": "redis"}.get(selected)
    if database is None:
        print("Invalid database choice.")
        return
    if mode == "1":
        show_recorded_index_evidence(database)
    else:
        compare_indexes_live(service, database)


def safe_update_demo():
    """Actual cross-DB update via existing service, on a uniquely scoped fixture."""
    heading("SAFE CROSS-DATABASE UPDATE DEMONSTRATION")
    print("Writes only a temporary fixture; original site records are not changed.")
    if input("Type YES to create, update and remove the temporary fixture: ").strip().upper() != "YES":
        print("Cancelled. No changes made.")
        return
    token = uuid4().hex
    with open_service(f"heritage:cli-demo:{token}") as demo:
        try:
            source = demo.sites.find_one({"site_id": DEMO_SITE_ID}, {"_id": 0})
            if source is None:
                raise IntegrationError("Reference site not found")
            fixture = create_fixture(demo, token, source["city"], source["category"])
            sid = fixture["site_id"]
            _, state = demo.cache.get_page(sid)
            if state != "CACHE MISS" or demo.cache.get_page(sid)[1] != "CACHE HIT":
                raise IntegrationError("Temporary page was not cached")
            print("Temporary page cached with original name.")
            new_name = "Updated CLI Demonstration Site"
            demo.update_site_name(sid, new_name)
            page, state = demo.cache.get_page(sid)
            if (state != "CACHE MISS" or page["name"] != new_name
                    or demo.graph_name(sid) != new_name
                    or demo.cache.get_page(sid)[1] != "CACHE HIT"):
                raise IntegrationError("Updated page was not reloaded consistently")
            print(f"Updated temporary name: {page['name']}")
            print("Next request: CACHE MISS -> updated MongoDB page")
            print("Following request: CACHE HIT -> refreshed Redis page")
        finally:
            clean_test_fixture(demo, token)
    print("SAFE WRITE DEMONSTRATION: PASS")


def interactive_menu(service):
    while True:
        print(MENU)
        choice = input("Choose an option: ").strip()
        if choice == "0":
            print("Thank you. Heritage Tourism CLI closed.")
            return
        try:
            if choice == "1":
                cities = sorted(service.sites.distinct("city"))
                categories = sorted(service.sites.distinct("category"))
                print("Cities: " + ", ".join(cities))
                print("Categories: " + ", ".join(categories))
                city = canonical_filter(input("City (blank = all): "), cities, "city")
                category = canonical_filter(input("Category (blank = all): "), categories, "category")
                search_sites(service, city, category)
            elif choice == "2":
                show_overview(service, read_identifier("Site ID (e.g. S004): ", r"S[0-9]{3}"))
            elif choice == "3":
                show_nearby(service, read_identifier("Site ID: ", r"S[0-9]{3}"))
            elif choice == "4":
                show_guides(service, read_identifier("Site ID: ", r"S[0-9]{3}"))
            elif choice == "5":
                show_top_five(service)
            elif choice == "6":
                show_bookings(service, read_identifier("Visitor ID (e.g. V029): ", r"V[0-9]{3}"))
            elif choice == "7":
                raw = input(f"Seconds until expiration (Enter = {DEFAULT_TTL}): ").strip()
                show_cache(service, int(raw) if raw else DEFAULT_TTL)
            elif choice == "8":
                safe_update_demo()
            elif choice == "9":
                index_comparison_menu(service)
            elif choice == "10":
                show_recommendations(service, read_identifier("Visitor ID (e.g. V001): ", r"V[0-9]{3}"))
            else:
                print("Invalid option. Select a number from 0 to 10.")
        except (ValueError, IntegrationError) as exc:
            print(f"Operation not completed: {exc}")
        except Exception as exc:
            # Do not print connection strings, credentials, or raw driver details.
            print(f"Operation not completed ({type(exc).__name__}). "
                  "Check Docker services and local .env configuration.")
        input("\nPress Enter to return to the menu...")


def run_demo(service):
    """Read-only primary records; cache-aside may create expiring Redis pages."""
    print("=== CLI LIVE DEMO | Database-backed, no dataset rebuild ===")
    search_sites(service, "Nablus", "Historical")
    first = show_overview(service, DEMO_SITE_ID)
    if first is None:
        raise IntegrationError(f"Demo site {DEMO_SITE_ID} not found")
    second = service.get_site_overview(DEMO_SITE_ID)
    if second is None or second["source"] != "CACHE HIT":
        raise IntegrationError("The second popular-site request did not hit Redis")
    print(f"\nSecond request for {DEMO_SITE_ID}: {second['source']}")
    show_top_five(service)
    show_bookings(service, "V029")
    show_cache(service)
    show_recorded_index_evidence()
    print("\nCLI LIVE DEMO: COMPLETED")


def main():
    parser = argparse.ArgumentParser(description="Heritage Tourism Platform CLI")
    parser.add_argument("--demo", action="store_true",
                        help="show a short live, read-only demonstration of primary records")
    args = parser.parse_args()
    try:
        with open_service() as service:
            if args.demo:
                run_demo(service)
            else:
                interactive_menu(service)
    except (KeyboardInterrupt, EOFError):
        print("\nCLI closed.")
    except (IntegrationError, ValueError) as exc:
        print(f"CLI operation failed: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"CLI operation failed ({type(exc).__name__}). "
              "Check Docker services, installed packages and local .env configuration.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
