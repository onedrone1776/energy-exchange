"""Data providers. Each returns a list of Update records and never raises:
a failure is reported in the run status and the zone keeps its old value."""
from dataclasses import dataclass


@dataclass
class Update:
    zone: str
    field: str        # a column of data/zones.csv
    value: float
    source: str       # short source name shown on the site
    as_of: str        # ISO date or time the value describes
    label: str        # live, reported, estimated or modelled
