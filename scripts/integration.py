"""Heritage Tourism Platform: application-managed cross-database integration."""
import os
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from setup_redis import SitePageCache
from geo_utils import MAX_NEARBY_KM

ROOT = Path(__file__).resolve().parents[1]
DEMO_SITE_ID = "S004"  # Al-Khadra Mosque; a popular site in the source dataset.


class IntegrationError(RuntimeError):
    """Cross-database write failed; message indicates compensation outcome."""


class HeritageService:
    """Shared application layer for integration tests and the future CLI."""

    def __init__(self, mongo_db, graph_driver, redis_client, prefix="heritage:site"):
        self.db = mongo_db
        self.sites = mongo_db["sites"]
        self.graph = graph_driver
        self.cache = SitePageCache(redis_client, self.sites, prefix)

    def graph_rows(self, query, **params):
        records, _, _ = self.graph.execute_query(
            query, parameters_=params, database_="neo4j"
        )
        return [record.data() for record in records]

    def graph_name(self, sid):
        rows = self.graph_rows("""
            MATCH (s:HeritageSite {site_id:$sid})
            RETURN s.name AS name
        """, sid=sid)
        if len(rows) != 1:
            raise IntegrationError(f"Expected one graph site for {sid}")
        return rows[0]["name"]

    def set_graph_name(self, sid, old_name, new_name):
        return self.graph_rows("""
            MATCH (s:HeritageSite {site_id:$sid})
            WHERE s.name = $old
            SET s.name = $new
            RETURN s.name AS name
        """, sid=sid, old=old_name, new=new_name)

    def get_site_overview(self, sid):
        """Fetch site page using cache-aside; obtain relationships from Neo4j."""
        page, source = self.cache.get_page(sid)
        if page is None:
            return None
        graph_site = self.graph_rows("""
            MATCH (s:HeritageSite {site_id:$sid})
            RETURN s.site_id AS site_id, s.name AS name, s.city AS city,
                   s.category AS category, s.popular AS popular,
                   s.latitude AS latitude, s.longitude AS longitude
        """, sid=sid)
        if len(graph_site) != 1 or any(
            page.get(key) != value for key, value in graph_site[0].items()
        ):
            raise IntegrationError(f"Site properties are inconsistent for {sid}")
        nearby = self.graph_rows("""
            MATCH (s:HeritageSite {site_id:$sid})-[r:NEARBY]-(n:HeritageSite)
            RETURN n.site_id AS site_id, n.name AS name,
                   r.distance_km AS distance_km
            ORDER BY distance_km, site_id
        """, sid=sid)
        guides = self.graph_rows("""
            MATCH (s:HeritageSite {site_id:$sid})-[:NEARBY]-(n:HeritageSite)
                  <-[:COVERS]-(g:TourGuide)
            WITH DISTINCT g, n
            ORDER BY n.site_id
            RETURN g.guide_id AS guide_id, g.name AS guide_name,
                   count(n) AS covered_sites, collect(n.site_id) AS site_ids
            ORDER BY covered_sites DESC, guide_id ASC
        """, sid=sid)
        for guide in guides:
            guide["site_ids"] = sorted(guide["site_ids"])
        return {"page": page, "source": source, "nearby": nearby, "guides": guides}

    def verify_cache_absent(self, sid):
        if (self.cache.r.exists(self.cache.key(sid))
                or self.cache.r.zscore(self.cache.index_key, sid) is not None):
            raise IntegrationError(f"Cached page or expiry index remains for {sid}")

    def update_site_name(self, sid, new_name, *, simulate_failure=False):
        """Write MongoDB -> Neo4j -> invalidate Redis, with best-effort rollback.

        Supports name updates only, not geographic coordinates: changing location
        would require recalculating NEARBY. The CLI prototype assumes one writer.
        simulate_failure is an explicit TEST-ONLY fault injection.
        """
        if not isinstance(new_name, str) or not new_name.strip():
            raise ValueError("New site name must be nonempty")
        new_name = new_name.strip()
        current = self.sites.find_one({"site_id": sid}, {"_id": 0})
        if current is None:
            raise ValueError(f"Unknown site: {sid}")
        old_name = current["name"]
        if old_name == new_name:
            raise ValueError("New name must be different")
        if self.graph_name(sid) != old_name:
            raise IntegrationError("Pre-existing MongoDB/Neo4j name mismatch; no write attempted")

        try:
            result = self.sites.update_one(
                {"site_id": sid, "name": old_name}, {"$set": {"name": new_name}}
            )
            if result.matched_count != 1:
                raise IntegrationError("MongoDB name update did not match the original value")
            print("1. MongoDB primary record updated: PASS")
            if simulate_failure:
                raise RuntimeError("TEST ONLY: simulated failure before Neo4j write")

            result = self.set_graph_name(sid, old_name, new_name)
            if result != [{"name": new_name}]:
                raise IntegrationError("Neo4j name update did not match the original value")
            print("2. Neo4j graph property synchronized: PASS")

            self.cache.invalidate(sid)
            self.verify_cache_absent(sid)
            print("3. Redis page and expiry index invalidated: PASS")
            return old_name, new_name

        except Exception as cause:
            # Each operation is attempted separately. Conditional updates avoid
            # overwriting values other than the name this operation attempted.
            recovery_errors = []
            actions = [
                ("MongoDB", lambda: self.sites.update_one(
                    {"site_id": sid, "name": new_name}, {"$set": {"name": old_name}}
                )),
                ("Neo4j", lambda: self.set_graph_name(sid, new_name, old_name)),
                ("Redis", lambda: self.cache.invalidate(sid)),
            ]
            for label, action in actions:
                try:
                    action()
                except Exception as recovery_error:
                    recovery_errors.append(f"{label}: {type(recovery_error).__name__}")
            try:
                restored = self.sites.find_one({"site_id": sid}, {"_id": 0})
                if restored is None or restored["name"] != old_name:
                    raise IntegrationError("MongoDB was not restored")
                if self.graph_name(sid) != old_name:
                    raise IntegrationError("Neo4j was not restored")
                self.verify_cache_absent(sid)
            except Exception as verification_error:
                recovery_errors.append(f"Verification: {type(verification_error).__name__}")
            if recovery_errors:
                raise IntegrationError(
                    "Write failed; compensation INCOMPLETE. Manual reconciliation required: "
                    + ", ".join(recovery_errors)
                ) from cause
            raise IntegrationError(
                "Write failed; compensation VERIFIED (original values restored, cache invalidated)"
            ) from cause


