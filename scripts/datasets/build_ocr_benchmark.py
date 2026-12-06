"""Synthetic Arabic OCR benchmark: NNA statements rendered as letter pages, then degraded.

    python scripts/datasets/build_ocr_benchmark.py <nna-chatbot.jsonl> <fonts dir> <out folder> [--pages 150]

Needs Playwright with a Chrome/Chromium (pip install playwright; playwright install chromium,
or set CHROME=path) and Pillow. Fonts dir: any .woff/.woff2/.ttf Arabic fonts (the shipped
set uses Amiri, Noto Naskh Arabic, Noto Kufi Arabic).

Every page is checked after layout: if the text overflows the page it is shortened at a
sentence boundary and laid out again, so the ground truth is exactly what is on the image.

Writes  pages/<id>/clean.png, scan.jpg, fax.png, photo.jpg   (four conditions per page)
        pages/<id>/truth.txt                                  (exact text, line breaks as rendered)
        manifest.jsonl  {"id","doc_id","agency","font","words","conditions": {...}}
        README.md
"""

# ruff: noqa: E501, RUF001

from __future__ import annotations

import argparse
import html
import io
import json
import os
import random
import re
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps

W, H = 1240, 1754  # A4 at 150 dpi
LETTERHEAD = {
    "isf": "المديرية العامة لقوى الأمن الداخلي<br>شعبة العلاقات العامة",
    "army": "الجيش اللبناني<br>قيادة الجيش – مديرية التوجيه",
    "state_security": "المديرية العامة لأمن الدولة<br>مكتب الإعلام والعلاقات العامة",
    "general_security": "المديرية العامة للأمن العام<br>مكتب شؤون الإعلام",
    "customs": "الجمارك اللبنانية<br>المجلس الأعلى للجمارك",
}


def page_html(doc: dict, body: str, font: str, size: int) -> str:
    paras = "".join(f"<p>{html.escape(p)}</p>" for p in body.split("\n") if p.strip())
    return f"""<!doctype html><html dir="rtl" lang="ar"><head><meta charset="utf-8"><style>
@font-face {{ font-family: F; src: url("{font}"); }}
html,body {{ margin:0; width:{W}px; height:{H}px; background:#fff; overflow:hidden; }}
body {{ font-family: F, "DejaVu Sans", serif; color:#111; }}
.page {{ position:absolute; inset:90px 110px 110px 110px; display:flex; flex-direction:column; }}
.head {{ text-align:center; font-size:{size + 6}px; line-height:1.5; border-bottom:2px solid #222; padding-bottom:14px; margin-bottom:26px; }}
.date {{ text-align:left; font-size:{size - 2}px; margin-bottom:18px; }}
h1 {{ font-size:{size + 8}px; text-align:center; margin:0 0 22px; font-weight:bold; }}
#body {{ flex:1; overflow:hidden; font-size:{size}px; line-height:1.75; text-align:justify; }}
p {{ margin:0 0 12px; }}
</style></head><body><div class="page">
<div class="head" id="head">{LETTERHEAD.get(doc.get("agency_statement") or "", "")}</div>
<div class="date" id="date">{html.escape(doc.get("date") or "")}</div>
<h1 id="title">{html.escape(doc["title"])}</h1>
<div id="body">{paras}</div></div></body></html>"""


_READ_LINES = """() => {
  // Every word on the page with its box, grouped into rendered lines, top to bottom.
  const words = [];
  for (const id of ["head", "date", "title", "body"]) {
    const el = document.getElementById(id);
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = walker.nextNode())) {
      const re = /\\S+/g; let m;
      while ((m = re.exec(node.textContent))) {
        const r = document.createRange(); r.setStart(node, m.index); r.setEnd(node, m.index + m[0].length);
        const rect = r.getBoundingClientRect();
        if (rect.height && rect.bottom <= el.getBoundingClientRect().bottom + 1) words.push({w: m[0], top: rect.top, h: rect.height});
      }
    }
  }
  const lines = [];
  for (const x of words) {
    const line = lines.find(l => Math.abs(l.top - x.top) < x.h * 0.5);
    if (line) line.words.push(x.w); else lines.push({top: x.top, words: [x.w]});
  }
  lines.sort((a, b) => a.top - b.top);
  const b = document.getElementById("body");
  return {lines: lines.map(l => l.words.join(" ")), overflow: b.scrollHeight > b.clientHeight + 2};
}"""


