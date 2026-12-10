---
name: mcmaster
description: Look up McMaster-Carr parts, specs, package/unit pricing, quantity breaks, delivery estimates, product images and CAD files (STEP, simplified STEP, IGES, SAT, Parasolid, SolidWorks, DXF, DWG, PDF) with the local `mcm` CLI or the `mcmaster` Python package. Use this skill whenever a task involves McMaster-Carr part numbers (like 91290A115), fastener or component sourcing, comparing catalog prices, filling a BOM with real McMaster parts, or getting STEP models for CAD work — even when the user only says something like "find me a 1/4-20 socket head cap screw", "how much is this screw", or "download the CAD for these parts".
---

# McMaster-Carr parts, pricing and CAD

`mcm` turns McMaster-Carr's catalog into data: search a family, filter on any spec, read package
prices and quantity breaks, and download images or CAD files. It handles the site's bot check with a
cached headless-browser session, then speaks plain HTTP.

Default repo location: `~/Code/mcmastercli` (override with `$MCMASTER_REPO`).

## Check the tool before anything else

```bash
command -v mcm || ls "${MCMASTER_REPO:-$HOME/Code/mcmastercli}/.venv/bin/mcm"
mcm version
```

If it is missing, install it once (uv keeps it out of the system Python):

```bash
cd "${MCMASTER_REPO:-$HOME/Code/mcmastercli}"
uv tool install --editable . --with playwright
```

There is no auth step to run. The first command that needs the network creates the session in
`~/.cache/mcmaster/session.json` by itself (headless Chrome, a few seconds) and re-creates it
whenever it expires or McMaster rejects it. `mcm auth` exists only to inspect or force a refresh.
If the tool is only in the project venv, use
`"${MCMASTER_REPO:-$HOME/Code/mcmastercli}/.venv/bin/mcm"` or activate `.venv` first.

The session is more than the four bot-check cookies (`bid`, `ak_bmsc`, `volver`, `cat`): McMaster's
page JS also sets `trkrvisit`, `cntnrwdth` and `viewporthgt` a moment later, and a session captured
without them is capped by Akamai (~6 requests) then answered 403. The bundled Playwright bootstrap
captures them; an alternative bootstrap (e.g. a Qt WebEngine one) must wait a beat for them too.

## Command reference

```bash
mcm search QUERY... [flags]     # list parts
mcm item PART...                # full detail for part numbers or URLs
mcm cad  PART... -o DIR [-f FMT]  # download CAD
mcm image PART... -o DIR        # download images
mcm --json ...                  # machine-readable output (global, before the command)
```

Search flags that matter:

