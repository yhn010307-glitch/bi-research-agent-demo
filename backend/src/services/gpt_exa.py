"""GPT Researcher 3582a684 ExaSearch.search result mapping (Apache-2.0).

Source: gpt_researcher/retrievers/exa/exa.py. Use the documented HTTP interface
instead of adding the optional exa_py SDK. The upstream search_type argument is
set to Exa's current documented default, auto; its old neural/use_autoprompt
defaults are not in the current API specification. No Agent API or content call.
https://exa.ai/docs/reference/search
"""
from __future__ import annotations

import requests


def search_exa(query: str, api_key: str, *, max_results: int, timeout: int) -> list[dict]:
    response = requests.post(
        "https://api.exa.ai/search",
        headers={"x-api-key": api_key, "Content-Type": "application/json"},
        json={"query": query, "type": "auto", "numResults": max_results,
              "includeDomains": None},
        timeout=timeout,
        allow_redirects=False,
    )
    response.raise_for_status()
    if response.status_code != 200:
        raise requests.HTTPError("Exa returned a non-200 search response", response=response)
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise ValueError("Exa returned an invalid search response")

    # ExaSearch.search's url/text/summary -> href/body mapping, adapted only
    # from SDK object attributes to the same fields in the JSON response.
    # Keep BI's existing error contract; never swallow request/parse failures.
    search_response = []
    for result in payload["results"]:
        if not isinstance(result, dict):
            continue
        href = result.get("url")
        if not href:
            continue
        body = result.get("text") or result.get("summary") or ""
        search_response.append({"href": href, "body": body})
    return search_response
