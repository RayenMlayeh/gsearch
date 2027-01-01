# F-0017 Sign-in wall from results page 4; the "More results" loader still serves those pages

- **Date:** 2027-01-01, evening local.
- **Network:** home IP (TN), no proxy, the home identity with its saved device and cookies.
- **Method:** two one-off probes: a browser search opened the session, then single HTTP requests 3 to 8 s apart.
- **Label:** OBSERVED-run, 2 sessions, 10 HTTP requests. A description, not a rate.
- **Prior work:** [google-past-page-3](https://github.com/RayenMlayeh/google-past-page-3) found the loader path on
  2026-12-18.

## The wall

`/search?q=...&start=30` in a valid signed-out session returns HTTP 200 with no results root and, in `<main>`, a link
to `accounts.google.com/ServiceLogin`. Google introduced it on 2026-12-16.

## The loader

Same URL plus `ei=<id of a results page>`, `asearch=arc`, `cs=1`, `yv=3` and
`async=arc_id:srp_<ei>_1<start>,ffilt:all,ve_name:MoreResultsContainer,use_ac:false,inf:1,_id:arc-srp_<ei>_1<start>,_pms:s,_fmt:pc`,
sent with the headers of a page script (`Accept: */*`, `Sec-Fetch-Dest: empty`, `Sec-Fetch-Mode: cors`).

| Session | # | Request | Answer |
|---|---|---|---|
| A | 1 | page 4, normal URL | sign-in wall |
| A | 2-5 | loader, page 4 (2 header variants, 2 other queries) | HTTP 200, 59 characters, no results |
| A | 6, 7 | loader, pages 10 and 50 | CAPTCHA |
| B | 1 | loader, page 4 | **9 results** (260,810 characters) |
| B | 2 | loader, page 4 of another query, same `ei`, `hl=en` | **9 results** for that query (194,446 characters) |
| B | 3 | loader, page 10 | CAPTCHA |

- The reply is `text/plain`: `)]}'`, then length-prefixed chunks, one of which is the HTML. The result blocks are
  the usual `[data-rpos]` ones, inside `body > div[eid] > div`, without `#search`, `#rso` or page links.
- The `ei` does not have to come from the same query.

## What the code does with it

- Never requests the walled URL before the loader: session A did, and every loader reply after it was empty.
- Treats an empty reply as `sign_in_wall`, not as "0 results", and opens a fresh session for the next search.

## Not shown (UNKNOWN)

- Why session A's replies were empty. ASSUMED: the walled request before them. The headers also differed (session A
  sent `Priority`), so the cause is not isolated.
- Whether page 10 draws a CAPTCHA because of its depth or because of the number of requests.
- What the loader answers past the last page of results.
- How the loader behaves through proxies, and the block rate on deep pages.
