"""etoro_inventario.py - v0.1 - INVENTARIO dati giornalieri eToro per i titoli di Europa e Asia.

Solo lettura, solo dati di mercato (pubblici). Nessun dato del conto, nessun ordine.
Per ogni titolo del paniere (15 Europa + 8 riserve + 15 Asia) legge fino a 1000 candele
giornaliere eToro e controlla:
  - numero di candele, prima e ultima data
  - buchi: sedute della borsa locale senza candela (calendario exchange_calendars)
  - candele in giorni senza seduta (weekend, festivita')
  - candele incoerenti (massimo < minimo, apertura/chiusura fuori range, prezzi <= 0)
  - salti di chiusura oltre il 15% (possibili split non corretti: da controllare a mano)
  - candele piatte (apertura = massimo = minimo = chiusura) e volume zero
  - chiusura dell'ultima seduta contro il prezzo ufficiale di chiusura eToro (closing-price)
Europa: prova se Twelvedata (piano free) ha il titolo e, se si', confronta le chiusure.
Doppioni: confronta i codici noti con instrumentId > 1.000.000 con i codici bassi.
La candela del giorno viene scartata se la borsa locale e' ancora aperta.

Output: Excel OUTPUT/Inventario_EU_Asia_AAAAMMGG_HHMM.xlsx + riepilogo su Telegram.
Segreti letti dall'ambiente: ETORO_API_KEY, ETORO_USER_KEY, TWELVEDATA_API_KEY (facoltativo),
TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID.
Uso: python etoro_inventario.py            -> inventario
     python etoro_inventario.py selftest   -> controllo della logica su dati finti (nessuna rete)
"""
import os
import sys
import time
import uuid
from datetime import datetime, timezone

import exchange_calendars as xcals
import pandas as pd
import requests

VERSIONE = "0.1"
ETORO = "https://public-api.etoro.com"
TWELVE = "https://api.twelvedata.com/time_series"
CANDELE = 1000
SALTO_PCT = 15.0          # variazione di chiusura oltre la quale la candela va controllata
SCARTO_PCT = 0.5          # scarto di chiusura tollerato tra fonti
SEDUTE_TD = 60            # sedute confrontate con Twelvedata
OUT_DIR = os.environ.get("OUT_DIR", "OUTPUT")

# borsa (codice MIC) -> valuta PRESUNTA (l'API eToro non fornisce la valuta)
VALUTA = {"XETR": "EUR", "XPAR": "EUR", "XAMS": "EUR", "XMAD": "EUR", "XMIL": "EUR",
          "XSWX": "CHF", "XTKS": "JPY", "XHKG": "HKD"}

# (simbolo eToro, instrumentId, gruppo, borsa MIC, simbolo Twelvedata o None)
PANIERE = [
    ("ASML.NV", 4509, "Europa", "XAMS", "ASML"), ("SAP.DE", 1202, "Europa", "XETR", "SAP"),
    ("SIE.DE", 1200, "Europa", "XETR", "SIE"), ("ALV.DE", 1204, "Europa", "XETR", "ALV"),
    ("DTE.DE", 1207, "Europa", "XETR", "DTE"), ("MC.PA", 1253, "Europa", "XPAR", "MC"),
    ("OR.PA", 1256, "Europa", "XPAR", "OR"), ("SAN.PA", 1262, "Europa", "XPAR", "SAN"),
    ("TTE.PA", 1246, "Europa", "XPAR", "TTE"), ("AIR.PA", 1234, "Europa", "XPAR", "AIR"),
    ("SU.PA", 1265, "Europa", "XPAR", "SU"), ("NESN.ZU", 1400, "Europa", "XSWX", "NESN"),
    ("NOVN.ZU", 2948, "Europa", "XSWX", "NOVN"), ("IBE.MC", 1330, "Europa", "XMAD", "IBE"),
    ("ISP.MI", 1288, "Europa", "XMIL", "ISP"),
    ("IFX.DE", 1221, "Riserva EU", "XETR", "IFX"), ("BNP.PA", 1238, "Riserva EU", "XPAR", "BNP"),
    ("ITX.MC", 1332, "Riserva EU", "XMAD", "ITX"), ("SAN.MC", 7615, "Riserva EU", "XMAD", "SAN"),
    ("ENEL.MI", 1282, "Riserva EU", "XMIL", "ENEL"), ("ENI.MI", 1283, "Riserva EU", "XMIL", "ENI"),
    ("UCG.MI", 1307, "Riserva EU", "XMIL", "UCG"), ("RACE.MI", 14266, "Riserva EU", "XMIL", "RACE"),
    ("7203.T", 14646, "Asia", "XTKS", None), ("6758.T", 14624, "Asia", "XTKS", None),
    ("8306.T", 14678, "Asia", "XTKS", None), ("6861.T", 14629, "Asia", "XTKS", None),
    ("8035.T", 14671, "Asia", "XTKS", None), ("9983.T", 14726, "Asia", "XTKS", None),
    ("9984.T", 14727, "Asia", "XTKS", None), ("6501.T", 14611, "Asia", "XTKS", None),
    ("9432.T", 14713, "Asia", "XTKS", None), ("4063.T", 14546, "Asia", "XTKS", None),
    ("0700.HK", 2339, "Asia", "XHKG", None), ("9988.HK", 2402, "Asia", "XHKG", None),
    ("1299.HK", 2334, "Asia", "XHKG", None), ("0941.HK", 2342, "Asia", "XHKG", None),
    ("1810.HK", 1180, "Asia", "XHKG", None),
]
# doppioni noti: (simbolo, id alto, id basso)
DOPPIONI = [("0700.HK", 1007223, 2339), ("ALV.DE", 1012961, 1204)]


