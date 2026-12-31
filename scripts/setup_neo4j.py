"""Import and verify the Heritage Tourism graph without changing MongoDB."""
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path
from uuid import uuid4
from geo_utils import MAX_NEARBY_KM, geographic_self_test

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "dataset"
DEMO_SITE = "S004"  # Al-Khadra Mosque


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def load_records(name):
    with (DATA / f"{name}.json").open(encoding="utf-8") as file:
        return json.load(file)


def prepare_dataset():
    """Validate the source data and build a Python reference graph."""
    sites = load_records("sites")
    guides = load_records("guides")
    nearby = load_records("nearby")
    site_map = {s["site_id"]: s for s in sites}
    guide_map = {g["guide_id"]: g for g in guides}
    cities = sorted({s["city"] for s in sites})

    check(len(sites) == len(site_map) == 50, "Invalid site IDs/count")
    check(len(guides) == len(guide_map) == 20, "Invalid guide IDs/count")
    check(len(cities) == 10, "Unexpected city count")

    coverage = set()
    for guide in guides:
        ids = guide["site_ids"]
        check(ids and len(ids) == len(set(ids)), "Invalid guide coverage")
        for sid in ids:
            check(sid in site_map, f"Unknown covered site: {sid}")
            coverage.add((guide["guide_id"], sid))
    check(all(n >= 2 for n in Counter(s for _, s in coverage).values())
          and {s for _, s in coverage} == set(site_map),
          "Each site must have at least two guides")

    geographic_self_test(sites, nearby)
    catalog = {s["site_id"]: s for s in load_records("heritage_coordinates")}
    check(all(all(s[k] == v for k, v in catalog[s["site_id"]].items())
              for s in sites), "Geographic catalog mismatch")

    pairs = {}
    adjacency = defaultdict(dict)
    edges = []
    for row in nearby:
        a, b = sorted((row["from_site"], row["to_site"]))
        d = row["distance_km"]
        check(a != b and a in site_map and b in site_map,
              f"Invalid NEARBY endpoints: {a}, {b}")
        check(type(d) in (int, float) and 0 < d <= MAX_NEARBY_KM,
              f"Invalid geographic distance: {d}")
        check((a, b) not in pairs, f"Duplicate NEARBY pair: {a}, {b}")
        pairs[a, b] = d
        adjacency[a][b] = d
        adjacency[b][a] = d
        edges.append({"from_site": a, "to_site": b, "distance_km": d})

    check(len(nearby) == len(pairs), "Expected unique NEARBY pairs")
    print("--- SOURCE DATA VALIDATION ---")
    print(f"Sites: {len(sites)} | Guides: {len(guides)} | Cities: {len(cities)}")
    print(f"COVERS: {len(coverage)} | Unique NEARBY pairs: {len(pairs)}")
    print("No self-links, duplicates or invalid references: PASS")
    print(f"Calculated great-circle distances (0 < d <= {MAX_NEARBY_KM:g} km): PASS")
    print(f"Source-backed coordinates: {len(sites)}/50")
    print(f"Sites with neighbors: {len(adjacency)}/50")

    return sites, guides, cities, site_map, guide_map, coverage, pairs, adjacency, edges


def expected_nearby(sid, site_map, adjacency):
    return sorted([
        {"site_id": other, "name": site_map[other]["name"], "distance_km": d}
        for other, d in adjacency[sid].items()
    ], key=lambda row: (row["distance_km"], row["site_id"]))


def expected_guides(sid, guide_map, adjacency):
    result = []
    for gid, guide in guide_map.items():
        matched = sorted(set(guide["site_ids"]) & set(adjacency[sid]))
        if matched:
            result.append({"guide_id": gid, "guide_name": guide["name"],
                           "covered_sites": len(matched), "site_ids": matched})
    return sorted(result, key=lambda row: (-row["covered_sites"], row["guide_id"]))


