"""Second-pass land mask (run AFTER build_heatmap.py and parcels.py). Usage: python pipeline/ownership.py <district_id> [...]   (run from repo root; edits land.png + s_*.png in place; hard zero)
Why: the first-pass mask is a 30 m raster of the *generalised* USFS Basic Ownership layer (~20 m simplification, a cell counts as USFS if its centre is inside) and never looked at tribal land.
This pass re-checks every 30 m cell against 3x3 sub-samples (10 m) of authoritative, un-generalised polygons and removes a cell if ANY sub-sample is not clearly cuttable USFS land:
  - USFS Surface Ownership (EDW_SurfaceOwnership_01): sub-sample must be USDA FOREST SERVICE and not inside any NON-FS polygon (private/state/other inholdings)
  - Census TIGERweb AIANNH (federal reservations, off-reservation trust land, state reservations, joint-use areas): any sub-sample inside -> masked (no cutting on tribal land)
  - BLM National SMA non-federal layers (BIA, State, Local, Private/Unknown): any sub-sample inside -> masked
Idempotent: only ever removes cells (but re-running reports 'before' = already-masked numbers). Records before/after numbers in meta.json['mask2']."""
import json, os, sys, time, urllib.request, urllib.parse
import numpy as np
from PIL import Image, ImageDraw
EDW = "https://apps.fs.usda.gov/arcx/rest/services/EDW"
SURF = EDW + "/EDW_SurfaceOwnership_01/MapServer/0"
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/AIANNHA/MapServer"
SMA = "https://gis.blm.gov/arcgis/rest/services/lands/BLM_Natl_SMA_LimitedScale/MapServer"   # 12 BIA, 14 State, 15 Local, 16 Private/Unknown
TRIBAL_LAYERS = {2: "federal reservation", 3: "off-reservation trust land", 4: "state reservation", 10: "joint-use area"}
K = 3
def get(url, tries=5):
    for i in range(tries):
        try: return json.load(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "treefinder-pipeline"}), timeout=180))
        except Exception:
            if i == tries-1: raise
            time.sleep(3*(i+1))
def feats(layer_url, bbox, fields, off=0.00003):
    out, o = [], 0
    while True:
        q = dict(where="1=1", geometry=",".join(map(str, bbox)), geometryType="esriGeometryEnvelope", inSR=4326, outSR=4326, spatialRel="esriSpatialRelIntersects",
                 outFields=fields, maxAllowableOffset=off, geometryPrecision=6, resultOffset=o, resultRecordCount=1000, f="geojson")
        d = get(layer_url + "/query?" + urllib.parse.urlencode(q)); fs = d.get("features", []); out += fs
        if len(fs) < 1000: return out
        o += 1000
def raster(fs, bbox, w, h):
    """union of polygons (holes respected per feature) on a w x h linear-lat/lon grid"""
    W, S, E, N = bbox; px = lambda c: ((c[0]-W)/(E-W)*w, (N-c[1])/(N-S)*h); out = np.zeros((h, w), bool)
    for f in fs:
        g = f.get("geometry")
        if not g: continue
        polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
        for p in polys:
            pts = [px(c) for c in p[0]]
            x0 = max(0, int(min(a for a, b in pts))-2); x1 = min(w, int(max(a for a, b in pts))+3); y0 = max(0, int(min(b for a, b in pts))-2); y1 = min(h, int(max(b for a, b in pts))+3)
            if x1 <= x0 or y1 <= y0: continue
            img = Image.new("L", (x1-x0, y1-y0), 0); dr = ImageDraw.Draw(img)
            dr.polygon([(a-x0, b-y0) for a, b in pts], fill=255)
            for hole in p[1:]: dr.polygon([(a-x0, b-y0) for a, b in map(px, hole)], fill=0)
            out[y0:y1, x0:x1] |= np.array(img) > 0
    return out
