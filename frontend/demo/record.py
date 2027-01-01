"""Records a running system into one web page that works without a server.

    npm run build
    python demo/record.py http://localhost:8000 ../docs/demo.html

Expects the files from samples/ to be uploaded and both comparisons from the README to have been run.
Every answer in the page is a real answer of the API. Needs httpx and Pillow.
"""

import base64
import io
import json
import re
import sys
from pathlib import Path

import httpx
from PIL import Image

HERE = Path(__file__).parent
DIST = HERE.parent / "dist"
SEARCHES = ["computer screens", "monitor", "office furniture", "cleaning", "internet", "kp-4128", "granite"]
NOTE = (
    "A recording of the sample documents. Everything can be opened and compared, nothing can be uploaded or saved. "
    "For meaning, search for <b>computer screens</b>."
)


def picture(data: bytes) -> str:
    im = Image.open(io.BytesIO(data)).convert("L")
    im.thumbnail((1100, 1500))
    out = io.BytesIO()
    im.save(out, "WEBP", quality=60)
    return "data:image/webp;base64," + base64.b64encode(out.getvalue()).decode()


def record(url: str) -> dict:
    with httpx.Client(base_url=url.rstrip("/") + "/api", timeout=60, trust_env=False) as c:

        def get(path, **params):
            return c.get(path, params=params).raise_for_status().json()

        r = {
            "stats": get("/stats"),
            "records": get("/records", limit=500)["items"],
            "pages": {},
            "pictures": {},
            "searches": {},
            "checks": [],
        }
        r["documents"] = [get(f"/documents/{d['id']}") for d in get("/documents", limit=500)["items"]]
        r["details"] = {x["id"]: get(f"/records/{x['id']}") for x in r["records"]}
        for d in r["documents"]:
            for p in d["pages"]:
                key, path = f"{d['id']}/{p['number']}", f"/documents/{d['id']}/pages/{p['number']}"
                r["pages"][key] = get(path)
                if p["source"] in ("text", "ocr"):
                    r["pictures"][key] = picture(c.get(path + "/image").raise_for_status().content)
        for q in SEARCHES:
            for mode in ("hybrid", "keyword", "semantic"):
                r["searches"][f"{mode}:{q}"] = get("/search", q=q, mode=mode, limit=50)["hits"]
        ids = {d["filename"]: d["id"] for d in r["documents"]}
        for x in get("/reconciliations"):
            r["checks"].append(
                {
                    "left": [ids[f] for f in x["left_files"]],
                    "right": [ids[f] for f in x["right_files"]],
                    "detail": get(f"/reconciliations/{x['id']}", limit=1000),
                }
            )
    return r


def page(recording: dict) -> str:
    css = next(DIST.glob("assets/*.css")).read_text()
    latin = next(DIST.glob("assets/libre-franklin-latin-wght-normal-*.woff2")).read_bytes()
    css = re.sub(r"@font-face\{[^}]*\}", "", css)
    font = f"@font-face{{font-family:'Libre Franklin Variable';font-weight:100 900;src:url(data:font/woff2;base64,{base64.b64encode(latin).decode()})}}"
    data = json.dumps(recording, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/")
    script = next(DIST.glob("assets/*.js")).read_text().replace("</script", "<\\/script")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Crossfoot demo</title>
<meta name="description" content="Clickable recording of Crossfoot with the sample documents.">
<style>{font}{css}.recording{{background:#000;color:#fff;margin:0;padding:8px 32px;max-width:none;font-size:14px}}</style>
</head>
<body>
<p class="recording">{NOTE}</p>
<div id="root"></div>
<script>const RECORDING = {data}</script>
<script>{(HERE / "replay.js").read_text()}</script>
<script type="module">{script}</script>
</body>
</html>
"""


if __name__ == "__main__":
    out = Path(sys.argv[2])
    out.write_text(page(record(sys.argv[1])), encoding="utf-8")
    print(f"{out} {out.stat().st_size / 1e6:.1f} MB")
