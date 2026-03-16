from __future__ import annotations

import asyncio
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import streamlit as st
from playwright.async_api import BrowserContext, Page, async_playwright

DEFAULT_BASE_URL = "https://reverb.com/marketplace?skip_autodirects=true&show_only_sold=true"
VALID_COUNTS = {100, 500, 1000}
ITEM_LINK_RE = re.compile(r"^https://reverb\.com/item/\d+[^?#]*(?:\?.*)?$", re.IGNORECASE)


@dataclass
class RunConfig:
    base_url: str
    count: int
    min_price: int | None
    max_price: int | None
    exclude_brand_new: bool
    scroll_pause_ms: int = 1800
    max_scrolls: int = 500
    concurrency: int = 5


class ReverbSoldLinkCollector:
    def __init__(
        self,
        start_url: str,
        count: int,
        exclude_brand_new: bool,
        scroll_pause_ms: int,
        max_scrolls: int,
        concurrency: int,
        progress_box,
    ) -> None:
        self.start_url = start_url
        self.target_count = count
        self.exclude_brand_new = exclude_brand_new
        self.scroll_pause_ms = scroll_pause_ms
        self.max_scrolls = max_scrolls
        self.concurrency = concurrency
        self.progress_box = progress_box

    def log(self, message: str) -> None:
        self.progress_box.markdown(message)

    async def run(self) -> list[str]:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True, args=["--disable-dev-shm-usage"])
            context = await browser.new_context(
                viewport={"width": 1440, "height": 1800},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/123.0.0.0 Safari/537.36"
                ),
            )
            try:
                page = await context.new_page()
                self.log(f"Opening marketplace page...\n\n`{self.start_url}`")
                await page.goto(self.start_url, wait_until="domcontentloaded", timeout=120000)
                await self._handle_cookie_banner(page)
                raw_links = await self._collect_listing_links(page)

                if self.exclude_brand_new:
                    links = await self._filter_non_brand_new(context, raw_links)
                else:
                    links = raw_links[: self.target_count]

                return links[: self.target_count]
            finally:
                await context.close()
                await browser.close()

    async def _handle_cookie_banner(self, page: Page) -> None:
        button_texts = ["Accept", "I Agree", "Agree", "Accept All", "Allow All", "Got it"]
        for text in button_texts:
            locator = page.get_by_role("button", name=re.compile(fr"^{re.escape(text)}$", re.I))
            try:
                if await locator.count():
                    await locator.first.click(timeout=1500)
                    await page.wait_for_timeout(500)
                    return
            except Exception:
                pass

    async def _collect_listing_links(self, page: Page) -> list[str]:
        seen: dict[str, None] = {}
        stagnant_rounds = 0
        last_count = 0

        for scroll_no in range(1, self.max_scrolls + 1):
            hrefs = await page.eval_on_selector_all(
                "a[href]",
                """
                (anchors) => anchors
                  .map(a => a.href)
                  .filter(Boolean)
                """,
            )

            for href in hrefs:
                normalized = normalize_item_url(href)
                if normalized:
                    seen.setdefault(normalized, None)

            current_count = len(seen)
            self.log(
                f"Collecting links...\n\n"
                f"- Scroll: **{scroll_no}**\n"
                f"- Unique item links found: **{current_count}**\n"
                f"- Target: **{self.target_count}**"
            )

            if current_count >= self.target_count and not self.exclude_brand_new:
                break

            if current_count == last_count:
                stagnant_rounds += 1
            else:
                stagnant_rounds = 0
                last_count = current_count

            if stagnant_rounds >= 6:
                self.log(
                    f"Stopped after no new links appeared for several rounds.\n\n"
                    f"Collected **{current_count}** unique links so far."
                )
                break

            await page.mouse.wheel(0, 5000)
            await page.wait_for_timeout(self.scroll_pause_ms)

        return list(seen.keys())

    async def _filter_non_brand_new(self, context: BrowserContext, candidate_links: list[str]) -> list[str]:
        results: list[str] = []
        pending = list(candidate_links)
        semaphore = asyncio.Semaphore(self.concurrency)

        async def inspect(url: str) -> tuple[str, bool]:
            async with semaphore:
                page = await context.new_page()
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=120000)
                    await page.wait_for_timeout(1200)
                    text = await page.locator("body").inner_text(timeout=10000)
                    return url, is_brand_new_text(text)
                except Exception:
                    return url, False
                finally:
                    await page.close()

        batch_size = max(5, self.concurrency * 3)
        for i in range(0, len(pending), batch_size):
            batch = pending[i : i + batch_size]
            inspected = await asyncio.gather(*(inspect(url) for url in batch))
            for url, brand_new in inspected:
                if not brand_new:
                    results.append(url)

                self.log(
                    f"Filtering conditions...\n\n"
                    f"- Checked: **{min(i + len(batch), len(pending))} / {len(pending)}**\n"
                    f"- Non-Brand-New kept: **{len(results)}**\n"
                    f"- Target: **{self.target_count}**"
                )

                if len(results) >= self.target_count:
                    return results

        return results


