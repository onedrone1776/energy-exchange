"""Turn a generation mix into renewable share and estimated carbon intensity."""
from .config import EMISSION_FACTORS

RENEWABLE = {"solar", "wind", "hydro", "geothermal", "biomass", "other_renewable", "marine"}
ZERO_CARBON = RENEWABLE | {"nuclear"}


def summarise(mix):
    """mix: {category: MWh}. Returns (renewable_pct, carbon_g_kwh) or None."""
    total = sum(v for v in mix.values() if v and v > 0)
    if total <= 0:
        return None
    renewable = sum(v for k, v in mix.items() if k in RENEWABLE and v and v > 0)
    grams = 0.0
    for k, v in mix.items():
        if not v or v <= 0:
            continue
        if k == "biomass":
            grams += v * EMISSION_FACTORS["biomass"]
        elif k in ZERO_CARBON:
            continue
        else:
            grams += v * EMISSION_FACTORS.get(k, EMISSION_FACTORS["other"])
    return round(renewable / total * 100, 1), round(grams / total)


# EIA-930 fuel type codes
EIA_FUEL = {
    "COL": "coal", "NG": "gas", "OIL": "oil", "NUC": "nuclear",
    "WAT": "hydro", "SUN": "solar", "WND": "wind", "GEO": "geothermal",
    "OTH": "other",
}


def entsoe_category(name):
    """Map an ENTSO-E production type name to a category, or None to skip."""
    n = name.lower()
    if "pumped" in n:
        return None  # storage, not generation
    if "lignite" in n:
        return "lignite"
    if "coal" in n or "peat" in n:
        return "coal"
    if "gas" in n:
        return "gas"
    if "oil" in n:
        return "oil"
    if "nuclear" in n:
        return "nuclear"
    if "hydro" in n:
        return "hydro"
    if "solar" in n:
        return "solar"
    if "wind" in n:
        return "wind"
    if "geothermal" in n:
        return "geothermal"
    if "biomass" in n:
        return "biomass"
    if "marine" in n:
        return "marine"
    if "other renewable" in n:
        return "other_renewable"
    return "other"
