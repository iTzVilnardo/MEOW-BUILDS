#!/usr/bin/env python3
"""
Descarga los iconos de ÍTEMS de Albion Online (armas, mano secundaria, casco,
armadura, botas, capa, comida y poción) a carpetas locales, para que la app
funcione sin llamar a la API.

Uso (solo necesitas Python 3, no hay que instalar nada):
    python descargar_iconos.py                  # tiers 4-8, encantamientos 0-4
    python descargar_iconos.py --enc 0          # mucho más liviano (solo .0)
    python descargar_iconos.py --tiers 8 --enc 0
    python descargar_iconos.py --si             # sin preguntar confirmación

Es reanudable: si se corta, vuelve a ejecutarlo y salta lo ya descargado.

Resultado:
    iconos/items/<slot>/<BASE>/T<tier>_<enc>.png     p.ej. iconos/items/weapon/MAIN_SWORD/T8_0.png
    iconos/datos/items_catalogo.json                 catálogo (base -> slot, nombre, tiers, encantamientos)
    iconos/datos/items_catalogo.js                   lo mismo como window.ALBION_ITEMS (se abre con doble clic, sin servidor)
"""
import argparse, json, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.request import Request, urlopen

ITEMS_TXT = "https://raw.githubusercontent.com/ao-data/ao-bin-dumps/master/formatted/items.txt"
RENDER = "https://render.albiononline.com/v1/item/"

# slot -> (patrón sobre la base sin "T#_", calidad)  [Sobresaliente = Excellent = 4]
SLOTS = {
    "weapon": (re.compile(r"^(MAIN|2H)_"), 4),
    "off":    (re.compile(r"^OFF_"), 4),
    "head":   (re.compile(r"^HEAD_"), 4),
    "armor":  (re.compile(r"^ARMOR_"), 4),
    "shoes":  (re.compile(r"^SHOES_"), 4),
    "cape":   (re.compile(r"^CAPEITEM_"), 4),
    "food":   (re.compile(r"^MEAL_"), 1),
    "potion": (re.compile(r"^POTION_"), 1),
}
EXCLUIR = re.compile(r"_(ARTEFACT|TOKEN)|_TOOL_|QUESTITEM|^UNIQUE_")


def fetch(url, tries=3):
    for i in range(tries):
        try:
            with urlopen(Request(url, headers={"User-Agent": "albion-builds/1.0"}), timeout=30) as r:
                return r.read()
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(1.5 * (i + 1))


def parse_rango(txt):
    out = set()
    for p in txt.split(","):
        p = p.strip()
        if "-" in p:
            a, b = p.split("-")
            out.update(range(int(a), int(b) + 1))
        elif p:
            out.add(int(p))
    return out


def leer_catalogo(texto):
    """items.txt -> {base: {slot, nombre, combos:{(tier,enc)}}}"""
    cat = {}
    for ln in texto.splitlines():
        m = re.match(r"^\s*\d+:\s*(\S+)\s*:\s*(.*)$", ln)
        if not m:
            continue
        p = re.match(r"^T(\d)_(.+?)(?:@(\d))?$", m.group(1))
        if not p:
            continue
        tier, base, enc = int(p.group(1)), p.group(2), int(p.group(3) or 0)
        if EXCLUIR.search(base):
            continue
        slot = next((s for s, (rx, _) in SLOTS.items() if rx.search(base)), None)
        if not slot:
            continue
        c = cat.setdefault(base, {"slot": slot, "nombre": "", "combos": set()})
        c["combos"].add((tier, enc))
        nombre = re.sub(r"^\S+'s\s+", "", m.group(2)).strip()
        if nombre and (not c["nombre"] or tier >= 4):
            c["nombre"] = nombre
    return cat


def trabajos(cat, tiers, encs, tam, carpeta):
    jobs = []
    for base, c in sorted(cat.items()):
        cal = SLOTS[c["slot"]][1]
        for tier, enc in sorted(c["combos"]):
            consumible = c["slot"] in ("food", "potion")
            if not consumible and tier not in tiers:
                continue
            if enc not in encs:
                continue
            ident = f"T{tier}_{base}" + (f"@{enc}" if enc else "")
            url = f"{RENDER}{ident}.png?quality={cal}&size={tam}"
            ruta = os.path.join(carpeta, "items", c["slot"], base, f"T{tier}_{enc}.png")
            jobs.append((url, ruta))
    return jobs


def descargar(job):
    url, ruta = job
    if os.path.exists(ruta) and os.path.getsize(ruta) > 100:
        return job, "saltado"
    datos = fetch(url)
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta + ".tmp", "wb") as f:
        f.write(datos)
    os.replace(ruta + ".tmp", ruta)
    return job, "ok"


def escribir_catalogo(cat, carpeta):
    d = os.path.join(carpeta, "datos")
    os.makedirs(d, exist_ok=True)
    out = {b: {"slot": c["slot"], "nombre": c["nombre"],
               "tiers": sorted({t for t, _ in c["combos"]}),
               "enc": sorted({e for _, e in c["combos"]})} for b, c in sorted(cat.items())}
    with open(os.path.join(d, "items_catalogo.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    with open(os.path.join(d, "items_catalogo.js"), "w", encoding="utf-8") as f:
        f.write("window.ALBION_ITEMS=" + json.dumps(out, ensure_ascii=False) + ";\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Descarga iconos de ítems de Albion Online")
    ap.add_argument("--carpeta", default="iconos")
    ap.add_argument("--tiers", default="4-8", help="tiers de equipo (comida y pociones bajan todos sus tiers). Ej: 4-8")
    ap.add_argument("--enc", default="0-4", help="encantamientos. Ej: 0-4 o 0")
    ap.add_argument("--tamano", type=int, default=128, help="tamaño en píxeles (64, 128, 217)")
    ap.add_argument("--hilos", type=int, default=6)
    ap.add_argument("--si", action="store_true", help="no pedir confirmación")
    a = ap.parse_args(argv)

    print("Descargando lista de ítems (ao-bin-dumps)...")
    cat = leer_catalogo(fetch(ITEMS_TXT).decode("utf-8", "replace"))
    if not cat:
        sys.exit("No pude leer la lista de ítems. Revisa tu conexión.")
    escribir_catalogo(cat, a.carpeta)
    jobs = trabajos(cat, parse_rango(a.tiers), parse_rango(a.enc), a.tamano, a.carpeta)
    pend = [j for j in jobs if not (os.path.exists(j[1]) and os.path.getsize(j[1]) > 100)]
    print(f"{len(cat)} ítems base, {len(jobs)} iconos en total, {len(pend)} por descargar "
          f"(~{len(pend) * 20 // 1024 + 1} MB aprox.).")
    if pend and not a.si and input("¿Continuar? [s/N] ").strip().lower() not in ("s", "si", "sí", "y"):
        return
    fallos, hechos = [], 0
    with ThreadPoolExecutor(max_workers=a.hilos) as ex:
        futs = {ex.submit(descargar, j): j for j in pend}
        for f in as_completed(futs):
            try:
                f.result()
            except Exception as e:
                fallos.append((futs[f][0], str(e)))
            hechos += 1
            if hechos % 200 == 0 or hechos == len(pend):
                print(f"  {hechos}/{len(pend)}  (fallos: {len(fallos)})")
    if fallos:
        with open(os.path.join(a.carpeta, "_fallos.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(f"{u}\t{e}" for u, e in fallos))
        print(f"Terminó con {len(fallos)} fallos (ver iconos/_fallos.txt). Vuelve a ejecutar para reintentar.")
    else:
        print("Listo, sin fallos.")


if __name__ == "__main__":
    main()
