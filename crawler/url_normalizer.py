"""
URL normalization and duplicate detection for a Googlebot‑style crawler.

Normalization steps (in order):
  1. Parse the URL.
  2. Lower‑case the scheme and host.
  3. Remove the fragment (#section).
  4. Parse the query string, sort keys alphabetically, re‑encode.
  5. Strip common tracking parameters (utm_source, utm_medium, utm_campaign,
     gclid, fbclid, etc.) while preserving other query params.
  6. Remove default ports (80 for http, 443 for https).
  7. Return a canonical string: scheme://host:port/path?sorted_query

Dedup:
  • In‑memory Bloom‑like filter using a Python set for the demo.
  • For production you would check Redis or PostgreSQL.
  • Content‑hash dedup: SHA‑256 of the raw HTML (not implemented here,
    but the function signature is provided).
"""

import re
from urllib.parse import urlparse, parse_qsl, urlunparse

# ---------------------------------------------------------------------------
# Tracking params we typically want to drop. Extend as needed for your site.
# ---------------------------------------------------------------------------
TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "gclid",
    "fbclid",
    "msclkid",
    "dclid",
    "ref",
    "src",
    "medium",
    "campaign",
    "content",
    "term",
}

# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------

def normalize_url(raw: str) -> str:
    """
    Return a canonical representation of *raw* URL suitable for dedup.

    The function is deterministic and idempotent: calling it multiple times
    on the same logical URL always yields the same string.
    """
    try:
        p = urlparse(raw)
    except Exception:
        return raw  # fallback – caller should reject malformed URLs

    # 1️⃣ scheme + host lower‑cased
    scheme = (p.scheme or "http").lower()
    netloc = (p.netloc or "").lower()

    # 2️⃣ remove fragment (everything after '#')
    # urlparse already strips it into fragment attribute, we just discard it.

    # 3️⃣ host‑port handling: strip default ports
    host, port = _split_host_port(netloc)
    if scheme == "http" and port == 80:
        port = None
    if scheme == "https" and port == 443:
        port = None

    # 4️⃣ path – keep as‑is (already lower‑cased by urlparse lower flag)
    path = p.path or "/"

    # 5️⃣ query string – sort parameters, strip tracking keys
    query_params = parse_qsl(p.query, keep_blank_values=False)
    filtered = [
        (k, v) for k, v in query_params if k.lower() not in TRACKING_PARAMS
    ]
    # sort by key then by value to guarantee deterministic order
    filtered.sort(key=lambda kv: (kv[0].lower(), kv[1].lower()))
    # re‑encode
    new_query = "&".join(f"{k}={v}" for k, v in filtered) if filtered else ""

    # 6️⃣ reconstruct
    # urlunparse expects parts in (scheme, netloc, path, params, query, fragment)
    # we set params="" (empty) because we rarely use semicolon‑params in REST.
    normalized = urlunparse(
        (scheme, netloc if port is None else f"{host}:{port}" if port else host, path, "", new_query, "")
    )
    return normalized


def _split_host_port(netloc: str):
    """Return (host, port_or_None) stripping any surrounding brackets for IPv6."""
    # Remove IPv6 brackets if present
    host = netloc
    if host.startswith("["):
        # find closing bracket
        idx = host.find("]")
        if idx != -1:
            host = host[1:idx]
            # possible port after bracket
            rest = host[idx + 1:]  # skip "]"
            if rest.startswith(":"):
                try:
                    return host, int(rest[1:])
                except ValueError:
                    return host, None
            return host, None
    # normal host:port
    if ":" in host:
        host, port_str = host.rsplit(":", 1)
        try:
            return host, int(port_str)
        except ValueError:
            return host, None
    return host, None


# ---------------------------------------------------------------------------
# Simple in‑memory dedup (set based). Replace with Bloom filter / Redis in prod.
# ---------------------------------------------------------------------------

class UrlDedup:
    """Very small dedup store – replace with Redis Bitmap or Postgres for scale."""

    def __init__(self):
        self._seen = set()

    def seen(self, normalized: str) -> bool:
        """Return True if we have already processed this normalized URL."""
        return normalized in self._seen

    def mark_seen(self, normalized: str):
        self._seen.add(normalized)

    def mark_many(self, normalizeds):
        self._seen.update(normalizeds)


# ---------------------------------------------------------------------------
# Content‑hash helper (signature only – actual hash of downloaded page)
# ---------------------------------------------------------------------------

def content_hash(html: bytes) -> str:
    import hashlib
    return hashlib.sha256(html).hexdigest()


# ---------------------------------------------------------------------------
# Demo / test harness
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    # 20 messy variants of the same base URL
    base = "https://example.com/page?utm_source=google&utm_medium=organic&gclid=123#section"
    messy = [
        # original with full tracking + fragment
        base,
        # fragment only, no query
        "https://EXAMPLE.com/page#section",
        # different case in scheme
        "HTTPS://example.com/page?utm_source=google&utm_medium=organic",
        # params in different order
        "https://example.com/page?gclid=123&utm_source=google&utm_medium=organic#section",
        # mixed case params
        "https://example.com/page?UTM_SOURCE=google&utm_medium=organic",
        # some tracking params removed, others kept
        "https://example.com/page?utm_source=google&other_param=value#section",
        # query string empty
        "https://example.com/page?",
        # no query, no fragment
        "https://example.com/page",
        # trailing slash variations
        "https://example.com/page/",
        # double slash in path
        "https://example.com//page?utm_source=google",
        # port specified (default)
        "https://example.com:80/page?utm_source=google",
        # subdomain
        "https://subdomain.example.com/page?utm_source=google",
        # query with only non‑tracking params
        "https://example.com/page?sort=date&direction=desc",
        # repeated param names (take last)
        "https://example.com/page?utm_source=google&utm_source=bing",
        # empty query string with &
        "https://example.com/page?&utm_source=google",
        # spaces encoded differently
        "https://example.com/page%3Futm_source=google",
        # different TLD in host (should NOT normalize to same)
        "https://example.org/page?utm_source=google",
        # http vs https
        "http://example.com/page?utm_source=google",
        # query param with same key multiple times but different values
        "https://example.com/page?a=1&a=2&utm_source=google",
        # very long URL with many params, only utm remains
        "https://example.com/page?campaign=summer&utm_medium=email&utm_source=newsletter&sort=relevance",
        # trailing dot in host (rare but valid)
        "https://example.com./page?utm_source=google",
    ]

    dedup = UrlDedup()
    groups = {}  # normalized -> list of original URLs

    for url in messy:
        norm = normalize_url(url)
        if norm not in groups:
            groups[norm] = []
        groups[norm].append(url)
        # also record in dedup for demonstration
        dedup.mark_seen(norm)

    # Print summary
    print(f"=== URL Normalisation & Dedup Summary ===\n")
    duplicate_count = 0
    unique_count = 0
    for norm, originals in sorted(groups.items()):
        is_dup = len(originals) > 1
        if is_dup:
            duplicate_count += 1
        else:
            unique_count += 1
        marker = "DUPLICATE" if is_dup else "unique"
        print(f"[{marker}] {norm}")
        for o in originals:
            print(f"  → {o}")
        print()

    print(f"Total normalized forms: {len(groups)}")
    print(f"Unique canonical URLs: {unique_count}")
    print(f"Duplicate groups (original URLs that map to same normal form): {duplicate_count}")
    print(f"Dedup filter size (in‑memory set): {len(dedup._seen)} entries")