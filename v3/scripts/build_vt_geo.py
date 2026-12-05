"""Build v3/views/vt_geo.js from public US Census data (run once; output is static). Usage: py -I scripts/build_vt_geo.py <dir with counties.json + 2020_gaz_cousubs_50.txt saved as cousubs.txt> views/vt_geo.js
town centroids, projected to one SVG coordinate space. Run once; the output is static."""
import json, math, sys, re
geo_dir, out = sys.argv[1], sys.argv[2]
W = 520                                           # SVG width; height follows Vermont's shape
LON0, LON1, LAT0, LAT1 = -73.46, -71.45, 42.71, 45.03
K = math.cos(math.radians((LAT0 + LAT1) / 2))     # equirectangular, scaled at mid-latitude
SC = W / ((LON1 - LON0) * K)
H = round((LAT1 - LAT0) * SC)
xy = lambda lon, lat: (round((lon - LON0) * K * SC, 1), round((LAT1 - lat) * SC, 1))

counties = []
for f in json.load(open(f"{geo_dir}/counties.json", encoding="utf-8"))["features"]:
    if not str(f["id"]).startswith("50"):
        continue
    g = f["geometry"]; polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
    d = ""
    for poly in polys:
        for ring in poly:
            pts = [xy(lon, lat) for lon, lat in ring]
            d += "M" + "L".join(f"{x},{y}" for x, y in pts) + "Z"
    counties.append({"fips": str(f["id"]), "name": f["properties"]["NAME"], "d": d})

towns = {}
rows = open(f"{geo_dir}/cousubs.txt", encoding="utf-8").read().splitlines()
for line in rows[1:]:
    c = [x.strip() for x in line.split("\t")]
    if len(c) < 11 or c[0] != "VT":
        continue
    m = re.search(r"\s+(town|city|gore|grant|unorganized territory|location|purchase)$", c[3], flags=re.I)
    name = c[3][:m.start()].strip() if m else c[3].strip()
    fips = "50" + c[1][2:5]
    rec = {"n": c[3].strip(), "c": fips, "p": xy(float(c[10]), float(c[9]))}
    if m and m.group(1).lower() == "city":
        towns[name.lower() + " city"] = rec       # Barre city vs Barre town are different places
        towns.setdefault(name.lower(), rec)       # a town of the same name overwrites this below
    else:
        towns[name.lower()] = rec

assert len(counties) == 14, len(counties)
js = ("// Vermont geography for the GGM funding map. Public US Census data (2020 county boundaries via\n"
      "// plotly/datasets, 2020 Gazetteer county subdivisions), projected once by build_geo.py. Static.\n"
      f"window.VT_GEO = {json.dumps({'w': W, 'h': H, 'counties': counties, 'towns': towns}, separators=(',', ':'))};\n")
open(out, "w", encoding="utf-8", newline="\n").write(js)
print("counties", len(counties), "towns", len(towns), "size", len(js), "h", H)
