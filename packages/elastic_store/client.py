from __future__ import annotations

import os

from elasticsearch import Elasticsearch

from src.config.elasticsearch_trust import elasticsearch_trust_kwargs_from_env


def make_client() -> Elasticsearch:
    return Elasticsearch(
        [os.getenv("ELASTICSEARCH_URL", "http://localhost:9200")],
        basic_auth=(os.getenv("ELASTICSEARCH_USER", "elastic"), os.getenv("ELASTICSEARCH_PASSWORD", "")),
        request_timeout=30,
        **elasticsearch_trust_kwargs_from_env(),
    )
