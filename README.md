# Heritage Tourism Platform

**Multi-Database Design for a Heritage Tourism Platform in Palestine**  
Palestine Polytechnic University · NoSQL · Main project  
Rahaf Al Natsheh and Abdelrahman Abu Rajab · Instructor Dr. Hani Salah

A visitor opens Al-Khadra Mosque in Nablus. Which heritage sites are nearby? Which guides cover them? Can the next request reuse the page without returning an outdated name after an edit?

This Python CLI answers those questicode README.md
| MongoDB · `mongo:8.0` | `127.0.0.1:27017` | Authoritative documents in `heritage_tourism` |
| Neo4j · `neo4j:5.26-community` | Browser on `7474`, Bolt on `7687` | Site, city and guide relationships |
| Redis · `redis:7.4-alpine` | `127.0.0.1:6379` | Cache-aside, 300-second default TTL, expiry index and AOF persistence |

Docker publishes the main ports on loopback. Redis and the separate replica lab have no configured password. Keep them on a trusted local development machine. The application caches popular site pages only. It does not store sessions in Redis.

### Records and geographic provenance

| MongoDB collection | Documents | Data |
|---|---:|---|
| [sites](dataset/sites.json) | 50 | Heritage sites, referenced coordinates and demo popularity flags |
| [guides](dataset/guides.json) | 20 | Synthetic guides |
| [visitors](dataset/visitors.json) | 200 | Synthetic visitors |
| [bookings](dataset/bookings.json) | 500 | Synthetic tour bookings |
| [reviews](dataset/reviews.json) | 232 | One synthetic review per completed booking |
| **Total** | **1,002** | Five collections |

The generator checks that each review belongs to the matching visitor and site and references a unique completed booking. Ratings and guide coverage are demonstration data. They do not represent public opinions or live availability.

