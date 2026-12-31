# Geographic NEARBY upgrade

## Purpose and changes

The 50 synthetic placeholder site names are replaced by names of actual heritage
places in ten existing regional groups. We preserve site IDs, city-group assignments,
popular flags, visitor/guide records, bookings, review IDs, ratings and references.
Reviews remain synthetic and explicitly marked; guide coverage and popularity are
also simulated. The city field retains the original regional grouping, rather than
asserting that every place is within a city's municipal limits. The new locality
field identifies the more specific place or area.

| File | Purpose |
| --- | --- |
| dataset/heritage_coordinates.json | 50 published geographic reference points, source URL and notes per site |
| scripts/geo_utils.py | Haversine distance, 8 km policy and reusable validation |
| scripts/generate_data.py | Overlay named real sites without changing the seeded transactional dataset; calculate NEARBY |
| scripts/setup_mongodb.py | Verify imported coordinates and synthetic review labels, retain existing CRUD, aggregation and compound indexing tests |
| scripts/setup_neo4j.py | Store coordinates on site nodes; replace obsolete simulated NEARBY edges atomically; verify the graph, CRUD, queries and indexing |
| Geographic_Upgrade_Notes.md | Rationale, provenance and local run guide |

No new dependency, external API, map service or change to the Docker setup is needed.

## Data provenance

The included catalog has published, named point coordinates for all 50 entries.
Source breakdown: Wikidata individual records (35), Destination Palestine tourism
asset records (4), Mapcarta (4), GeoView (3), and named entries in the Wikimedia
Commons Wiki Loves Monuments Palestine inventory (4). Each record has its specific
source URL and a note. The four inventory entries are Al-Bireh Church ruins,
Cave of Umm Al-Balabil, Sanur Citadel, and Al Ain Mosque; additional identity
sources are named in their notes. Al Ain Mosque is also corroborated approximately
by a separate mapping page. Three inventory point coordinates have not been
independently corroborated. Other records are published site-specific points,
not necessarily independently corroborated or surveyed. The catalog is a
source-backed reference dataset, not an official geographic survey or a claim
that every coordinate has two independent sources. Report this qualification.

Some community inventory entries have swapped coordinate order or ambiguous points.
We did not automatically ingest the aggregate inventory. Conflicting or ambiguous
sites were avoided or replaced by traceable named places. The selected coordinates
pass regional bounds checks; a range check does not itself prove accuracy.
Site descriptions are deliberately minimal, not fabricated history.
Traditional tomb names are traditional identifications, not historical proof.
No actual visitor comments, real booking records, or real guide availability are used.
Synthetic reviews and the top-five ranking must never be represented as public ratings.

## Calculation and decision

Haversine spherical great-circle distance, mean Earth radius 6371.0088 km:
a = sin²((phi2-phi1)/2) + cos(phi1) cos(phi2) sin²((lambda2-lambda1)/2)
d = 2 R asin(sqrt(a)), angles in radians.
All 50 choose 2 = 1,225 unique pairs are examined. No random distances or
city-only restriction. Keep every pair with 0 < d <= 8 km, once, canonically
oriented from the lower site_id to the higher one. Persist distance_km rounded
to six decimal places; this is computational precision, not source accuracy.
Use undirected Cypher pattern -[:NEARBY]- for traversal in either direction.
COVERS means a synthetic guide provides guiding services for a site, not that
they are currently booked or available. LOCATED_IN links the site to its
regional city group for this prototype.

Radius sensitivity (calculated with the included catalog, offline):

| Max distance (km) | Unique pairs | Sites with at least one neighbor |
| ---: | ---: | ---: |
| 1 | 22 | 22 |
| 2 | 31 | 31 |
| 3 | 40 | 35 |
| 5 | 53 | 40 |
| 8 | 76 | 45 |
| 10 | 100 | 47 |
| 15 | 187 | 50 |

