#!/usr/bin/env python3
"""
generar_items.py  —  genera el catálogo REAL de ítems para index.html (offline).

Fuente única de verdad: ao-data/ao-bin-dumps
  - formatted/items.txt   -> qué ítems existen, por tier y encantamiento (T4_MEAL_STEW@3 ...)
  - localization.json     -> nombres reales del juego (@ITEMS_T<n>_<BASE>), ES-ES y EN-US
  - render.albiononline.com -> iconos (solo para comprobar que existen y guardarlos)

Salida:
  iconos/datos/items_juego.js      window.ALBION_ITEMS_JUEGO (lo lee index.html)
  iconos/datos/pendientes_es.json  ítems sin nombre ES-ES (para traducir a mano)
  informe_items.txt                conteos por slot, ítems quitados y por qué
  iconos/items/<slot>/<BASE>/T<t>_<enc>.png   (mismo formato que descargar_iconos.py;
                                               los que ya existen no se vuelven a bajar)

Uso:
  python generar_items.py                 # descarga datos + iconos que falten
  python generar_items.py --sin-iconos    # solo datos (usa los PNG que ya tengas)
"""
import json, re, sys, time, urllib.request, urllib.error
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RAW = "https://raw.githubusercontent.com/ao-data/ao-bin-dumps/master/"
FUENTES = {
    "items.txt": RAW + "formatted/items.txt",
    "localization.json": RAW + "localization.json",
}
RENDER = "https://render.albiononline.com/v1/item/{id}.png?quality={q}&size=128"
CARPETA = Path(__file__).resolve().parent
DATOS = CARPETA / "datos_fuente"
ICONOS = CARPETA / "iconos" / "items"
SALIDA_JS = CARPETA / "iconos" / "datos" / "items_juego.js"
PENDIENTES = CARPETA / "iconos" / "datos" / "pendientes_es.json"
INFORME = CARPETA / "informe_items.txt"

TIERS = range(4, 9)  # el selector de la app es T4-T8
SLOTS = [  # mismo orden y regex que SLOTS en index.html
    ("weapon", re.compile(r"^(MAIN|2H)_")), ("off", re.compile(r"^OFF_")),
    ("head", re.compile(r"^HEAD_")), ("armor", re.compile(r"^ARMOR_")),
    ("shoes", re.compile(r"^SHOES_")), ("cape", re.compile(r"^CAPEITEM_")),
    ("food", re.compile(r"^MEAL_")), ("potion", re.compile(r"^POTION_")),
]
# BASE que pediste quitar (dan 404 en el servidor de renders)
EXCLUIR = {
    "2H_IRONGAUNTLETS_HELL": "404 en render.albiononline.com (T4-T8, @0-@3)",
    "ARMOR_PLATE_PROTOTYPE": "404 en render.albiononline.com (T8, @0-@4)",
    "HEAD_PLATE_PROTOTYPE": "404 en render.albiononline.com (T8, @0-@4)",
    "SHOES_PLATE_PROTOTYPE": "404 en render.albiononline.com (T8, @0-@4)",
}
CONECTORES = {"de", "del", "la", "el", "los", "las", "of", "the"}


def descargar(url, destino, reintentos=3):
    destino.parent.mkdir(parents=True, exist_ok=True)
    if destino.exists() and destino.stat().st_size > 0:
        return
    print("Descargando", url)
    for i in range(reintentos):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                destino.write_bytes(r.read())
            return
        except Exception as e:  # noqa
            if i == reintentos - 1:
                sys.exit(f"No pude descargar {url}: {e}")
            time.sleep(2)


# ---------------------------------------------------------------- items.txt
LINEA = re.compile(r"^\s*\d+:\s+(\S+)\s*(?::\s*(.*))?$")
ID = re.compile(r"^T(\d)_(.+?)(?:@(\d))?$")


def leer_items_txt(ruta):
    """-> {base: {tier: set(enc)}}, {base: nombre_en (de cualquier tier)}"""
    disp = defaultdict(lambda: defaultdict(set))
    for linea in ruta.read_text(encoding="utf-8", errors="replace").splitlines():
        m = LINEA.match(linea)
        if not m:
            continue
        mi = ID.match(m.group(1))
        if not mi:
            continue
        t, base, enc = int(mi.group(1)), mi.group(2), int(mi.group(3) or 0)
        if t in TIERS:
            disp[base][t].add(enc)
    return disp


def slot_de(base):
    for k, rx in SLOTS:
        if rx.match(base):
            return k
    return None