def log(m):
    print(m, flush=True)


# ---------------------------------------------------------------- rete
def _etoro_get(path, params=None):
    """GET eToro con chiavi dai Secrets. Ritorna (json o None, messaggio). Mai il corpo nel log."""
    api = os.environ.get("ETORO_API_KEY", "").strip()
    user = os.environ.get("ETORO_USER_KEY", "").strip()
    if not api or not user:
        return None, "chiavi eToro mancanti"
    for tentativo in range(3):
        h = {"x-api-key": api, "x-user-key": user, "x-request-id": str(uuid.uuid4())}
        try:
            r = requests.get(ETORO + path, headers=h, params=params, timeout=60)
        except requests.RequestException as e:
            if tentativo < 2:
                time.sleep(5)
                continue
            return None, "rete: " + type(e).__name__
        if r.status_code == 429 and tentativo < 2:
            attesa = int(r.headers.get("Retry-After", "60") or 60)
            log("    eToro: limite al minuto, attendo %d s" % attesa)
            time.sleep(attesa + 1)
            continue
        if r.status_code != 200:
            return None, "codice %d" % r.status_code
        try:
            return r.json(), "OK"
        except ValueError:
            return None, "formato inatteso"
    return None, "limite API"


def etoro_candele(iid):
    """Ultime CANDELE candele D1. Ritorna (DataFrame indicizzato per data, messaggio)."""
    j, msg = _etoro_get("/api/v1/market-data/instruments/%d/history/candles/desc/OneDay/%d"
                        % (iid, CANDELE))
    if j is None:
        return None, msg
    try:
        blocchi = j["candles"]
        lista = blocchi[0]["candles"] if blocchi else []
    except (KeyError, IndexError, TypeError):
        return None, "formato inatteso"
    righe = []
    for c in lista:
        try:
            righe.append({"data": c["fromDate"][:10], "ora": c["fromDate"][11:16],
                          "open": float(c["open"]), "high": float(c["high"]),
                          "low": float(c["low"]), "close": float(c["close"]),
                          "volume": float(c.get("volume") or 0)})
        except (KeyError, TypeError, ValueError):
            pass
    if not righe:
        return None, "nessuna candela"
    df = pd.DataFrame(righe).drop_duplicates("data", keep="last").set_index("data").sort_index()
    return df, "OK"


def etoro_anagrafica(ids):
    """Dati del titolo (nome, borsa, fonte prezzo). Una richiesta per tutti."""
    j, msg = _etoro_get("/api/v1/market-data/instruments",
                        {"instrumentIds": ",".join(str(i) for i in ids)})
    if j is None:
        log("Anagrafica eToro: " + msg)
        return {}
    out = {}
    for d in j.get("instrumentDisplayDatas", []) or []:
        out[d.get("instrumentID")] = {"nome": d.get("instrumentDisplayName", ""),
                                      "simbolo": d.get("symbolFull", ""),
                                      "fonte_prezzo": d.get("priceSource", ""),
                                      "exchange_id": d.get("exchangeID", "")}
    return out


