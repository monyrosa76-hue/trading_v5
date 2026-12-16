"""etoro_dati.py - v0.1 - VERIFICA INCROCIATA prezzi giornalieri Twelvedata <-> eToro.

Solo lettura, solo dati di mercato (pubblici). Nessun dato del conto, nessun ordine.
Per ogni strumento di prova confronta, giorno per giorno, apertura/massimo/minimo/chiusura
di Twelvedata con le candele giornaliere eToro, sia del codice normale sia del codice .RTH
(presi da tabella_simboli.csv). Risultato: scarto medio e massimo in %, su Telegram e nel log.

Segreti letti dall'ambiente: ETORO_API_KEY, ETORO_USER_KEY, TWELVEDATA_API_KEY,
TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID.
Uso: python etoro_dati.py            -> verifica
     python etoro_dati.py selftest   -> controllo della logica su dati finti (nessuna rete)
"""
import csv
import os
import sys
import time
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

VERSIONE = "0.1"
ETORO = "https://public-api.etoro.com"
TWELVE = "https://api.twelvedata.com/time_series"
SEDUTE = 60
CAMPI = ("open", "high", "low", "close")
NOMI = {"open": "Apert.", "high": "Max", "low": "Min", "close": "Chius."}

# ticker dei segnali -> borsa usata da segnali_rsi2.py (None = titolo quotato negli USA)
PROVA = {"AAPL": "NASDAQ", "HD": None, "BRK.B": "NYSE", "CVX": None, "SPY": None}


def log(m):
    print(m, flush=True)


def leggi_tabella(percorso="tabella_simboli.csv"):
    with open(percorso, encoding="utf-8") as f:
        return {r["ticker_segnali"]: r for r in csv.DictReader(f)}


# ---------------------------------------------------------------- dati
def twelvedata(simbolo, borsa):
    """Ritorna (dict data->{open,high,low,close}, messaggio)."""
    p = {"symbol": simbolo, "interval": "1day", "outputsize": SEDUTE + 10,
         "apikey": os.environ.get("TWELVEDATA_API_KEY", "").strip(),
         "order": "ASC", "timezone": "America/New_York", "format": "JSON"}
    if borsa:
        p["exchange"] = borsa
    else:
        p["country"] = "United States"
    for tentativo in range(2):
        try:
            j = requests.get(TWELVE, params=p, timeout=30).json()
        except Exception as e:
            return None, "rete: " + type(e).__name__
        if j.get("status") == "error" or "values" not in j:
            if j.get("code") == 429 and tentativo == 0:
                log("    Twelvedata: limite al minuto, attendo 65 s")
                time.sleep(65)
                continue
            return None, "errore %s" % j.get("code", "?")
        out = {}
        for v in j["values"]:
            try:
                out[v["datetime"][:10]] = {c: float(v[c]) for c in CAMPI}
            except (KeyError, ValueError):
                pass
        return out, "OK"
    return None, "limite API"


def etoro(instrument_id):
    """Candele giornaliere eToro. Ritorna (dict data->{...}, messaggio)."""
    api = os.environ.get("ETORO_API_KEY", "").strip()
    user = os.environ.get("ETORO_USER_KEY", "").strip()
    if not api or not user:
        return None, "chiavi eToro mancanti"
    path = "/api/v1/market-data/instruments/%s/history/candles/asc/OneDay/%d" % (
        instrument_id, SEDUTE + 10)
    h = {"x-api-key": api, "x-user-key": user, "x-request-id": str(uuid.uuid4())}
    try:
        r = requests.get(ETORO + path, headers=h, timeout=30)
    except requests.RequestException as e:
        return None, "rete: " + type(e).__name__
    if r.status_code != 200:
        return None, "codice %d" % r.status_code  # il corpo non viene stampato
    try:
        blocchi = r.json()["candles"]
        lista = blocchi[0]["candles"] if blocchi else []
    except (ValueError, KeyError, IndexError):
        return None, "formato inatteso"
    out = {}
    for c in lista:
        try:
            out[c["fromDate"][:10]] = {k: float(c[k]) for k in CAMPI}
        except (KeyError, TypeError, ValueError):
            pass
    return out, "OK"


# ---------------------------------------------------------------- confronto
def confronta(td, et, oggi):
    """Confronta due serie data->{campi}. Esclude oggi (candela non definitiva).
    Ritorna dict con giorni in comune, mancanti e, per campo, scarto medio/massimo in %
    e la data dello scarto massimo."""
    td = {d: v for d, v in td.items() if d < oggi}
    et = {d: v for d, v in et.items() if d < oggi}
    comuni = sorted(set(td) & set(et))[-SEDUTE:]
    if comuni:
        primo = comuni[0]
        solo_td = [d for d in td if d >= primo and d not in et]
        solo_et = [d for d in et if d >= primo and d not in td]
    else:
        solo_td, solo_et = list(td), list(et)
    ris = {"giorni": len(comuni), "solo_twelvedata": sorted(solo_td),
           "solo_etoro": sorted(solo_et), "campi": {}}
    for c in CAMPI:
        scarti = [(abs(et[d][c] - td[d][c]) / td[d][c] * 100, d) for d in comuni if td[d][c] > 0]
        if scarti:
            mx = max(scarti)
            ris["campi"][c] = {"medio": sum(s for s, _ in scarti) / len(scarti),
                               "max": mx[0], "data_max": mx[1]}
    return ris