# ------------------------------------------------------------ localization
def buscar_tu(nodo):
    """Encuentra la lista de unidades de traducción (dicts con '@tuid') sin depender de la ruta exacta."""
    if isinstance(nodo, list):
        if nodo and isinstance(nodo[0], dict) and "@tuid" in nodo[0]:
            return nodo
        for x in nodo:
            r = buscar_tu(x)
            if r:
                return r
    elif isinstance(nodo, dict):
        for v in nodo.values():
            r = buscar_tu(v)
            if r:
                return r
    return None


def leer_localizacion(ruta):
    """-> {(tier, base): {"ES-ES": nombre, "EN-US": nombre}}"""
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    tus = buscar_tu(datos)
    if not tus:
        sys.exit("localization.json: no encontré las entradas '@tuid' (¿cambió el formato?)")
    pat = re.compile(r"^@ITEMS_T(\d)_(.+)$")
    nombres = {}
    for tu in tus:
        m = pat.match(tu.get("@tuid", ""))
        if not m:
            continue
        tuv = tu.get("tuv", [])
        if isinstance(tuv, dict):
            tuv = [tuv]
        d = {}
        for v in tuv:
            lang = v.get("@xml:lang")
            if lang in ("ES-ES", "EN-US") and v.get("seg"):
                d[lang] = v["seg"].strip()
        if d:
            nombres[(int(m.group(1)), m.group(2))] = d
    return nombres


# ------------------------------------------------- quitar el adjetivo de rango
def toks(s):
    return s.split()


def recortar_conectores(t):
    while t and t[-1].lower() in CONECTORES:
        t = t[:-1]
    while t and t[0].lower() in CONECTORES:
        t = t[1:]
    return t


def base_comun(nombres):
    """Parte común (prefijo+sufijo de palabras) de los nombres de distintos tiers."""
    L = [toks(n) for n in nombres]
    p = 0
    while all(len(x) > p for x in L) and len({x[p].lower() for x in L}) == 1:
        p += 1
    s = 0
    while all(len(x) - p > s for x in L) and len({x[-1 - s].lower() for x in L}) == 1:
        s += 1
    pref, suf = L[0][:p], (L[0][len(L[0]) - s:] if s else [])
    return pref, suf, L


def quitar_rango(por_tier, vocab):
    """por_tier {t: nombre}. Devuelve (nombre_sin_rango, revisar:bool). Aprende vocab (palabras de rango)."""
    nombres = list(por_tier.values())
    if len(nombres) >= 2 and len(set(n.lower() for n in nombres)) == 1:  # el nombre no cambia con el tier
        return nombres[0], False
    if len(nombres) >= 2:
        pref, suf, L = base_comun(nombres)
        for x in L:  # lo que cambia entre tiers = palabras de rango
            medio = x[len(pref):len(x) - len(suf)] if suf else x[len(pref):]
            vocab.update(w.lower() for w in medio if w.lower() not in CONECTORES)
        t = recortar_conectores(pref + suf)
        if t:
            return " ".join(t), False
    return nombres[0], True  # un solo tier: se resuelve después con el vocabulario


def limpiar_con_vocab(nombre, vocab):
    t = toks(nombre)
    while t and (t[0].lower() in vocab or t[0].lower() in CONECTORES):
        t = t[1:]
    while t and (t[-1].lower() in vocab or t[-1].lower() in CONECTORES):
        t = t[:-1]
    return " ".join(t) if t else nombre


def cap(s):
    return s[:1].upper() + s[1:]


