#!/usr/bin/env python3
"""
Crawl a website and build a JSON graph of all internal page-to-page links.

Usage:
  python3 crawl.py https://example.com                    # crawl with defaults
  python3 crawl.py https://example.com --limit 200        # limit to 200 pages
  python3 crawl.py https://example.com -o my_graph.json   # custom output file
"""

import argparse
import json
import re
import sys
import time
from collections import defaultdict
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

TIMEOUT = 15
DEFAULT_LIMIT = 600
DELAY = 0.3

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}

SKIP_EXT = (
    ".pdf", ".jpg", ".jpeg", ".png", ".gif", ".svg",
    ".css", ".js", ".zip", ".doc", ".docx", ".xml",
    ".ico", ".woff", ".woff2", ".ttf", ".eot",
    ".mp3", ".mp4", ".webm", ".mov",
)


def is_internal(url, domain):
    parsed = urlparse(url)
    return parsed.netloc == "" or domain in parsed.netloc


def normalize_url(url, base_url):
    parsed = urlparse(url)
    clean = parsed._replace(fragment="")
    result = clean.geturl()
    if result.endswith("/") and result != base_url + "/":
        result = result.rstrip("/")
    return result


def extract_title(soup):
    title_tag = soup.find("title")
    if title_tag:
        return title_tag.get_text(strip=True)[:100]
    h1 = soup.find("h1")
    if h1:
        return h1.get_text(strip=True)[:100]
    return ""


def classify_group(path):
    """Classify a URL path into a content group. Override this for your site."""
    path = path.lower()
    if "/blog" in path or "/post" in path or "/article" in path:
        return "blog"
    if "/doc" in path or "/guide" in path or "/how-to" in path or "/tutorial" in path:
        return "docs"
    if "/about" in path or "/team" in path or "/profile" in path or "/people" in path:
        return "about"
    if "/product" in path or "/feature" in path or "/pricing" in path:
        return "product"
    if "/api" in path or "/reference" in path:
        return "api"
    if "/legal" in path or "/privacy" in path or "/terms" in path:
        return "legal"
    if "/support" in path or "/help" in path or "/faq" in path:
        return "support"
    if "/news" in path or "/press" in path or "/release" in path:
        return "news"
    return "other"


def crawl(base_url, limit=DEFAULT_LIMIT, delay=DELAY):
    domain = urlparse(base_url).netloc
    visited = set()
    queue = {base_url}
    page_data = {}
    edges = []
    count = 0

    print(f"Crawling {base_url} (max {limit} pages)...", file=sys.stderr)

    while queue and count < limit:
        url = queue.pop()
        if url in visited:
            continue
        visited.add(url)
        count += 1

        if count % 50 == 0:
            print(f"  [{count}] {url}", file=sys.stderr)

        try:
            resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT,
                                allow_redirects=True)
            status = resp.status_code
            final_url = resp.url

            norm_url = normalize_url(url, base_url)
            norm_final = normalize_url(final_url, base_url)
            if (norm_final != norm_url and norm_final != norm_url + "/"
                    and norm_url != norm_final + "/"):
                if is_internal(norm_final, domain):
                    page_data[url] = {
                        "title": f"REDIRECT -> {norm_final}",
                        "status": status, "redirect": norm_final,
                    }
                    if norm_final not in visited:
                        queue.add(norm_final)
                    continue

            if "text/html" not in resp.headers.get("content-type", ""):
                page_data[url] = {"title": "(non-HTML)", "status": status}
                continue

            soup = BeautifulSoup(resp.text, "html.parser")
            title = extract_title(soup)
            page_data[url] = {"title": title, "status": status}

            for tag in soup.find_all("a", href=True):
                raw_href = tag["href"].strip()
                if raw_href.startswith(("mailto:", "tel:", "javascript:", "#")):
                    continue
                abs_url = normalize_url(urljoin(url, raw_href), base_url)
                if not abs_url.startswith(("http://", "https://")):
                    continue
                if not is_internal(abs_url, domain):
                    continue
                edges.append((url, abs_url))
                path = urlparse(abs_url).path.lower()
                if not any(path.endswith(ext) for ext in SKIP_EXT):
                    if abs_url not in visited:
                        queue.add(abs_url)

        except Exception as e:
            page_data[url] = {"title": f"ERROR: {str(e)[:60]}", "status": 0}

        time.sleep(delay)

    print(f"\nCrawled {count} pages, found {len(edges)} raw edges.", file=sys.stderr)
    return page_data, edges, base_url


def build_graph(page_data, edges, base_url):
    """Build the JSON graph structure from crawl results."""
    all_urls = set(page_data.keys())
    for src, tgt in edges:
        all_urls.add(src)
        all_urls.add(tgt)

    url_to_id = {}
    nodes = []
    for i, url in enumerate(sorted(all_urls)):
        url_to_id[url] = i
        info = page_data.get(url, {"title": "(not crawled)", "status": -1})
        path = urlparse(url).path or "/"
        nodes.append({
            "id": i,
            "url": url,
            "path": path,
            "title": info.get("title", ""),
            "status": info.get("status", -1),
            "group": classify_group(path),
        })

    # Compute degrees
    in_deg = defaultdict(int)
    out_deg = defaultdict(int)
    for src, tgt in edges:
        s = url_to_id.get(src)
        t = url_to_id.get(tgt)
        if s is not None and t is not None:
            out_deg[s] += 1
            in_deg[t] += 1

    for node in nodes:
        node["in_links"] = in_deg.get(node["id"], 0)
        node["out_links"] = out_deg.get(node["id"], 0)

    # Deduplicate edges
    seen = set()
    links = []
    for src, tgt in edges:
        s = url_to_id.get(src)
        t = url_to_id.get(tgt)
        if s is not None and t is not None and s != t:
            key = (s, t)
            if key not in seen:
                seen.add(key)
                links.append({"source": s, "target": t})

    return {
        "nodes": nodes,
        "links": links,
        "meta": {
            "base_url": base_url,
            "pages_crawled": len(page_data),
            "total_nodes": len(nodes),
            "total_links": len(links),
            "crawl_date": time.strftime("%Y-%m-%d %H:%M"),
        },
    }


def main():
    parser = argparse.ArgumentParser(
        description="Crawl a website and build a link graph JSON file."
    )
    parser.add_argument("url", help="Base URL to crawl (e.g., https://example.com)")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT,
                        help=f"Max pages to crawl (default: {DEFAULT_LIMIT})")
    parser.add_argument("-o", "--output", default="graph.json",
                        help="Output file (default: graph.json)")
    parser.add_argument("--delay", type=float, default=DELAY,
                        help=f"Delay between requests in seconds (default: {DELAY})")
    args = parser.parse_args()

    base_url = args.url.rstrip("/")
    page_data, edges, base_url = crawl(base_url, args.limit, args.delay)
    graph = build_graph(page_data, edges, base_url)

    with open(args.output, "w") as f:
        json.dump(graph, f)

    print(f"\nGraph written to {args.output}", file=sys.stderr)
    print(f"  {graph['meta']['total_nodes']} nodes, "
          f"{graph['meta']['total_links']} unique links", file=sys.stderr)


if __name__ == "__main__":
    main()