def etoro_chiusure_ufficiali(ids):
    """Prezzo ufficiale di chiusura eToro (seduta precedente). Una richiesta per tutti."""
    j, msg = _etoro_get("/api/v1/market-data/instruments/history/closing-price")
    if j is None:
        log("Chiusure ufficiali eToro: " + msg)
        return {}
    voluti, out = set(ids), {}
    for d in j if isinstance(j, list) else []:
        iid = d.get("instrumentId")
        if iid in voluti:
            daily = (d.get("closingPrices") or {}).get("daily") or {}
            out[iid] = {"prezzo": daily.get("price"), "data": str(daily.get("date", ""))[:10],
                        "ufficiale": d.get("officialClosingPrice")}
    return out


def twelvedata(simbolo, mic):
    """Ritorna (DataFrame data->close o None, esito testuale)."""
    key = os.environ.get("TWELVEDATA_API_KEY", "").strip()
    if not key:
        return None, "chiave Twelvedata mancante"
    p = {"symbol": simbolo, "mic_code": mic, "interval": "1day", "outputsize": SEDUTE_TD + 10,
         "apikey": key, "order": "ASC", "format": "JSON"}
    for tentativo in range(2):
        try:
            j = requests.get(TWELVE, params=p, timeout=30).json()
        except Exception as e:
            return None, "rete: " + type(e).__name__
        if j.get("status") == "error" or "values" not in j:
            codice = j.get("code", "?")
            if codice == 429 and tentativo == 0:
                log("    Twelvedata: limite al minuto, attendo 65 s")
                time.sleep(65)
                continue
            testo = str(j.get("message", ""))[:120]
            if len(key) >= 8:
                testo = testo.replace(key, "***")
            return None, "non disponibile (codice %s: %s)" % (codice, testo)
        righe = {}
        for v in j["values"]:
            try:
                righe[v["datetime"][:10]] = float(v["close"])
            except (KeyError, ValueError):
                pass
        return pd.Series(righe, dtype=float).sort_index(), "disponibile"
    return None, "limite API"


# ---------------------------------------------------------------- analisi
_CAL = {}


def calendario(mic):
    if mic not in _CAL:
        _CAL[mic] = xcals.get_calendar(mic, start="2020-01-01")
    return _CAL[mic]


def scarta_seduta_in_corso(df, mic, adesso):
    """Toglie la candela di oggi (data locale della borsa) se la seduta non e' ancora chiusa."""
    cal = calendario(mic)
    oggi = adesso.astimezone(cal.tz).strftime("%Y-%m-%d")
    if oggi in df.index and cal.is_session(oggi):
        if pd.Timestamp(adesso) < cal.session_close(oggi):
            return df.drop(index=oggi), True
    return df, False


def analizza(df, mic):
    """Controlli su un DataFrame di candele. Ritorna (riassunto, lista buchi, lista anomalie)."""
    cal = calendario(mic)
    prima, ultima = df.index[0], df.index[-1]
    sedute = {d.strftime("%Y-%m-%d") for d in cal.sessions_in_range(prima, ultima)}
    date = set(df.index)
    mancanti = sorted(sedute - date)
    fuori = sorted(date - sedute)
    buchi = [{"data": d, "tipo": "seduta senza candela"} for d in mancanti]
    for d in fuori:
        wd = pd.Timestamp(d).weekday()
        buchi.append({"data": d, "tipo": "candela in weekend" if wd >= 5
                      else "candela in giorno di borsa chiusa (festivita')"})
    anomalie = []

    def add(d, tipo, dettaglio=""):
        anomalie.append({"data": d, "tipo": tipo, "dettaglio": dettaglio})

    for d, r in df.iterrows():
        o, h, l, c = r["open"], r["high"], r["low"], r["close"]
        if min(o, h, l, c) <= 0:
            add(d, "prezzo <= 0", "O %.4g H %.4g L %.4g C %.4g" % (o, h, l, c))
            continue
        if h < l:
            add(d, "massimo < minimo", "H %.4g L %.4g" % (h, l))
        if not (l <= c <= h) or not (l <= o <= h):
            add(d, "apertura/chiusura fuori range", "O %.4g H %.4g L %.4g C %.4g" % (o, h, l, c))
        if o == h == l == c:
            add(d, "candela piatta", "C %.4g" % c)
        if r["volume"] == 0:
            add(d, "volume zero", "")
    var = df["close"].pct_change() * 100
    for d, v in var.items():
        if pd.notna(v) and abs(v) > SALTO_PCT:
            add(d, "salto di chiusura > %d%%" % SALTO_PCT, "%+.1f%% (split non corretto?)" % v)
    ore = sorted(set(df["ora"]))
    conta = {t: sum(1 for a in anomalie if a["tipo"] == t) for t in {a["tipo"] for a in anomalie}}
    gravi = sum(v for t, v in conta.items() if t not in ("volume zero", "candela piatta"))
    riass = {"candele": len(df), "prima_data": prima, "ultima_data": ultima,
             "anni": round((pd.Timestamp(ultima) - pd.Timestamp(prima)).days / 365.25, 1),
             "sedute_calendario": len(sedute), "buchi": len(mancanti), "fuori_calendario": len(fuori),
             "incoerenti_o_salti": gravi, "piatte": conta.get("candela piatta", 0),
             "volume_zero": conta.get("volume zero", 0), "ora_candela_UTC": ", ".join(ore)}
    return riass, buchi, anomalie


