"""Tool schemas exposed to the LLM agent (implemented in v0.5).

The agent never measures anything itself: it plans, calls these tools, and writes the
report only from the numbers they return.
"""

TOOLS: list[dict] = [
    {
        "name": "search_sites",
        "description": "Find sites already stored in the Sinon database by name, kind or area.",
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Free text, e.g. 'Rotterdam crude terminals'"},
                "kind": {"type": "string"},
                "bbox": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
            },
        },
    },
    {
        "name": "discover_sites_osm",
        "description": "Look up candidate sites in OpenStreetMap when the database has none. "
        "Results are stored as unverified.",
        "input_schema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string"},
                "bbox": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
            },
            "required": ["kind", "bbox"],
        },
    },
    {
        "name": "run_analysis",
        "description": "Run an analysis module on sites over a period; cached dates are reused.",
        "input_schema": {
            "type": "object",
            "properties": {
                "module": {"type": "string"},
                "site_ids": {"type": "array", "items": {"type": "integer"}},
                "start": {"type": "string", "format": "date"},
                "end": {"type": "string", "format": "date"},
            },
            "required": ["module", "site_ids", "start", "end"],
        },
    },
    {
        "name": "build_report",
        "description": "Assemble map, charts, tables and the written commentary into a report.",
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "site_ids": {"type": "array", "items": {"type": "integer"}},
                "signals": {"type": "array", "items": {"type": "string"}},
                "commentary": {"type": "string"},
                "format": {"type": "string", "enum": ["markdown", "html", "pdf"]},
            },
            "required": ["title", "site_ids", "signals", "commentary"],
        },
    },
]
