"""Command line interface: ``mcm``."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Dict, List, Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from . import __version__
from .api import McMaster, from_url
from .errors import McMasterError
from .models import Item, Listing, SearchResults

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    rich_markup_mode="rich",
    help="Search McMaster-Carr, inspect pricing, and download images / STEP files.",
)
console = Console()
err_console = Console(stderr=True)

#: Spec columns that read well in a compact table, in order of preference.
#: Identifying dimensions (fastener sizes, bearing bore/OD/width) come first,
#: then material/finish, then the remaining physical attributes.
PREFERRED_SPECS = [
    "Thread Size",
    "Length",
    "Lg.",
    "For Shaft Dia.",
    "For Housing ID",
    "Bore",
    "OD",
    "Width",
    "Wd.",
    "ID",
    "Dia.",
    "Material",
    "Finish",
    "Head Dia.",
    "Pkg. Qty.",
]


class State:
    """Lazily built client, so ``mcm --help`` never touches the network."""

    def __init__(
        self,
        *,
        cache_dir: Optional[Path],
        min_interval: float,
        timeout: float,
        headless: bool,
        as_json: bool,
    ) -> None:
        self.cache_dir = cache_dir
        self.min_interval = min_interval
        self.timeout = timeout
        self.headless = headless
        self.as_json = as_json
        self._client: Optional[McMaster] = None

    @property
    def mcm(self) -> McMaster:
        if self._client is None:
            self._client = McMaster(
                cache_dir=self.cache_dir,
                min_interval=self.min_interval,
                timeout=self.timeout,
                headless=self.headless,
                log=lambda msg: err_console.print(f"[dim]{msg}[/dim]"),
            )
        return self._client


@app.callback()
def main_callback(
    ctx: typer.Context,
    as_json: bool = typer.Option(False, "--json", help="Emit JSON instead of tables."),
    cache_dir: Optional[Path] = typer.Option(
        None, "--cache-dir", help="Where to cache the browser session (default ~/.cache/mcmaster)."
    ),
    min_interval: float = typer.Option(
        1.0, "--min-interval", min=0.0, help="Minimum seconds between requests."
    ),
    timeout: float = typer.Option(40.0, "--timeout", help="HTTP timeout in seconds."),
    headed: bool = typer.Option(False, "--headed", help="Show the browser while bootstrapping the session."),
) -> None:
    ctx.obj = State(
        cache_dir=cache_dir,
        min_interval=min_interval,
        timeout=timeout,
        headless=not headed,
        as_json=as_json,
    )


# --------------------------------------------------------------------------- search
@app.command()
def search(
    ctx: typer.Context,
    query: List[str] = typer.Argument(..., help="Search terms or a part number."),
    limit: int = typer.Option(20, "-n", "--limit", help="Rows to show (0 = all)."),
    offset: int = typer.Option(0, "--offset", help="Skip the first N rows."),
    details: int = typer.Option(
        0, "-d", "--details", help="Enrich the first N rows with full item data."
    ),
    stock: bool = typer.Option(False, "--stock", help="Include delivery estimates for enriched rows."),
    filters: Optional[List[str]] = typer.Option(
        None, "--filter", help="Filter rows: 'Thread Size=M3' (repeatable)."
    ),
    facets: bool = typer.Option(
        False, "--facets", help="List the available filter values (the live filter)."
    ),
    order: Optional[str] = typer.Option(
        None, "--sort", help="Sort by 'price', 'price-desc' or a spec column name."
    ),
    family: Optional[str] = typer.Option(
        None, "--family", help="Pick a product family when a query spans several."
    ),
    csv_out: Optional[Path] = typer.Option(None, "--csv", help="Write rows to a CSV file."),
) -> None:
    """Search the catalog and list matching parts."""
    state: State = ctx.obj
    text = " ".join(query).strip()
    parsed_filters = _parse_filters(filters)

    if facets:
        _print_facets(state.mcm.facets(text, family=family), state.as_json)
        return

    results = state.mcm.search(
        text,
        limit=limit or None,
        offset=offset,
        details=details,
        include_stock=stock,
        filters=parsed_filters,
        sort=order,
        family=family,
    )

    if csv_out:
        _write_csv(results, csv_out)
        console.print(f"[green]wrote[/green] {csv_out} ({len(results.listings)} rows)")
        return

    if state.as_json:
        _dump(_results_dict(results))
        return

    if not results.listings:
        if results.families:
            _print_families(text, results)
            raise typer.Exit(0)
        console.print("[yellow]no matching parts[/yellow]")
        raise typer.Exit(1)

    if results.search_type == "part" and results.listings[0].item is not None:
        _print_item(results.listings[0].item)
        return

    console.print(
        f"[bold]{results.search_name or text}[/bold] — "
        f"{results.total:,} matching parts"
        + (f", showing {len(results.listings)}" if len(results.listings) != results.total else "")
    )
    if len(results.families) > 1:
        others = [
            f"{family.title} ({family.product_count:,})"
            for family in results.families
            if family.title != results.product_family
        ]
        if others:
            more = " …" if len(others) > 4 else ""
            console.print(f"[dim]other families: {', '.join(others[:4])}{more}  (--family)[/dim]")
    _print_listings(results.listings)


# --------------------------------------------------------------------------- item
@app.command()
def item(
    ctx: typer.Context,
    parts: List[str] = typer.Argument(..., help="Part number(s) or McMaster URLs."),
    stock: bool = typer.Option(True, "--stock/--no-stock", help="Include delivery estimate."),
) -> None:
    """Show the full detail page for one or more part numbers."""
    state: State = ctx.obj
    payload = []
    for raw in parts:
        part_number = from_url(raw)
        try:
            details = state.mcm.item(part_number, include_stock=stock, use_cache=False)
        except McMasterError as exc:
            if state.as_json:
                payload.append({"part_number": part_number, "error": str(exc)})
                continue
            err_console.print(f"[red]{part_number}:[/red] {exc}")
            continue
        payload.append(details)

    if state.as_json:
        _dump([p.to_dict() if isinstance(p, Item) else p for p in payload])
        return

    for details in payload:
        if isinstance(details, dict):
            continue
        _print_item(details)


# --------------------------------------------------------------------------- CAD
@app.command()
def cad(
    ctx: typer.Context,
    parts: List[str] = typer.Argument(..., help="Part number(s) or McMaster URLs."),
    fmt: str = typer.Option("step", "-f", "--format", help="step, step-simplified, iges, sat, x_t, sldprt, dxf, dwg, pdf..."),
    out: Path = typer.Option(Path("."), "-o", "--out", help="Destination directory."),
    all_formats: bool = typer.Option(False, "--all", help="Download every format McMaster offers."),
    keep_names: bool = typer.Option(False, "--keep-names", help="Keep McMaster's original filenames."),
    overwrite: bool = typer.Option(False, "--overwrite", help="Replace existing files."),
) -> None:
    """Download CAD files (STEP by default) for selected parts."""
    state: State = ctx.obj
    saved: Dict[str, List[Path]] = {}
    errors: Dict[str, str] = {}
    for raw in parts:
        part_number = from_url(raw)
        try:
            saved[part_number] = state.mcm.download_cad(
                part_number,
                out,
                fmt,
                all_formats=all_formats,
                keep_names=keep_names,
                overwrite=overwrite,
            )
        except McMasterError as exc:
            errors[part_number] = str(exc)

    if state.as_json:
        _dump(
            {
                "saved": {k: [str(p) for p in v] for k, v in saved.items()},
                "errors": errors,
            }
        )
    else:
        for part_number, files in saved.items():
            for path in files:
                size = path.stat().st_size / 1024
                console.print(f"[green]✓[/green] {part_number}  {path}  [dim]({size:,.0f} KB)[/dim]")
        for part_number, message in errors.items():
            err_console.print(f"[red]✗ {part_number}:[/red] {message}")

    if errors:
        raise typer.Exit(1)


# --------------------------------------------------------------------------- images
@app.command()
def image(
    ctx: typer.Context,
    parts: List[str] = typer.Argument(..., help="Part number(s) or McMaster URLs."),
    out: Path = typer.Option(Path("."), "-o", "--out", help="Destination directory."),
    size: str = typer.Option("large", "--size", help="large, small or thumbnail."),
    every: bool = typer.Option(False, "--all", help="Download every image, not just the first."),
    url_only: bool = typer.Option(False, "--url", help="Print image URLs instead of downloading."),
    overwrite: bool = typer.Option(False, "--overwrite", help="Replace existing files."),
) -> None:
    """Download product images."""
    state: State = ctx.obj
    saved: Dict[str, List[str]] = {}
    errors: Dict[str, str] = {}
    for raw in parts:
        part_number = from_url(raw)
        try:
            if url_only:
                details = state.mcm.item(part_number, include_stock=False, include_price=False)
                saved[part_number] = [i.url for i in details.images]
            else:
                files = state.mcm.download_image(
                    part_number, out, size=size, all_images=every, overwrite=overwrite
                )
                saved[part_number] = [str(p) for p in files]
        except McMasterError as exc:
            errors[part_number] = str(exc)

    if state.as_json:
        _dump({"saved": saved, "errors": errors})
    else:
        for part_number, values in saved.items():
            for value in values:
                console.print(f"[green]✓[/green] {part_number}  {value}")
        for part_number, message in errors.items():
            err_console.print(f"[red]✗ {part_number}:[/red] {message}")
    if errors:
        raise typer.Exit(1)


# --------------------------------------------------------------------------- auth
@app.command()
def auth(
    ctx: typer.Context,
    refresh: bool = typer.Option(False, "--refresh", help="Force a new browser session."),
    show: bool = typer.Option(False, "--show", help="Print cookie names and values."),
) -> None:
    """Inspect, force-refresh, or debug the cached session.

    Sessions are created automatically on first use, so this is optional — it is
    here for troubleshooting and for CI jobs that want to warm the cache.
    """
    state: State = ctx.obj
    client = state.mcm
    if refresh:
        client.session.refresh()

    data = client.session.data
    info = {
        "session_file": str(client.session.session_file),
        "api_version": client.session.api_version,
        "user_agent": data.user_agent,
        "cookies": len(data.cookies),
        "age_seconds": round(client.session.session_age),
    }
    if state.as_json:
        _dump({**info, "cookie_names": [c["name"] for c in data.cookies]})
        return

    table = Table(show_header=False, box=None)
    for key, value in info.items():
        table.add_row(f"[dim]{key}[/dim]", str(value))
    console.print(Panel(table, title="McMaster session", border_style="cyan"))
    if show:
        for cookie in data.cookies:
            console.print(f"{cookie['name']}={cookie['value']}")


@app.command()
def version() -> None:
    """Print the installed version."""
    console.print(f"mcmaster {__version__}")


# --------------------------------------------------------------------------- output
def _dump(payload: object) -> None:
    typer.echo(json.dumps(payload, indent=2, default=str))


def _results_dict(results: SearchResults) -> Dict[str, object]:
    return {
        "query": results.query,
        "url": results.url,
        "search_type": results.search_type,
        "total": results.total,
        "product_family": results.product_family,
        "families": [family.to_dict() for family in results.families],
        "listings": [listing.to_dict() for listing in results.listings],
    }


def _parse_filters(filters: Optional[List[str]]) -> Dict[str, str]:
    parsed: Dict[str, str] = {}
    for raw in filters or []:
        if "=" not in raw:
            raise typer.BadParameter(f"filter must look like 'Column=Value', got {raw!r}")
        key, value = raw.split("=", 1)
        parsed[key.strip()] = value.strip()
    return parsed


def _is_numeric(value: str) -> bool:
    """True when a spec value looks like a measurement (contains a digit)."""
    return any(ch.isdigit() for ch in (value or ""))


def _spec_columns(listings: List[Listing], limit: int = 4) -> List[str]:
    counts: Dict[str, int] = {}
    numeric: Dict[str, bool] = {}
    for listing in listings:
        for key, value in listing.specs.items():
            if value:
                counts[key] = counts.get(key, 0) + 1
                numeric[key] = numeric.get(key, False) or _is_numeric(value)

    ordered: List[str] = []
    for preferred in PREFERRED_SPECS:
        for key in counts:
            if key.lower() == preferred.lower() and key not in ordered:
                ordered.append(key)

    def by_frequency(name: str) -> tuple:
        return (-counts[name], name)

    # After the preferred columns, measurements (numeric values) read better in a
    # compact table than free-text descriptors, so they go first.
    ordered.extend(
        sorted(
            (key for key in counts if key not in ordered and numeric.get(key, False)),
            key=by_frequency,
        )
    )
    ordered.extend(
        sorted(
            (key for key in counts if key not in ordered and not numeric.get(key, False)),
            key=by_frequency,
        )
    )
    return ordered[:limit]


def _print_facets(facets: Dict[str, List[str]], as_json: bool) -> None:
    """Render the live-filter values available for a search."""
    if as_json:
        _dump(facets)
        return
    for column, values in facets.items():
        console.print(f"[bold]{column}[/bold]  [dim]({len(values)})[/dim]")
        console.print("  " + "  ".join(values))


def _print_families(text: str, results: SearchResults) -> None:
    """List every product family a broad query matched, for the user to pick one."""
    console.print(
        f"[bold]{results.search_name or text}[/bold] — "
        f"{results.total:,} matching parts across {len(results.families)} families"
    )
    table = Table(box=None, pad_edge=False, header_style="bold")
    table.add_column("#", justify="right", style="dim", no_wrap=True)
    table.add_column("Family")
    table.add_column("Parts", justify="right", no_wrap=True)
    for index, family in enumerate(results.families, start=1):
        table.add_row(str(index), family.title, f"{family.product_count:,}")
    console.print(table)
    console.print(f"[dim]pick one with  --family \"{results.families[0].title}\"[/dim]")


def _print_listings(listings: List[Listing]) -> None:
    table = Table(box=None, pad_edge=False, header_style="bold")
    table.add_column("#", justify="right", style="dim", no_wrap=True)
    table.add_column("Part number", no_wrap=True)
    table.add_column("Price", justify="right", no_wrap=True)
    specs = _spec_columns(listings)
    if any(l.item for l in listings):
        table.add_column("Stock", no_wrap=True, overflow="ellipsis", max_width=24)
    for column in specs:
        table.add_column(column, overflow="ellipsis", max_width=26)

    for index, listing in enumerate(listings, start=1):
        row = [str(index), listing.part_number, listing.price_text or "—"]
        if any(l.item for l in listings):
            stock = (listing.item.stock if listing.item else None) or "—"
            row.append(stock)
        row.extend(listing.specs.get(column, "") for column in specs)
        table.add_row(*row)
    console.print(table)


def _print_item(item: Item) -> None:
    header = f"[bold]{item.part_number}[/bold]  {item.title}"
    lines = [header]
    if item.price_text:
        lines.append(f"[green]{item.price_text}[/green]")
    for tier in item.price_breaks:
        lines.append(f"  {tier.quantity:<16} {tier.price_text}")
    if item.stock:
        lines.append(f"[cyan]{item.stock}[/cyan]")
    if item.discontinued:
        lines.append(f"[red]discontinued: {item.discontinued_message}[/red]")
    console.print(Panel("\n".join(lines), border_style="cyan"))
    if item.description:
        console.print(f"[dim]{item.description[:600]}[/dim]\n")

    specs = Table(show_header=False, box=None, pad_edge=False)
    specs.add_column(style="dim", no_wrap=True)
    specs.add_column()
    for name, value in item.specs.items():
        specs.add_row(name, value)
    console.print(specs)

    if item.cad_files:
        cad_table = Table(title="CAD files", box=None, header_style="bold")
        cad_table.add_column("Format")
        cad_table.add_column("File")
        for cad in item.cad_files:
            label = cad.name + (" (simplified)" if cad.simplified else "")
            cad_table.add_row(label, cad.filename)
        console.print(cad_table)

    if item.images:
        console.print("[bold]Images[/bold]")
        for image in item.images:
            console.print(f"  {image.large_url}")
    console.print(f"[dim]{item.url}[/dim]\n")


def _write_csv(results: SearchResults, path: Path) -> None:
    spec_columns: List[str] = []
    for listing in results.listings:
        for key in listing.specs:
            if key not in spec_columns:
                spec_columns.append(key)

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["part_number", "price", "price_text", "package_quantity", "unit_price", "unit", "url", *spec_columns]
        )
        for listing in results.listings:
            writer.writerow(
                [
                    listing.part_number,
                    "" if listing.price is None else f"{listing.price:.4f}",
                    listing.price_text or "",
                    listing.package_quantity or "",
                    "" if listing.unit_price is None else f"{listing.unit_price:.6f}",
                    listing.unit or "",
                    listing.url,
                    *(listing.specs.get(column, "") for column in spec_columns),
                ]
            )


def main() -> None:
    try:
        app()
    except McMasterError as exc:
        err_console.print(f"[red]error:[/red] {exc}")
        raise SystemExit(1) from exc


if __name__ == "__main__":  # pragma: no cover
    main()