def riga(etichetta, ris):
    if not ris["campi"]:
        return "%s: nessun giorno in comune" % etichetta
    parti = ["%s %.2f/%.2f" % (NOMI[c], ris["campi"][c]["medio"], ris["campi"][c]["max"])
             for c in CAMPI]
    extra = ""
    if ris["solo_twelvedata"] or ris["solo_etoro"]:
        extra = " | mancano: %d su eToro, %d su Twelvedata" % (
            len(ris["solo_twelvedata"]), len(ris["solo_etoro"]))
    return "%s (%d gg): %s%s" % (etichetta, ris["giorni"], " · ".join(parti), extra)


# ---------------------------------------------------------------- telegram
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
    tab = leggi_tabella()
    oggi = datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
    righe, errori = [], []
    for k, (ticker, borsa) in enumerate(PROVA.items()):
        r = tab.get(ticker)
        if not r:
            errori.append("%s: assente in tabella_simboli.csv" % ticker)
            continue
        if k:
            time.sleep(9)  # Twelvedata piano free: max 8 richieste al minuto
        td, msg = twelvedata(ticker, borsa)
        log("%s Twelvedata: %s" % (ticker, msg))
        if td is None:
            errori.append("%s Twelvedata: %s" % (ticker, msg))
            continue
        versioni = [(r["simbolo_etoro"], r["instrument_id"])]
        if r["instrument_id_rth"]:
            versioni.append((r["simbolo_rth"], r["instrument_id_rth"]))
        for simbolo, iid in versioni:
            et, msg = etoro(iid)
            log("  %s (%s) eToro: %s" % (simbolo, iid, msg))
            if et is None:
                errori.append("%s eToro: %s" % (simbolo, msg))
                continue
            ris = confronta(td, et, oggi)
            righe.append(riga(simbolo, ris))
            for c in CAMPI:
                if c in ris["campi"]:
                    log("    %-6s medio %.3f%%  max %.3f%% (il %s)" % (
                        NOMI[c], ris["campi"][c]["medio"], ris["campi"][c]["max"],
                        ris["campi"][c]["data_max"]))
            if ris["solo_twelvedata"] or ris["solo_etoro"]:
                log("    date solo Twelvedata: %s" % ris["solo_twelvedata"])
                log("    date solo eToro: %s" % ris["solo_etoro"])
    testo = ("Verifica dati Twelvedata vs eToro v%s (ultime %d sedute chiuse)\n"
             "Scarto %% medio/massimo per Apertura, Massimo, Minimo, Chiusura:\n\n" % (VERSIONE, SEDUTE)
             + "\n".join(righe))
    if errori:
        testo += "\n\nProblemi:\n" + "\n".join(errori)
    testo += "\n\n(Solo dati di mercato, nessun dato del conto.)"
    log("\n" + testo)
    telegram(testo)
    return 0 if righe else 1


def selftest():
    td = {"2026-12-10": {"open": 100, "high": 110, "low": 90, "close": 105},
          "2026-12-11": {"open": 100, "high": 110, "low": 90, "close": 100},
          "2026-12-12": {"open": 100, "high": 110, "low": 90, "close": 100},
          "2026-12-16": {"open": 1, "high": 1, "low": 1, "close": 1}}
    et = {"2026-12-10": {"open": 101, "high": 110, "low": 90, "close": 105},
          "2026-12-11": {"open": 100, "high": 110, "low": 90, "close": 102},
          "2026-12-15": {"open": 100, "high": 110, "low": 90, "close": 100},
          "2026-12-16": {"open": 9, "high": 9, "low": 9, "close": 9}}
    r = confronta(td, et, "2026-12-16")
    assert r["giorni"] == 2, r
    assert r["solo_twelvedata"] == ["2026-12-12"] and r["solo_etoro"] == ["2026-12-15"], r
    assert abs(r["campi"]["open"]["medio"] - 0.5) < 1e-9
    assert abs(r["campi"]["close"]["max"] - 2.0) < 1e-9 and r["campi"]["close"]["data_max"] == "2026-12-11"
    assert r["campi"]["high"]["max"] == 0
    tab = leggi_tabella()
    assert len(tab) == 46 and all(t in tab for t in PROVA)
    assert tab["CVX"]["instrument_id"] == "1014" and tab["HD"]["instrument_id_rth"] == "8772"
    log("selftest OK")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "selftest":
        selftest()
        sys.exit(0)
    sys.exit(main())
