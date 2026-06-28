import re
import json
from datetime import timedelta
from functools import cached_property, reduce
from typing import TYPE_CHECKING, Iterable, Any

import django_rq
from django_redis import get_redis_connection
from django.db import connection
from loguru import logger

from common.models.misc import int_
from common.search import Index, QueryParser, SearchResult

if TYPE_CHECKING:
    from catalog.models import Item

_PENDING_INDEX_KEY = "pending_catalog_index_ids"
_PENDING_INDEX_QUEUE = "import"
_PENDING_INDEX_JOB_ID = "pending_catalog_index_flush"

def _update_catalog_index_task():
    logger.info(f"Catalog index updated for {updated} items")

# unused but must be there, gets imported by __init__.py
class CatalogQueryParser(QueryParser):
    fields = [
        "tag",
        "category",
        "format",
        "genre",
        "people",
        "company",
        "year",
        "language",
        "id",
    ]
    skip_backtick = ["date"]
    default_search_params = {
        "query_by": "title, people, company, lookup_id, extra_title",
        "sort_by": "_text_match(bucket_size:20):desc,mark_count:desc",
        "per_page": 20,
        "include_fields": "id, item_id",
        "highlight_fields": "",
        "facet_by": "item_class",
    }

    def __init__(
        self,
        query: str,
        page: int = 1,
        page_size: int = 0,
        filter_categories=[],
        exclude_categories=[],
    ):
        from catalog.models import item_categories

        super().__init__(query, page, page_size)

        # each page will be sorted by relevance, then popularity within page
        if page_size:
            self.sort_by = [
                f"_text_match(bucket_size:{page_size}):desc",
                "mark_count:desc",
            ]

        # parse filters from query string
        for field in ["tag", "format", "genre", "people", "company", "language"]:
            v = [i for i in set(self.parsed_fields.get(field, "").split(",")) if i]
            if v:
                self.filter_by[field] = v

        # parse categories from query string or search option
        v = [
            i for i in set(self.parsed_fields.get("category", "").split(",")) if i
        ] or filter_categories
        if v:
            cats = {
                c.value: [ic.__name__ for ic in cl]
                for c, cl in item_categories().items()
            }
            v = list(set(v) & cats.keys())
            v = reduce(lambda a, b: a + b, [cats[i] for i in v], [])
        if v:
            self.filter_by["item_class"] = v
        elif exclude_categories:
            # apply exclude categories if no categories are specified
            cs = reduce(
                lambda a, b: a + b, [_cat_to_class(c) for c in exclude_categories], []
            )
            self.exclude("item_class", cs)

        # parse id filter from query string (exact match on lookup_id)
        v = self.parsed_fields.get("id", "").strip()
        if v and re.fullmatch(r"[A-Za-z0-9]+", v):
            self.filter("_", f"lookup_id:=`{v}`")

        # parse date filter from query string
        v = self.parsed_fields.get("year", "").split("..")
        if len(v) == 2:
            start = int_(v[0])
            end = int_(v[1])
            if start and end:
                self.filter_by["date"] = [f"{start * 10000}..{end * 10000 + 9999}"]
        elif len(v) == 1:
            year = int_(v[0])
            if year:
                self.filter_by["date"] = [f"{year * 10000}..{year * 10000 + 9999}"]


class CatalogSearchResult(SearchResult):
    @property
    def facet_by_item_class(self):
        return self.get_facet("item_class")

    @cached_property
    def items(self):
        return []

    def __iter__(self):
        return iter(self.items)

    def __getitem__(self, key):
        return self.items[key]

    def __contains__(self, item):
        return item in self.items


class CatalogIndex(Index):
    name = "catalog"
    search_result_class = CatalogSearchResult

    @classmethod
    def items_to_docs(cls, items: "Iterable[Item]") -> list[dict]:
        logger.info(f"Noop catalog search items_to_docs")
        docs = [i.to_indexable_doc() for i in items]
        return [d for d in docs if d]

    def delete_all(self):
        logger.info(f"Noop catalog search delete_all")
        return 0
        #return self.delete_docs("id", "*")

    def delete(self, item_ids):
        logger.info(f"Noop catalog search delete")
        return True

    def replace_items(self, item_ids):
        logger.info(f"Noop catalog search replace_items")
        return True

    def replace_item(self, item: "Item"):
        logger.info(f"Noop catalog search replace_item")

    @classmethod
    def enqueue_replace_items(cls, item_ids: list[int]):
        logger.info(f"Noop catalog search enqueue_replace_items")

    def delete_item(self, item: "Item"):
        logger.info(f"Noop catalog search delete_item")

    def search(
        self,
        query,
    ) -> CatalogSearchResult:
        logger.info(f"Noop catalog search")
        
        response = {
            "hits": 0,
            "found": 0,
            "page": query.page,
            "request_params": {
                "q": "",
                "per_page": -1,
                "page": query.page,
            }
        }
        return CatalogSearchResult(self, response)
