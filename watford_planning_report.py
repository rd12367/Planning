#!/usr/bin/env python3
"""Generate a structured report for a Watford planning application reference.

Workflow:
1) Open public access portal
2) Search by application reference
3) Open first matched result
4) Visit documents tab and download available PDFs
5) Extract text and generate grouped summaries
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import re
from collections import defaultdict
from pathlib import Path
from typing import Iterable

from pypdf import PdfReader
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

BASE_URL = "https://pa.watford.gov.uk/publicaccess/"

CATEGORY_KEYWORDS = {
    "site_plans": ["site plan", "location plan", "block plan"],
    "proposed_plans": ["proposed", "as proposed", "new layout", "new elevation"],
    "existing_plans": ["existing", "as existing", "current layout", "current elevation"],
    "design_access": ["design and access", "statement", "planning statement", "heritage statement"],
}


@dataclasses.dataclass
class DocumentRecord:
    title: str
    url: str
    local_path: Path | None = None
    extracted_text: str = ""
    category: str = "other"


def normalise_reference(reference: str) -> str:
    cleaned = re.sub(r"\s+", "", reference)
    return cleaned.replace("/", "_")


def classify_document(title: str, text_sample: str) -> str:
    haystack = f"{title}\n{text_sample}".lower()
    for category, words in CATEGORY_KEYWORDS.items():
        if any(word in haystack for word in words):
            return category
    return "other"


def extract_pdf_text(pdf_path: Path, max_pages: int = 20) -> str:
    try:
        reader = PdfReader(str(pdf_path))
    except Exception as exc:  # noqa: BLE001
        return f"[Could not read PDF: {exc}]"

    text_chunks: list[str] = []
    for page in reader.pages[:max_pages]:
        try:
            text_chunks.append(page.extract_text() or "")
        except Exception as exc:  # noqa: BLE001
            text_chunks.append(f"[Page extraction error: {exc}]")

    combined = "\n".join(text_chunks)
    combined = re.sub(r"\n{3,}", "\n\n", combined)
    return combined.strip()


def simple_summary(text: str, max_points: int = 6) -> list[str]:
    if not text.strip():
        return ["No extractable text found."]

    sentences = re.split(r"(?<=[.!?])\s+", text)
    scored: list[tuple[int, str]] = []
    for sentence in sentences:
        s = sentence.strip().replace("\n", " ")
        if len(s) < 50:
            continue
        score = 0
        if re.search(r"\b(proposed|existing|site|elevation|layout|drawing|scale|boundary)\b", s, re.I):
            score += 2
        if re.search(r"\b(access|parking|landscape|materials|highway|flood|drainage)\b", s, re.I):
            score += 1
        score += min(len(s) // 80, 3)
        scored.append((score, s))

    scored.sort(key=lambda x: x[0], reverse=True)
    chosen = []
    seen = set()
    for _, sentence in scored:
        h = hashlib.sha1(sentence.encode("utf-8")).hexdigest()
        if h in seen:
            continue
        seen.add(h)
        chosen.append(sentence)
        if len(chosen) >= max_points:
            break

    if not chosen:
        return [text[:300] + ("..." if len(text) > 300 else "")]

    return chosen


def build_markdown_report(reference: str, documents: Iterable[DocumentRecord]) -> str:
    grouped: dict[str, list[DocumentRecord]] = defaultdict(list)
    for doc in documents:
        grouped[doc.category].append(doc)

    category_titles = {
        "site_plans": "Site Plans",
        "proposed_plans": "Proposed Plans",
        "existing_plans": "Existing Plans",
        "design_access": "Design & Access / Statements",
        "other": "Other Documents",
    }

    lines: list[str] = []
    lines.append(f"# Planning Application Report: {reference}")
    lines.append("")
    lines.append("## Executive Summary")
    lines.append(
        f"Processed **{sum(len(v) for v in grouped.values())}** document(s) from Watford Public Access and grouped by inferred type."
    )
    lines.append("")

    for key in ["site_plans", "proposed_plans", "existing_plans", "design_access", "other"]:
        docs = grouped.get(key, [])
        lines.append(f"## {category_titles[key]}")
        if not docs:
            lines.append("No documents identified in this category.")
            lines.append("")
            continue

        for i, doc in enumerate(docs, start=1):
            lines.append(f"### {i}. {doc.title}")
            lines.append(f"- Source: {doc.url}")
            if doc.local_path:
                lines.append(f"- Local file: `{doc.local_path.as_posix()}`")
            bullet_points = simple_summary(doc.extracted_text)
            lines.append("- Key points:")
            for point in bullet_points:
                lines.append(f"  - {point}")
            lines.append("")

    return "\n".join(lines).strip() + "\n"


def scrape_documents(reference: str, output_dir: Path, headless: bool = True) -> list[DocumentRecord]:
    output_dir.mkdir(parents=True, exist_ok=True)
    downloads_dir = output_dir / "downloads"
    downloads_dir.mkdir(parents=True, exist_ok=True)

    documents: list[DocumentRecord] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context(accept_downloads=True)
        page = context.new_page()

        page.goto(BASE_URL, wait_until="domcontentloaded")

        try:
            page.get_by_role("link", name=re.compile("Search", re.I)).first.click(timeout=7000)
        except PlaywrightTimeoutError:
            pass

        search_field = None
        candidates = [
            page.get_by_label(re.compile("Application Number", re.I)),
            page.locator("input[id*='applicationNumber']"),
            page.locator("input[name*='searchCriteria']"),
        ]
        for locator in candidates:
            if locator.count() > 0:
                search_field = locator.first
                break

        if search_field is None:
            browser.close()
            raise RuntimeError("Could not locate application reference search field.")

        search_field.fill(reference)

        submit_candidates = [
            page.get_by_role("button", name=re.compile("Search", re.I)),
            page.get_by_role("link", name=re.compile("Search", re.I)),
            page.locator("input[type='submit']"),
        ]
        for locator in submit_candidates:
            if locator.count() > 0:
                locator.first.click()
                break

        page.wait_for_load_state("domcontentloaded")
        page.wait_for_timeout(1200)

        results = page.locator("a").filter(has_text=re.compile(reference.replace("_", "/"), re.I))
        if results.count() == 0:
            results = page.locator("a").filter(has_text=re.compile(reference, re.I))

        if results.count() == 0:
            browser.close()
            raise RuntimeError(f"No results found for reference '{reference}'.")

        results.first.click()
        page.wait_for_load_state("domcontentloaded")

        docs_tab_candidates = [
            page.get_by_role("link", name=re.compile("Documents", re.I)),
            page.locator("a[href*='documents']"),
        ]
        for locator in docs_tab_candidates:
            if locator.count() > 0:
                locator.first.click()
                page.wait_for_load_state("domcontentloaded")
                page.wait_for_timeout(1000)
                break

        doc_links = page.locator("a[href*='document'], a[href*='.pdf'], a").filter(
            has_text=re.compile(r"(PDF|Download|Plan|Statement|Drawing)", re.I)
        )

        for idx in range(doc_links.count()):
            link = doc_links.nth(idx)
            title = (link.inner_text() or "Untitled Document").strip()
            href = link.get_attribute("href") or ""
            absolute_url = href if href.startswith("http") else page.url.rstrip("/") + "/" + href.lstrip("/")

            record = DocumentRecord(title=title, url=absolute_url)

            if ".pdf" in absolute_url.lower() or "document" in absolute_url.lower():
                try:
                    with page.expect_download(timeout=6000) as dl:
                        link.click()
                    download = dl.value
                    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", title)[:90] or f"doc_{idx}"
                    target = downloads_dir / f"{safe_name}.pdf"
                    download.save_as(str(target))
                    record.local_path = target
                    record.extracted_text = extract_pdf_text(target)
                except Exception:
                    # Keep record for traceability even if file could not be downloaded.
                    record.extracted_text = "[Download failed or non-downloadable document.]"

            record.category = classify_document(record.title, record.extracted_text[:1200])
            documents.append(record)

        browser.close()

    unique_by_url: dict[str, DocumentRecord] = {}
    for record in documents:
        unique_by_url[record.url] = record
    return list(unique_by_url.values())


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build a report for a Watford planning application reference.")
    parser.add_argument("--reference", required=True, help="Application reference number, e.g. 24_1234")
    parser.add_argument("--output-dir", default="reports", help="Directory where report artifacts are saved")
    parser.add_argument("--show-browser", action="store_true", help="Run browser in headed mode")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    reference = normalise_reference(args.reference)

    app_dir = Path(args.output_dir) / reference
    documents = scrape_documents(reference=reference, output_dir=app_dir, headless=not args.show_browser)
    report = build_markdown_report(reference, documents)

    report_path = app_dir / "report.md"
    report_path.write_text(report, encoding="utf-8")
    print(f"Generated report: {report_path}")
    print(f"Documents processed: {len(documents)}")


if __name__ == "__main__":
    main()
