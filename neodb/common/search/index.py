import re
from functools import cached_property
from json import JSONDecodeError
from time import sleep
from typing import Iterable, List, Self, cast

import httpx
from django.conf import settings
from loguru import logger
from requests import RequestException
from typesense.exceptions import ObjectNotFound, TypesenseClientError
from typesense.sync.client import Client
from typesense.sync.collection import Collection
from typesense.types.collection import (
    CollectionCreateSchema,
    CollectionSchema,
    CollectionUpdateSchema,
)
from typesense.types.document import MultiSearchCommonParameters, SearchResponse
from typesense.types.multi_search import MultiSearchRequestSchema

from common.models.site_config import SiteConfig

class QueryParser:
    fields = ["sort"]
    default_search_params = {
        "q": "",
        "query_by": "",
        "sort_by": "",
        "per_page": 20,
        "include_fields": "id",
        "highlight_fields": "",
    }  # https://typesense.org/docs/latest/api/search.html#search-parameters
    skip_backtick = []  # filter fields that should not be backticked
    max_pages = 100

    @classmethod
    def re(cls):
        return re.compile(
            r"\b(?P<field>" + "|".join(cls.fields) + r')\s*:(?P<value>[^ "]+|"[^"]+")',
            re.I,
        )

    def __init__(self, query: str, page: int = 1, page_size: int = 0):
        """Parse fields from a query string, subclass should define and use these fields"""
        self.raw_query = str(query) if query else ""
        if self.fields:
            r = self.re()
            self.q = r.sub("", self.raw_query).strip()
            self.parsed_fields = {
                m.group("field").strip().lower(): m.group("value").strip('  "').lower()
                for m in r.finditer(self.raw_query)
                if m.group("value").strip('  "')
            }
        else:
            self.q = self.raw_query.strip()
            self.parsed_fields = {}
        self.page = page
        self.page_size = page_size
        self.filter_by = {}
        self.exclude_by = {}
        self.query_by = []
        self.sort_by = []
        self.facet_by = []

    def is_valid(self):
        """Check if the parsed query is valid"""
        return (
            self.page > 0
            and self.page <= self.max_pages
            and bool(self.q or self.filter_by)
        )

    def __bool__(self):
        return self.is_valid()

    def filter(self, field: str, value: list[int | str] | int | str):
        """Override a specific filter"""
        self.filter_by[field] = value if isinstance(value, list) else [value]

    def exclude(self, field: str, value: list[int] | list[str] | int | str):
        """Exclude a specific filter"""
        self.exclude_by[field] = value if isinstance(value, list) else [value]

    def sort(self, fields: list[str]):
        """Override the default sort fields"""
        self.sort_by = fields

    def to_search_params(self) -> dict:
        """Convert the parsed query to search parameters"""
        params = self.default_search_params.copy()
        params["q"] = self.q
        params["page"] = (
            self.page if self.page > 0 and self.page <= self.max_pages else 1
        )
        if self.page_size:
            params["per_page"] = self.page_size
        filters = []
        if self.filter_by:
            for field, values in self.filter_by.items():
                if field == "_":
                    filters += values
                elif values:
                    if field in self.skip_backtick:
                        v = (
                            f"[{','.join(str(x) for x in values)}]"
                            if len(values) > 1
                            else str(values[0])
                        )
                    else:
                        v = (
                            f"[{','.join(_backtick(x) for x in values)}]"
                            if len(values) > 1
                            else _backtick(values[0])
                        )
                    filters.append(f"{field}:{v}")
        if self.exclude_by:
            for field, values in self.exclude_by.items():
                if values:
                    if field in self.skip_backtick:
                        v = (
                            f"[{','.join(str(x) for x in values)}]"
                            if len(values) > 1
                            else str(values[0])
                        )
                    else:
                        v = (
                            f"[{','.join(_backtick(x) for x in values)}]"
                            if len(values) > 1
                            else _backtick(values[0])
                        )
                    filters.append(f"{field}:!={v}")
        if filters:
            params["filter_by"] = " && ".join(filters)
        if self.query_by:
            params["query_by"] = ",".join(self.query_by)
        if self.sort_by:
            params["sort_by"] = ",".join(self.sort_by)
        if self.facet_by:
            params["facet_by"] = ",".join(self.facet_by)
        return params