[Coordinate records](dataset/heritage_coordinates.json) provide the geographic inputs. For example, the CLI reports [Wikidata Q4702683](https://www.wikidata.org/wiki/Q4702683) for `S004` at 32.212356, 35.270889. [Geographic utilities](scripts/geo_utils.py) calculate direct surface distances with the Haversine formula. The [nearby pairs](dataset/nearby.json) use **0 < distance ≤ 8 km**. This rule produced **76** unique pairs. Road routes and travel times are outside the model.

The graph has **80 nodes** (50 sites, 20 guides, 10 cities) and **226 relationships** (50 `LOCATED_IN`, 100 `COVERS`, 76 `NEARBY`). Three distinctions matter:

- **Storage direction.** Each neighboring pair has one stored edge, avoiding duplicates.
- **Geographic proximity.** A query can traverse that edge in either direction.
- **Distance.** The relationship property `distance_km` holds the calculated distance. Rounding is for display.

```cypher
MATCH (s:HeritageSite {site_id: 'S004'})-[r:NEARBY]-(n:HeritageSite)
RETURN n.site_id AS site, n.name AS name, round(r.distance_km, 3) AS km
ORDER BY r.distance_km
```

## Query results

| Store | Question and method | Recorded local result |
|---|---|---|
| MongoDB | Group reviews by site, calculate count and mean, filter to at least three reviews, sort and take five. Filtering first keeps ineligible sites from consuming a position. | S030 and S034 both displayed 4.67/5, from six and three reviews respectively. |
| Neo4j | Traverse `NEARBY` from S004, then follow incoming `COVERS` relationships and count distinct neighboring sites per guide. | Great Mosque of Nablus 0.645 km, Al-Nimr Palace 0.960 km and Manara Clock Tower 1.150 km. Five guides matched. G020 covered two sites. |
| Redis | Find popular pages expiring within 180 seconds. A sorted set stores absolute expiry deadlines as scores so a range query can identify candidates. | The controlled run found S001 and S002 by both paths. |

### Option 8 · Update consistency

The application creates a temporary site, caches the original name, updates MongoDB, synchronizes the Neo4j property, then invalidates the Redis page and its expiry entry. The next request reloaded the updated page from MongoDB. The following request hit Redis. The run reported cleanup of the test document, node, relationship and cache namespace.

**Compensation was tested with a simulated failure after the MongoDB write.** The separate integration test restored the original names, invalidated the cached copy and reloaded the original value. This demonstrates recovery for that specific scenario. It provides no distributed ACID guarantee or general automatic recovery mechanism.

### Option 9 · Index comparisons

| Query | Reference path | Indexed path | Exact result check |
|---|---|---|---|
| MongoDB · Nablus and Historical | 50 documents examined | 2 documents examined with `city_category_idx` | S024, S034 |
| Neo4j · Nablus, all categories | `NodeByLabelScan` | `NodeIndexSeek` with `heritage_site_city` | S004, S014, S024, S034, S044 |
| Redis · 180-second window | 10 page keys examined | 2 candidates retrieved by sorted-set range | S001, S002 |

MongoDB examined 96% fewer documents for this query. Neo4j evidence records plan operators without a comparable node count. Redis counts refer to the two query paths, excluding fixture preparation. **No elapsed-time improvement was measured.**

Live Redis comparison first checks for at least ten pages with expirations inside and outside the window. When the application cache was empty, the CLI read popular records from MongoDB and built an isolated temporary fixture. Its TTLs were 60, 120, 240, 245, 250, 260, 270, 280, 290 and 300 seconds. Only the first two fell inside the window.

A page can expire while its sorted-set entry remains. Acceptance tests covered stale entries, bounded retry during expiry, stable index mismatch detection, repeated runs, exception cleanup and protection of unrelated keys. The populated-cache acceptance scenario used a separate test namespace. The live CLI run reported fixture cleanup.

## Bonus 1 Similar visitors

[Option 10](scripts/recommendations.py) uses completed bookings to find other visitors who share a visited site with the target visitor. It excludes the target's previously visited sites and ranks new destinations by the number of distinct similar visitors who completed a visit. Duplicate bookings cannot inflate support. The result contains at most five sites.

For **V001**, the completed history was S033 and S039. Ten similar visitors contributed to the candidate pool.

| Rank | Site | City | Distinct supporters |
|---:|---|---|---:|
| 1 | S047 · Iraqi Army Martyrs Cemetery | Jenin | 2 |
| 2 | S010 · Cave of Umm Al-Balabil | Qalqilya | 1 |
| 3 | S024 · Manara Clock Tower | Nablus | 1 |
| 4 | S030 · Sanniriya Mosque | Qalqilya | 1 |
| 5 | S035 · Nabi Musa | Jericho | 1 |

Option 5 ranks overall ratings. Option 10 personalizes results from shared history. It is a deterministic, read-only MongoDB heuristic. The live snapshot matched an independent reference for 200 visitors. The test also covered V004's cold start, unknown IDs, CLI dispatch and unchanged content fingerprints for all five collections. Recommendation quality on real visitors remains unmeasured.

## Bonus 2 Replica set and failover

[The separate Compose project](docker-compose.replica.yml) runs three MongoDB 8.0 containers on one host. Each member has a dedicated volume. The lab uses its own network and the database `heritage_bonus_test`. The main CLI continues to use the original MongoDB instance on port 27017.

| Member | Host port | Final observed role |
|---|---:|---|
| mongo-rs1 | 27018 | PRIMARY |
| mongo-rs2 | 27019 | SECONDARY |
| mongo-rs3 | 27020 | SECONDARY |

The team verified identical copies of a test document written with `w: 3`, then tested majority acknowledgement. A majority requires two of the three voting data-bearing members in this configuration. After a controlled stop of the primary, another member became primary and the election term increased. The team verified the earlier documents, a new majority write and replication across the surviving members.

The final status showed three healthy members, one primary and two secondaries. That status alone does not establish exact document equality on a rejoined member. The lab demonstrates local election and write continuity after election. A single-host deployment cannot demonstrate resilience to loss of the entire host. No sharding or throughput benchmark was performed.

<details>
<summary>Optional lab startup and status inspection in CMD</summary>

Start only the isolated lab when needed.

```cmd
docker compose -p heritage-replica -f docker-compose.replica.yml up -d
docker compose -p heritage-replica -f docker-compose.replica.yml ps
```

On a **new, uninitialized** lab only, wait for all three containers to be healthy, then initialize once. Skip this command for existing replica volumes.

```cmd
docker exec heritage-rs1 mongosh --quiet --eval "rs.initiate({_id:'heritageRS',members:[{_id:0,host:'mongo-rs1:27017'},{_id:1,host:'mongo-rs2:27017'},{_id:2,host:'mongo-rs3:27017'}]})"
```

Inspect the current roles and term from a running member. Elections can change which member is primary.

```cmd
docker exec heritage-rs1 mongosh --quiet --eval "const s=rs.status(); print(s.set, s.term); s.members.forEach(m=>print(m.name,m.stateStr,m.health))"
```

Stop only the lab with `docker compose -p heritage-replica -f docker-compose.replica.yml stop`.

</details>

## Verification and project notes

The results above come from local runs. To inspect existing evidence, use the gallery below. These optional commands exercise the initialized project and are unnecessary for a normal demo.

| Command | Scope |
|---|---|
| `python scripts/integration.py` | Integrated reads, temporary cross-store writes, simulated failure and cleanup |
| `python scripts/test_cli_index_comparison.py` | Real Redis with isolated test keys and read-only MongoDB access |
| `python scripts/test_recommendations.py` | Offline recommendation fixtures |
| `python scripts/test_recommendations.py --live` | Offline checks plus read-only comparison with the local MongoDB snapshot |

**Presentation roles.** Abdelrahman covers the problem, data model, MongoDB, Redis and indexing. Rahaf covers architecture, geographic relationships, integration, the CLI and both extensions.

**AI assistance.** ChatGPT assisted with design, code, tests and documentation. The team ran the local checks and reviewed the outputs. [Option 10 development notes](AI_Assisted_Development_Option10.md) explain the recommendation work. See also the [geographic design notes](Geographic_Upgrade_Notes.md).

**Future work.** Add image metadata to each site after verifying image rights, source URLs and accessibility descriptions. Invalidate cached pages when metadata changes. This feature remains outside the tested implementation. Larger datasets would also be needed to evaluate scaling and latency.

## Evidence index

The 47 links below follow the repository filenames. Earlier setup, import and menu screenshots document development milestones. Later geographic and bonus checks extend those earlier versions. The CLI results above also draw on local terminal transcripts.

<details>
<summary>Environment and dataset · 13 screenshots</summary>

- [01 Environment Setup](docs/evidence/01_Environment_Setup_PASS.png)
- [02 Python Interpreter](docs/evidence/02_Python_Interpreter_PASS.png)
- [03 Database Libraries](docs/evidence/03_Database_Libraries_PASS.png)
- [04 Environment GitHub Sync](docs/evidence/04_Environment_GitHub_Sync_PASS.png)
- [05 Docker Containers](docs/evidence/05_Docker_Containers_PASS.png)
- [06 Database Connections](docs/evidence/06_Database_Connections_PASS.png)
- [07 Dataset Generation](docs/evidence/07_Dataset_Generation_PASS.png)
- [07B 01 Review Generation Statistics](docs/evidence/07B_01_Review_Generation_Statistics_PASS.png)
- [07B 02 Review Distribution By Site](docs/evidence/07B_02_Review_Distribution_By_Site.png)
- [07B 03 Review And Dataset Validation](docs/evidence/07B_03_Review_And_Dataset_Validation_PASS.png)
- [07B Review Generation Validation](docs/evidence/07B_Review_Generation_Validation_PASS.png)
- [07C Docker Database Services RUNNING](docs/evidence/07C_Docker_Database_Services_RUNNING.png)
- [07G Geographic Dataset Validation](docs/evidence/07G_Geographic_Dataset_Validation_PASS.png)

</details>

<details>
<summary>MongoDB and Neo4j · 7 screenshots</summary>

- [08 MongoDB Data Import CRUD](docs/evidence/08_MongoDB_Data_Import_CRUD_PASS.png)
- [09 MongoDB Complex Query](docs/evidence/09_MongoDB_Complex_Query_PASS.png)
- [09G MongoDB Geographic Import](docs/evidence/09G_MongoDB_Geographic_Import_PASS.png)
- [10 MongoDB Indexing](docs/evidence/10_MongoDB_Indexing_PASS.png)
- [14G Neo4j Geographical Validation](docs/evidence/14G_Neo4j_Geographical_Validation_PASS.png)
- [15 Neo4j Geographic Graph](docs/evidence/15_Neo4j_Geographic_Graph_PASS.png)
- [15B Neo4j Calculated Distances](docs/evidence/15B_Neo4j_Calculated_Distances_PASS.png)

</details>

<details>
<summary>Redis, integration and CLI · 10 screenshots</summary>

- [16A Redis Connection Cache CRUD](docs/evidence/16A_Redis_Connection_Cache_CRUD_PASS.png)
- [16B Redis Popular Sites TTL](docs/evidence/16B_Redis_Popular_Sites_TTL_PASS.png)
- [16C Redis Complex Query Indexing](docs/evidence/16C_Redis_Complex_Query_Indexing_PASS.png)
- [17A Integration Read](docs/evidence/17A_Integration_Read_PASS.png)
- [17B Integration Write Consistency](docs/evidence/17B_Integration_Write_Consistency_PASS.png)
- [17C Integration Compensation Final](docs/evidence/17C_Integration_Compensation_Final_PASS.png)
- [18D CLI Interactive Menu](docs/evidence/18D_CLI_Interactive_Menu.png)
- [18E CLI Safe Update](docs/evidence/18E_CLI_Safe_Update_PASS.png)
- [18H Option 9 Acceptance](docs/evidence/18H_Option9_Acceptance_PASS.png)
- [18I Final CLI Regression](docs/evidence/18I_Final_CLI_Regression_PASS.png)

</details>

<details>
<summary>Bonus 1 · Recommendations · 4 screenshots</summary>

- [21A Option 10 Safe Installation](docs/evidence/21A_Option10_Safe_Installation_PASS.png)
- [21B Option 10 Offline Acceptance](docs/evidence/21B_Option10_Offline_Acceptance_PASS.png)
- [21C Option 10 Live Recommendations](docs/evidence/21C_Option10_Live_Recommendations_PASS.png)
- [21D Option 10 Live Validation](docs/evidence/21D_Option10_Live_Validation_PASS.png)

</details>

<details>
<summary>Bonus 2 · Replica set · 13 screenshots</summary>

- [22A Cluster Resource Baseline](docs/evidence/22A_Cluster_Resource_Baseline.png)
- [22B Replica Set Environment Check](docs/evidence/22B_Replica_Set_Environment_Check_PASS.png)
- [22C MongoDB Replica Containers Healthy](docs/evidence/22C_MongoDB_Replica_Containers_Healthy_PASS.png)
- [22D Replica Set Initialization Election](docs/evidence/22D_Replica_Set_Initialization_Election_PASS.png)
- [22E Data Replication Verification](docs/evidence/22E_Data_Replication_Verification_PASS.png)
- [22F Majority Write Concern](docs/evidence/22F_Majority_Write_Concern_PASS.png)
- [22G 01 Pre Failover Validation](docs/evidence/22G_01_Pre_Failover_Validation_PASS.png)
- [22G 02 Primary Controlled Shutdown](docs/evidence/22G_02_Primary_Controlled_Shutdown_PASS.png)
- [22G 03 Automatic Failover Election](docs/evidence/22G_03_Automatic_Failover_Election_PASS.png)
- [22H 01 Data Integrity After Failover](docs/evidence/22H_01_Data_Integrity_After_Failover_PASS.png)
- [22H 02 Majority Write After Failover](docs/evidence/22H_02_Majority_Write_After_Failover_PASS.png)
- [22H 03 Post Failover Replication](docs/evidence/22H_03_Post_Failover_Replication_PASS.png)
- [22I 01 Final Replica Recovery](docs/evidence/22I_01_Final_Replica_Recovery_PASS.png)

</details>
