"""Euro reference exchange rates from the European Central Bank (free, no key)."""
import xml.etree.ElementTree as ET

import requests

ECB_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"


def parse(xml_text):
    """Return (date, {currency: units per euro})."""
    root = ET.fromstring(xml_text)
    rates, date = {}, None
    for el in root.iter():
        if el.tag.endswith("Cube") and "time" in el.attrib:
            date = el.attrib["time"]
        if el.tag.endswith("Cube") and "currency" in el.attrib:
            rates[el.attrib["currency"]] = float(el.attrib["rate"])
    return date, rates


def usd_per_eur(session=None):
    s = session or requests.Session()
    r = s.get(ECB_URL, timeout=30)
    r.raise_for_status()
    date, rates = parse(r.text)
    return date, rates["USD"]