def normalize_item_url(url: str) -> str | None:
    parsed = urlparse(url)
    if parsed.netloc.lower() not in {"reverb.com", "www.reverb.com"}:
        return None

    if not ITEM_LINK_RE.match(f"https://reverb.com{parsed.path}{('?' + parsed.query) if parsed.query else ''}"):
        return None

    clean_query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    clean_query["show_sold"] = "true"
    normalized = parsed._replace(
        scheme="https",
        netloc="reverb.com",
        fragment="",
        query=urlencode(sorted(clean_query.items())),
    )
    return urlunparse(normalized)


def build_marketplace_url(base_url: str, min_price: int | None, max_price: int | None) -> str:
    parsed = urlparse(base_url)
    if not parsed.scheme:
        raise ValueError("Base URL must include https://")

    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query["skip_autodirects"] = "true"
    query["show_only_sold"] = "true"

    if min_price is not None:
        query["price_min"] = str(min_price)
    if max_price is not None:
        query["price_max"] = str(max_price)

    return urlunparse(parsed._replace(query=urlencode(sorted(query.items()))))


def is_brand_new_text(text: str) -> bool:
    normalized = re.sub(r"\s+", " ", text).strip().lower()
    patterns = [
        r"\bcondition\b.{0,40}\bbrand new\b",
        r"\bbrand new\b",
    ]
    return any(re.search(pattern, normalized, re.I | re.S) for pattern in patterns)


def write_lines(path: Path, lines: Iterable[str]) -> None:
    text = "\n".join(lines).strip()
    if text:
        text += "\n"
    path.write_text(text, encoding="utf-8")


async def collect_links(config: RunConfig, progress_box) -> tuple[list[str], str]:
    start_url = build_marketplace_url(config.base_url, config.min_price, config.max_price)
    collector = ReverbSoldLinkCollector(
        start_url=start_url,
        count=config.count,
        exclude_brand_new=config.exclude_brand_new,
        scroll_pause_ms=config.scroll_pause_ms,
        max_scrolls=config.max_scrolls,
        concurrency=max(1, config.concurrency),
        progress_box=progress_box,
    )
    links = await collector.run()
    return links, start_url


def main() -> None:
    st.set_page_config(page_title="Reverb Sold Links Collector", page_icon="🎸", layout="centered")
    st.title("🎸 Reverb Sold Links Collector")
    st.write(
        "Collect direct links to sold Reverb listings, choose 100 / 500 / 1000 items, "
        "set a price range, and optionally exclude **Brand New** items."
    )

    with st.form("collector_form"):
        base_url = st.text_input(
            "Marketplace URL",
            value=DEFAULT_BASE_URL,
            help="You can paste your own Reverb marketplace sold-results URL here.",
        )

        col1, col2 = st.columns(2)
        with col1:
            count = st.selectbox("How many items", options=sorted(VALID_COUNTS), index=0)
            min_price = st.number_input("Minimum price (USD)", min_value=0, value=10000, step=100)
        with col2:
            max_price_enabled = st.checkbox("Use maximum price")
            max_price = st.number_input("Maximum price (USD)", min_value=0, value=0, step=100, disabled=not max_price_enabled)

        exclude_brand_new = st.checkbox("Exclude Brand New items", value=True)

        with st.expander("Advanced"):
            scroll_pause_ms = st.slider("Scroll pause (ms)", min_value=500, max_value=5000, value=1800, step=100)
            max_scrolls = st.slider("Max scrolls", min_value=50, max_value=1000, value=500, step=50)
            concurrency = st.slider("Detail-page concurrency", min_value=1, max_value=10, value=5, step=1)

        submitted = st.form_submit_button("Start collecting")

    if submitted:
        try:
            max_price_value = int(max_price) if max_price_enabled and int(max_price) > 0 else None
            min_price_value = int(min_price) if int(min_price) > 0 else None
            config = RunConfig(
                base_url=base_url.strip(),
                count=int(count),
                min_price=min_price_value,
                max_price=max_price_value,
                exclude_brand_new=exclude_brand_new,
                scroll_pause_ms=int(scroll_pause_ms),
                max_scrolls=int(max_scrolls),
                concurrency=int(concurrency),
            )

            progress_box = st.empty()
            with st.spinner("Collecting sold item links..."):
                links, source_url = asyncio.run(collect_links(config, progress_box))

            st.success(f"Finished. Collected {len(links)} link(s).")
            st.caption(f"Source URL: {source_url}")

            output_text = "\n".join(links)
            st.text_area("Collected links", output_text, height=320)

            with tempfile.NamedTemporaryFile(delete=False, suffix=".txt") as tmp:
                tmp_path = Path(tmp.name)
            write_lines(tmp_path, links)

            st.download_button(
                label="Download TXT file",
                data=tmp_path.read_bytes(),
                file_name="reverb_sold_links.txt",
                mime="text/plain",
            )
        except Exception as exc:
            st.error(f"Error: {exc}")
            st.info(
                "If this is on Streamlit Community Cloud, make sure your app includes "
                "`playwright install chromium` during setup. See the README included in this project."
            )

    st.markdown("---")
    st.markdown(
        "**Tip:** paste a URL like `https://reverb.com/marketplace?skip_autodirects=true&price_min=10000&query=&show_only_sold=true` "
        "and the app will normalize it to keep the sold filter on."
    )


if __name__ == "__main__":
    main()
