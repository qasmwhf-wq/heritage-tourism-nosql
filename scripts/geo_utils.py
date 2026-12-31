"""Geographic reference data and deterministic NEARBY generation."""
from itertools import combinations
from math import asin, cos, isclose, isfinite, radians, sin, sqrt

EARTH_RADIUS_KM = 6371.0088
MAX_NEARBY_KM = 8.0


def haversine_km(lat1, lon1, lat2, lon2):
    """Great-circle distance, not road distance."""
    phi1, phi2 = radians(lat1), radians(lat2)
    dphi, dlambda = phi2 - phi1, radians(lon2 - lon1)
    a = sin(dphi / 2) ** 2 + cos(phi1) * cos(phi2) * sin(dlambda / 2) ** 2
    return 2 * EARTH_RADIUS_KM * asin(sqrt(max(0.0, min(1.0, a))))


def distance_between(first, second):
    return haversine_km(first["latitude"], first["longitude"],
                        second["latitude"], second["longitude"])


def validate_sites(sites):
    assert len(sites) == 50
    assert {s["site_id"] for s in sites} == {f"S{i:03d}" for i in range(1, 51)}
    assert len({s["name"] for s in sites}) == len(sites)
    assert len({(s["latitude"], s["longitude"]) for s in sites}) == len(sites)
    for s in sites:
        lat, lon = s["latitude"], s["longitude"]
        assert type(lat) in (int, float) and type(lon) in (int, float)
        assert isfinite(lat) and isfinite(lon)
        # Regional sanity check; this does not independently verify source accuracy.
        assert 31 <= lat <= 33 and 34 <= lon <= 36, s["site_id"]
        assert s["coordinate_source"].startswith("https://")
        assert s["locality"] and s["coordinate_note"] and s["source_checked_on"]


def build_nearby(sites, radius_km=MAX_NEARBY_KM):
    assert isfinite(radius_km) and radius_km > 0
    edges = []
    for a, b in combinations(sorted(sites, key=lambda s: s["site_id"]), 2):
        distance = distance_between(a, b)
        if 0 < distance <= radius_km:
            edges.append({"from_site": a["site_id"], "to_site": b["site_id"],
                          "distance_km": round(distance, 6)})
    return sorted(edges, key=lambda r: (r["distance_km"], r["from_site"], r["to_site"]))


def validate_nearby(sites, edges):
    validate_sites(sites)
    site_map = {s["site_id"]: s for s in sites}
    found = {}
    for r in edges:
        a, b, d = r["from_site"], r["to_site"], r["distance_km"]
        assert a in site_map and b in site_map and a < b
        assert (a, b) not in found
        assert type(d) in (int, float) and isfinite(d) and 0 < d <= MAX_NEARBY_KM
        computed = distance_between(site_map[a], site_map[b])
        assert 0 < computed <= MAX_NEARBY_KM
        assert isclose(d, computed, rel_tol=0, abs_tol=0.00000051)
        assert isclose(computed, distance_between(site_map[b], site_map[a]),
                       rel_tol=0, abs_tol=1e-9)
        found[a, b] = d
    # Check completeness: every eligible pair is present, not just sampled pairs.
    reference = {
        (a["site_id"], b["site_id"])
        for a, b in combinations(sorted(sites, key=lambda s: s["site_id"]), 2)
        if 0 < distance_between(a, b) <= MAX_NEARBY_KM
    }
    assert set(found) == reference


def geographic_self_test(sites, edges):
    assert haversine_km(0, 0, 0, 0) == 0
    assert isclose(haversine_km(0, 0, 0, 1), 111.195, abs_tol=0.001)
    # Independently specified analytical quarter-circumference case.
    assert isclose(haversine_km(0, 0, 90, 0), EARTH_RADIUS_KM * radians(90),
                   abs_tol=1e-8)
    assert isclose(haversine_km(31, 35, 32, 36), haversine_km(32, 36, 31, 35),
                   abs_tol=1e-9)
    validate_nearby(sites, edges)
    print("Haversine reference cases, symmetry and zero-distance test: PASS")
    print("Complete radius-filtered graph, positive distances and unique pairs: PASS")
