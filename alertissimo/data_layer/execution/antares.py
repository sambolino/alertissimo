"""ANTARES object lookups and source-owned products."""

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


def latest_thumbnail_links(*, object_id, survey, thumbnail_url, archive_urls):
    """Resolve the latest survey detection before requesting its PNG thumbnails."""
    from antares_client.config import config
    from antares_client.search import get_by_lsst_dia_object_id, get_by_ztf_object_id
    from .transports import _latest_image_links, _latest_stamp_source

    ztf = survey == "ztf"
    oid = str(object_id)
    lookup = get_by_ztf_object_id if ztf else get_by_lsst_dia_object_id
    locus = lookup(oid)
    if locus is None:
        raise ValueError(f"ANTARES has no locus for {survey} object {oid}")
    if ztf:
        identities = (locus.properties.get("survey") or {}).get(survey) or {}
        ztf_owners = {str(value) for value in (identities.get("id") or [])}
        if locus.properties.get("ztf_object_id"):
            ztf_owners.add(str(locus.properties["ztf_object_id"]))
    owner_field = "ztf_object_id" if ztf else "lsst_diaSource_diaObjectId"
    source_field = "ztf_candid" if ztf else "lsst_diaSource_diaSourceId"
    prefix = "ztf_candidate:" if ztf else "lsst:"
    alerts = [{"alert_id": alert.alert_id, "mjd": alert.mjd, "properties": alert.properties}
              for alert in locus.alerts]
    rows = []
    for alert in alerts:
        alert_id = alert["alert_id"]
        if not alert_id.startswith(prefix):
            continue
        properties = alert["properties"]
        owner = properties.get(owner_field)
        if owner is None and ztf and ztf_owners == {oid}:
            owner = oid
        if owner is None:
            raise ValueError(f"ANTARES {survey} alert history lacks source ownership")
        if str(owner) != oid:
            continue
        native_id = alert_id.removeprefix(prefix)
        if str(properties.get(source_field, native_id)) != native_id:
            raise ValueError(f"ANTARES {survey} alert ID disagrees with its source ID")
        epoch = alert["mjd"] if ztf else properties.get("lsst_diaSource_midpointMjdTai")
        rows.append({"source_id": native_id, "mjd": epoch})
    source_id, mjd = _latest_stamp_source(rows, oid=oid, identity="source_id", epoch="mjd", owners=())
    alert_id = prefix + source_id
    url = thumbnail_url.format(alert_id=quote(alert_id, safe=""))
    with urlopen(url, timeout=config["API_TIMEOUT"]) as response:
        thumbnail_response = json.load(response)
    thumbnails = thumbnail_response.get("data") if isinstance(thumbnail_response, dict) else None
    if not isinstance(thumbnails, list):
        raise ValueError(f"ANTARES thumbnail response lacks data for {alert_id}")
    count = (thumbnail_response.get("meta") or {}).get("count")
    if (count is not None and count != len(thumbnails)) or (thumbnail_response.get("links") or {}).get("next"):
        raise ValueError(f"ANTARES returned an incomplete thumbnail response for {alert_id}")
    links = defaultdict(list)
    for item in thumbnails:
        if isinstance(item, dict) and isinstance(item.get("src"), str):
            links[item.get("thumbnail_type")].append(item["src"])
    result = _latest_image_links(oid=object_id, source_id=int(source_id), mjd=mjd,
                                 links=links, prefixes=archive_urls, image_format="png")
    return {**result, "locus_id": locus.locus_id, "alerts": alerts, "thumbnail_response": thumbnail_response}