Median nearest-site separation is about 1.21 km; 75th percentile about
4.10 km. Keep the previous prototype's upper bound of 8 km as a uniform
local-proximity policy: it increases graph coverage to 45/50 relative
to 40/50 at 5 km without stretching to 10 or 15 km merely to reach an
edge target or eliminate isolated sites. This is an engineering choice,
not a geographic, transport, or official tourism standard.
Five sites have no neighboring site within the cutoff; returning zero
neighbors is valid. 100 is not an enforced target.

Examples computed from this catalog: Al-Aqsa Mosque to Dome of the Rock
= 0.223 km (included); Al-Aqsa Mosque to Church of the Nativity = 8.419 km
(excluded). The distance is straight-line geographic separation, never road
distance, accessibility, travel time or permission to travel. Coordinates
may represent approximate reference points rather than exact site boundaries.
Source precision and spherical-model approximation limit accuracy.

## Verified before delivery (offline)

Python generation and reference graph validation ran successfully, with
50 sites, 20 guides, 200 visitors, 500 bookings, 232 reviews, 76 NEARBY pairs and
45 connected sites. All bookings, visitors, guides and review IDs, ratings and
references were compared against the original generator and are unchanged.
Review comments now use real place names with synthetic labels.
The independent Python rating comparison still has at least five eligible
sites, and Nablus/Historical has two matching site records.
Haversine tests include zero distance, symmetry, 1 degree at the equator
(~111.195 km), a quarter-circle reference, completeness across all pairs,
positive distance, cutoff checks and duplicate detection.
The scripts pass Python compilation. Actual MongoDB/Neo4j server tests must
be run locally; no live database result is claimed here.

## Apply and run locally (Windows CMD)

Make a backup of your scripts and dataset outside the repository. Extract
the archive directly into C:\NoSQL\heritage-tourism-nosql and allow the three
existing Python files to be replaced. Do not delete your .env or compose file.

From the project root, with .venv active and Docker running:

```cmd
docker compose up -d
python scripts\generate_data.py
python scripts\setup_mongodb.py
python scripts\setup_neo4j.py
```

For an offline graph check, use `python scripts\setup_neo4j.py --validate-only`.
Successful database import should be established by ALL MONGODB TESTS: PASS
and ALL NEO4J TESTS: PASS printed by the actual server-connected runs.
Redis and the final integrated CLI are not yet implemented. The Neo4j
setup script prints calculated straight-line distances; reuse its Cypher
query in the future integrated CLI. Avoid writing old simulated results as
results of the new version.

## Neo4j Browser evidence

Open http://localhost:7474/browser/ locally, use bolt://localhost:7687 and
the existing neo4j password from .env. Run:

```cypher
MATCH (s:HeritageSite {site_id:'S004'})-[r:NEARBY]-(n:HeritageSite)
MATCH (s)-[sl:LOCATED_IN]->(sc:City)
MATCH (n)-[l:LOCATED_IN]->(c:City)
MATCH (g:TourGuide)-[v:COVERS]->(n)
RETURN s,r,n,sl,sc,l,c,g,v
```

Show Graph view and adjust nodes for readability, then capture
15_Neo4j_Geographic_Graph_PASS.png. For a distinct numeric proof, run:

```cypher
MATCH (s:HeritageSite {site_id:'S004'})-[r:NEARBY]-(n:HeritageSite)
RETURN s.name AS source, n.name AS nearby_site,
       round(r.distance_km, 3) AS distance_km
ORDER BY distance_km
```

Capture the Table view as 15B_Neo4j_Calculated_Distances_PASS.png.
Both screenshots must come from the updated database.

## Suggested report wording (after live verification)

Geographical distances are calculated from published source-backed latitude
and longitude coordinates using the Haversine formula. This provides a
consistent basis for identifying nearby heritage sites and storing distances
in NEARBY relationships. The 8 km cutoff was selected from a sensitivity
analysis of candidate radii and the previous prototype's distance range,
not to force the graph to contain a predetermined number of relationships.
Coordinates are traceable to their publication sources; not all points
are independently corroborated and the values are not surveyed positions.
Distance is geographic separation, not road distance.

Distinguish relationship storage direction, geographical proximity, and the
distance property in the report and presentation. State actual live-test
counts only after re-running the scripts.
