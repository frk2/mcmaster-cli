# mcmaster

Search **McMaster-Carr**, read listings and pricing, and pull product images and CAD files (STEP by
default) from Python or the terminal.

It talks to the same JSON endpoints the McMaster web app uses, so you get real structured data —
part numbers, every spec column, package pricing, price breaks, stock estimates, image URLs and
CAD file listings — rather than scraped HTML.

```python
from mcmaster import McMaster

with McMaster() as mcm:
    results = mcm.search("socket head cap screw", limit=5, details=1)
    print(results[0].part_number, results[0].price_text)   # 91290A115  $13.23

    item = mcm.item("91290A115")
    print(item.title)          # Black-Oxide Alloy Steel Socket Head Screw, ...
    print(item.price_breaks)   # [] / [PriceBreak(quantity='1-24 Each', price=8.18), ...]
    print(item.specs["Thread Size"])

    mcm.download_cad("91290A115", "models")     # models/91290A115.step
    mcm.download_image("91290A115", "images")   # images/91290A115.png
```

```console
$ mcm search "socket head cap screw" -n 5 -d 1
Steel Socket Head Screws — 3,587 matching parts, showing 5
┏━━━┳━━━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━┳━━━━━━┳━━━━━━━━┓
┃ # ┃ Part number ┃ Price     ┃ Thread Size   ┃ Lg.         ┃ Head ┃ Stock  ┃
┡━━━╇━━━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━╇━━━━━━╇━━━━━━━━┩
│ 1 │ 91290A115   │ $13.23    │ M3 × 0.5 mm   │ 10 mm       │ ...  │ ...    │
└───┴────────────┴───────────┴───────────────┴─────────────┴──────┴────────┘

$ mcm cad 91290A115 92196A102 -o models
✓ 91290A115  models/91290A115.step  (1,697 KB)
✓ 92196A102  models/92196A102.step  (2,140 KB)
```

---

## Install

```bash
pip install mcmaster
# only needed once, to mint the browser session used to get past the bot check:
pip install 'mcmaster[browser]'
```

The browser step needs a Chrome/Chromium binary. The tool looks for `google-chrome`, `chromium`,
`$MCMASTER_CHROME`, or Playwright's bundled Chromium (then run `playwright install chromium`).
You can also drive it headed once with `mcm --headed auth --refresh`.

## CLI

```
mcm search "socket head cap screw"      # table of parts
mcm item 91290A115                      # specs, price breaks, stock, CAD list, images
mcm cad 91290A115 -o models -f step     # download STEP (default)
mcm cad 91290A115 -f step-simplified    # simplified STEP
mcm cad 91290A115 --all                 # every 2-D and 3-D format
mcm image 91290A115 -o images --all     # all images, large size
mcm auth                                # show the cached session
mcm auth --refresh                      # re-mint the session
```

Useful flags:

| Flag | Meaning |
| --- | --- |
| `--json` | machine-readable output (global) |
| `-n, --limit` / `--offset` | page through rows |
| `-d, --details N` | enrich the first N rows with price breaks, stock, images, CAD |
| `--filter "Thread Size=M3"` | filter rows on any spec column (repeatable) |
| `--family stainless` | pick a product family when a query spans several |
| `--sort price` / `--sort "Thread Size"` | sort rows |
| `--csv out.csv` | write rows to CSV |
| `--min-interval 2` | seconds between requests (global, default 1.0) |

## Python API

### `McMaster(...)`

| Argument | Default | Meaning |
| --- | --- | --- |
| `cache_dir` | `~/.cache/mcmaster` | where the browser session is cached |
| `session_file` | `<cache_dir>/session.json` | explicit session path |
| `min_interval` | `1.0` | throttling between requests |
| `timeout` | `40.0` | HTTP timeout |
| `headless` | `True` | browser visibility during bootstrap |
| `auto_refresh` | `True` | re-mint the session automatically on HTTP 403 |

`sessions` are also honoured from `MCMASTER_SESSION_FILE` (a JSON file) so you can ship one around.

### Methods

