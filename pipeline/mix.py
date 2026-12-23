"""Turn a generation mix into renewable share and estimated carbon intensity."""
from .config import EMISSION_FACTORS, WATER_FACTORS

RENEWABLE = {"solar", "wind", "hydro", "geothermal", "biomass", "other_renewable", "marine"}


def summarise(mix):
    """mix: {category: MWh}. Returns (renewable_pct, carbon_g_kwh) or None."""
    total = sum(v for v in mix.values() if v and v > 0)
    if total <= 0:
        return None
    renewable = sum(v for k, v in mix.items() if k in RENEWABLE and v and v > 0)
    grams = 0.0
    for k, v in mix.items():
        if v and v > 0:
            grams += v * EMISSION_FACTORS.get(k, EMISSION_FACTORS["other"])
    return round(renewable / total * 100, 1), round(grams / total)


def water_intensity(mix):
    """Litres of water consumed per kWh generated, or None. Hydropower counts
    as generation but its reservoir evaporation is left out."""
    total = sum(v for v in mix.values() if v and v > 0)
    if total <= 0:
        return None
    return sum(v * WATER_FACTORS.get(k, WATER_FACTORS["other"]) for k, v in mix.items() if v and v > 0) / total


# EIA-930 fuel type codes. Since mid-2024 EIA-930 also reports storage and
# storage-paired plants separately. Storage discharge is energy generated
# earlier and moved in time, so it is left out of the mix (None), as pumped
# storage is for Europe. Solar or wind paired with a battery counts as solar
# or wind.
EIA_FUEL = {
    "COL": "coal", "NG": "gas", "OIL": "oil", "NUC": "nuclear",
    "WAT": "hydro", "SUN": "solar", "WND": "wind", "GEO": "geothermal",
    "OTH": "other",
    "BAT": None, "PS": None, "OES": None, "UES": None,
    "SNB": "solar", "WNB": "wind",
}


def eia_category(code, name=""):
    """Map an EIA-930 fuel code (or, for a code not listed, its type name) to
    a mix category. None means skip: storage, not generation."""
    if code in EIA_FUEL:
        return EIA_FUEL[code]
    n = (name or "").lower()
    if "solar" in n:
        return "solar"
    if "wind" in n:
        return "wind"
    if "storage" in n or "battery" in n or "pumped" in n:
        return None
    if "unknown" in n:
        return "other"
    return entsoe_category(name) if n else "other"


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