def confronta_chiusure(et_close, altra):
    """et_close, altra: Series data->chiusura. Ultime SEDUTE_TD date in comune."""
    comuni = sorted(set(et_close.index) & set(altra.index))[-SEDUTE_TD:]
    if not comuni:
        return {"giorni": 0}
    sc = [(abs(et_close[d] - altra[d]) / altra[d] * 100, d) for d in comuni if altra[d] > 0]
    mx = max(sc)
    return {"giorni": len(comuni), "medio": sum(s for s, _ in sc) / len(sc),
            "max": mx[0], "data_max": mx[1]}


def esito(r):
    if r.get("errore"):
        return "KO"
    if r["candele"] < 250 or r["buchi"] > 0.05 * max(r["sedute_calendario"], 1):
        return "KO"
    att = (r["buchi"] > 2 or r["fuori_calendario"] > 0 or r["incoerenti_o_salti"] > 0
           or (r.get("scarto_chiusura_ufficiale_pct") or 0) > SCARTO_PCT
           or (r.get("td_scarto_medio_pct") or 0) > SCARTO_PCT)
    return "ATTENZIONE" if att else "OK"


# ---------------------------------------------------------------- output
def salva_excel(riep, buchi, anomalie, doppioni, td, adesso):
    os.makedirs(OUT_DIR, exist_ok=True)
    percorso = os.path.join(OUT_DIR, "Inventario_EU_Asia_%s.xlsx" % adesso.strftime("%Y%m%d_%H%M"))
    note = pd.DataFrame({"Nota": [
        "Inventario v%s del %s UTC - solo dati di mercato eToro, nessun dato del conto." % (
            VERSIONE, adesso.strftime("%d/%m/%Y %H:%M")),
        "Valuta: PRESUNTA dalla borsa (l'API eToro non la fornisce) [DA VERIFICARE].",
        "Bid o mid: non determinabile dall'API [DA VERIFICARE con chiusure ufficiali di borsa].",
        "Buchi: sedute del calendario exchange_calendars senza candela eToro.",
        "Esito KO: meno di 250 candele o buchi > 5%% delle sedute. ATTENZIONE: buchi > 2, "
        "candele fuori calendario, incoerenze o salti > %d%%, scarti di chiusura > %.1f%%." % (
            SALTO_PCT, SCARTO_PCT),
        "Candele piatte e volume zero sono solo informativi (non cambiano l'esito).",
        "Twelvedata: chiusure rettificate secondo le impostazioni Twelvedata; eToro forse no.",
    ]})
    with pd.ExcelWriter(percorso, engine="openpyxl") as xw:
        fogli = [("Riepilogo", pd.DataFrame(riep)), ("Buchi", pd.DataFrame(buchi)),
                 ("Anomalie", pd.DataFrame(anomalie)), ("Doppioni", pd.DataFrame(doppioni)),
                 ("Twelvedata", pd.DataFrame(td)), ("Note", note)]
        for nome, df in fogli:
            if df.empty:
                df = pd.DataFrame({"esito": ["nessun elemento"]})
            df.to_excel(xw, sheet_name=nome, index=False)
            ws = xw.sheets[nome]
            ws.freeze_panes = "A2"
            for col in ws.columns:
                larg = max(len(str(c.value)) if c.value is not None else 0 for c in col)
                ws.column_dimensions[col[0].column_letter].width = min(max(10, larg + 2), 90)
    return percorso