```python
mcm.search(query, limit=None, offset=0, details=0, include_stock=False, filters=None,
           family=None, sort=None) -> SearchResults
mcm.item(part_number, include_stock=True, include_price=True) -> Item
mcm.price(part_number) -> Listing
mcm.cad_files(part_number) -> list[CadFile]
mcm.download_cad(part_number, dest=".", fmt="step", formats=None, all_formats=False,
                 keep_names=False, overwrite=False) -> list[Path]
mcm.download_cads(part_numbers, dest=".", fmt="step", **kw) -> (saved, errors)
mcm.image_url(part_number, size="large", index=0) -> str
mcm.download_image(part_number, dest=".", size="large", index=0,
                   all_images=False, overwrite=False) -> list[Path]
mcm.download_images(part_number, dest=".", **kw) -> list[Path]
```

`SearchResults` is iterable and indexable; `Listing.specs` is a `dict` of the table's columns.

### CAD formats

`step` (default), `step-simplified`, `iges`, `sat`, `parasolid`/`x_t`, `solidworks`/`sldprt`,
`pdf-3d`, `dxf`, `dwg`, `edrw`, `pdf`, `solidworks-2d`/`slddrw`.

Files are named `<part>.<ext>` by default (`91290A115.step`, `91290A115-simplified.step`); pass
`keep_names=True` / `--keep-names` for McMaster's original filenames.

### Errors

All errors derive from `mcmaster.McMasterError`:

```python
AuthenticationError  # bot check refused us even after refreshing
SessionError         # could not establish a browser session
NoResults            # query returned no product table
NotFound             # unknown part or URL
DownloadError        # file download failed
RateLimited
```

## How it works

McMaster is a JavaScript app behind Akamai Bot Manager, and it does not expose a public product API.
This package:

1. Opens a headless browser **once** and lets the Akamai sensor run, capturing the session cookies
   (`_abck`, `bid`, `ak_bmsc`, …) and the site's API build tag (`volver`, e.g. `mv1796676537`).
   That snapshot is cached in `~/.cache/mcmaster/session.json` and reused for hours.
2. Uses `httpx` with Chrome-shaped headers for every request:

   | Purpose | Endpoint |
   | --- | --- |
   | interpret query | `/mv…/Search/WebSrchEng.aspx` |
   | result grid | `/mv…/Navigate/ContentWebPart.aspx` |
   | item detail, images, CAD list | `/mv…/Navigate/ItmPrsnttnWebPart.aspx` |
   | price + price breaks | `/mv…/WebParts/OrderServer/ItmPrsnttnDynamicDat.aspx?acttxt=dynamicdat` |
   | delivery estimate | same endpoint with `acttxt=getstockstatus` |

3. Parses the grid's real table model (`Rows` + `ColumnIds` + cell metadata), so pricing, package
   quantities and every spec column come through as data.
4. Refreshes the cached session automatically the first time a request comes back `403`.

### Known quirks

* **Merged tables use generic column names.** When a family defines a "stacked" attribute, McMaster's
  payload only has a placeholder (`GS 1 - Base`, `GH - Default`) because the display label lives
  elsewhere. Those columns surface as `group_1`, `pack`, … — their *values* are correct, and the
  per-item specs from `item()` always have real names (`Material`, `Finish`, `Thread Size`, …).
* A search returns one product family's grid, not every family the search matched — that is how the
  site itself behaves. `results.families` lists the alternatives and `--family "stainless"` (or
  `family=...` in Python) switches grids.
* Prices are per package; `Listing.unit_price` divides by `package_quantity`.
* Stock text is a delivery estimate and changes during the day.

## Legal

This is an unofficial tool. It is not affiliated with McMaster-Carr, and it uses undocumented
endpoints that can change at any time. Respect McMaster's terms of use: keep request rates low
(default is one request per second), cache what you fetch, and use it for your own quoting and CAD
lookups rather than bulk redistribution of their catalog.

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev,browser]'
pytest                        # parser tests, no network
MCMASTER_E2E=1 pytest tests/test_live.py   # live smoke test
```
