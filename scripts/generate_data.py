import json
import random
from pathlib import Path
from datetime import date, timedelta
from collections import Counter
from geo_utils import (MAX_NEARBY_KM, build_nearby, validate_sites,
                       geographic_self_test, distance_between)

AS_OF = date(2026, 12, 28)

# Reproducible dataset
random.seed(42)

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "dataset"
DATA_DIR.mkdir(exist_ok=True)

cities = [
    "Jerusalem", "Bethlehem", "Hebron",
    "Nablus", "Jericho", "Ramallah",
    "Jenin", "Tulkarm", "Salfit", "Qalqilya"
]

categories = [
    "Historical", "Religious",
    "Archaeological", "Cultural"
]

# 1. Generate 50 heritage sites
sites = []

for i in range(1, 51):
    city = cities[(i - 1) % len(cities)]

    sites.append({
        "site_id": f"S{i:03d}",
        "name": f"{city} Heritage Site {(i-1)//10+1}",
        "city": city,
        "category": random.choice(categories),
        "description": f"Demo heritage attraction in {city}",
        "popular": i <= 10
    })

# 2. Generate 20 tour guides
guides = []

for i in range(1, 21):
    guides.append({
        "guide_id": f"G{i:03d}",
        "name": f"Tour Guide {i:02d}",
        "languages": random.choice([
            ["Arabic", "English"],
            ["Arabic", "French"],
            ["Arabic", "English", "French"]
        ]),
        "site_ids": []
    })

# Ensure every site has at least two guides
for site in sites:
    for guide in random.sample(guides, 2):
        guide["site_ids"].append(site["site_id"])

# Ensure every guide covers at least one site
for guide in guides:
    if not guide["site_ids"]:
        guide["site_ids"].append(
            random.choice(sites)["site_id"]
        )

# 3. Generate 200 visitors
visitors = []

for i in range(1, 201):
    visitors.append({
        "visitor_id": f"V{i:03d}",
        "name": f"Visitor {i:03d}",
        "city": random.choice(cities)
    })

# 4. Generate 500 tour bookings
bookings = []

for i in range(1, 501):
    site = random.choice(sites)
    visitor = random.choice(visitors)

    available_guides = [
        g for g in guides
        if site["site_id"] in g["site_ids"]
    ]

    guide = random.choice(available_guides)

    booking_date = date(2026, 1, 1) + timedelta(
        days=random.randint(0, 364)
    )

    bookings.append({
        "booking_id": f"B{i:03d}",
        "visitor_id": visitor["visitor_id"],
        "site_id": site["site_id"],
        "guide_id": guide["guide_id"],
        "tour_date": booking_date.isoformat(),
        "status": random.choice([
            "completed", "completed",
            "confirmed", "cancelled"
        ])
    })


# Preserve booking IDs, references and status distribution.
# Reserve three completed bookings at each of five existing sites.
completed = [b for b in bookings if b["status"] == "completed"]
assert len(completed) == 232
repair_rng = random.Random(43)
reserved_sites = repair_rng.sample(sites, 5)
reserved = set()
for site in reserved_sites:
    sid = site["site_id"]
    existing = [b for b in completed if b["site_id"] == sid]
    for b in existing[:3]:
        reserved.add(b["booking_id"])
    for _ in range(max(0, 3 - len(existing))):
        candidates = [b for b in completed
                      if b["booking_id"] not in reserved
                      and b["site_id"] not in {s["site_id"] for s in reserved_sites}]
        b = repair_rng.choice(candidates)
        b["site_id"] = sid
        b["guide_id"] = repair_rng.choice([g for g in guides
                                           if sid in g["site_ids"]])["guide_id"]
        reserved.add(b["booking_id"])

# Completed visits must precede the reference date.
for b in bookings:
    tour_date = date.fromisoformat(b["tour_date"])
    if b["status"] == "completed" and tour_date >= AS_OF:
        b["tour_date"] = (AS_OF - timedelta(days=repair_rng.randint(1, 30))).isoformat()
    elif b["status"] == "confirmed" and tour_date < AS_OF:
        b["tour_date"] = (AS_OF + timedelta(days=repair_rng.randint(1, 30))).isoformat()

# 5. Generate diverse synthetic ratings and reviews
review_rng = random.Random(42)