def telegram(testo):
    tok = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not tok or not chat:
        log("Telegram non configurato.")
        return
    try:
        r = requests.post("https://api.telegram.org/bot%s/sendMessage" % tok,
                          data={"chat_id": chat, "text": testo}, timeout=30)
        log("Telegram: codice %d" % r.status_code)
    except requests.RequestException as e:
        log("Telegram: errore " + type(e).__name__)


# ---------------------------------------------------------------- main
def main():
    adesso = datetime.now(timezone.utc)
    ids = [p[1] for p in PANIERE]
    anag = etoro_anagrafica(ids + [d[1] for d in DOPPIONI])
    time.sleep(1)
    uff = etoro_chiusure_ufficiali(ids)
    riep, tutti_buchi, tutte_anom, td_righe, serie = [], [], [], [], {}

    for simbolo, iid, gruppo, mic, td_sym in PANIERE:
        time.sleep(0.6)  # quota eToro 120/minuto condivisa
        a = anag.get(iid, {})
        r = {"gruppo": gruppo, "simbolo": simbolo, "instrumentId": iid, "borsa": mic,
             "valuta_presunta": VALUTA.get(mic, "?"), "nome_eToro": a.get("nome", ""),
             "simbolo_eToro": a.get("simbolo", ""), "fonte_prezzo_eToro": a.get("fonte_prezzo", "")}
        df, msg = etoro_candele(iid)
        log("%-8s %6d  eToro: %s" % (simbolo, iid, msg))
        if df is None:
            r["errore"] = msg
            r["esito"] = "KO"
            riep.append(r)
            continue
        df, tolta = scarta_seduta_in_corso(df, mic, adesso)
        serie[iid] = df["close"]
        riass, buchi, anom = analizza(df, mic)
        r.update(riass)
        r["candela_oggi_scartata"] = "si" if tolta else "no"
        u = uff.get(iid)
        if u and u.get("prezzo") and u["data"] in df.index and u["prezzo"] > 0:
            r["chiusura_ufficiale_data"] = u["data"]
            r["scarto_chiusura_ufficiale_pct"] = round(
                abs(df.loc[u["data"], "close"] - u["prezzo"]) / u["prezzo"] * 100, 3)
        else:
            r["chiusura_ufficiale_data"] = "non confrontabile"
        if td_sym:
            time.sleep(9)  # Twelvedata piano free: max 8 richieste al minuto
            tds, esito_td = twelvedata(td_sym, mic)
            log("           Twelvedata %s/%s: %s" % (td_sym, mic, esito_td))
            riga_td = {"simbolo": simbolo, "twelvedata": "%s (%s)" % (td_sym, mic),
                       "esito": esito_td}
            if tds is not None:
                cf = confronta_chiusure(df["close"], tds)
                riga_td.update({"giorni_confrontati": cf["giorni"],
                                "scarto_medio_pct": round(cf.get("medio", 0), 3),
                                "scarto_max_pct": round(cf.get("max", 0), 3),
                                "data_scarto_max": cf.get("data_max", "")})
                if cf["giorni"]:
                    r["td_scarto_medio_pct"] = round(cf["medio"], 3)
            td_righe.append(riga_td)
        r["esito"] = esito(r)
        riep.append(r)
        tutti_buchi += [dict(simbolo=simbolo, borsa=mic, **b) for b in buchi]
        tutte_anom += [dict(simbolo=simbolo, **a) for a in anom]

    doppioni = []
    for simbolo, alto, basso in DOPPIONI:
        time.sleep(0.6)
        df, msg = etoro_candele(alto)
        riga = {"simbolo": simbolo, "id_alto": alto, "id_basso": basso,
                "anagrafica_id_alto": "trovata" if alto in anag else "assente",
                "candele_id_alto": msg if df is None else len(df)}
        if df is not None and basso in serie:
            cf = confronta_chiusure(df["close"], serie[basso])
            riga.update({"giorni_in_comune": cf["giorni"],
                         "scarto_medio_pct": round(cf.get("medio", 0), 3),
                         "scarto_max_pct": round(cf.get("max", 0), 3),
                         "prima_data_id_alto": df.index[0]})
        doppioni.append(riga)

    percorso = salva_excel(riep, tutti_buchi, tutte_anom, doppioni, td_righe, adesso)
    log("Excel: " + percorso)
    n = {k: sum(1 for r in riep if r["esito"] == k) for k in ("OK", "ATTENZIONE", "KO")}
    td_ok = sum(1 for t in td_righe if t["esito"] == "disponibile")
    testo = ["Inventario dati eToro Europa/Asia v%s" % VERSIONE,
             "%d titoli: OK %d · ATTENZIONE %d · KO %d" % (len(riep), n["OK"], n["ATTENZIONE"], n["KO"]),
             "Twelvedata (piano free): %d su %d titoli europei disponibili" % (td_ok, len(td_righe))]
    for r in riep:
        if r["esito"] != "OK":
            testo.append("- %s: %s (%s)" % (r["simbolo"], r["esito"], r.get("errore") or
                         "buchi %s, fuori cal. %s, incoer./salti %s" % (
                             r.get("buchi"), r.get("fuori_calendario"), r.get("incoerenti_o_salti"))))
    testo.append("Dettagli nell'Excel (artifact del run). Solo dati di mercato.")
    testo = "\n".join(testo)
    log("\n" + testo)
    telegram(testo)
    return 0 if any(r["esito"] != "KO" for r in riep) else 1


