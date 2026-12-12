#!/usr/bin/env python3
"""Rastreador de precios BazarFitness.
Lee sources.json, visita cada URL activa (respetando robots.txt), extrae precio y
descuento de los datos estándar schema.org (JSON-LD) y guarda data/ofertas.json
con histórico de precios. Solo librería estándar de Python."""
import json, re, time, sys, os, urllib.request, urllib.robotparser, urllib.parse
from datetime import datetime, timezone

UA = "BazarFitnessBot/1.0 (+https://bazarfitness.com; comparador de precios)"
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "data", "ofertas.json")
_robots = {}

def allowed(url):
    p = urllib.parse.urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    if base not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            req = urllib.request.Request(base + "/robots.txt", headers={"User-Agent": UA})
            txt = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
            rp.parse(txt.splitlines())
        except Exception:
            rp = None  # sin robots.txt accesible: no rastreamos por prudencia
        _robots[base] = rp
    rp = _robots[base]
    return bool(rp) and rp.can_fetch(UA, url)

def to_num(v):
    if v is None: return None
    s = re.sub(r"[^\d,.\-]", "", str(v))
    if not s: return None
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try: return float(s)
    except ValueError: return None

def _walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values(): yield from _walk(v)
    elif isinstance(o, list):
        for v in o: yield from _walk(v)

def parse_product(html):
    """Devuelve dict con nombre, precio, precio_original, foto, disponible o None."""
    for blk in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
        try: data = json.loads(blk.strip())
        except Exception: continue
        for node in _walk(data):
            t = node.get("@type")
            if t == "Product" or (isinstance(t, list) and "Product" in t):
                offers = node.get("offers")
                offs = [o for o in _walk(offers)] if offers else []
                prices = []
                for o in offs:
                    pr = to_num(o.get("price") or o.get("lowPrice"))
                    if pr: prices.append((pr, o))
                if not prices: continue
                price, off = min(prices, key=lambda x: x[0])
                orig = None
                spec = off.get("priceSpecification")
                for sp in _walk(spec) if spec else []:
                    if "ListPrice" in str(sp.get("priceType", "")) or sp.get("valueAddedTaxIncluded") is None and sp.get("price") and to_num(sp.get("price")) != price:
                        v = to_num(sp.get("price"))
                        if v and v > price: orig = v
                img = node.get("image")
                if isinstance(img, list): img = img[0] if img else None
                if isinstance(img, dict): img = img.get("url")
                return {"nombre": node.get("name"), "precio": price, "precio_original": orig,
                        "foto": img, "disponible": "InStock" in str(off.get("availability", "InStock"))}
    # respaldo: metaetiquetas de Open Graph
    m = re.search(r'product:price:amount"\s+content="([^"]+)"', html) or re.search(r'content="([^"]+)"\s+property="product:price:amount"', html)
    if m and to_num(m.group(1)):
        n = re.search(r'og:title"\s+content="([^"]+)"', html)
        i = re.search(r'og:image"\s+content="([^"]+)"', html)
        return {"nombre": n.group(1) if n else None, "precio": to_num(m.group(1)), "precio_original": None,
                "foto": i.group(1) if i else None, "disponible": True}
    return None

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "es-ES,es;q=0.9"})
    return urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "ignore")

def main():
    src = json.load(open(os.path.join(HERE, "sources.json"), encoding="utf-8"))
    prev = {}
    if os.path.exists(OUT):
        try: prev = {o["url"]: o for o in json.load(open(OUT, encoding="utf-8")).get("ofertas", [])}
        except Exception: pass
    hoy = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    ofertas, log = [], []
    for it in src.get("productos", []):
        if not it.get("enabled"): continue
        url = it["url"]
        try:
            if not allowed(url):
                log.append(f"SALTADO (robots.txt no lo permite o no accesible): {url}"); continue
            r = parse_product(fetch(url))
            if not r:
                log.append(f"SIN PRECIO legible: {url}"); continue
            old = prev.get(url, {})
            hist = [h for h in old.get("historico", []) if h["fecha"] != hoy]
            hist.append({"fecha": hoy, "precio": r["precio"]})
            hist = hist[-180:]
            ant = hist[-2]["precio"] if len(hist) > 1 else None
            orig = r["precio_original"]
            desc = round((1 - r["precio"] / orig) * 100) if orig and orig > r["precio"] else 0
            ofertas.append({
                "url": url, "tienda": it["tienda"], "marca": it["marca"], "tipo": it.get("tipo", ""),
                "modelo": it.get("modelo") or r["nombre"], "foto": r["foto"] or "",
                "precio": r["precio"], "precio_original": orig, "descuento_pct": desc,
                "precio_anterior": ant, "minimo_historico": min(h["precio"] for h in hist),
                "disponible": r["disponible"], "actualizado": hoy, "historico": hist})
            log.append(f"OK {it['tienda']} · {it['marca']} {it.get('modelo','')}: {r['precio']} €")
        except Exception as e:
            log.append(f"ERROR {url}: {e}")
            if url in prev: ofertas.append(prev[url])  # conserva el último dato bueno
        time.sleep(3)  # pausa educada entre peticiones
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({"generado": datetime.now(timezone.utc).isoformat(), "ofertas": ofertas},
              open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n".join(log) or "Sin fuentes activas (enabled:true).")

if __name__ == "__main__":
    main()