# ---------------------------------------------------------------------- main
def main():
    sin_iconos = "--sin-iconos" in sys.argv
    for nombre, url in FUENTES.items():
        descargar(url, DATOS / nombre)
    disp = leer_items_txt(DATOS / "items.txt")
    loc = leer_localizacion(DATOS / "localization.json")

    quitados = []  # (base, motivo)
    bases = {}
    for base, tiers in disp.items():
        k = slot_de(base)
        if not k:
            continue
        if base in EXCLUIR:
            quitados.append((base, EXCLUIR[base]))
            continue
        bases[base] = (k, {t: set(e) for t, e in tiers.items()})

    # ---- iconos: comprobar/descargar cada (base, tier, enc)
    faltan = defaultdict(list)
    trabajos = []
    for base, (k, tiers) in bases.items():
        for t, encs in tiers.items():
            for e in sorted(encs):
                dest = ICONOS / k / base / f"T{t}_{e}.png"
                trabajos.append((base, k, t, e, dest))

    def bajar(j):
        base, k, t, e, dest = j
        if dest.exists() and dest.stat().st_size > 0:
            return j, "ok"
        if sin_iconos:
            return j, "sin_archivo"
        iid = f"T{t}_{base}" + (f"@{e}" if e else "")
        q = 1 if k in ("food", "potion") else 4
        dest.parent.mkdir(parents=True, exist_ok=True)
        for i in range(3):
            try:
                with urllib.request.urlopen(RENDER.format(id=iid, q=q), timeout=60) as r:
                    dest.write_bytes(r.read())
                return j, "ok"
            except urllib.error.HTTPError as ex:
                if ex.code == 404:
                    return j, "404"
                time.sleep(1.5)
            except Exception:  # noqa
                time.sleep(1.5)
        return j, "error"

    with ThreadPoolExecutor(8) as ex:
        for (base, k, t, e, dest), estado in ex.map(bajar, trabajos):
            if estado != "ok":
                faltan[base].append((t, e, estado))
                bases[base][1][t].discard(e)
    for base in list(bases):
        bases[base] = (bases[base][0], {t: e for t, e in bases[base][1].items() if e})
        if not bases[base][1]:
            quitados.append((base, "ningún tier/encantamiento tiene icono (" +
                             ", ".join(sorted({s for *_, s in faltan[base]})) + ")"))
            del bases[base]
        elif faltan[base]:
            quitados.append((base, f"{len(faltan[base])} combinaciones sin icono, se ocultan solo esas"))

    # ---- nombres (sin adjetivo de rango)
    vocab = {"es": set(), "en": set()}
    res = {}
    for base, (k, tiers) in bases.items():
        res[base] = {}
        for lang, clave in (("es", "ES-ES"), ("en", "EN-US")):
            por_tier = {t: loc[(t, base)][clave] for t in range(1, 9)
                        if (t, base) in loc and clave in loc[(t, base)]}
            if por_tier:
                res[base][lang] = quitar_rango(por_tier, vocab[lang])
    revisar = []
    ITEMS = {}
    pendientes = []
    for base, (k, tiers) in bases.items():
        r = res[base]
        en, dud_en = r.get("en", (base, True))
        if dud_en and "en" in r:
            en = limpiar_con_vocab(en, vocab["en"])
        if "es" in r:
            es, dud = r["es"]
            if dud:
                es = limpiar_con_vocab(es, vocab["es"])
                revisar.append((base, es))
            fuente = "juego"
        else:
            es, fuente = "", "manual"
            pendientes.append({"base": base, "slot": k, "en": cap(en)})
        ITEMS[base] = {"s": k, "en": cap(en), "es": cap(es) if es else "", "f": fuente,
                       "t": {str(t): sorted(e) for t, e in sorted(tiers.items())}}

    SALIDA_JS.parent.mkdir(parents=True, exist_ok=True)
    SALIDA_JS.write_text("window.ALBION_ITEMS_JUEGO=" + json.dumps(ITEMS, ensure_ascii=False, separators=(",", ":")) + ";\n",
                         encoding="utf-8")
    PENDIENTES.write_text(json.dumps(pendientes, ensure_ascii=False, indent=1), encoding="utf-8")

    # ---- informe
    por_slot = defaultdict(lambda: [0, 0, 0])
    for b, d in ITEMS.items():
        c = por_slot[d["s"]]
        c[0] += 1
        c[1] += d["f"] == "juego"
        c[2] += d["f"] == "manual"
    L = ["ÍTEMS POR SLOT (total / nombre ES-ES del juego / sin ES-ES)"]
    for k, _ in SLOTS:
        c = por_slot[k]
        L.append(f"  {k:8s} {c[0]:5d} {c[1]:5d} {c[2]:5d}")
    tot = [sum(c[i] for c in por_slot.values()) for i in range(3)]
    L.append(f"  {'TOTAL':8s} {tot[0]:5d} {tot[1]:5d} {tot[2]:5d}")
    L.append("\nQUITADOS / RECORTADOS")
    L += [f"  {b}: {m}" for b, m in sorted(quitados)] or ["  (ninguno)"]
    L.append("\nSIN ES-ES (traducir a mano, ver pendientes_es.json)")
    L += [f"  {p['base']}: {p['en']}" for p in pendientes] or ["  (ninguno)"]
    L.append("\nNOMBRE ES CON UN SOLO TIER (revisar que el rango se quitó bien)")
    L += [f"  {b}: {n}" for b, n in revisar] or ["  (ninguno)"]
    INFORME.write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