# ---------------------------------------------------------------- selftest
def selftest():
    assert len(PANIERE) == 38 and len({p[1] for p in PANIERE}) == 38
    assert sum(1 for p in PANIERE if p[2] == "Riserva EU") == 8
    for mic in {p[3] for p in PANIERE}:
        calendario(mic)
    # 5 sedute XETR dal 07/12 all'11/12/2026; manca il 09/12, in piu' sabato 12/12
    righe = []
    for d, o, h, l, c, v in [("2026-12-07", 100, 102, 99, 101, 10), ("2026-12-08", 101, 103, 100, 102, 10),
                             ("2026-12-10", 102, 101, 103, 102, 0), ("2026-12-11", 102, 104, 101, 130, 10),
                             ("2026-12-12", 130, 130, 130, 130, 10)]:
        righe.append({"data": d, "ora": "00:00", "open": o, "high": h, "low": l, "close": c, "volume": v})
    df = pd.DataFrame(righe).set_index("data")
    r, buchi, anom = analizza(df, "XETR")
    tipi = {a["tipo"] for a in anom}
    assert r["buchi"] == 1 and buchi[0]["data"] == "2026-12-09", buchi
    assert r["fuori_calendario"] == 1 and any(b["tipo"] == "candela in weekend" for b in buchi)
    assert "massimo < minimo" in tipi and "volume zero" in tipi and "candela piatta" in tipi
    assert "apertura/chiusura fuori range" in tipi and any(t.startswith("salto") for t in tipi)
    # seduta in corso: 17/12/2026 alle 12:00 UTC Xetra e' aperta, alle 17:00 UTC e' chiusa
    df2 = pd.DataFrame([{"data": "2026-12-16", "ora": "00:00", "open": 1, "high": 1, "low": 1,
                         "close": 1, "volume": 1},
                        {"data": "2026-12-17", "ora": "00:00", "open": 1, "high": 1, "low": 1,
                         "close": 1, "volume": 1}]).set_index("data")
    _, tolta = scarta_seduta_in_corso(df2, "XETR", datetime(2026, 12, 17, 12, tzinfo=timezone.utc))
    assert tolta
    _, tolta = scarta_seduta_in_corso(df2, "XETR", datetime(2026, 12, 17, 17, tzinfo=timezone.utc))
    assert not tolta
    cf = confronta_chiusure(pd.Series({"a": 101.0, "b": 100.0}), pd.Series({"a": 100.0, "b": 100.0, "c": 5.0}))
    assert cf["giorni"] == 2 and abs(cf["medio"] - 0.5) < 1e-9 and cf["data_max"] == "a"
    assert esito({"candele": 1000, "sedute_calendario": 1000, "buchi": 0, "fuori_calendario": 0,
                  "incoerenti_o_salti": 0}) == "OK"
    assert esito({"candele": 1000, "sedute_calendario": 1000, "buchi": 3, "fuori_calendario": 0,
                  "incoerenti_o_salti": 0}) == "ATTENZIONE"
    assert esito({"candele": 100, "sedute_calendario": 100, "buchi": 0, "fuori_calendario": 0,
                  "incoerenti_o_salti": 0}) == "KO"
    log("selftest OK")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "selftest":
        selftest()
        sys.exit(0)
    sys.exit(main())
