"""Which source covers which grid zone.

Each zone in data/baseline/zone_list.csv can be refreshed by several
providers. A provider only runs if its API key is set (Electricity Maps is
the optional paid upgrade). A value no provider can fetch keeps its last good
value, or stays blank.
"""
from datetime import date

# EIA-930 balancing authority codes (United States). California and Texas are
# read from CAISO and ERCOT; EIA-930 stands in when those feeds are down.
EIA_RESPONDENT = {
    "US-VA": "PJM",
    "US-IL": "PJM",
    "US-OH": "PJM",
    "US-TX": "ERCO",
    "US-OR": "BPAT",
    "US-AZ": "AZPS",
    "US-CA": "CISO",
    "US-GA": "SOCO",
}

# ICE trading hub (EIA wholesale data) used for each US zone's wholesale
# price. California uses CAISO's own day-ahead price and Texas ERCOT's.
# Georgia has no traded hub: its price comes from Southern Company's filing
# with FERC (data/baseline/published_prices.csv).
ICE_HUB = {
    "US-VA": "PJM West", "US-OH": "PJM West", "US-IL": "PJM West",
    "US-OR": "Mid-C", "US-AZ": "Palo Verde",
}

# US zones whose generation mix comes from the grid operator: series name
# in data/history, and the EIA-930 code that fills days the operator's feed missed.
ISO_MIX = {"US-CA": ("CAISO", "CISO"), "US-TX": ("ERCOT", "ERCO")}

# EIA retail sales: state used for each US zone's industrial tariff
EIA_STATE = {
    "US-VA": "VA", "US-IL": "IL", "US-OH": "OH", "US-TX": "TX",
    "US-OR": "OR", "US-AZ": "AZ", "US-CA": "CA", "US-GA": "GA",
}

# Eurostat country codes for business electricity prices (nrg_pc_205).
# Great Britain left the dataset after 2019.
EUROSTAT_GEO = {
    "IE": "IE", "NL": "NL", "DE": "DE", "FR": "FR",
    "SE": "SE", "NO": "NO", "ES": "ES", "IT": "IT",
    "AT": "AT", "DK": "DK", "FI": "FI", "GR": "EL", "PL": "PL", "PT": "PT",
    "TR": "TR",
}

# European zones whose wholesale price comes from Ember's monthly price file
# instead of ENTSO-E or Energy-Charts, which take minutes per zone.
EMBER_PRICE_COUNTRY = {
    "AT": "AUT", "DK": "DNK", "FI": "FIN", "GR": "GRC", "PL": "POL", "PT": "PRT",
}

# Energy-Charts (Fraunhofer ISE, free, no key): zone -> (country, bidding zone).
# A bidding zone of None means prices are not fetched there.
ENERGY_CHARTS = {
    "IE": ("ie", "IE(SEM)"),
    "GB": ("uk", None),        # no GB day-ahead price on Energy-Charts
    "NL": ("nl", "NL"),
    "DE": ("de", "DE-LU"),
    "FR": ("fr", "FR"),
    "SE": ("se", "SE1"),
    "NO": ("no", "NO2"),
    "ES": ("es", "ES"),
    "IT": ("it", "IT-North"),
}

# ENTSO-E bidding zones (Europe), as named by entsoe-py. Optional: runs only
# when ENTSOE_API_KEY is set, and then wins over Energy-Charts.
ENTSOE_AREA = {
    "IE": "IE_SEM",
    "NL": "NL",
    "DE": "DE_LU",
    "FR": "FR",
    "SE": "SE_1",      # Lulea sits in SE1
    "NO": "NO_2",      # Stavanger sits in NO2
    "ES": "ES",
    "IT": "IT_NORD",   # Milan sits in the North zone
}