def cell_ha(m):
    W, S, E, N = m["bbox"]; return (E-W)/m["w"]*111320*np.cos(np.radians((S+N)/2))*(N-S)/m["h"]*111320/1e4
def run(D, base="data/heat"):
    m = json.load(open(f"{base}/{D}/meta.json")); bbox = m["bbox"]; w, h = m["w"], m["h"]; ha = cell_ha(m)
    land = np.array(Image.open(f"{base}/{D}/land.png")) > 0
    sp = [f for f in os.listdir(f"{base}/{D}") if f.startswith("s_") and f.endswith(".png")]
    heat = np.zeros_like(land)
    for f in sp: heat |= np.array(Image.open(f"{base}/{D}/{f}")) >= 31
    surf = feats(SURF, bbox, "ownerclassification")
    usfs = raster([f for f in surf if f["properties"].get("ownerclassification") == "USDA FOREST SERVICE"], bbox, w*K, h*K)
    nonfs = raster([f for f in surf if f["properties"].get("ownerclassification") != "USDA FOREST SERVICE"], bbox, w*K, h*K)
    ok_sub = usfs & ~nonfs
    own_ok = ok_sub.reshape(h, K, w, K).all(axis=(1, 3))          # every 10 m sub-sample is clearly USFS
    tfs = []; tnames = {}
    for lid, kind in TRIBAL_LAYERS.items():
        t = feats(f"{TIGER}/{lid}", bbox, "*", off=0.00005); tfs += t
        for f in t: tnames[next((str(v) for k, v in f["properties"].items() if k.upper() == "NAME"), "?")] = kind
    tribal_any = raster(tfs, bbox, w*K, h*K).reshape(h, K, w, K).any(axis=(1, 3)) if tfs else np.zeros((h, w), bool)
    sma_fs = []
    for lid in (12, 14, 15, 16):
        try: sma_fs += feats(f"{SMA}/{lid}", bbox, "OBJECTID")
        except Exception as ex: print(D, "SMA", lid, "failed", ex)
    sma_any = raster(sma_fs, bbox, w*K, h*K).reshape(h, K, w, K).any(axis=(1, 3)) if sma_fs else np.zeros((h, w), bool)
    new = land & own_ok & ~tribal_any & ~sma_any
    stat = dict(
        before=dict(land_ha=round(land.sum()*ha, 1), heat_ha=round((heat & land).sum()*ha, 1)),
        removed_not_clearly_usfs_ha=round((land & ~own_ok).sum()*ha, 1), removed_tribal_ha=round((land & tribal_any).sum()*ha, 1),
        heat_removed_not_clearly_usfs_ha=round((heat & land & ~own_ok).sum()*ha, 1), heat_removed_tribal_ha=round((heat & land & tribal_any).sum()*ha, 1),
        removed_blm_sma_nonfed_ha=round((land & sma_any).sum()*ha, 1), heat_removed_blm_sma_nonfed_ha=round((heat & land & sma_any).sum()*ha, 1),
        after=dict(land_ha=round(new.sum()*ha, 1), heat_ha=round((heat & new).sum()*ha, 1)), tribal_areas=sorted(tnames))
    land_img = (new*255).astype(np.uint8); Image.fromarray(land_img).save(f"{base}/{D}/land.png", optimize=True)
    for f in sp:
        s = np.array(Image.open(f"{base}/{D}/{f}")); s[~new] = 0; Image.fromarray(s).save(f"{base}/{D}/{f}", optimize=True)
    m["mask2"] = dict(rule="cell kept only if all 3x3 10 m sub-samples are USFS (EDW Surface Ownership, no NON-FS overlap) none are inside Census AIANNH tribal boundaries, and none are BLM SMA State/Local/BIA/Private", **stat)
    json.dump(m, open(f"{base}/{D}/meta.json", "w"), indent=1)
    print(D, json.dumps(stat), flush=True)
if __name__ == "__main__":
    for D in sys.argv[1:]: run(D)
