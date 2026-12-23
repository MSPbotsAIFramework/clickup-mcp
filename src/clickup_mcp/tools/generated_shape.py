"""Vendor hooks for the generated tools: page-size limit and "how to get the next page" notes."""
import json
import re

from . import generated as G
from .generated_ops import OPS, SECRET_TOOLS
from .generated import error_envelope


async def guard(op, kw, client):
    """Runs before any ClickUp call. A page larger than what is returned would silently skip rows."""
    for name in ("page", "offset"):
        v = kw.get(name)
        if v is not None and (not isinstance(v, int) or isinstance(v, bool) or v < 0):
            return error_envelope("invalid_argument", f"{name} must be 0 or greater.")
    limit = kw.get("limit")
    if limit is not None and not 1 <= limit <= G.MAX_ITEMS:
        return error_envelope("invalid_argument", f"limit must be between 1 and {G.MAX_ITEMS}.")
    return None


# Paged reads send an explicit page size, so "next page" never skips rows that ClickUp's own larger default would have held.
_LIMIT_PATHS = [re.compile("^" + re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(o["path"])) + "$")
                for o in OPS if o["cls"] in ("read", "restricted_read") and o["method"] == "GET" and any(p["py"] == "limit" for p in o["params"])]


class DefaultLimitClient:
    """Wraps the client of generated reads: adds limit=50 to a paged GET when the caller gave none."""

    def __init__(self, client):
        self._client = client

    def __getattr__(self, name):
        return getattr(self._client, name)

    async def request(self, method, path, *, params=None, **kw):
        if method == "GET" and any(r.match(path) for r in _LIMIT_PATHS) and "limit" not in (params or {}):
            params = {**(params or {}), "limit": G.MAX_ITEMS}
        return await self._client.request(method, path, params=params, **kw)


def with_default_limit(client_factory):
    def factory():
        client = client_factory()
        return None if client is None else DefaultLimitClient(client)
    return factory


def shape(op, kw, data):
    """Returns the rendered text; when the answer was cut, says how to continue."""
    names = {p["py"] for p in op["params"]}
    # The tools that exist to return a secret keep it; every other tool withholds those fields.
    text = G.render(data, frozenset(names), strict=op["name"] not in SECRET_TOOLS, cap=op["name"] not in SECRET_TOOLS)
    obj = json.loads(text)
    cut = isinstance(obj, dict) and obj.get("truncated") is True and "partial" in obj
    if not cut:
        cut = '"_truncated"' in text
    if not cut:
        return text if op["name"] in SECRET_TOOLS else None  # the generic renderer would withhold the secret
    if "limit" in names and isinstance(obj, dict) and obj.get("truncated") is True:
        how = ("The answer was too long and was cut, so a cursor may be missing. Call again with a smaller limit (for example 10)"
               + (" and cursor=<next_cursor>." if "cursor" in names else "."))
    elif "cursor" in names:
        how = (f"Not all rows are shown. Call again with limit<={G.MAX_ITEMS} and cursor=<next_cursor from this response, "
               "if present>. Add filters to narrow the result.")
    elif "page" in names:
        how = (f"Only the first {G.MAX_ITEMS} rows of this page are shown. ClickUp's page may hold more, so page=N+1 would skip rows; "
               "this endpoint cannot return the rest. Narrow the result with the tool's filters.")
    else:
        how = "Not all rows are shown and this endpoint has no paging. Narrow the result with the tool's filters."
    if isinstance(obj, dict):
        obj["_how_to_continue"] = how
    else:
        obj = {"items": obj, "_how_to_continue": how}
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
