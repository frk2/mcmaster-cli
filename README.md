# mcmaster

**Search McMaster-Carr, read real prices, and download product images and CAD files from your
terminal or from Python.**

McMaster has no public product API, and the site is a JavaScript app behind a bot check. This tool
handles that once, then gives you the catalog as data: part numbers, every spec column, package
prices and quantity breaks, delivery estimates, image URLs, and the full CAD file list — including
STEP downloads.

```console
$ mcm search "socket head cap screw" --filter "Thread Size=M3" --sort price -n 4
socket head cap screws — 117 matching parts, showing 4
#  Part number  Price  Thread Size  Lg.    Head Dia.  Fastener Strength Grade/Class
1  91290A573    $3.30  M3 × 0.5 mm  55 mm  5.5 mm     Class 12.9
2  91290A079    $3.96  M3 × 0.5 mm  45 mm  5.5 mm     Class 12.9
3  91290A111    $11.59 M3 × 0.5 mm  6 mm   5.5 mm     Class 12.9
4  91290A109    $13.80 M3 × 0.5 mm  4 mm   5.5 mm     Class 12.9

$ mcm cad 91290A115 -o models
✓ 91290A115  models/91290A115.step  (1,696 KB)
```

---

## Contents

- [Install](#install)
- [First run](#first-run)
- [CLI](#cli)
- [Recipes](#recipes)
- [Python API](#python-api)
- [How it works](#how-it-works)
- [Limits and quirks](#limits-and-quirks)
- [Troubleshooting](#troubleshooting)
- [Development](#development)

## Install

```bash
git clone https://github.com/frk2/mcmaster-cli.git ~/Code/mcmastercli
cd ~/Code/mcmastercli
```

Then pick whichever fits your setup:

```bash
# uv (recommended — keeps it out of your system Python)
uv tool install --editable . --with playwright

# pipx
pipx install --editable . && pipx inject mcmaster playwright

# plain pip, in a venv
python -m venv .venv && .venv/bin/pip install -e '.[browser]'
```

`playwright` is only used to create the initial browser session. Everything after that is plain
HTTP. You do **not** need to run `playwright install` if Google Chrome or Chromium is already
installed — the tool finds it automatically. If you have neither, run `playwright install chromium`
once.

Without the `browser` extra, `mcm` can still reuse a session file you point it at with
`MCMASTER_SESSION_FILE`; only creating a new session needs Playwright.

## First run

There isn't one. The first command that needs the network creates the session by itself — headless
Chrome opens for a couple of seconds, McMaster's bot check runs, and the cookies are cached in
`~/.cache/mcmaster/session.json` for the next few hours.

```console
$ mcm item 91290A115
creating a McMaster session (this happens automatically, once every few hours)
$13.23 per pack of 100
```

If the session expires, is deleted, or gets rejected mid-run, the next request creates a new one and
retries. You only need `mcm auth` to look at the cache or force a refresh by hand.

## CLI

### Commands

| Command | What it does |
| --- | --- |
| `mcm search "..."` | search the catalog and list parts |
| `mcm item 91290A115` | full detail: specs, price breaks, stock, CAD list, images |
| `mcm cad 91290A115` | download CAD files (STEP by default) |
| `mcm image 91290A115` | download product images |
| `mcm auth` | inspect or force-refresh the cached session (normally automatic) |
| `mcm version` | print the version |

### Global flags

These go before the command (`mcm --json search ...`):

| Flag | Meaning |
| --- | --- |
| `--json` | emit JSON instead of human tables |
| `--cache-dir PATH` | where to cache the session (default `~/.cache/mcmaster`) |
| `--min-interval SECONDS` | minimum gap between requests (default `1.0`) |
| `--timeout SECONDS` | HTTP timeout (default `40`) |
| `--headed` | show the browser while creating a session |

### `mcm search`

```
mcm search QUERY... [-n N] [--offset N] [-d N] [--stock] [--filter COL=VAL]...
           [--sort price|price-desc|part|COLUMN] [--family NAME] [--facets] [--csv FILE]
```

| Flag | Meaning |
| --- | --- |
| `-n, --limit N` | rows to show (`0` = all) |
| `--offset N` | skip the first N rows |
| `-d, --details N` | enrich the first N rows with price breaks, images, CAD and specs |
| `--stock` | include delivery estimates for enriched rows |
| `--filter "Thread Size=M3"` | filter on any spec column; repeatable |
| `--facets` | list the available filter values (McMaster's live filter) |
| `--sort price` | sort by `price`, `price-desc`, `part` or a spec column name |
| `--family stainless` | choose a product family when a query spans several |
| `--csv FILE` | write the rows to CSV |

Notes:

- A bare part number works as a query: `mcm search 91290A115` prints the item page.
- Filters are narrowed **server-side** (McMaster's live filter), so a query returns only
  the matching rows instead of the whole family. Values match on token boundaries, so
  `--filter "Lg.=40"` selects 40 mm, not 140 mm. Unrecognised values fall back to a
  client-side match.
- Specs written into the query are honoured too: `mcm search "M6 x 40 mm socket head screw"`
  parses `M6` and `40 mm` server-side and returns ~8 rows instead of the whole family.
- Use `--facets` to see the exact values a column accepts before filtering.

### `mcm item`

```
mcm item PART... [--stock/--no-stock]
```

Prints the title, package price, price breaks, delivery estimate, all specs, every CAD format and
every image URL. Accepts part numbers or full URLs (`https://www.mcmaster.com/91290A115/`).

### `mcm cad`

```
mcm cad PART... [-f FORMAT] [-o DIR] [--all] [--keep-names] [--overwrite]
```

| Flag | Meaning |
| --- | --- |
| `-f, --format` | `step` (default), `step-simplified`, `iges`, `sat`, `parasolid`/`x_t`, `solidworks`/`sldprt`, `pdf-3d`, `dxf`, `dwg`, `edrw`, `pdf`, `solidworks-2d`/`slddrw` |
| `-o, --out` | destination directory (default `.`) |
| `--all` | download every 2-D and 3-D format |
| `--keep-names` | keep McMaster's original filenames |
| `--overwrite` | replace files that already exist |

Files are named `<part>.<ext>` (`91290A115.step`, `91290A115-simplified.step`). With `--all`,
variants get a suffix (`91290A115-no-threads.step`) so nothing is overwritten.

### `mcm image`

```
mcm image PART... [-o DIR] [--size large|small|thumbnail] [--all] [--url] [--overwrite]
```

`--url` prints the image URLs instead of downloading them, which is handy when you just need to
embed a picture in a document.

## Recipes

**Find a part that fits a constraint, cheapest first**

```bash
mcm search "socket head cap screw" --filter "Thread Size=1/4-20" --filter "Lg.=1" --sort price -n 10
```

**Get exact pricing, including quantity breaks**

```bash
mcm item 6389K11
#  1-24 Each      $8.18
#  25-99          $7.36
#  100 or more    $6.54
```

**Quote a bill of materials**

```bash
mcm --json item 91290A115 92196A102 6389K11 \
  | jq '. | map({part_number, price_text, stock})'
```

**Download STEP files for an assembly**

```bash
mcm cad 91290A115 92196A102 6389K11 -o models
```

**Grab a picture for a build doc**

```bash
mcm image 91290A115 -o images && ls images
```

**See what other families a search matched**

```bash
mcm search "socket head cap screw" -n 3
# other families: Stainless Steel Socket Head Screws (2,676), …  (--family)
mcm search "socket head cap screw" --family stainless -n 3
```

## Python API

```python
from mcmaster import McMaster

with McMaster() as mcm:
    results = mcm.search("socket head cap screw", limit=5, details=1, sort="price")
    print(results.total, results.product_family)      # 3587 Steel Socket Head Screws
    for listing in results:
        print(listing.part_number, listing.price_text, listing.unit_price)

    item = mcm.item("91290A115")
    print(item.title)                                  # Black-Oxide Alloy Steel Socket Head Screw, …
    print(item.price_text)                             # $13.23 per pack of 100
    print(item.specs["Thread Size"])                   # M3 × 0.5 mm
    print([c.name for c in item.cad_files])
    print(item.images[0].large_url)

    paths = mcm.download_cad("91290A115", "models")    # [PosixPath('models/91290A115.step')]
    mcm.download_image("91290A115", "images")
```

### Constructor

| Argument | Default | Meaning |
| --- | --- | --- |
| `cache_dir` | `~/.cache/mcmaster` | session cache directory |
| `session_file` | `<cache_dir>/session.json` | explicit session path |
| `min_interval` | `1.0` | seconds between requests |
| `timeout` | `40.0` | HTTP timeout |
| `headless` | `True` | browser visibility during session creation |
| `auto_refresh` | `True` | re-create the session automatically on HTTP 403 |

`MCMASTER_SESSION_FILE` and `MCMASTER_CHROME` are honoured from the environment.

### Methods

```python
mcm.search(query, limit=None, offset=0, details=0, include_stock=False,
           filters=None, family=None, sort=None) -> SearchResults
mcm.item(part_number, include_stock=True, include_price=True, use_cache=True) -> Item
mcm.price(part_number) -> Listing
mcm.cad_files(part_number) -> list[CadFile]
mcm.download_cad(part_number, dest=".", fmt="step", formats=None,
                 all_formats=False, keep_names=False, overwrite=False) -> list[Path]
mcm.download_cads(part_numbers, dest=".", fmt="step", **kwargs) -> (saved, errors)
mcm.image_url(part_number, size="large", index=0) -> str
mcm.download_image(part_number, dest=".", size="large", index=0,
                   all_images=False, overwrite=False) -> list[Path]
```

`SearchResults` is iterable, indexable and has `.part_numbers`, `.families`, `.cheapest()`.
`Listing.specs` is a `dict` of the grid's spec columns.

### Data model

| Type | Fields |
| --- | --- |
| `Listing` | `part_number`, `specs`, `price`, `price_text`, `package_quantity`, `unit_price`, `unit`, `url`, `item` |
| `Item` | `part_number`, `title`, `description`, `specs`, `spec_groups`, `images`, `cad_files`, `price_text`, `price`, `price_breaks`, `unit`, `stock`, `discontinued`, `breadcrumbs` |
| `CadFile` | `name`, `path`, `url`, `extension`, `dimension`, `simplified`, `filename` |
| `Image` | `url`, `large_url`, `small_url`, `thumbnail_url`, `width`, `height`, `alt` |
| `PriceBreak` | `quantity`, `price`, `price_text`, `level` |

### Errors

All errors derive from `mcmaster.McMasterError`:

```python
AuthenticationError  # bot check refused the request even after refreshing
SessionError         # could not create a browser session
NoResults            # the query returned no product grid
NotFound             # unknown part number or URL
DownloadError        # a download failed
RateLimited
```

## How it works

McMaster is a JavaScript app behind Akamai Bot Manager. Instead of scraping the rendered page, this
tool calls the same JSON endpoints the app calls:

1. A headless browser runs once to satisfy the bot check and capture the session cookies plus the
   site's API build tag (the `volver` cookie, e.g. `mv1796676537`). That snapshot lives in
   `~/.cache/mcmaster/session.json`. This happens automatically on first use and whenever the cached
   session is missing, stale, or rejected — there is no setup command to remember.
2. `httpx` sends Chrome-shaped requests to those endpoints:

   | Purpose | Endpoint |
   | --- | --- |
   | interpret a query | `/mv…/Search/WebSrchEng.aspx` |
   | result grid | `/mv…/Navigate/ContentWebPart.aspx` |
   | item specs, images, CAD list | `/mv…/Navigate/ItmPrsnttnWebPart.aspx` |
   | price and quantity breaks | `/mv…/WebParts/OrderServer/ItmPrsnttnDynamicDat.aspx` |
   | delivery estimate | same endpoint, `acttxt=getstockstatus` |

3. The grid is returned as a real table model (`Rows`, `ColumnIds`, cell metadata), which is why
   every spec column and package price comes through as data rather than parsed HTML.
4. A `403` from the bot check triggers an automatic session refresh and retry (twice), so a
   session that goes bad mid-run heals itself.
5. The session is more than the four bot-check cookies (`bid`, `ak_bmsc`, `volver`, `cat`).
   McMaster's page JavaScript also sets `trkrvisit`, `cntnrwdth` and `viewporthgt` a moment later;
   a session captured the instant the sensor cookies arrive is missing them, and Akamai caps it at
   roughly six requests before answering `403`. The bundled Playwright bootstrap waits a beat for
   them (and drives a 1440×1000 viewport, which the width/height cookies record). An alternative
   bootstrap — e.g. a Qt WebEngine one — must do the same or it will see intermittent "bot check
   refused" failures.

A search makes two requests for a narrow query, and up to four for a broad one (category, family,
grid); an item makes two or three; each CAD file is one download.

## Limits and quirks

- **One family per search.** McMaster's own search lands on a family (e.g. "Steel Socket Head
  Screws"). `results.families` lists the rest; switch with `--family` / `family=`.
- **Broad queries list their families.** A one-word query like `screws` lands on a category page; the
  client returns every matching family (`results.families`) with its count instead of drilling into
  one, and `--family` picks the one you want ("hex head", "stainless", …).
- **Generic column names in merged tables.** When a family defines a stacked attribute, the payload
  only contains a placeholder name (`GS 1 - Base`). Those columns appear as `group_1`, `pack`, ….
  Values are correct, and `item()` always gives the real spec names (`Material`, `Finish`, …).
- **Prices are per package.** `$13.23 per pack of 100` means `Listing.unit_price == 0.1323`.
  Quote the basis, not just the number.
- **Delivery estimates move during the day.** Treat `stock` as a snapshot, not a promise.
- **No ordering, account pricing or lead times.** This is catalog data only.
- **The endpoints are undocumented**, so a site change can break parsing until the parser is updated.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `SessionError: Playwright is required` | `pip install playwright` (or use the `browser` extra) |
| `SessionError: could not launch a browser` | install Chrome/Chromium, or set `MCMASTER_CHROME=/path/to/chrome` |
| `AuthenticationError` / repeated 403 | usually self-heals on the next command; if not, wait a minute and retry, then `mcm --headed auth --refresh` |
| Works locally but not on a server | the session is tied to IP + user agent; refresh there, or copy a `session.json` and set `MCMASTER_SESSION_FILE` |
| `NoResults` on a valid query | the query may be too broad for a grid; add a material or size word, or use `--family` |
| Wrong/empty specs in a merged table | use `mcm item <part>` for authoritative spec names |
| Slow responses | the default throttle is 1 request/second; raise `--min-interval` if you get 403s |

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev,browser]'

pytest                                      # parser + CLI tests, no network
MCMASTER_E2E=1 pytest tests/test_live.py    # live smoke test (search, item, STEP)
```

Layout:

```
src/mcmaster/api.py       McMaster client
src/mcmaster/client.py    HTTP session, throttling, 403 recovery
src/mcmaster/_browse.py   one-time browser cookie bootstrap
src/mcmaster/_parse.py    parsers for search, grid, item and pricing payloads
src/mcmaster/models.py    dataclasses returned to callers
src/mcmaster/cli.py       the mcm command
tests/                    offline fixture tests + live smoke tests
.agents/skills/mcmaster/  agent skill describing how to use the tool
```

## Legal

Unofficial tool. Not affiliated with McMaster-Carr. It uses undocumented endpoints that may change
without notice. Keep request rates low (the default is one per second), cache what you fetch, and use
it for your own quoting and CAD lookups rather than redistributing McMaster's catalog.
