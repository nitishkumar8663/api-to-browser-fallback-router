# API-to-Browser Fallback Router

Resilient agents that adapt to broken environments: try the cheap HTTP
fetch first; spawn a headless browser only when the fetch cannot read
the page. Stdlib-only Python, no services, no models.

## What it formalises

The Spark's live-page-checks pattern, as a library instead of a habit:

- **Cheap text fetch first, always** - the `browser.open` half of the
  pattern: a plain `urllib` fetch with a timeout, whose failure is
  *classified* (`404`, `blocked`, `timeout`, `connection_error`,
  `empty_body`, `marker_missing`, `http_error`) instead of a bare
  exception. A failed fetch says nothing about the target; it is a
  statement about the fetch.
- **Live browser only on a defined trigger** - the `browser.browse`
  half: fall back when the fetch failed, the page is a robot check /
  sign-in wall / error page, or its text does not settle the question
  (the expected marker is absent).
- **Same-goal continuation** - the browser leg starts from the same goal
  (same URL, same expected marker) and returns its result in the *same
  shape* as the fetch leg's, so the caller cannot tell which leg
  served it.
- **Unified state** - one result object and one per-run state record,
  so a run's history shows exactly which leg served each step.

## Routing policy

`RoutingPolicy` is data, not code hidden in the router - the trigger
set, retry cap and timeouts are fields, visible in every run's state
record.

| Fetch outcome | Default action | Why |
|---|---|---|
| `ok` | Serve from fetch leg | Never fall back on success |
| `not_found` (404) | Fall back to browser | The API path is gone; the page may exist in the GUI |
| `blocked` (403/429, or bot-check markers in body) | Fall back to browser | A real browser may pass the check / render the challenge |
| `timeout` | Fall back to browser | The fetch gave up; the browser waits longer |
| `marker_missing` | Fall back to browser | Text does not settle the question; maybe it renders in JS |
| `empty_body` | Fall back to browser | Nothing to read; maybe the browser gets content |
| `connection_error` | **No fallback** | Host unreachable - a browser on the same machine fails the same way |
| `http_error` (other 4xx/5xx) | **No fallback** | A server error is not evidence a browser would do better |

The trigger set is extendable (`fallback_triggers={...}`) - e.g. add
`connection_error` if the API host and the site genuinely differ.
The browser leg is retried up to `max_browser_attempts` (default 2)
per URL, then the run fails honestly with the original fallback reason
and every attempt on the record. The browser is created lazily and
only when a fallback triggers: a fetch success never spawns one.

Bot-check markers (matched case-insensitively in the body): `verify
you are human`, `are you a robot`, `captcha`, `access denied`, `robot
check`, `please verify`, `unusual traffic`, `checking your browser`,
`attention required`, `enable javascript`. Deliberately phrases, not
single words - a lone "blocked" appears in legitimate pages.

## Result / state schema

`RouterResult` - identical whichever leg served the request:

```python
{
  "url": ..., "ok": bool, "leg": "fetch" | "browser",
  "status": int | None,            # browser leg: navigation responseStatus
  "title": str | None, "content": str,
  "marker_found": bool | None,     # None when no marker configured
  "fallback_reason": str | None,   # None when no fallback happened
  "attempts": [                    # one entry per leg attempt
    {"leg": ..., "kind": ..., "status": ..., "elapsed_ms": ...,
     "detail": ...}],
  "fetch_ms": ..., "browser_ms": ..., "total_ms": ...
}
```

Per-run record (`runs/<run_id>/`, written by `RunRecorder`):

```
runs/<run_id>/
    state.json    # policy + result summary (content excerpted)
    ledger.jsonl  # append-only: run_started, attempt, run_finished
```

`state.json` writes are atomic (temp file, fsync, `os.replace`), as in
the Durable Agent State Machine.

## Run the demo

```bash
python demo/demo.py
```

Serves six pages from localhost (no external site is ever touched)
and routes each through one `Router` (fetch timeout 1s, marker
`PRICE: £42.00`, max 2 browser attempts). Writes
`demo/evidence.txt` (transcript) and `demo/results.json`.