@contextmanager
def open_service(prefix="heritage:site"):
    """Open the same local database connections that passed individual tests."""
    import redis
    from dotenv import load_dotenv
    from pymongo import MongoClient
    from neo4j import GraphDatabase

    load_dotenv(ROOT / ".env")
    for variable in ("MONGO_USER", "MONGO_PASSWORD", "NEO4J_PASSWORD"):
        if not os.getenv(variable):
            raise RuntimeError(f"Missing configuration variable: {variable}")
    with MongoClient(
        host="localhost", port=27017,
        username=os.getenv("MONGO_USER"), password=os.getenv("MONGO_PASSWORD"),
        authSource="admin", serverSelectionTimeoutMS=5000
    ) as mongo, GraphDatabase.driver(
        "bolt://localhost:7687", auth=("neo4j", os.getenv("NEO4J_PASSWORD")),
        connection_timeout=5
    ) as graph, redis.Redis(
        host="localhost", port=6379, db=0, decode_responses=True,
        socket_connect_timeout=5, socket_timeout=5
    ) as cache_client:
        yield HeritageService(mongo["heritage_tourism"], graph, cache_client, prefix)


def validate_integrated_read(service):
    print("\n--- INTEGRATED READ: REAL SITE ---")
    before = service.cache.mongo_reads
    first = service.get_site_overview(DEMO_SITE_ID)
    assert first is not None and first["source"] == "CACHE MISS"
    page = first["page"]
    assert page["popular"] is True
    assert first["nearby"] and first["guides"]
    print(f"Site: {page['site_id']} | {page['name']} | {page['city']}")
    print("First page request: CACHE MISS -> MongoDB")

    # Validate the returned graph references against actual MongoDB documents.
    nearby_ids = {row["site_id"] for row in first["nearby"]}
    assert len(nearby_ids) == len(first["nearby"])
    matched = {
        row["site_id"]: row["name"] for row in service.sites.find(
            {"site_id": {"$in": sorted(nearby_ids)}},
            {"_id": 0, "site_id": 1, "name": 1}
        )
    }
    assert matched == {row["site_id"]: row["name"] for row in first["nearby"]}
    print(f"Nearby heritage sites: {len(first['nearby'])}")
    for row in first["nearby"]:
        assert 0 < row["distance_km"] <= MAX_NEARBY_KM
        print(f"  {row['site_id']} | {row['name']} | {row['distance_km']:.3f} km")

    expected = []
    for guide in service.db["guides"].find(
        {"site_ids": {"$in": sorted(nearby_ids)}}, {"_id": 0}
    ):
        covered = sorted(set(guide["site_ids"]) & nearby_ids)
        expected.append({"guide_id": guide["guide_id"], "guide_name": guide["name"],
                         "covered_sites": len(covered), "site_ids": covered})
    expected.sort(key=lambda row: (-row["covered_sites"], row["guide_id"]))
    assert first["guides"] == expected
    print(f"Guides covering nearby sites: {len(first['guides'])}")
    for guide in first["guides"]:
        print(f"  {guide['guide_id']} | {guide['guide_name']} | "
              f"{guide['covered_sites']} site(s)")
    print("Neo4j references and MongoDB records match: PASS")

    second = service.get_site_overview(DEMO_SITE_ID)
    assert second is not None and second["source"] == "CACHE HIT"
    assert {k:v for k,v in first.items() if k != "source"} == {
        k:v for k,v in second.items() if k != "source"
    }
    assert service.cache.mongo_reads - before == 1
    print("Second page request: CACHE HIT -> Redis")
    print("MongoDB site-page reads for two requests: 1 - PASS")
    print("Combined MongoDB + Neo4j + Redis response: PASS")
    print("INTEGRATED READ: PASS")
    return page


