# Web Crawler Architecture

## 1. How This Architecture Was Formed

This architecture is designed around one core insight: **crawling billions of pages politely is simultaneously a graph traversal problem, a queue management problem, and a rate-limiting problem.** You cannot solve it with a simple recursive function or a single Python list. The design evolved from three constraints:

| Constraint | Implication | Design Response |
|---|---|---|
| 1B pages/month (~385 pages/sec avg, 5k/sec peak) | Storage and bandwidth dominate, not CPU | Content hash dedup, S3 object storage, async I/O |
| 100M pending URL frontier | Cannot live in one Python list | Redis Sorted Sets for priority frontier |
| Same page appears with tracking params, fragments, different orderings | Duplicate URLs waste bandwidth and storage | URL normalization + Bloom filter + exact dedup |

### Core Design Decision: Two-Level Frontier

Instead of one queue, the frontier is **two levels**:

```
Seed URLs -> URL Frontier (Priority + Politeness) -> Fetcher Workers -> Parser -> Content Store (S3)
                    ^                                            |
                    |                                            v
              Dedup (Bloom + Hash) <- Link Extractor <- DNS Cache + robots.txt Cache
```

**Priority queues** handle *importance*: news homepage and high PageRank pages go first; random deep pages go to low priority. Scored by importance, freshness, and change frequency.

**Politeness queues** handle *host rate limits*: one queue per host/domain with a delay between fetches (e.g., 1 request/sec per domain). A worker picks a host whose delay has expired — not just the next URL overall.

This connects **heap** (priority), **queue** (politeness), and **rate limiter** (per-host delay) in one system.

---

## 2. High-Level Design

### Component Diagram

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                          CLIENT / CONTROL LAYER                              │
│  POST /crawl {seed_url, max_pages}     GET /status                          │
│  GET /resume      POST /ask {question}                                        │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                    URL FRONTIER (Redis Sorted Sets)                          │
│  • Priority ZSET: score = importance + freshness_decay                      │
│  • Per-host ready time: politeness delay (1 req/sec/domain default)        │
│  • Worker picks host whose delay expired                                     │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                      DEDUP LAYER                                            │
│  • Bloom Filter (RedisBloom): fast probable check                          │
│  • Exact Set (Redis SET): definitive membership                            │
│  • Content Hash (SHA-256/SimHash): skip duplicate bodies                   │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                    FETCHER WORKERS (asyncio + httpx)                        │
│  • 50 concurrent fetches per worker (semaphore)                            │
│  • 5 sec timeout, 2MB max HTML, text/html only                             │
│  • DNS cache with TTL (avoid killing DNS servers)                          │
│  • robots.txt: fetched once per host, cached 24h, obey disallow + delay    │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                    PARSER + LINK EXTRACTOR                                  │
│  • Extract title, text, outgoing links                                      │
│  • Filter: skip mailto:, javascript:, login/logout, >4 query params        │
│  • Priority: source importance / outgoing links (mini PageRank)             │
│  • Push new URLs to frontier AFTER dedup check                              │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                    STORAGE + FRESHNESS                                      │
│  • Raw HTML in S3 keyed by content hash                                     │
│  • Metadata in Postgres: url, host, content_hash, fetched_at, status       │
│  • Recrawl: news hourly, product daily, static monthly                      │
│  • Kafka queue for indexing (separate system)                               │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 3. URL Normalization & Dedup (Implemented)

This is the **only fully implemented subsystem** in this repository.

### Normalization Pipeline

```
Raw URL
    │
    ▼
1. Parse with urllib.parse.urlparse
    │
    ▼
2. Lowercase scheme + host (EXAMPLE.com -> example.com)
    │
    ▼
3. Remove fragment (#section, #footer)
    │
    ▼
4. Strip default ports (:80 for http, :443 for https)
    │
    ▼
5. Parse query string, sort keys alphabetically
    │
    ▼
6. Strip tracking params: utm_source, utm_medium, utm_campaign,
   utm_term, utm_content, gclid, fbclid, msclkid, dclid, ref, src,
   medium, campaign, content, term
    │
    ▼
7. Reconstruct: scheme://host:port/path?sorted_query
    │
    ▼
Canonical normalized URL
```

### Dedup Strategy

| Tier | Technology | Speed | Accuracy | Purpose |
|---|---|---|---|---|
| Tier 1 | Bloom Filter / In-memory set | <1ms | Probable (false positives possible) | Fast pre-check, avoid DB lookup for most new URLs |
| Tier 2 | Redis SET / PostgreSQL UNIQUE | <5-20ms | Exact | Definitive membership check for Bloom positives |

**Key property:** Bloom says "definitely not seen" or "maybe seen." It never says "definitely seen" incorrectly — so you never skip a genuinely new URL due to Bloom false negatives. False positives mean you occasionally skip a URL you hadn't seen (acceptable trade-off at scale).

---

## 4. Requirements, Capacity, Trade-offs

### 4.1 Requirements

