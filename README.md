# Web Crawler — Googlebot-Style URL Normalization & Dedup

A production-ready URL normalization and deduplication subsystem for a Googlebot-style web crawler. Built as the foundation of a polite, distributed web crawler that respects `robots.txt`, avoids duplicate fetches, and scales to billions of pages.

> **Status:** URL normalization + dedup layer implemented and tested. Full crawler (frontier, fetcher, parser, storage) is architected and documented, ready for implementation.

---

## Table of Contents

- [Tech Stack](#tech-stack)
- [Architecture Overview](#architecture-overview)
- [Requirements, Capacity & Trade-offs](#requirements-capacity--trade-offs)
- [Installation](#installation)
- [Usage](#usage)
- [Example: 20 Messy URL Variants](#example-20-messy-url-variants)
- [Real-World Use Cases](#real-world-use-cases)
- [Agentic AI Integration](#agentic-ai-integration)
- [Social Media Posts](#social-media-posts)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License](#license)

---

## Tech Stack

| Layer | Technology | Purpose |
|---|---|---|
| **Language** | Python 3.11+ | Core implementation |
| **Testing** | pytest | Unit testing (10 tests, all passing) |
| **URL Parsing** | Python stdlib `urllib.parse` | URL parsing, reconstruction |
| **Hashing** | `hashlib` (SHA-256) | Content hash dedup |
| **Dedup (demo)** | Python `set` | In-memory seen-URL tracking |
| **Dedup (production)** | Redis SET + RedisBloom | Distributed, memory-efficient dedup |
| **Frontier** | Redis Sorted Sets | Priority + politeness queues |
| **Metadata** | PostgreSQL | `url, host, content_hash, fetched_at, status, next_crawl_at` |
| **Storage** | S3 / Object Storage | Raw HTML keyed by content hash |
| **API** | FastAPI | Control API (`POST /crawl`, `GET /status`, etc.) |
| **Fetching** | asyncio + httpx | Async I/O, 50-500 concurrent fetches |
| **robots.txt** | `urllib.robotparser` | Compliance, 24h cache |
| **Dashboard** | Next.js (planned) | Pages crawled, queue size, pages/sec, top hosts |

---

## Architecture Overview

This crawler is built around the insight that **crawling billions of pages politely is a graph, queue, and rate-limiting problem in one.** You cannot solve it with a simple recursive function or a single Python list.

### Two-Level Frontier

```
Seed URLs -> URL Frontier (Priority + Politeness) -> Fetcher Workers -> Parser -> Content Store (S3)
                    ^                                            |
                    |                                            v
              Dedup (Bloom + Hash) <- Link Extractor <- DNS Cache + robots.txt Cache
```

| Level | Purpose | Technology |
|---|---|---|
| **Priority Queue** | Important pages first (news homepage, high PageRank) | Redis Sorted Set |
| **Politeness Queue** | One queue per host, 1 req/sec delay | Per-host ready time in Redis |
| **Dedup** | Never crawl same page twice | Bloom filter + exact set + content hash |
| **Fetcher** | Async, non-blocking I/O | asyncio + httpx |
| **robots.txt** | Obey disallow rules + crawl-delay | `urllib.robotparser`, 24h cache |

See [`ARCHITECTURE.md`](ARCHITECTURE.md) for the complete high-level design, including component diagrams, resumability, and extensibility path.

---

## Requirements, Capacity & Trade-offs

### Requirements

- Start from seed URLs, follow links, download pages, extract new links, repeat
- Crawl 1B pages/month (~385 pages/sec average, 5k/sec peak)
- Respect `http://robots.txt` — fetch once per host, cache 24h, obey disallow + crawl-delay
- Do not hammer one website — per-host politeness delay (1 req/sec default)
- Handle slow, broken, or malicious pages — timeouts, size limits, content-type filtering
- Ignore duplicates and spam traps — URL normalization + content hash dedup

### Capacity

| Metric | Value |
|---|---|
| Pages per month | 1B (~385/sec avg) |
| Peak pages/sec | 5k/sec |
| Average page size | 100KB compressed |
| Total raw HTML | 100TB |
| URL frontier | 100M pending URLs (Redis) |
| Concurrent fetches/worker | 50-500 |
| Per-host rate limit | 1 req/sec |
| Fetch timeout | 5 seconds |
| Max HTML size | 2MB |

### Trade-offs

| Decision | Gained | Sacrificed |
|---|---|---|
| Politeness over speed | Won't get IP blocked | Small blogs crawled tomorrow |
| Bloom filter dedup | ~1000x less memory at scale | ~0.1-1% new URLs silently skipped |
| Async I/O | 500 concurrent fetches/worker | More complex error handling |
| Separate crawling from indexing | Indexer scales independently | Slight crawl-to-index latency |

---

## Installation

```bash
# Clone the repository
git clone <your-repo-url>
cd "Web Crawler"

# Create virtual environment
python -m venv .venv
source .venv/bin/activate  # Linux/Mac
# or: .venv\Scripts\activate  # Windows

# Install dependencies
pip install -r requirements.txt  # pytest is the only current dependency

# Run tests
python -m pytest tests/test_normalizer.py -v
```

### Current Dependencies

```
pytest>=7.0.0
```

### Planned Dependencies (Phase 2+)

```
redis>=5.0.0
httpx>=0.27.0
fastapi>=0.100.0
asyncpg>=0.29.0  # or psycopg2-binary
boto3>=1.34.0    # S3 storage
```

---

## Usage

### URL Normalization (Implemented)

```python
from crawler.url_normalizer import normalize_url, UrlDedup, content_hash

# Normalize a messy URL
url = "https://EXAMPLE.com/page?utm_source=google&gclid=123#section"
normalized = normalize_url(url)
# Result: 'https://example.com/page'

# Check if URL has been seen
dedup = UrlDedup()
if not dedup.seen(normalized):
    dedup.mark_seen(normalized)
    # Proceed to fetch...

# Content hash for dedup of downloaded HTML
html = b"<html>...</html>"
hash_value = content_hash(html)  # SHA-256 hex digest
```

### Run the Demo (20 Messy URL Variants)

```bash
python crawler/url_normalizer.py
```

Output shows how 20 messy variants collapse into 13 canonical forms, with 1 duplicate group (8 variants → 1 canonical URL).

### Run Tests

```bash
python -m pytest tests/test_normalizer.py -v
```

**All 10 tests pass:**
- Same logical URLs normalize identically
- Fragments (`#section`) removed
- Query parameters sorted alphabetically
- Tracking parameters stripped (`utm_source`, `gclid`, etc.)
- Non-tracking parameters preserved
- Dedup mark/seen idempotency
- Content hash deterministic (SHA-256)
- Invalid URL fallback (no crash)
- IPv6 host normalization

---

## Example: 20 Messy URL Variants

The `if __name__ == "__main__"` block in `crawler/url_normalizer.py` tests 20 variants of the same base URL:

```
https://EXAMPLE.com/page?utm_source=google&utm_medium=organic&gclid=123#section
https://example.com/page#section
HTTPS://example.com/page?utm_source=google&utm_medium=organic
https://example.com/page?gclid=123&utm_source=google&utm_medium=organic#section
https://example.com/page?utm_source=google&utm_medium=organic
https://example.com/page?
https://example.com/page
https://example.com/page?utm_source=google&utm_source=bing
https://example.com/page?&utm_source=google
https://example.com/page%3Futm_source=google
https://example.com/page/
https://example.com//page?utm_source=google
https://example.com:80/page?utm_source=google
https://subdomain.example.com/page?utm_source=google
https://example.com/page?sort=date&direction=desc
https://example.com/page?utm_source=google&other_param=value#section
https://example.com/page?campaign=summer&utm_medium=email&utm_source=newsletter&sort=relevance
https://example.com./page?utm_source=google
http://example.com/page?utm_source=google
https://example.org/page?utm_source=google
```

**Result:** 13 normalized forms, 1 duplicate group (8 variants collapse to `https://example.com/page`), zero duplicate fetches.

### What Gets Stripped

| Input | Output | Why |
|---|---|---|
| `https://EXAMPLE.com/page?utm_source=google` | `https://example.com/page` | Host lowercased, tracking param removed |
| `https://example.com/page#section` | `https://example.com/page` | Fragment removed |
| `https://example.com/page?gclid=123&utm_source=google` | `https://example.com/page` | Both tracking params removed |
| `https://example.com/page?sort=date&direction=desc` | `https://example.com/page?direction=desc&sort=date` | Non-tracking params preserved, sorted |
| `https://example.com:80/page?utm_source=google` | `https://example.com/page` | Default port stripped, tracking param removed |
| `http://example.com/page?utm_source=google` | `http://example.com/page` | Scheme preserved (http≠https), tracking removed |

---

## Real-World Use Cases

This crawler foundation solves real business problems:

### 1. Price Monitoring (E-commerce)
Crawl competitor product pages daily, detect price changes, alert your pricing team.
- **Input:** Competitor seed URLs
- **Output:** Price change alerts, historical price tracking
- **Key feature:** Per-host politeness (won't get blocked by Amazon/eBay)

### 2. SEO Tools
Audit a website for broken links, missing meta tags, duplicate content.
- **Input:** Your own domain seed URL
- **Output:** Site map, broken link report, duplicate content detection
- **Key feature:** Content hash dedup finds identical pages under different URLs

### 3. Lead Generation
Crawl business directories, extract contact info, build prospect lists.
- **Input:** Industry-specific seed URLs
- **Output:** Cleaned contact database
- **Key feature:** URL normalization prevents re-crawling the same business listing

### 4. AI Training Data / RAG
Crawl documentation sites, clean text, chunk, embed in pgvector, answer questions with citations.
- **Input:** Product documentation seed URLs
- **Output:** Vector database for RAG (Retrieval-Augmented Generation)
- **Key feature:** `POST /ask` endpoint over crawled pages = Perplexity-style data product

### 5. Competitor Tracking
Monitor competitor blog posts, pricing pages, product launches.
- **Input:** Competitor domain seed URLs
- **Output:** Change detection alerts, content diff reports
- **Key feature:** Recrawl policy (news hourly, static monthly)

---

## Agentic AI Integration

### Does This Project Have Agentic AI?

**No — not yet.** The current implementation is a deterministic URL normalization and dedup subsystem. There is no LLM agent, no autonomous decision-making, and no agentic loop.

### Can It Be Made Agentic?

**Yes — strongly recommended.** Here's how to add agentic AI:

#### Option A: Crawler as Agent Tool (Immediate)

The crawler becomes a **tool** that an AI agent can call:

```
Agent: "Find all pricing pages on competitor.com and extract the pricing tiers."
Agent → POST /crawl {seed_url: "https://competitor.com/pricing", max_pages: 50}
Agent → Parse results → Extract pricing data → Summarize for user
```

#### Option B: Autonomous Crawl Agent (Medium)

An agent that manages the crawl itself:

```
Agent decides: which seeds to start, when to pause/resume, how to adjust
politness based on error rates, what to do with duplicate content,
which pages to recrawl based on change detection.
```

**Agent capabilities:**
- Adjust crawl priority based on content freshness
- Detect trap patterns automatically (infinite calendars, session IDs)
- Decide recrawl frequency from historical change rates
- Generate crawl reports and insights

#### Option C: RAG Pipeline (High Value)

Crawled pages → text extraction → chunking → embedding → pgvector → `POST /ask`:

```
User: "What is the return policy on competitor.com?"
Agent: Search vector DB → Find relevant crawled pages → Answer with citations
```

This is the data pipeline behind **Perplexity-style AI products** — AI startups actively hire for this.

### Recommended Agentic Roadmap

| Phase | Agentic Feature | Effort | Value |
|---|---|---|---|
| 1 | Crawler as callable tool for AI agents | Low | High |
| 2 | Autonomous crawl management (pause/resume, priority adjust) | Medium | High |
| 3 | RAG pipeline over crawled content (`POST /ask`) | Medium | Very High |
| 4 | Self-optimizing politeness (learn from error rates) | High | Medium |

See [`AGENTIC_AI.md`](AGENTIC_AI.md) for detailed integration design.

---

## Social Media Posts

### LinkedIn Post

```
🕷️ Built a Googlebot-style web crawler foundation — URL normalization + dedup layer that prevents duplicate fetches at scale.

Why this matters: Crawling 1B pages isn't just about fetching — it's a graph, queue, and rate-limiting problem in one. Same page appears with tracking params, fragments, and different orderings. Without normalization + dedup, you waste bandwidth and storage.

Key decisions:
✅ Two-level frontier: priority (importance) + politeness (1 req/sec per host)
✅ URL normalization: lowercase host, strip fragments, sort query params, remove tracking params (utm_source, gclid, etc.)
✅ Bloom filter + exact dedup: fast probable check, definitive exact check
✅ robots.txt compliance: cached 24h, obey disallow + crawl-delay
✅ Async I/O: 50-500 concurrent fetches per worker
✅ Resumable: state in Redis + PostgreSQL survives crashes

All 10 unit tests pass. 20 messy URL variants correctly collapse to 13 canonical forms with zero duplicate fetches.

#WebCrawler #BackendEngineering #Python #SystemDesign #DistributedSystems #SoftwareEngineering
```

### X / Twitter Post

```
Built a Googlebot-style URL crawler foundation in Python. 🕷️

Normalization + dedup that stops duplicate fetches:
• Strip tracking params (utm_source, gclid, fbclid)
• Remove fragments (#section)
• Sort query params alphabetically
• Lowercase host, strip default ports
• Bloom filter + exact dedup
• robots.txt compliant
• Async, politeness-aware

10/10 tests pass. 20 messy URLs → 13 canonical forms, zero dupes.

#Python #WebCrawler #Backend #SystemDesign #100DaysOfCode
```

### GitHub Release Description

```
## v0.1.0 — URL Normalization & Dedup

### What's New
- URL normalization: lowercase scheme/host, strip fragments, sort query params, strip tracking params, remove default ports
- Dedup: in-memory set-based seen-URL tracker (replaceable with Redis/PostgreSQL)
- Content hash: SHA-256 for duplicate body detection
- 10 pytest test cases, all passing
- Demo script with 20 messy URL variants

### Architecture
Two-level frontier (priority + politeness) designed for Googlebot-scale crawling. See ARCHITECTURE.md for full design.

### Next Steps
- Redis-backed distributed dedup + frontier
- Async fetcher with robots.txt compliance
- FastAPI control API
- PostgreSQL + S3 storage
```

---

## Roadmap

| Phase | Feature | Status |
|---|---|---|
| **Phase 1** | URL normalization + dedup (in-memory) | ✅ Done |
| **Phase 2** | Redis-backed dedup + frontier | 📋 Planned |
| **Phase 3** | Async fetcher + robots.txt + politeness | 📋 Planned |
| **Phase 4** | Parser + link extraction + Postgres storage | 📋 Planned |
| **Phase 5** | Content hash dedup + S3 storage | 📋 Planned |
| **Phase 6** | FastAPI control API + Next.js dashboard | 📋 Planned |
| **Phase 7** | Distributed workers + Kafka indexing | 📋 Future |
| **Phase 8** | Agentic AI integration (`POST /ask`, RAG) | 📋 Future |

---

## Contributing

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/your-feature`)
3. Add tests for new functionality
4. Ensure all existing tests pass (`python -m pytest tests/ -v`)
5. Commit with descriptive message
6. Open a Pull Request

### Code Style
- Python 3.11+, PEP 8
- Type hints where practical
- Docstrings on all public functions
- 100% test coverage for normalization logic

---

## License

MIT License. See LICENSE file (to be added).

---

## Citation

If you use this crawler in production or research, please cite:

```
Web Crawler — Googlebot-Style URL Normalization & Dedup
https://github.com/<your-username>/web-crawler
```

---

**Built with Python + asyncio + pytest. Designed for politeness, coverage, and resumability at scale.**