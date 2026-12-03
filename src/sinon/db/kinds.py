"""Kinds of sites SinoN knows, with the attributes that make sense for each.

The list is meant to grow: adding a kind is one entry here, no change to the database.
Attribute names are shared across kinds where they mean the same thing (capacity,
operator, status...), so that one query can compare, say, the capacity of reservoirs and
of oil terminals, each in its own unit.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Attributes any site may carry, whatever its kind.
COMMON_ATTRIBUTES: dict[str, str] = {
    "operator": "Company or body running the site",
    "owner": "Owner, when different from the operator",
    "status": "operating, construction, planned, closed or abandoned",
    "start_year": "Year the site started operating",
    "capacity": "Nominal capacity (number); unit in capacity_unit",
    "capacity_unit": "Unit of capacity: hm3, m3, bbl, MW, t/yr...",
    "wikidata": "Wikidata identifier (Q...)",
    "website": "Official page",
    "notes": "Free text",
}


@dataclass(frozen=True)
class Kind:
    name: str
    description: str
    metrics: tuple[str, ...]  # what SinoN can measure (or plans to) on this kind of site
    tags: tuple[str, ...]  # default scenario tags
    attributes: dict[str, str] = field(default_factory=dict)  # kind-specific, beyond COMMON


KINDS: dict[str, Kind] = {k.name: k for k in (
    Kind("reservoir", "Artificial lake behind a dam", ("water_area",),
         ("water", "energy", "agriculture"),
         {"river": "River dammed", "basin": "River basin or authority",
          "use": "Main uses: hydropower, irrigation, drinking water...",
          "full_area_km2": "Surface at full supply level"}),
    Kind("lake", "Natural lake", ("water_area",), ("water",)),
    Kind("oil_terminal", "Crude or product storage terminal, often in a port",
         ("oil_fill_ratio", "built_up_area"), ("energy", "finance"),
         {"commodity": "crude, products, LNG...", "n_tanks": "Number of storage tanks"}),
    Kind("tank_farm", "Group of storage tanks outside a port", ("oil_fill_ratio",),
         ("energy", "finance"), {"commodity": "Stored product", "n_tanks": "Number of tanks"}),
    Kind("refinery", "Oil refinery", ("built_up_area", "no2"), ("energy", "finance"),
         {"throughput": "Crude throughput, in capacity_unit"}),
    Kind("lng_terminal", "Liquefied natural gas terminal", ("built_up_area",),
         ("energy", "finance")),
    Kind("port", "Seaport or river port", ("vessel_count", "built_up_area"),
         ("trade", "finance")),
    Kind("chokepoint", "Strait or canal on a major shipping route", ("vessel_count",),
         ("trade", "finance")),
    Kind("power_plant", "Power station (thermal, nuclear, solar, wind...)",
         ("built_up_area", "no2"), ("energy",), {"fuel": "coal, gas, nuclear, solar..."}),
    Kind("industrial_site", "Factory, steel mill, chemical plant...", ("built_up_area", "no2"),
         ("industry", "finance"), {"sector": "steel, cement, chemicals..."}),
    Kind("mine", "Open-pit mine or quarry", ("bare_soil_area", "water_area"),
         ("industry", "finance"), {"commodity": "Mined product"}),
    Kind("datacenter", "Data centre campus", ("built_up_area", "bare_soil_area"),
         ("technology", "energy"), {"power_mw": "Announced electrical capacity, MW"}),
    Kind("farmland", "Agricultural area followed as a whole", ("vegetation_area",),
         ("agriculture",), {"crop": "Main crop", "irrigated": "yes, no or partly"}),
    Kind("forest", "Forest area", ("vegetation_area", "burnt_area"), ("environment",)),
    Kind("glacier", "Glacier or permanent snowfield", ("snow_area",), ("environment",)),
    Kind("urban_area", "City or district", ("built_up_area", "vegetation_area"), ("urban",)),
    Kind("construction_site", "Large construction project", ("built_up_area", "bare_soil_area"),
         ("industry",)),
    Kind("airport", "Airport", ("built_up_area",), ("transport",)),
    Kind("conflict_area", "Area affected by armed conflict (aggregated analyses only)",
         ("built_up_area", "burnt_area"), ("conflict",)),
    Kind("other", "Anything else measurable; describe it in attributes.notes", (), ()),
)}


def check_kind(kind: str) -> Kind:
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}; see `sinon sites kinds` "
                         f"(or use 'other' and describe it)")
    return KINDS[kind]