# Ember country codes (ISO 3166 alpha-3). Country level only, so zones that
# are a small part of a large country (Quebec, Ontario) are left out. Chinese,
# Japanese, Indian and Australian zones differ in price only: no free feed gives
# their carbon by province or state, so they share their country's figures.
EMBER_COUNTRY = {
    "MX-QRO": "MEX",
    "GB": "GBR",
    "IE": "IRL",
    "NL": "NLD",
    "DE": "DEU",
    "FR": "FRA",
    "SE": "SWE",
    "NO": "NOR",
    "ES": "ESP",
    "IT": "ITA",
    "AE": "ARE",
    "SA": "SAU",
    "BR": "BRA",
    "CL": "CHL",
    "CO": "COL",
    "AR": "ARG",
    "ZA": "ZAF",
    "NG": "NGA",
    "KE": "KEN",
    "EG": "EGY",
    "GH": "GHA",
    "AU-NSW": "AUS", "AU-VIC": "AUS",
    "CN-HE": "CHN", "CN-NM": "CHN", "CN-AH": "CHN",
    "HK": "HKG",
    "IN-MH": "IND",
    "ID": "IDN",
    "JP-TKY": "JPN", "JP-KSI": "JPN",
    "MY": "MYS",
    "NZ": "NZL",
    "PK": "PAK",
    "PH": "PHL",
    "SG": "SGP",
    "KR": "KOR",
    "TW": "TWN",
    "TH": "THA",
    "VN": "VNM",
    "AT": "AUT",
    "DK": "DNK",
    "FI": "FIN",
    "GR": "GRC",
    "IS": "ISL",
    "PL": "POL",
    "PT": "PRT",
    "RU": "RUS",
    "TR": "TUR",
    "ET": "ETH",
    "MA": "MAR",
    "PE": "PER",
}

# Electricity Maps zone ids (paid upgrade; used only when a key is set)
ELECTRICITYMAPS_ZONE = {
    "US-VA": "US-MIDA-PJM", "US-IL": "US-MIDA-PJM", "US-OH": "US-MIDA-PJM",
    "US-TX": "US-TEX-ERCO", "US-OR": "US-NW-BPAT", "US-AZ": "US-SW-AZPS",
    "US-CA": "US-CAL-CISO", "US-GA": "US-SE-SOCO",
    "CA-QC": "CA-QC", "CA-ON": "CA-ON", "MX-QRO": "MX",
    "IE": "IE", "GB": "GB", "NL": "NL", "DE": "DE", "FR": "FR", "SE": "SE-SE1",
    "NO": "NO-NO2", "ES": "ES", "IT": "IT-NO", "AE": "AE", "SA": "SA",
    "BR": "BR-CS", "CL": "CL-SEN", "CO": "CO", "AR": "AR",
    "ZA": "ZA", "NG": "NG", "KE": "KE", "EG": "EG", "GH": "GH",
}

# Lifecycle emission factors in gCO2e per kWh, the same set Ember uses
# (IPCC AR5, Annex III, 2014), so zones estimated from a live generation
# mix compare fairly with zones that use Ember's reported intensity.
# They include upstream methane, supply chains and manufacturing.
EMISSION_FACTORS = {
    "coal": 820,
    "lignite": 820,
    "gas": 490,
    "oil": 700,          # Ember: other fossil
    "other_fossil": 700,
    "other": 700,        # unspecified, mostly fossil or waste
    "biomass": 230,
    "solar": 48,
    "hydro": 24,
    "geothermal": 38,    # Ember: other renewables
    "other_renewable": 38,
    "marine": 38,
    "nuclear": 12,
    "wind": 11,
}

# Water consumed per kWh generated, in litres: median operational factors from
# Macknick et al. (2012), Environ. Res. Lett. 7 045802, converted from gallons
# per MWh. Thermal plants are taken as having cooling towers, which overstates
# coastal and river-cooled plants. Evaporation from hydropower reservoirs
# (median 17 L/kWh, but shared with other uses and hugely variable) is left out.
WATER_FACTORS = {
    "coal": 2.60, "lignite": 2.60,             # 687
    "gas": 0.78,                               # combined cycle, 205
    "nuclear": 2.54,                           # 672
    "biomass": 2.09,                           # steam, 553
    "oil": 3.13, "other_fossil": 3.13,         # steam turbine, 826
    "geothermal": 0.06, "other_renewable": 0.06,  # flash, 15
    "solar": 0.004,                            # photovoltaic, 1
    "wind": 0.0, "hydro": 0.0, "marine": 0.0,
    "other": 0.78,
}

# Trends page: first day of the history, and the address used in the alert feed.
HISTORY_START = date(2025, 1, 1)
SITE_URL = "https://internationalenergyexchange.com"