| Page | What happens |
|---|---|
| `/ok` | Served by the fetch leg; no browser spawned |
| `/challenge` | Fetch sees the bot-check page → browser renders the JS, marker found |
| `/slow` (3s delay) | Fetch times out at 1s → browser waits, serves it |
| `/gone` (404) | Fallback engages, browser also 404s → honest FAIL after the cap |
| `/blocked` (static bot-check) | Fallback engages, browser hits the same wall → honest FAIL |
| `/empty` | Fallback engages, browser gets nothing → honest FAIL |

## Run the tests

```bash
python -m unittest discover -s tests -v
```

Covers: fetch-leg classification of every failure class; routing
policy (fallback only on the defined set, never on success, retry cap
respected); result-shape unification (same fields regardless of leg);
state records (attempts and reasons logged); browser-leg behaviour
against the local test pages with a fake leg - plus real headless
Chromium integration tests (`tests/test_browser.py`, skipped when no
Chromium / puppeteer-core is present).

## Use it

```python
from fbrouter import Router, RoutingPolicy

policy = RoutingPolicy(
    expected_marker="£",          # absence triggers fallback
    fetch_timeout_s=10.0,
    browser_timeout_s=30.0,
    max_browser_attempts=2,
)
result = Router(policy).route("https://example.com/product")
print(result.summary())           # OK ... [leg=browser status=200 ...]
print(result.content)             # same shape either way
```

Or from the command line:

```bash
python -m fbrouter fetch https://example.com/product --marker "£"
```

## The browser leg

`CdpBridgeBrowserLeg` spawns the vendored thin Node bridge
(`fbrouter/cdp_bridge.js`, adapted from the Computer-Use GUI Agent's bridge - vendored,
not imported across projects) speaking NDJSON over stdin/stdout. It
launches its **own** headless Chromium with a **throwaway profile**,
using the Spark's shared `puppeteer-core` install. It never connects
to the signed-in headed Chromium and never touches live sessions.

## Pointing it at real targets (design, not wired in)

The router takes a URL and an optional expected marker; nothing about
a specific site is baked in. To use it for real checks: pass the
store's own product page URL and a marker from the page text (e.g. a
price or stock phrase). The fetch leg answers when the text settles
the question; the browser leg engages exactly when the live-page-checks
skill says a live browser is warranted. Sign-in walls, carts, member
prices and per-store inventory are browser-leg territory by design  - 
the fetch leg will classify them as `blocked` / `marker_missing` and
hand over.

## What it is not (v1 limits)

- The browser leg extracts rendered text only (`innerText` + title +
  navigation status). No clicking, form-filling or login flows - that
  is the Computer-Use GUI Agent; this router hands over to a browser, it
  does not drive one.
- No JavaScript challenge *solving*: if the rendered page is still a
  bot-check after the retry cap, the run fails honestly. The router
  adapts to broken environments; it does not defeat access controls.
- One URL per `route()` call; no crawling, no concurrency, no caching.
  Batching and politeness (rate limits, robots) belong to the caller.
- The fetch leg caps bodies at 2 MB and decodes as UTF-8 with
  replacement; binary targets are out of scope.
- Browser-leg `status` comes from navigation timing
  (`responseStatus`); exotic navigations (e.g. downloads, redirects
  to non-HTTP schemes) may report `null`.

## Layout

```
fbrouter/
    __init__.py       # public API
    errors.py         # RouterError, BrowserError
    fetch_leg.py      # cheap urllib fetch + classification
    browser_leg.py    # BrowserLeg interface + CDP bridge leg
    policy.py         # RoutingPolicy + default trigger set
    result.py         # Attempt + RouterResult (unified shape)
    state.py          # RunRecorder (state.json + ledger.jsonl)
    router.py         # Router: fetch first, browser on trigger
    cli.py            # python -m fbrouter fetch <url>
    cdp_bridge.js     # vendored thin CDP transport (launch/goto/eval/close)
demo/
    local_server.py   # localhost pages: ok/challenge/slow/gone/blocked/empty
    demo.py           # runs the router over all six, writes evidence
    evidence.txt      # transcript of the last verified demo run
    results.json      # unified result dicts from the demo run
tests/
    fake_browser.py   # canned browser leg for unit tests
    helpers.py        # local server + closed-port helpers
    test_fetch.py     # classification of every failure class
    test_policy.py    # trigger set, no-fallback cases, validation
    test_result_state.py  # unified shape + state records
    test_router.py    # policy enforcement, retry cap, shape, state
    test_browser.py   # real headless Chromium vs local pages
```