def create_fixture(service, token, city, category):
    """Create a temporary, clearly labeled test record, not a real site."""
    sid = "IT_" + token
    page = {
        "site_id": sid, "name": "Temporary Integration Test Site",
        "city": city, "category": category, "popular": True,
        "description": "TEST FIXTURE ONLY. Not a real heritage site.",
        "integration_test_token": token
    }
    service.sites.insert_one(dict(page))
    records = service.graph_rows("""
        MATCH (c:City {name:$city})
        CREATE (s:HeritageSite {
            site_id:$sid, name:$name, city:$city, category:$category,
            popular:true, integration_test_token:$token
        })-[:LOCATED_IN]->(c)
        RETURN s.site_id AS site_id
    """, sid=sid, name=page["name"], city=city, category=category, token=token)
    assert records == [{"site_id": sid}]
    return page


def validate_integrated_write(service, token, source_page):
    print("\n--- INTEGRATED WRITE: ISOLATED TEST FIXTURE ---")
    fixture = create_fixture(service, token, source_page["city"], source_page["category"])
    sid = fixture["site_id"]
    old_name = fixture["name"]
    print("Temporary MongoDB record and Neo4j node created: PASS")
    original, source = service.cache.get_page(sid)
    assert source == "CACHE MISS" and original == fixture
    warmed, source = service.cache.get_page(sid)
    assert source == "CACHE HIT" and warmed["name"] == old_name
    assert service.cache.r.zscore(service.cache.index_key, sid) is not None
    print("Old version cached in Redis: PASS")

    new_name = "Updated Temporary Integration Test Site"
    service.update_site_name(sid, new_name)
    assert service.sites.find_one({"site_id": sid})["name"] == new_name
    assert service.graph_name(sid) == new_name
    service.verify_cache_absent(sid)
    print("MongoDB and Neo4j updated names match: PASS")
    updated, source = service.cache.get_page(sid)
    assert source == "CACHE MISS" and updated["name"] == new_name
    assert service.cache.get_page(sid) == (updated, "CACHE HIT")
    print("Next request: CACHE MISS -> updated MongoDB record")
    print("Following request: CACHE HIT -> updated Redis page")
    print("No stale cache after successful update: PASS")
    print("INTEGRATED WRITE: PASS")

    # A controlled failure, not a real database outage. Test compensation.
    print("\n--- APPLICATION-MANAGED CONSISTENCY: FAULT INJECTION ---")
    try:
        service.update_site_name(sid, "TEST FAILED UPDATE", simulate_failure=True)
    except IntegrationError as error:
        if ("compensation VERIFIED" not in str(error)
                or str(error.__cause__) != "TEST ONLY: simulated failure before Neo4j write"):
            raise
        print("Simulated failure after MongoDB write: detected")
        print("Compensation: original MongoDB and Neo4j names restored")
    else:
        raise AssertionError("Expected a simulated failure")
    assert service.sites.find_one({"site_id": sid})["name"] == new_name
    assert service.graph_name(sid) == new_name
    service.verify_cache_absent(sid)
    print("Redis stale copy invalidated after compensation: PASS")
    reload, source = service.cache.get_page(sid)
    assert source == "CACHE MISS" and reload["name"] == new_name
    print("Correct original value reloaded: PASS")
    print("COMPENSATION TEST: PASS (simulated failure)")