reviews = []
used_comments = set()

site_map = {
    s["site_id"]: s for s in sites
}

visitor_ids = {
    v["visitor_id"] for v in visitors
}

# Simulated quality profile for each site
site_quality = {
    s["site_id"]: review_rng.uniform(2.5, 4.8)
    for s in sites
}

# Different review styles for each rating
review_openings = {
    1: [
        "The visit was disappointing.",
        "The tour did not meet my expectations.",
        "I expected a much better experience.",
        "The overall experience was unsatisfactory."
    ],
    2: [
        "The visit could have been better.",
        "Some parts of the tour were disappointing.",
        "The experience needs improvement.",
        "The tour was below my expectations."
    ],
    3: [
        "The visit was reasonably enjoyable.",
        "The overall experience was acceptable.",
        "It was an interesting but average tour.",
        "The visit had both strengths and weaknesses."
    ],
    4: [
        "I really enjoyed the heritage tour.",
        "The visit was informative and enjoyable.",
        "This was a memorable cultural experience.",
        "The tour exceeded most of my expectations."
    ],
    5: [
        "An excellent heritage tourism experience.",
        "The visit was absolutely wonderful.",
        "I thoroughly enjoyed this cultural tour.",
        "This was an outstanding experience."
    ]
}

topics = [
    "historical background",
    "cultural heritage",
    "local traditions",
    "tour organization",
    "guide explanations",
    "architectural details",
    "visitor experience",
    "educational content"
]

positive_details = [
    "was particularly interesting",
    "made the visit more enjoyable",
    "was presented clearly",
    "added value to the experience",
    "was a memorable part of the tour"
]

neutral_details = [
    "was reasonably presented",
    "was interesting in some parts",
    "could have been explained further",
    "was acceptable overall"
]

negative_details = [
    "could have been better organized",
    "needed more attention",
    "did not meet my expectations",
    "could have been presented more clearly"
]

completed_bookings = [
    b for b in bookings
    if b["status"] == "completed"
]

for booking in completed_bookings:

    site = site_map[booking["site_id"]]

    # Ratings vary between visitors and sites
    rating = round(
        review_rng.gauss(
            site_quality[site["site_id"]],
            0.9
        )
    )

    rating = max(1, min(5, rating))

    if rating >= 4:
        details = positive_details
    elif rating == 3:
        details = neutral_details
    else:
        details = negative_details

    # Generate a unique written review
    for attempt in range(1000):

        opening = review_rng.choice(
            review_openings[rating]
        )

        topic = review_rng.choice(topics)
        detail = review_rng.choice(details)

        comment = (
            f"{opening} During my visit to "
            f"{site['name']}, the {topic} "
            f"{detail}."
        )

        if comment not in used_comments:
            used_comments.add(comment)
            break

    else:
        raise RuntimeError(
            "Unable to generate a unique review"
        )

    reviews.append({
        "review_id": f"R{len(reviews)+1:03d}",
        "booking_id": booking["booking_id"],
        "visitor_id": booking["visitor_id"],
        "site_id": booking["site_id"],
        "rating": rating,
        "comment": comment
    })

# Validate review integrity
booking_map = {
    b["booking_id"]: b for b in bookings
}

assert len(reviews) == len(completed_bookings)
assert len(used_comments) == len(reviews)

assert len({
    r["review_id"] for r in reviews
}) == len(reviews)

assert len({
    r["booking_id"] for r in reviews
}) == len(reviews)

for review in reviews:

    booking = booking_map[review["booking_id"]]

    assert review["visitor_id"] in visitor_ids
    assert review["site_id"] in site_map
    assert 1 <= review["rating"] <= 5

    assert booking["status"] == "completed"
    assert date.fromisoformat(booking["tour_date"]) < AS_OF

    assert review["visitor_id"] == booking["visitor_id"]
    assert review["site_id"] == booking["site_id"]

# Validate complex query eligibility
review_counts = Counter(
    r["site_id"] for r in reviews
)

eligible_sites = [
    site_id
    for site_id, count in review_counts.items()
    if count >= 3
]

assert len(eligible_sites) >= 5
assert all(review_counts[s["site_id"]] >= 3 for s in reserved_sites)
assert len(set(review_counts.values())) > 1