def main():
    (sites, guides, cities, site_map, guide_map,
     coverage, pairs, adjacency, edges) = prepare_dataset()

    if "--validate-only" in sys.argv:
        print(f"Reference demo site: {DEMO_SITE} - {site_map[DEMO_SITE]['name']}")
        for row in expected_nearby(DEMO_SITE, site_map, adjacency):
            print(row)
        print("Python reference data validation: PASS (no database connection)")
        return

    from dotenv import load_dotenv
    from neo4j import GraphDatabase

    load_dotenv(ROOT / ".env")
    password = os.getenv("NEO4J_PASSWORD")
    check(bool(password), "NEO4J_PASSWORD is missing from .env")

    with GraphDatabase.driver("bolt://localhost:7687",
                              auth=("neo4j", password)) as driver:
        driver.verify_connectivity()

        def run(query, **params):
            records, summary, _ = driver.execute_query(
                query, parameters_=params, database_="neo4j")
            return [r.data() for r in records], summary

        def rows(query, **params):
            return run(query, **params)[0]

        print("\n=== NEO4J IMPLEMENTATION ===")
        print("\n--- DATA IMPORT ---")

        # Uniqueness constraints provide identity protection and backing indexes.
        for query in [
            "CREATE CONSTRAINT heritage_site_id IF NOT EXISTS "
            "FOR (s:HeritageSite) REQUIRE s.site_id IS UNIQUE",
            "CREATE CONSTRAINT tour_guide_id IF NOT EXISTS "
            "FOR (g:TourGuide) REQUIRE g.guide_id IS UNIQUE",
            "CREATE CONSTRAINT city_name IF NOT EXISTS "
            "FOR (c:City) REQUIRE c.name IS UNIQUE",
        ]:
            run(query)

        # MERGE makes repeated imports safe for the same dataset.
        run("""
            UNWIND $cities AS name
            MERGE (:City {name: name})
        """, cities=cities)

        run("""
            UNWIND $sites AS row
            MERGE (s:HeritageSite {site_id: row.site_id})
            SET s.name = row.name, s.city = row.city,
                s.category = row.category, s.popular = row.popular,
                s.latitude = row.latitude, s.longitude = row.longitude,
                s.locality = row.locality, s.coordinate_source = row.coordinate_source,
                s.coordinate_note = row.coordinate_note,
                s.source_checked_on = row.source_checked_on
            WITH s, row
            MATCH (c:City {name: row.city})
            MERGE (s)-[:LOCATED_IN]->(c)
        """, sites=sites)

        run("""
            UNWIND $guides AS row
            MERGE (g:TourGuide {guide_id: row.guide_id})
            SET g.name = row.name, g.languages = row.languages
            WITH g, row
            UNWIND row.site_ids AS sid
            MATCH (s:HeritageSite {site_id: sid})
            MERGE (g)-[:COVERS]->(s)
        """, guides=guides)

        # Replace obsolete simulated links only between the existing project sites.
        # One write transaction ensures deletion rolls back if replacement fails.
        def replace_nearby(tx):
            tx.run("""
                MATCH (a:HeritageSite)-[r:NEARBY]->(b:HeritageSite)
                WHERE a.site_id IN $ids AND b.site_id IN $ids
                DELETE r
            """, ids=list(site_map)).consume()
            tx.run("""
                UNWIND $edges AS row
                MATCH (a:HeritageSite {site_id: row.from_site}),
                      (b:HeritageSite {site_id: row.to_site})
                MERGE (a)-[r:NEARBY]->(b)
                SET r.distance_km = row.distance_km
            """, edges=edges).consume()

        with driver.session(database="neo4j") as session:
            session.execute_write(replace_nearby)

        # Check actual graph contents, not just totals.
        for label, key, expected in [
            ("HeritageSite", "site_id", set(site_map)),
            ("TourGuide", "guide_id", set(guide_map)),
            ("City", "name", set(cities)),
        ]:
            actual = rows(f"MATCH (n:{label}) RETURN n.{key} AS id")
            check(len(actual) == len(expected)
                  and {r["id"] for r in actual} == expected,
                  f"Unexpected {label} nodes")
            print(f"{label}: {len(actual)} nodes - PASS")

        site_properties = rows("""
            MATCH (s:HeritageSite)
            RETURN s.site_id AS site_id, s.name AS name, s.city AS city,
                   s.category AS category, s.popular AS popular,
                   s.latitude AS latitude, s.longitude AS longitude,
                   s.locality AS locality, s.coordinate_source AS coordinate_source,
                   s.coordinate_note AS coordinate_note,
                   s.source_checked_on AS source_checked_on
        """)
        check(all(all(site_map[r["site_id"]][k] == v for k, v in r.items())
                  for r in site_properties), "Neo4j site properties mismatch")
        print(f"Imported geographic source-backed coordinates: {len(site_properties)}/50 - PASS")

        located = rows("""
            MATCH (s:HeritageSite)-[:LOCATED_IN]->(c:City)
            RETURN s.site_id AS sid, c.name AS city
        """)
        check(len(located) == 50 and {(r["sid"], r["city"]) for r in located}
              == {(s["site_id"], s["city"]) for s in sites}, "LOCATED_IN mismatch")
        actual_coverage = rows("""
            MATCH (g:TourGuide)-[:COVERS]->(s:HeritageSite)
            RETURN g.guide_id AS gid, s.site_id AS sid
        """)
        check(len(actual_coverage) == len(coverage)
              and {(r["gid"], r["sid"]) for r in actual_coverage} == coverage,
              "COVERS mismatch")
        actual_nearby = rows("""
            MATCH (a:HeritageSite)-[r:NEARBY]->(b:HeritageSite)
            RETURN a.site_id AS a, b.site_id AS b, r.distance_km AS distance
        """)
        check(len(actual_nearby) == len(pairs)
              and {(r["a"], r["b"]): r["distance"] for r in actual_nearby} == pairs,
              "NEARBY mismatch or duplicated direction")
        print(f"LOCATED_IN: {len(located)} relationships - PASS")
        print(f"COVERS: {len(actual_coverage)} relationships - PASS")
        print(f"NEARBY: {len(actual_nearby)} relationships - PASS")
        print(f"Total: {len(sites)+len(guides)+len(cities)} nodes, "
              f"{len(located)+len(actual_coverage)+len(actual_nearby)} relationships")
        print("Graph data integrity: PASS")

        # Temporary node is removed even if a CRUD test fails.
        print("\n--- CRUD OPERATIONS ---")
        test_id = "TEST_" + uuid4().hex
        try:
            run("CREATE (:HeritageSite {site_id:$sid, name:'Test Heritage Site'})",
                sid=test_id)
            print("CREATE: PASS")
            check(rows("MATCH (s:HeritageSite {site_id:$sid}) RETURN s.name AS name",
                       sid=test_id) == [{"name": "Test Heritage Site"}], "READ failed")
            print("READ: PASS")
            run("MATCH (s:HeritageSite {site_id:$sid}) SET s.name='Updated Test Site'",
                sid=test_id)
            check(rows("MATCH (s:HeritageSite {site_id:$sid}) RETURN s.name AS name",
                       sid=test_id) == [{"name": "Updated Test Site"}], "UPDATE failed")
            print("UPDATE: PASS")
            run("MATCH (s:HeritageSite {site_id:$sid}) DELETE s", sid=test_id)
            check(not rows("MATCH (s:HeritageSite {site_id:$sid}) RETURN s",
                           sid=test_id), "DELETE failed")
            print("DELETE: PASS")
        finally:
            run("MATCH (s:HeritageSite {site_id:$sid}) DELETE s", sid=test_id)

        # No arrow: works regardless of the stored NEARBY direction.
        nearby_query = """
            MATCH (s:HeritageSite {site_id:$sid})-[r:NEARBY]-(n:HeritageSite)
            RETURN n.site_id AS site_id, n.name AS name,
                   r.distance_km AS distance_km
            ORDER BY distance_km, site_id
        """
        print("\n--- QUERY 1: NEARBY HERITAGE SITES ---")
        # Verify every starting site (including reverse traversal).
        for sid in sorted(site_map):
            check(rows(nearby_query, sid=sid) ==
                  expected_nearby(sid, site_map, adjacency),
                  f"NEARBY query mismatch for {sid}")
        results = rows(nearby_query, sid=DEMO_SITE)
        print(f"Selected site: {DEMO_SITE} | {site_map[DEMO_SITE]['name']}")
        for r in results:
            print(f"{r['site_id']} | {r['name']} | {r['distance_km']:.2f} km (calculated straight-line)")
        print("50/50 starting sites match the Python reference")
        print("Bidirectional traversal: PASS")
        print("NEARBY QUERY: PASS")

        # Complex query: two-hop traversal plus grouping and ranking.
        guides_query = """
            MATCH (s:HeritageSite {site_id:$sid})-[:NEARBY]-(n:HeritageSite)
                  <-[:COVERS]-(g:TourGuide)
            WITH DISTINCT g, n
            ORDER BY n.site_id
            RETURN g.guide_id AS guide_id, g.name AS guide_name,
                   count(n) AS covered_sites, collect(n.site_id) AS site_ids
            ORDER BY covered_sites DESC, guide_id ASC
        """
        print("\n--- QUERY 2: GUIDES COVERING NEARBY SITES ---")
        # Compare results for all 50 sites with an independent Python calculation.
        for sid in sorted(site_map):
            found = rows(guides_query, sid=sid)
            for r in found:
                r["site_ids"] = sorted(r["site_ids"])
            check(found == expected_guides(sid, guide_map, adjacency),
                  f"Guide coverage query mismatch for {sid}")
        for r in rows(guides_query, sid=DEMO_SITE):
            print(f"{r['guide_id']} | {r['guide_name']} | "
                  f"Covers {r['covered_sites']} | {', '.join(sorted(r['site_ids']))}")
        print("50/50 guide queries match the Python reference")
        print("COMPLEX CYPHER QUERY: PASS")

        # Explicit range index for filtering heritage sites by city.
        print("\n--- INDEXING ---")
        run("CREATE INDEX heritage_site_city IF NOT EXISTS "
            "FOR (s:HeritageSite) ON (s.city)")
        run("CALL db.awaitIndexes(60)")
        city = "Nablus"
        scan, scan_summary = run("""
            PROFILE MATCH (s:HeritageSite)
            USING SCAN s:HeritageSite
            WHERE s.city = $city
            RETURN s.site_id AS site_id ORDER BY site_id
        """, city=city)
        indexed, index_summary = run("""
            PROFILE MATCH (s:HeritageSite)
            USING INDEX s:HeritageSite(city)
            WHERE s.city = $city
            RETURN s.site_id AS site_id ORDER BY site_id
        """, city=city)

        def operators(plan):
            if not plan:
                return []
            root = plan.get("operatorType", plan.get("operator_type", ""))
            return [root] + [op for child in plan.get("children", [])
                             for op in operators(child)]

        scan_ops = operators(scan_summary.profile)
        index_ops = operators(index_summary.profile)
        check(scan == indexed == [
            {"site_id": s["site_id"]} for s in sorted(sites, key=lambda s: s["site_id"])
            if s["city"] == city], "Index result mismatch")
        check(any("LabelScan" in op for op in scan_ops),
              f"Expected label scan; got {scan_ops}")
        check(any("IndexSeek" in op for op in index_ops),
              f"Expected index seek; got {index_ops}")
        print("Index: heritage_site_city")
        print("Scan plan:", " -> ".join(scan_ops))
        print("Index plan:", " -> ".join(index_ops))
        print(f"Matching sites: {len(indexed)} (same results)")
        print("INDEXING: PASS")
        print("\nALL NEO4J TESTS: PASS")


if __name__ == "__main__":
    main()
