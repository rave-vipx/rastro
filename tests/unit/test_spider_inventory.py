"""N59: inventory mode reports new and gone detail URLs between runs."""

import pytest
from pydantic import BaseModel, ValidationError

from rastro import Rastro, Recipe, Source
from rastro.adapters.scrapling import ScraplingParser
from rastro.application.crawl_checkpoint import crawl_state
from rastro.application.spider import extract_spider
from rastro.domain.acquisition import AcquisitionPolicy
from rastro.domain.models import Limits
from rastro.domain.spider import SpiderPolicy


class Item(BaseModel):
    name: str


RECIPE = Recipe(strategy="css", record_selector="article", fields={"name": "h2::text"})
POLICY = AcquisitionPolicy(allowed_hosts=["a.example"], max_concurrency=1, min_interval_seconds=0)


def page(name, *hrefs):
    anchors = "".join(f'<a class="l" href="{h}">x</a>' for h in hrefs)
    return f"<html><body><article><h2>{name}</h2></article>{anchors}</body></html>"


class Site:
    def __init__(self, products):
        self.products = products
        self.fetched = []

    async def fetch(self, source, harvest):
        path = source.url.removeprefix("https://a.example")
        self.fetched.append(path)
        html = (
            page("Category", *(f"/p/{p}?ref=x" for p in self.products))
            if path == "/"
            else page(path)
        )
        result = Rastro().extract_html(html, source=source, schema=Item, recipe=RECIPE)
        harvest.add(source.url, html, result, "html")
        return result


async def crawl(site, tmp_path, **spider):
    values = {"mode": "spider", "links": "a.l::attr(href)", "inventory": True, **spider}
    with crawl_state(tmp_path, "job"):
        return await extract_spider(
            source=Source(url="https://a.example/"),
            schema=Item,
            spider=SpiderPolicy.model_validate(values),
            policy=POLICY,
            parser=ScraplingParser(),
            limits=Limits(),
            sequential=True,
            fetch_page=site.fetch,
        )


def paths(rows):
    return sorted(row.path for row in rows)


@pytest.mark.asyncio
async def test_inventory_reports_new(tmp_path):
    first = await crawl(Site(["1", "2"]), tmp_path)
    assert paths(first.spider.inventory.new) == ["/p/1", "/p/2"]  # no query in the report
    second = await crawl(Site(["1", "2", "3"]), tmp_path)
    inventory = second.spider.inventory
    assert paths(inventory.new) == ["/p/3"] and inventory.new_count == 1
    assert inventory.gone == () and inventory.total == 3
    assert "ref=x" not in second.spider.model_dump_json()


@pytest.mark.asyncio
async def test_inventory_gone_after_two_runs(tmp_path):
    await crawl(Site(["1", "2"]), tmp_path)
    second = await crawl(Site(["1"]), tmp_path)
    assert second.spider.inventory.gone == ()  # one absence may be flapping
    third = await crawl(Site(["1"]), tmp_path)
    assert paths(third.spider.inventory.gone) == ["/p/2"]
    fourth = await crawl(Site(["1"]), tmp_path)
    assert fourth.spider.inventory.gone == () and fourth.spider.inventory.total == 1


@pytest.mark.asyncio
async def test_a_url_that_comes_back_is_neither_new_nor_gone(tmp_path):
    await crawl(Site(["1", "2"]), tmp_path)
    await crawl(Site(["1"]), tmp_path)
    back = await crawl(Site(["1", "2"]), tmp_path)
    assert back.spider.inventory.new == () and back.spider.inventory.gone == ()


@pytest.mark.asyncio
async def test_inventory_respects_bounds(tmp_path):
    site = Site(["1", "2", "3", "4"])
    result = await crawl(site, tmp_path, max_pages=2)
    assert len(site.fetched) == 2
    assert result.pagination_stop == "spider_page_limit"
    # an incomplete crawl never ages the set toward "gone"
    shrunk = Site(["1", "5", "6", "7"])
    await crawl(shrunk, tmp_path, max_pages=2)
    again = await crawl(shrunk, tmp_path, max_pages=2)
    assert again.spider.inventory.gone == ()
    assert again.spider.inventory.total == 7


@pytest.mark.asyncio
async def test_inventory_off_unchanged(tmp_path):
    result = await crawl(Site(["1"]), tmp_path, inventory=False)
    assert result.spider.inventory is None
    assert "inventory" not in result.spider.model_dump(mode="json")
    assert not list(tmp_path.rglob("*inventory*"))


def test_inventory_needs_a_bounded_crawl():
    with pytest.raises(ValidationError):
        SpiderPolicy.model_validate(
            {
                "mode": "spider",
                "links": "a::attr(href)",
                "inventory": True,
                "max_pages": "unbounded",
            }
        )