**Functional:**
- Start from seed URLs, follow links, download pages, extract new links, repeat
- Crawl 1B pages/month (~385 pages/sec average, 5k/sec peak)
- Respect `http://robots.txt` — fetch once per host, cache 24h, obey disallow rules and crawl-delay
- Do not hammer one website — per-host politeness delay (1 req/sec default)
- Handle slow, broken, or malicious pages — timeouts, size limits, content-type filtering
- Ignore duplicates and spam traps — URL normalization + content hash dedup

**Non-Functional:**
- Async I/O, not thread-per-page (one asyncio worker holds 500 concurrent fetches)
- Politeness and coverage over raw speed
- Crawl small blogs tomorrow; never take a site down or get IP blocked
- Separate crawling from indexing (never index synchronously in the fetcher)

### 4.2 Capacity

| Metric | Value |
|---|---|
| Pages per month | 1B (~385/sec avg) |
| Peak pages per second | 5k/sec |
| Average page size | 100KB compressed |
| Total raw HTML storage | 100TB |
| URL frontier capacity | 100M pending URLs (Redis) |
| Concurrent fetches per worker | 50-500 (asyncio semaphore) |
| Per-host rate limit | 1 request/sec (configurable) |
| robots.txt cache TTL | 24 hours |
| DNS cache TTL | Configurable (default minutes-hours) |
| Fetch timeout | 5 seconds |
| Max HTML size | 2MB |

### 4.3 Trade-offs

| Decision | What We Gained | What We Sacrificed |
|---|---|---|
| Politness over speed | Won't get IP blocked; won't take sites down | Small blogs crawled tomorrow instead of today |
| Bloom filter dedup | ~1000x less memory than exact set at scale | ~0.1-1% of new URLs silently skipped (false positives) |
| Async I/O (not threads) | 500 concurrent fetches per worker | More complex error handling; no CPU-bound parsing parallelism |
| Separate crawling from indexing | Indexer can scale independently; fetcher stays fast | Slight latency between crawl and index availability |
| Content hash dedup | Two URLs with identical content stored once | Near-duplicates need SimHash (not yet implemented) |
| 1 req/sec per host | Safe for most sites; respects robots.txt | Slow for sites with 10M URLs (takes ~115 days at 1/sec) |

---

## 5. Bottlenecks & Mitigations

| Bottleneck | Risk | Mitigation |
|---|---|---|
| **Duplicate URLs** | Same page with tracking params, fragments, different param orderings | URL normalization + Bloom filter + exact dedup |
| **Hot host** | 10M URLs from one domain fetched in parallel → banned | Per-host politeness queue; 1 req/sec delay |
| **Traps** | Calendar pages with infinite dates, session IDs, link farms | Max depth, max URLs per host, skip URLs with >4 query params |
| **Slow servers** | Hold worker forever | 5 sec timeout; size limits; only text/html |
| **DNS overload** | Resolving same domain 10k times | DNS cache with TTL |

---

## 6. Resumability Design

All crawl state lives in Redis + PostgreSQL, not in worker memory:

```
Crawler Startup:
1. Load Redis Set `crawled_urls` — all already-fetched normalized URLs
2. Load Redis Sorted Set `frontier` — pending URLs with priority scores
3. Load PostgreSQL `crawled_pages` — metadata for recrawl scheduling
4. Resume from remaining priority entries in frontier

During Crawl:
5. Normalize URL → SISMEMBER crawled_urls → if YES, skip
6. Fetch → mark_seen in Redis → store metadata in Postgres
7. Extract links → normalize → dedup → push to frontier

After Crash/Restart:
8. State fully recovered from Redis + Postgres — no data loss
9. In-flight URLs (fetched but not marked_seen) may be re-fetched — acceptable (idempotent)
```

**At-least-once + idempotent consumer:** A URL may be crawled twice if a worker crashes after fetch but before marking_seen. This is fine because fetches are idempotent and content_hash prevents indexing duplicates.

---

## 7. Extensibility Path

| Phase | Component | Status |
|---|---|---|
| Phase 1 | URL normalization + dedup (in-memory) | ✅ Implemented |
| Phase 2 | Redis-backed dedup + frontier | 📋 Planned |
| Phase 3 | Async fetcher + robots.txt + politeness | 📋 Planned |
| Phase 4 | Parser + link extraction + Postgres storage | 📋 Planned |
| Phase 5 | Content hash dedup + S3 storage | 📋 Planned |
| Phase 6 | FastAPI control API + dashboard | 📋 Planned |
| Phase 7 | Distributed workers + Kafka indexing | 📋 Future |

---

## 8. Folder Structure

```
Web Crawler/
├── PRD.md                    # Product Requirements Document
├── ARCHITECTURE.md           # High-level design (this file)
├── README.md                 # Installation, usage, examples, real-world posts
├── AGENTIC_AI.md             # Agentic AI integration analysis
├── crawler/
│   ├── __init__.py
│   ├── url_normalizer.py     # URL normalization + dedup (implemented)
│   ├── __pycache__/
├── tests/
│   ├── __init__.py
│   ├── test_normalizer.py    # 10 tests, all passing
│   ├── __pycache__/
└── .pytest_cache/
```