def degrade(img: Image.Image, kind: str, rng: random.Random) -> Image.Image:
    g = img.convert("L")
    if kind == "scan":  # flatbed: slight skew, blur, sensor noise, paper tint
        g = g.rotate(rng.uniform(-1.5, 1.5), resample=Image.BICUBIC, expand=False, fillcolor=255)
        g = g.filter(ImageFilter.GaussianBlur(0.8))
        noise = Image.effect_noise(g.size, 18).convert("L")
        g = Image.blend(g, noise, 0.08)
        return ImageOps.autocontrast(g, cutoff=1)
    if kind == "fax":  # 100 dpi then 1-bit threshold: broken strokes, lost dots
        small = g.resize((W * 2 // 3, H * 2 // 3), Image.BILINEAR).filter(
            ImageFilter.GaussianBlur(0.6)
        )
        return small.point(lambda v: 255 if v > rng.randint(150, 175) else 0, mode="1").convert("L")
    if kind == "photo":  # phone photo: perspective, uneven light, strong JPEG
        w, h = g.size
        d = [rng.randint(10, 45) for _ in range(8)]
        quad = (d[0], d[1], d[2], h - d[3], w - d[4], h - d[5], w - d[6], d[7])
        g = g.transform(g.size, Image.QUAD, quad, resample=Image.BICUBIC, fillcolor=235)
        grad = Image.linear_gradient("L").rotate(rng.choice([0, 90, 180, 270])).resize(g.size)
        g = Image.composite(g, Image.eval(g, lambda v: int(v * 0.72)), grad)
        g = g.filter(ImageFilter.GaussianBlur(1.1)).resize(
            (int(w * 0.8), int(h * 0.8)), Image.BILINEAR
        )
        buf = io.BytesIO()
        g.save(buf, "JPEG", quality=35)
        return Image.open(io.BytesIO(buf.getvalue()))
    return g


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus", type=Path)
    ap.add_argument("fonts", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--pages", type=int, default=150)
    ap.add_argument("--seed", type=int, default=31)
    args = ap.parse_args()
    from playwright.sync_api import sync_playwright

    fonts = sorted(
        p for p in args.fonts.iterdir() if p.suffix in {".woff", ".woff2", ".ttf", ".otf"}
    )
    rng = random.Random(args.seed)
    statements = [
        d
        for d in map(json.loads, args.corpus.open(encoding="utf-8"))
        if d.get("agency_statement") and d["words"] >= 60
    ]
    by_agency: dict[str, list[dict]] = {}
    for d in statements:
        by_agency.setdefault(d["agency_statement"], []).append(d)
    quota = {
        "isf": 0.35,
        "army": 0.35,
        "state_security": 0.12,
        "general_security": 0.12,
        "customs": 0.06,
    }
    picked = []
    for a, share in quota.items():
        pool = by_agency.get(a, [])
        picked += rng.sample(pool, min(len(pool), round(args.pages * share)))
    rng.shuffle(picked)
    (args.out / "pages").mkdir(parents=True, exist_ok=True)
    manifest = (args.out / "manifest.jsonl").open("w", encoding="utf-8")
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROME") or None)
        page = browser.new_page(viewport={"width": W, "height": H})
        for i, doc in enumerate(picked, 1):
            pid = f"p{i:03d}"
            font = rng.choice(fonts)
            size = rng.choice([22, 24, 26])
            body = re.sub(r"\n{2,}", "\n", doc["text"]).strip()
            if body.startswith(doc["title"]):
                body = body[len(doc["title"]) :].strip()
            sentences = re.split(r"(?<=[.!؟:])\s+", body)
            while True:
                page.set_content(
                    page_html(
                        doc, " ".join(sentences).replace(" \n", "\n"), font.resolve().as_uri(), size
                    )
                )
                page.evaluate("document.fonts.ready")
                res = page.evaluate(_READ_LINES)
                if not res["overflow"] or len(sentences) <= 1:
                    break
                sentences = sentences[:-1]
            folder = args.out / "pages" / pid
            folder.mkdir(exist_ok=True)
            clean = Image.open(io.BytesIO(page.screenshot(full_page=False))).convert("L")
            clean.save(folder / "clean.png", optimize=True)
            conds = {"clean": "clean.png"}
            for kind, ext in (("scan", "jpg"), ("fax", "png"), ("photo", "jpg")):
                im = degrade(clean, kind, rng)
                im.save(
                    folder / f"{kind}.{ext}",
                    **({"quality": 88} if ext == "jpg" else {"optimize": True}),
                )
                conds[kind] = f"{kind}.{ext}"
            truth = "\n".join(res["lines"])
            (folder / "truth.txt").write_text(truth + "\n", encoding="utf-8")
            manifest.write(
                json.dumps(
                    {
                        "id": pid,
                        "doc_id": doc["id"],
                        "agency": doc["agency_statement"],
                        "font": font.stem,
                        "font_px": size,
                        "words": len(truth.split()),
                        "conditions": conds,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            if i % 25 == 0:
                print(i, "pages", flush=True)
        browser.close()
    manifest.close()
    print(f"{len(picked)} pages -> {args.out}")


if __name__ == "__main__":
    main()