| Flag | Use it for |
| --- | --- |
| `-n/--limit N`, `--offset N` | how many rows to show |
| `--filter "Column=Value"` | narrow server-side by any spec column; repeatable, token-boundary match |
| `--facets` | list the exact values a spec column accepts (McMaster's live filter) |
| `--sort price\|price-desc\|part\|COLUMN` | cheapest first, etc. |
| `--family NAME` | pick another product family when a query spans several |
| `-d/--details N` + `--stock` | add unit price, breaks, stock, images, CAD for the first N rows |
| `--csv FILE` | hand a spreadsheet to the user |

`mcm cad -f` accepts `step` (default), `step-simplified`, `iges`, `sat`, `parasolid`/`x_t`,
`solidworks`/`sldprt`, `pdf-3d`, `dxf`, `dwg`, `edrw`, `pdf`, `solidworks-2d`/`slddrw`, and `--all`
for every format.

## Workflow

1. **Search broad, then narrow.** Start with the product words the user used. A one-word query
   ("screws", "bearings") returns the matching product families with their counts; pick one with
   `--family`. Add `--filter` per constraint ("Thread Size=1/4-20", "Lg.=1", "Material=18-8")
   rather than stuffing everything into one query — filters map to the catalog's own spec columns and
   narrow **server-side**, so the grid only contains matching rows. Values match on token boundaries
   ("40" selects 40 mm, not 140 mm). Use `--facets` to see the exact values a column accepts, and note
   that specs written into the query ("M6 x 40 mm socket head screw") are honoured too.
2. **Confirm the exact part before quoting or downloading.** `mcm item <part>` prints the title,
   specs, price basis, breaks and stock. A part number that does not exist returns `NotFound`.
3. **Quote with the price basis.** Listings are priced per package. Use `price_text` verbatim
   (`$13.23 per pack of 100`) or `price` + `package_quantity`, never a bare number.
4. **Download files only after the part is confirmed**, into a directory the user named or a
   sensible one (`models/`, `images/`). Report the paths and sizes.

Prefer `--json` whenever you need to compute, compare or filter in code; prefer the human table when
the user is just reading. The two combine well:

```bash
mcm --json search "socket head cap screw" --filter "Thread Size=M3" --sort price -n 20 \
  | jq -r '.listings[] | [.part_number, .price_text, .specs["Lg."]] | @tsv'
```

## Recipes

**Find something that meets constraints**

```bash
mcm search "socket head cap screw" --filter "Thread Size=1/4-20" --filter "Lg.=1" --sort price -n 8
```

If the family is wrong (steel vs stainless vs low-profile), the header prints the alternatives; rerun
with `--family stainless`.

**Price one or many part numbers**

```bash
mcm item 91290A115 92196A102
mcm --json item 91290A115 92196A102 | jq '.[] | {part_number, price_text, stock}'
```

**Pull STEP files for a BOM**

```bash
mcm cad 91290A115 92196A102 6389K11 -o models          # one file each
mcm cad 91290A115 --all -o models/all                  # every format
```

**Get an image into a document**

```bash
mcm image 91290A115 -o images        # images/91290A115.png
mcm image 91290A115 --url            # just print URLs
```

**Compare two families on the same spec**

```bash
mcm search "socket head cap screw" --family stainless --filter "Thread Size=M3" -n 5
mcm search "socket head cap screw" --family steel    --filter "Thread Size=M3" -n 5
```

## Reading results correctly

`--json` gives `{query, total, product_family, families, listings[]}` for search and an array of
items for `item`. Key fields:

- `listing.part_number`, `listing.specs` (dict of the grid's columns), `listing.price`,
  `listing.price_text`, `listing.package_quantity`, `listing.unit_price`, `listing.unit`
- `item.title`, `item.description`, `item.specs` (real names: `Material`, `Thread Size`, `Finish`),
  `item.price_breaks` (`[{quantity: "1-24 Each", price: 8.18}]`), `item.stock`,
  `item.images[]`, `item.cad_files[]` (`name`, `extension`, `simplified`, `url`)
- `search.total` is the full family count; `listings` is only what you asked to see.

Three traps:

1. **`group_1` / `pack` columns.** In merged tables McMaster only exposes placeholder column names,
   so material/finish may appear as `group_1` and pack size as `pack`. The values are correct; for
   authoritative names always read `item.specs`.
2. **Package vs each.** `unit_price` is `price / package_quantity`; use it for per-piece comparisons,
   but quote the package price the user will actually pay.
3. **One family per search.** `search.total` covers the selected family, not every family the words
   matched. Say so if the user expects a global count.

## Errors and what to do

| Error | Action |
| --- | --- |
| `AuthenticationError` (HTTP 403) | it already refreshed and retried twice; wait ~60s and rerun the command, then `mcm --headed auth --refresh` as a last resort |
| `SessionError` | Playwright or a browser is missing: `pip install playwright` and install Chrome/Chromium; it retries a visible window automatically when one is available |
| `NoResults` | query too broad or not a catalog term; add material/size words, or use a part number |
| `NotFound` | the part number is wrong or discontinued; search for it instead of guessing |
| `DownloadError` | retry once; if it still fails, report the file that failed rather than skipping silently |

Never invent a part number, price or spec. If the lookup fails or the catalog has nothing that
matches, say that plainly and offer the closest matches you did find.

## House rules

- Keep the default 1 second between requests (`--min-interval`). Bulk jobs of more than ~20 parts take
  a while: run them once, save the output, and reuse it rather than re-querying.
- Downloaded files go to the directory the user chose; do not delete or overwrite existing files
  without `--overwrite` and a reason.
- This is a personal quoting/CAD tool against an unofficial API. Do not build bulk scrapes of the
  catalog or redistribute the data.
- The tool cannot place orders, see account-specific pricing, or promise lead times — say so if asked.
