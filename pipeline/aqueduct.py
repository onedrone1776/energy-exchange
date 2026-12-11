"""Look up each site's baseline water stress in WRI Aqueduct 4.0.

    python -m pipeline.aqueduct

Downloads the Aqueduct 4.0 data (about a gigabyte, CC BY 4.0, WRI), finds
the sub-basin each site sits in and writes its baseline water stress score
(0 to 5) and category into data/sites.csv. Run by hand or by the
aqueduct.yml workflow: the scores change only when WRI publishes a new
version, so this does not run hourly.
"""
import csv
import io
import sys
import tempfile
import zipfile
from pathlib import Path

import requests

URL = "https://files.wri.org/aqueduct/aqueduct-4-0-water-risk-data.zip"
SITES = Path(__file__).resolve().parent.parent / "data" / "sites.csv"
COLUMNS = ["water_stress", "water_stress_label"]


def score_label(score, category_label):
    """Aqueduct marks arid, low-water-use basins with bws_score 5 and the label
    'Arid and Low Water Use'; keep that label so it is not read as high use."""
    return round(float(score), 2), str(category_label or "")


def lookup(gdb_path, points):
    """points: [(site_id, lon, lat)] -> {site_id: (score, label)}."""
    import geopandas as gpd
    import pyogrio

    layers = [name for name, _ in pyogrio.list_layers(gdb_path)]
    layer = next(n for n in layers if "baseline" in n.lower() and "annual" in n.lower())
    basins = gpd.read_file(gdb_path, layer=layer, columns=["bws_score", "bws_label"])
    pts = gpd.GeoDataFrame(
        {"site_id": [p[0] for p in points]},
        geometry=gpd.points_from_xy([p[1] for p in points], [p[2] for p in points]),
        crs="EPSG:4326",
    ).to_crs(basins.crs)
    joined = gpd.sjoin(pts, basins, how="left", predicate="within")
    out = {}
    for _, row in joined.iterrows():
        if row.get("bws_score") is not None and row["bws_score"] == row["bws_score"] and row["bws_score"] >= 0:
            out.setdefault(row["site_id"], score_label(row["bws_score"], row.get("bws_label")))
    return out


def write_sites(text, found):
    rows = list(csv.reader(io.StringIO(text.replace("\r\n", "\n"))))
    head = rows[0]
    for c in COLUMNS:
        if c not in head:
            head.append(c)
    idx = {c: head.index(c) for c in head}
    for r in rows[1:]:
        r += [""] * (len(head) - len(r))
        if r[0] in found:
            score, label = found[r[0]]
            r[idx["water_stress"]] = f"{score:g}"
            r[idx["water_stress_label"]] = label
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\r\n").writerows(rows)
    return buf.getvalue()


def main():
    with open(SITES, newline="") as f:
        text = f.read()
    reader = csv.DictReader(io.StringIO(text))
    points = [(r["site_id"], float(r["lon"]), float(r["lat"])) for r in reader]
    with tempfile.TemporaryDirectory() as tmp:
        zpath = Path(tmp) / "aqueduct.zip"
        with requests.get(URL, stream=True, timeout=600) as r:
            r.raise_for_status()
            with open(zpath, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
        with zipfile.ZipFile(zpath) as z:
            z.extractall(tmp)
        gdbs = [p for p in Path(tmp).rglob("*.gdb") if p.is_dir()]
        if not gdbs:
            print("no .gdb folder in the Aqueduct download", file=sys.stderr)
            return 1
        found = lookup(str(gdbs[0]), points)
    print(f"Aqueduct: {len(found)} of {len(points)} sites matched")
    for sid, (score, label) in sorted(found.items()):
        print(f"  {sid}: {score} {label}")
    with open(SITES, "w", newline="") as f:
        f.write(write_sites(text, found))
    return 0


if __name__ == "__main__":
    sys.exit(main())
