import concurrent.futures, hashlib, html, io, json, os, re, time
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse, unquote
import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageOps

ROOT=Path(__file__).resolve().parent
OUT=Path(os.environ.get("PORTRAIT_OUTPUT","portrait-review"))
OUT.mkdir(parents=True,exist_ok=True)
INDEX=json.loads((ROOT.parent/"portrait-path-index.json").read_text())
QUEUE=json.loads((ROOT/"queue.json").read_text())
ALLOWED={"frieren-anime.jp","www.frieren-anime.jp","jujutsukaisen.jp","frieren.fandom.com","jujutsu-kaisen.fandom.com","static.wikia.nocookie.net"}
HEADERS={"User-Agent":"V4-portrait-review/1.0 (character reference candidate collection)"}
Image.MAX_IMAGE_PIXELS=25_000_000

def get(url, maxbytes=12_000_000):
    if urlparse(url).scheme!="https" or urlparse(url).hostname not in ALLOWED:
        raise ValueError("unapproved source host")
    with requests.get(url,headers=HEADERS,timeout=(10,25),stream=True) as r:
        r.raise_for_status()
        if urlparse(r.url).hostname not in ALLOWED: raise ValueError("redirect outside allowlist")
        chunks=[]; count=0
        for c in r.iter_content(65536):
            count+=len(c)
            if count>maxbytes: raise ValueError("source too large")
            chunks.append(c)
        return b"".join(chunks),r.url

def get_candidates(rec):
    pages=[]
    if rec.get("official"): pages.append(("official",rec["official"]))
    pages.append(("wiki_reference","https://"+rec["wiki"]+".fandom.com/wiki/"+quote(rec["title"].replace(" ","_"))))
    found=[]; errors=[]
    for typ,url in pages:
        try:
            body,source=get(url)
            soup=BeautifulSoup(body,"html.parser")
            selectors=(
                (["img[alt]"] if rec.get("official_alt") else ["main img","[class*='chara'] img","[class*='character'] img"]) if typ=="official" else
                ["aside.portable-infobox figure a.image","aside.portable-infobox figure img","aside.portable-infobox img.pi-image-thumbnail"]
            )
            seen=set()
            for selector in selectors:
                for tag in soup.select(selector):
                    if typ=="official" and rec.get("official_alt"):
                        norm=lambda s: re.sub(r"\s+","",s).replace("禅","禪")
                        if norm(tag.get("alt","")) != norm(rec["official_alt"]): continue
                    val=tag.get("href") if tag.name=="a" else tag.get("data-src") or tag.get("src")
                    if not val or val.startswith("data:"): continue
                    image_url=urljoin(source,val)
                    if urlparse(image_url).hostname not in ALLOWED: continue
                    if image_url in seen: continue
                    seen.add(image_url)
                    if re.search(r"logo|icon|banner|button|bnr|arrow|sprite|nav|social",urlparse(image_url).path,re.I):continue
                    try:
                        data,actual=get(image_url)
                        with Image.open(io.BytesIO(data)) as im:
                            im.verify()
                        with Image.open(io.BytesIO(data)) as im:
                            if min(im.size)<140 or im.width*im.height<50000:continue
                            ext={"PNG":"png","JPEG":"jpg","WEBP":"webp","GIF":"gif"}.get(im.format)
                            if not ext:continue
                            n=len(found)+1
                            path=f'{rec["id"]}-{n:02d}.{ext}'
                            (OUT/path).write_bytes(data)
                            thumb=ImageOps.contain(ImageOps.exif_transpose(im).convert("RGBA"),(480,580))
                            canvas=Image.new("RGBA",(480,580),(0,0,0,0))
                            canvas.alpha_composite(thumb,((480-thumb.width)//2,(580-thumb.height)//2))
                            preview=f'{rec["id"]}-{n:02d}-preview.png'
                            canvas.save(OUT/preview)
                            found.append(dict(path=path,preview=preview,source=source,image_url=actual,source_type=typ,sha256=hashlib.sha256(data).hexdigest(),size=list(im.size),alt=tag.get("alt",""),official_approval=False))
                    except Exception as exc:
                        errors.append(str(exc)[:180])
                    if len(found)>=4: break
                if len(found)>=4:break
            if typ=="official" and len(found)>=2:break
        except Exception as exc:errors.append(f"{typ}: {exc}"[:240])
        if len(found)>=4:break
    return dict(**rec,status="review_required" if found else "not_found",candidates=found,errors=errors[:8],official_approval=False)

def worker(rec):
    if any(r[1]==rec["id"] and r[7]=="present" and r[4] and "candidate" not in r[6].lower() for r in INDEX["rows"]):
        return dict(**rec,status="already_registered",candidates=[],official_approval=False)
    return get_candidates(rec)

with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    rows=list(pool.map(worker,QUEUE))
report={"official_approval":False,"rows":rows}
(OUT/"manifest.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
cards=[]
for r in rows:
    images=[]
    for c in r["candidates"]:
        images.append(f'<figure><img loading="lazy" src="{html.escape(c["preview"])}"><figcaption>{html.escape(c["source_type"])} · <a href="{html.escape(c["source"],quote=True)}">source</a></figcaption></figure>')
    cards.append(f'<section><h2>{html.escape(r["name"])} · {html.escape(r["id"])}</h2><p>{html.escape(r["status"])} · {html.escape(r["variant"])}</p><div>{"".join(images)}</div></section>')
(OUT/"review.html").write_text('<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Portrait review</title><style>body{font:16px system-ui;max-width:1000px;margin:16px auto;padding:0 12px}section{border-bottom:1px solid #aaa}section div{display:flex;flex-wrap:wrap}figure{margin:4px}img{width:140px;height:169px;object-fit:contain;background:#ddd}figcaption{font-size:12px}</style><h1>V4 원본 초상 후보 · 자동 승인 아님</h1>'+''.join(cards),encoding="utf-8")
print(json.dumps({s:sum(x["status"]==s for x in rows) for s in ("review_required","not_found","already_registered")},ensure_ascii=False))
