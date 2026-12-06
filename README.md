# NM Christmas Tree Finder (PWA)
Plain static site (HTML/JS/PNG/binary grids, all relative paths). Any static web server works; nothing server-side is needed.

## Run it on Windows (no Python)
In PowerShell, from the `christmas-tree-app` folder:

    powershell -ExecutionPolicy Bypass -File .\serve.ps1
    # or: .\serve.ps1 -Root C:\Users\rmesl\TreeFinder\christmas-tree-app -Port 8000

Open http://localhost:8000/ . If you use your own HttpListener script, make sure it maps `/` to `index.html`
and sends `.js` as `text/javascript` (needed for offline mode; the map works either way).
After an update, press Ctrl+Shift+R once.

## Other servers
`python3 -m http.server 8000` · `npx serve` · GitHub Pages / Netlify (HTTPS – needed for GPS + install on Android).

## Install on Android
Host on HTTPS (e.g. GitHub Pages), open in Chrome, menu → Install app / Add to Home screen.

## Rebuild heat map / masks
`python pipeline/build_heatmap.py <area_id> W S E N [width]` (needs numpy, tifffile, pillow, scipy).
No-cut distances per forest live in `setbacks.js` (verified vs DEFAULT, with sources) and are applied live in the browser.

## Land-mask passes (run in this order after build_heatmap.py)
1. `python pipeline/parcels.py <id>` - county assessor parcels (NOTE: the OSE parcel service now requires a token, so it cannot be re-run; the Oct 2026 results are baked into land.png / s_*.png and are never undone by the later passes).
2. `python pipeline/ownership.py <id>` - re-checks every 30 m cell with 3x3 sub-samples against USFS Surface Ownership (+NON-FS), Census AIANNH tribal land and BLM SMA non-federal layers; removes any cell that touches them. Results in meta.json `mask2`.
Re-running build_heatmap.py regenerates land.png from the first-pass layers, so run both passes again afterwards.
The map draws the (latitude-linear) rasters in Mercator-correct horizontal strips (`drawMerc` in app.js); a single stretched drawImage drifted up to 50-170 m.
