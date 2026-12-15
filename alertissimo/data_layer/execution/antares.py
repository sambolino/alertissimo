"""ANTARES object lookups with the original catalogue-match response attached."""

import json
from collections import defaultdict
from urllib.parse import quote, urljoin
from urllib.request import urlopen


def _with_catalogue_matches(locus):
    if locus is None:
        return None

    from antares_client.config import config

    locus_id = quote(locus.locus_id, safe="")
    url = urljoin(config["ANTARES_API_BASE_URL"], f"loci/{locus_id}/catalog-matches")
    with urlopen(url, timeout=config["API_TIMEOUT"]) as response:  # Registry client base URL.
        payload = json.load(response)

    rows = payload["data"]
    count = payload.get("meta", {}).get("count")
    if (count is not None and count != len(rows)) or (count is None and payload.get("links", {}).get("next")):
        raise ValueError("ANTARES returned an incomplete catalogue-match response")

    # The SDK exposes properties grouped by catalogue name. Fill that same cache
    # from this response so legacy mappings do not issue a second request.
    catalog_objects = defaultdict(list)
    for row in rows:
        name = row["id"].split(":", 1)[0]
        catalog_objects[name].append(row["attributes"].get("properties", {}))
    locus.catalog_objects = catalog_objects
    locus.catalog_match_response = payload
    return locus


def get_by_ztf_object_id(ztf_object_id):
    from antares_client.search import get_by_ztf_object_id as lookup

    return _with_catalogue_matches(lookup(ztf_object_id))


def get_by_lsst_dia_object_id(lsst_object_id):
    from antares_client.search import get_by_lsst_dia_object_id as lookup

    return _with_catalogue_matches(lookup(lsst_object_id))