def clean_test_fixture(service, token):
    """Only remove records bearing this run's unique identifier and token."""
    sid = "IT_" + token
    errors = []

    def clear_test_cache():
        keys = list(service.cache.r.scan_iter(match=f"{service.cache.prefix}:*"))
        if keys:
            service.cache.r.delete(*keys)
        assert not list(service.cache.r.scan_iter(match=f"{service.cache.prefix}:*"))

    def clear_test_graph():
        service.graph_rows("""
            MATCH (s:HeritageSite {site_id:$sid, integration_test_token:$token})
            DETACH DELETE s
        """, sid=sid, token=token)
        assert not service.graph_rows("""
            MATCH (s:HeritageSite {site_id:$sid})
            RETURN s.site_id AS site_id
        """, sid=sid)

    def clear_test_mongo():
        service.sites.delete_one({"site_id": sid, "integration_test_token": token})
        assert service.sites.find_one({"site_id": sid}) is None

    for name, action in [
        ("Redis test namespace", clear_test_cache),
        ("Neo4j test node and its relationship", clear_test_graph),
        ("MongoDB test document", clear_test_mongo),
    ]:
        try:
            action()
            print(f"{name} removed: PASS")
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}")
    if errors:
        raise IntegrationError(f"Test fixture cleanup incomplete for {sid}: {errors}")


def main():
    token = uuid4().hex
    prefix = f"heritage:integration-test:{token}"
    print("=== DATABASE INTEGRATION ===")
    print("Existing datasets are not rebuilt or modified.")
    print("Integration test uses an isolated Redis namespace and temporary fixture.")
    print(f"Temporary fixture ID: IT_{token}")
    with open_service(prefix) as service:
        try:
            page = validate_integrated_read(service)
            validate_integrated_write(service, token, page)
        finally:
            print("\n--- TEST CLEANUP ---")
            clean_test_fixture(service, token)
    print("\nALL DATABASE INTEGRATION TESTS: PASS")


if __name__ == "__main__":
    main()