rating_distribution = Counter(
    r["rating"] for r in reviews
)

assert len(rating_distribution) > 1

print("=== REVIEW VALIDATION ===")
print(f"Generated reviews: {len(reviews)}")
print(f"Unique comments: {len(used_comments)}")
print(f"Reviewed sites: {len(review_counts)}")
print(f"Eligible sites: {len(eligible_sites)}")

for stars in range(1, 6):
    print(
        f"{stars}-star reviews: "
        f"{rating_distribution[stars]}"
    )

print(f"Reference date: {AS_OF}")
print("Completed visit dates: PASS")
print("Review counts by site:")
for sid in sorted(site_map):
    print(f"{sid}: {review_counts[sid]}")
print("Review references: PASS")
print("Rating range: PASS")
print("Unique review comments: PASS")
print("Complex query eligibility: PASS")
print("REVIEW VALIDATION: PASS")


# 6. Replace placeholder site metadata with published geographic records.
# Apply after synthetic generation to preserve all seeded random draws, IDs,
# bookings, guide coverage, and ratings from the previously tested dataset.
with (DATA_DIR / "heritage_coordinates.json").open(encoding="utf-8") as file:
    catalog = json.load(file)
validate_sites(catalog)
catalog_map = {s["site_id"]: s for s in catalog}
old_names = {s["site_id"]: s["name"] for s in sites}
for site in sites:
    row = catalog_map[site["site_id"]]
    assert site["city"] == row["city"], "City group must remain stable"
    site.update(row)
    site["description"] = (
        f"Heritage site in {site['locality']}. "
        "Published location reference is provided in coordinate_source."
    )
for review in reviews:
    sid = review["site_id"]
    review["comment"] = "[Synthetic demo review] " + review["comment"].replace(
        old_names[sid], catalog_map[sid]["name"])
    review["data_origin"] = "synthetic"
assert len({r["comment"] for r in reviews}) == len(reviews)

# All pairs are tested across city boundaries; keep only those within radius.
nearby = build_nearby(sites)
geographic_self_test(sites, nearby)

print("\n=== GEOGRAPHIC NEARBY VALIDATION ===")
print(f"Published source-backed coordinates: {len(catalog)}/50")
print(f"Candidate pairs: {len(sites) * (len(sites)-1)//2}")
print(f"Maximum straight-line distance: {MAX_NEARBY_KM:g} km")
connected = {r[k] for r in nearby for k in ("from_site", "to_site")}
print(f"NEARBY relationships: {len(nearby)}")
print(f"Sites with neighbors: {len(connected)}/{len(sites)}")
print(f"Sites without neighbors: {len(sites)-len(connected)}")
for a, b in [("S001", "S011"), ("S001", "S002")]:
    d = distance_between(site_map[a], site_map[b])
    result = "NEARBY" if 0 < d <= MAX_NEARBY_KM else "not NEARBY"
    print(f"{site_map[a]['name']} - {site_map[b]['name']}: {d:.3f} km | {result}")
print("GEOGRAPHIC VALIDATION: PASS")
print("Ratings, bookings, guides and reviews are synthetic demonstration data.")

# 7. Save all datasets as JSON
datasets = {
    "sites": sites,
    "guides": guides,
    "visitors": visitors,
    "bookings": bookings,
    "reviews": reviews,
    "nearby": nearby
}

print("=== HERITAGE TOURISM DATASET ===")

for name, records in datasets.items():
    file_path = DATA_DIR / f"{name}.json"

    with file_path.open("w", encoding="utf-8") as file:
        json.dump(records, file, indent=2,
                  ensure_ascii=False)

    print(f"{name}: {len(records)} records")

# 8. Validate generated data
site_ids = {s["site_id"] for s in sites}
visitor_ids = {v["visitor_id"] for v in visitors}
guide_map = {g["guide_id"]: g for g in guides}

assert len(sites) == 50
assert len(guides) == 20
assert len(visitors) == 200
assert len(bookings) == 500

assert all(
    b["site_id"] in site_ids
    and b["visitor_id"] in visitor_ids
    and b["site_id"] in guide_map[b["guide_id"]]["site_ids"]
    for b in bookings
)

print("\nCore records: 770")
print("Referential integrity: PASS")
print("DATASET GENERATION: PASS")

