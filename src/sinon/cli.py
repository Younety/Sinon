import json

import typer

from sinon.data.overpass import KIND_FILTERS, BBox, discover

app = typer.Typer(help="Sinon — macro indicators from open Earth-observation data.")
sites_app = typer.Typer(help="Manage sites of interest.")
app.add_typer(sites_app, name="sites")


@sites_app.command("discover")
def sites_discover(
    bbox: tuple[float, float, float, float] = typer.Option(
        ..., help="west south east north, in degrees"
    ),
    kind: str = typer.Option("oil_tank", help=f"One of: {', '.join(sorted(KIND_FILTERS))}"),
    as_json: bool = typer.Option(False, "--json", help="Print GeoJSON instead of a table"),
) -> None:
    """List candidate sites from OpenStreetMap in a bounding box."""
    candidates = discover(kind, BBox(*bbox))
    if as_json:
        features = [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [c.lon, c.lat]},
                "properties": {"name": c.name, "source": "osm", "source_ref": c.source_ref,
                               "licence": "ODbL-1.0", "verified": False, **c.tags},
            }
            for c in candidates
        ]
        typer.echo(json.dumps({"type": "FeatureCollection", "features": features}, indent=2))
        return
    typer.echo(f"{len(candidates)} candidate(s) — © OpenStreetMap contributors (ODbL)")
    for c in candidates:
        typer.echo(f"{c.source_ref:<22} {c.lat:9.5f} {c.lon:10.5f}  {c.name}")


@app.command()
def version() -> None:
    from sinon import __version__

    typer.echo(__version__)


if __name__ == "__main__":
    app()
