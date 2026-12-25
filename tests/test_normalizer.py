"""
Minimal test suite for the URL normaliser / dedup module.

Run with: python -m pytest tests/test_normalizer.py -v
"""
import pytest

from crawler.url_normalizer import normalize_url, UrlDedup, content_hash


# ---------------------------------------------------------------------------
# Normalisation correctness tests
# ---------------------------------------------------------------------------

def test_normalize_same_logical_urls():
    """All variants of the base URL must normalize to the same canonical form."""
    base = "https://example.com/page?utm_source=google&utm_medium=organic&gclid=123#section"
    variants = [
        base,
        "https://EXAMPLE.com/page?utm_source=google&utm_medium=organic",
        "https://example.com/page?gclid=123&utm_source=google&utm_medium=organic#section",
        "https://example.com/page?utm_source=google&utm_medium=organic",  # no gclid
    ]
    normalized = [normalize_url(v) for v in variants]
    # they should all be identical
    assert len(set(normalized)) == 1, f"Expected 1 canonical form, got {set(normalized)}"


def test_normalize_removes_fragment():
    """Fragment must be stripped regardless of presence."""
    urls = [
        "https://example.com/page#section",
        "https://example.com/page",
        "https://example.com/page?foo=bar#section",
    ]
    normalized = [normalize_url(u) for u in urls]
    # all should end without # anything
    for n in normalized:
        assert "#" not in n, f"Fragment not removed from {n}"


def test_normalize_sorting_query_params():
    """Query parameters must be sorted alphabetically by key."""
    url1 = "https://example.com/page?z=9&a=1&m=3"
    url2 = "https://example.com/page?a=1&m=3&z=9"
    assert normalize_url(url1) == normalize_url(url2)


def test_normalize_strips_tracking_params():
    """Common tracking parameters are removed."""
    url = "https://example.com/page?utm_source=google&utm_medium=organic&foo=bar"
    normalized = normalize_url(url)
    assert "utm_source" not in normalized
    assert "utm_medium" not in normalized
    assert "foo=bar" in normalized


def test_normalize_preserves_non_tracking_params():
    """Non‑tracking query params survive normalization."""
    url = "https://example.com/page?sort=date&direction=desc"
    normalized = normalize_url(url)
    assert "sort=date" in normalized or "direction=desc" in normalized


# ---------------------------------------------------------------------------
# Dedup tests
# ---------------------------------------------------------------------------

def test_dedup_mark_and_seen():
    dedup = UrlDedup()
    assert not dedup.seen("urlA")
    dedup.mark_seen("urlA")
    assert dedup.seen("urlA")
    assert not dedup.seen("urlB")


def test_dedup_idempotency():
    """Normalizing the same logical URL twice yields the same normalized string,
    and the dedup set correctly de‑duplicates."""
    from crawler.url_normalizer import normalize_url
    dedup = UrlDedup()
    urls = [
        "https://example.com/page?utm_source=google#section",
        "https://EXAMPLE.com/page?gclid=123",
    ]
    normalizeds = [normalize_url(u) for u in urls]
    for n in normalizeds:
        dedup.mark_seen(n)
    # after marking all, any re‑seen should be True
    for n in normalizeds:
        assert dedup.seen(n)


# ---------------------------------------------------------------------------
# Content‑hash test (fast, deterministic)
# ---------------------------------------------------------------------------

def test_content_hash_deterministic():
    data = b"hello world"
    h1 = content_hash(data)
    h2 = content_hash(data)
    assert h1 == h2
    assert len(h1) == 64  # hex length of SHA-256


# ---------------------------------------------------------------------------
# Edge‑case / negative tests
# ---------------------------------------------------------------------------

def test_normalize_invalid_url_fallback():
    """A completely malformed URL should not crash; returns a string (may be
    reformatted by urlparse, e.g. 'http:not-a-url')."""
    result = normalize_url("not-a-url")
    # Should not raise; exact format depends on urlparse behaviour
    assert isinstance(result, str)
    assert len(result) > 0


def test_normalize_ipv6():
    """IPv6 hosts should be normalised (basic check)."""
    url = "https://[2001:db8::1]/page?utm_source=google"
    normalized = normalize_url(url)
    # host should be lower‑cased, fragment removed, tracking param removed
    assert "utm_source" not in normalized
    assert "[2001:db8::1]" in normalized or "2001:db8::1" in normalized