class SearchResult:
    def __init__(self, index: "Index", response: SearchResponse):
        self.index = index
        self.response = response
        self.request_params = response.get("request_params", {})
        self.page_size = self.request_params.get("per_page", 1)
        self.total = response.get("found", 0)
        self.page = response.get("page", 1)
        self.code = response.get("code", 0)
        self.error = response.get("error", None)
        self.pages = (self.total + self.page_size - 1) // self.page_size

    def __repr__(self):
        return f"SearchResult(search '{self.request_params.get('q', '')}', found {self.total} out of {self.response.get('out_of', -1)}, page {self.page})"

    def __str__(self):
        return f"SearchResult(search '{self.request_params.get('q', '')}', found {self.total} out of {self.response.get('out_of', -1)}, page {self.page})"

    def get_facet(self, field):
        facets = self.response.get("facet_counts", [])
        f = next(
            (f for f in facets if f["field_name"] == field),
            None,
        )
        if not f:
            return {}
        return {v["value"]: v["count"] for v in f["counts"]}

    @property
    def facet_by_category(self) -> dict[str, int]:
        from catalog.models import ItemCategory, item_categories

        item_class_facets = self.get_facet("item_class")

        # Initialize with all categories set to 0
        category_facets = {cat.value: 0 for cat in ItemCategory}

        if item_class_facets:
            # Map from class names to category values
            class_to_cat = {}
            for cat, classes in item_categories().items():
                for cls in classes:
                    class_to_cat[cls.__name__] = cat.value

            # Group facet counts by category
            for class_name, count in item_class_facets.items():
                if class_name in class_to_cat:
                    cat = class_to_cat[class_name]
                    category_facets[cat] += count

        return category_facets

    def __bool__(self):
        return len(self.response.get("hits", [])) > 0

    def __len__(self):
        return len(self.response.get("hits", []))

    def __iter__(self):
        return iter(self.response.get("hits", []))

    def __getitem__(self, key):
        return self.response.get("hits", [])[key]

    def __contains__(self, item):
        return item in self.response.get("hits", [])


class Index:
    name = ""  # must be set in subclass
    schema = {"fields": []}  # must be set in subclass
    search_result_class = SearchResult

    _instance = None
    _client: Client

    @classmethod
    def instance(cls) -> Self:
        if not cls._instance:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def get_client(cls):
        logger.error(f"common.search.noop-index: get_client")
        return None

    def __init__(self):
        logger.error(f"common.search.noop-index: __init__")
        self._client = None

    def _get_collection(self, for_write=False) -> Collection:
        logger.error(f"common.search.noop-index: _get_collection")
        return None

    @cached_property
    def read_collection(self) -> Collection:
        return self._get_collection()

    @cached_property
    def write_collection(self) -> Collection:
        return self._get_collection(True)

    @classmethod
    def get_schema(cls) -> CollectionCreateSchema:
        logger.error(f"common.search.noop-index: get_schema")
        schema = {"name": cname}
        return schema  # type: ignore

    def check(self) -> CollectionSchema:
        logger.error(f"common.search.noop-index: check")
        return self.read_collection.retrieve()

    def create_collection(self):
        logger.error(f"common.search.noop-index: create_collection")

    def delete_collection(self):
        logger.error(f"common.search.noop-index: delete_collection")

    def update_schema(self, schema: CollectionUpdateSchema):
        logger.error(f"common.search.noop-index: update_schema")

    def initialize_collection(self, max_wait=5) -> bool:
        logger.error(f"common.search.noop-index: initialize_collection")
        return False

    def replace_docs(self, docs: List[dict]):
        logger.error(f"common.search.noop-index: replace_docs")
        return 0

    def insert_docs(self, docs: List[dict]) -> int:
        logger.error(f"common.search.noop-index: insert_docs")
        return 0

    def delete_docs(self, field: str, values: Iterable[int | str] | int | str) -> int:
        logger.error(f"common.search.noop-index: delete_docs")
        return 0

    def delete_all(self):
        raise NotImplementedError("Index.delete_all() must be implemented in subclass")

    def patch_docs(self, partial_doc: dict, doc_filter: str):
        logger.error(f"common.search.noop-index: patch_docs")

    def get_doc(self, doc_id: int | str) -> dict | None:
        logger.error(f"common.search.noop-index: get_doc")
        return None

    def _error_result(self, error: str) -> SearchResult:
        return self.search_result_class(self, {"error": error, "code": -1})  # type:ignore

    def search(
        self,
        query: QueryParser,
    ) -> SearchResult:
        logger.error(f"common.search.noop-index: search")
        return self._error_result("invalid response")
