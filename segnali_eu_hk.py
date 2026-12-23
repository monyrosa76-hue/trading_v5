#!/usr/bin/env python3
"""segnali_eu_hk.py - v1.1 - Segnali RSI(2) giornalieri per EUROPA e HONG KONG (conto DEMO eToro).

v1.1 (23/12/2026): titoli letti da tabella_simboli_eu_hk.csv (condivisa con segnali_rsi2.py v1.6, che conta
le posizioni EU/HK nel tetto); data di inizio per titolo (colonna inizio_demo) al posto di INIZIO_EU_HK.
Importo di ogni posizione nel messaggio, con avviso se si scosta di oltre il 10% dall'importo fisso.

Approvato da Mony il 19/12/2026 (proposta del 17/12):
  - script separato: le regole sono quelle di segnali_rsi2.py, caricato dal file con importlib
    (funziona con python -I). segnali_rsi2.py (USA, in produzione) non viene modificato.
  - universo: 21 titoli europei (14 + 7 riserve) e 5 di Hong Kong; RACE.MI escluso (nessun backtest).
  - dati: candele giornaliere eToro (unica fonte gratuita); sedute sul calendario della borsa locale.
  - candela mancante in una delle ultime 5 sedute del titolo -> SALTA (RSI(2) calcolato su dati incompleti).
  - candela di oggi mancante: nessun invio, si riprova al tentativo successivo; all'ultimo tentativo
    si invia comunque, con i titoli senza candela segnati SALTA.
  - posizioni RSI(2) EU/HK riconosciute nel conto se aperte da 'inizio_demo' (tabella_simboli_eu_hk.csv);
    il tetto del 75% conta le posizioni RSI(2) di TUTTI i mercati (USA da tabella_simboli.csv).
  - un invio per mercato e per giornata (STATO_FILE separato per mercato).

REGOLE: quelle di segnali_rsi2.py (SMA200, RSI(2) < 10, SL/TP = 2 x ATR(20), 10 sedute, importo fisso,
tetto 75%). Entrata all'apertura locale del giorno dopo.

Variabili d'ambiente: MERCATO (eu|hk), ETORO_API_KEY, ETORO_USER_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID,
IMPORTO_FISSO, TETTO_PCT, STATO_FILE, OUT_DIR, EVENTO, ULTIMO_TENTATIVO (true/false).
Dati del conto SOLO su Telegram: mai nel log ne' nel report Excel (il repository e' pubblico).

Uso: python -I segnali_eu_hk.py            -> segnali del mercato in MERCATO
     python -I segnali_eu_hk.py selftest   -> controlli su dati finti (nessuna rete)

ATTENZIONE: strategia NON validata. Solo conto demo, nessun ordine automatico.
"""
import importlib.util
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import pandas as pd
import requests

VERSIONE = "1.1"
CARTELLA = os.path.dirname(os.path.abspath(__file__))


def _carica_regole():
    """Carica segnali_rsi2.py dal file (funziona anche con python -I)."""
    spec = importlib.util.spec_from_file_location("segnali_rsi2", os.path.join(CARTELLA, "segnali_rsi2.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


R2 = _carica_regole()
ROMA = ZoneInfo("Europe/Rome")
ETORO = "https://public-api.etoro.com"
CANDELE = 1000                 # come il backtest del 17/12
PAUSA = 0.5                    # secondi tra le chiamate eToro
ULTIME_SEDUTE = 5              # finestra del controllo dati incompleti (decisione 19/12)
IMPORTO_FISSO = R2.IMPORTO_FISSO
TETTO_PCT = R2.TETTO_PCT
MAX_SEDUTE = R2.MAX_SEDUTE
OUT_DIR = os.environ.get("OUT_DIR", "") or "OUTPUT"
VALUTE = {"XETR": "EUR", "XPAR": "EUR", "XAMS": "EUR", "XMAD": "EUR", "XMIL": "EUR",
          "XSWX": "CHF", "XHKG": "HKD"}
SIMBOLO_VALUTA = {"EUR": "€", "CHF": "CHF", "HKD": "HK$"}

# Titoli da tabella_simboli_eu_hk.csv (condivisa con segnali_rsi2.py): mercato -> [(simbolo, id, gruppo, MIC)]
TABELLA = R2.leggi_tabella_eu_hk()
TITOLI = {"eu": [], "hk": []}
for _r in TABELLA:
    TITOLI.setdefault(_r["mercato"], []).append((_r["simbolo"], _r["instrument_id"], _r["gruppo"], _r["borsa"]))
INIZIO = {_r["instrument_id"]: pd.Timestamp(_r["inizio_demo"]) for _r in TABELLA}
for _r in TABELLA:
    if _r["borsa"] not in VALUTE or _r["mercato"] not in ("eu", "hk"):
        raise SystemExit(f"tabella_simboli_eu_hk.csv: borsa o mercato non previsti per {_r['simbolo']}")
NOME_MERCATO = {"eu": "EUROPA", "hk": "HONG KONG"}
NOTA_ENTRATA = {
    "eu": "",
    "hk": "Hong Kong apre di notte: ordine da inserire la sera a mercato chiuso, eseguito all'apertura "
          "[DA VERIFICARE in demo al primo segnale]. Se eToro non lo accetta: avvisare, NON comprare al mattino.",
}
BACKTEST_RIGA = ("Backtest EU+HK (ingressi 08/2023-12/2026, 572 trade, costi 0,20%): media +0,13 R "
                 "(Europa +0,16 · riserve +0,11 · Hong Kong +0,08). Vantaggio sui casuali NON dimostrato (t 0,65); "
                 "fino a 13 perdite di fila.")
PREZZI_RIGA = ("Prezzi da candele eToro: possono differire dalla chiusura ufficiale (asta) fino a ~3% "
               "nelle giornate agitate.")

_CAL = {}


def log(m):
    print(m, flush=True)


def cal(mic):
    if mic not in _CAL:
        _CAL[mic] = xcals.get_calendar(mic, start="2022-01-01")
    return _CAL[mic]


def fmt(x, d=2):
    return R2.fmt(x, d)


# ---------------------------------------------------------------- calendario
def ultima_seduta_chiusa(mic, adesso):
    """Ultima seduta della borsa gia' chiusa al momento 'adesso' (datetime con fuso)."""
    c = cal(mic)
    d = pd.Timestamp(adesso.astimezone(c.tz).date())
    if c.is_session(d):
        return d if pd.Timestamp(adesso) >= c.session_close(d) else c.previous_session(d)
    return c.date_to_session(d, direction="previous")


def apertura_dopo(mic, seduta):
    """Apertura (UTC) della seduta successiva a 'seduta'."""
    c = cal(mic)
    return c.session_open(c.next_session(seduta))


def chiusura_dopo(mic, seduta):
    c = cal(mic)
    return c.session_close(c.next_session(seduta))


def togli_seduta_in_corso(df, mic, adesso):
    """La candela di oggi compare gia' a borsa aperta: se la seduta non e' chiusa si toglie."""
    if df is None or df.empty:
        return df
    return df[df.time <= ultima_seduta_chiusa(mic, adesso)].reset_index(drop=True)


def mancanti_recenti(df, mic, seduta, n=ULTIME_SEDUTE):
    """Sedute (tra le ultime n fino a 'seduta' compresa) senza candela eToro."""
    sedute = cal(mic).sessions_window(seduta, -n)
    presenti = set(df.time) if df is not None else set()
    return [s for s in sedute if s not in presenti]


def data_locale(pos, mic):
    """Giorno (ora della borsa) in cui la posizione e' stata aperta."""
    try:
        t = pd.Timestamp(str(pos.get("openDateTime") or ""))
        t = t.tz_localize("UTC") if t.tzinfo is None else t
        return pd.Timestamp(t.tz_convert(cal(mic).tz).date())
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------- dati eToro
def etoro_candele(iid):
    api = os.environ.get("ETORO_API_KEY", "").strip()
    user = os.environ.get("ETORO_USER_KEY", "").strip()
    if not api or not user:
        return None, "chiavi eToro mancanti"
    path = "/api/v1/market-data/instruments/%d/history/candles/desc/OneDay/%d" % (iid, CANDELE)
    for tentativo in range(3):
        h = {"x-api-key": api, "x-user-key": user, "x-request-id": str(uuid.uuid4())}
        try:
            r = requests.get(ETORO + path, headers=h, timeout=60)
        except requests.RequestException as e:
            if tentativo < 2:
                time.sleep(5)
                continue
            return None, "rete: " + type(e).__name__
        if r.status_code == 429 and tentativo < 2:
            time.sleep(int(r.headers.get("Retry-After", "60") or 60) + 1)
            continue
        if r.status_code != 200:
            return None, "codice %d" % r.status_code
        try:
            blocchi = r.json()["candles"]
            lista = blocchi[0]["candles"] if blocchi else []
        except (ValueError, KeyError, IndexError, TypeError):
            return None, "formato inatteso"
        df = pd.DataFrame([{"time": c.get("fromDate", "")[:10], "open": c.get("open"), "high": c.get("high"),
                            "low": c.get("low"), "close": c.get("close")} for c in lista])
        if df.empty:
            return None, "nessuna candela"
        df["time"] = pd.to_datetime(df["time"])
        for c in ("open", "high", "low", "close"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
        df = df.dropna().sort_values("time", kind="stable").drop_duplicates("time", keep="last")
        bad = (df.high < df.low) | (df.close <= 0) | (df.open > df.high) | (df.open < df.low) \
            | (df.close > df.high) | (df.close < df.low)
        return df[~bad].reset_index(drop=True), "OK" + (" (%d incoerenti scartate)" % bad.sum() if bad.any() else "")
    return None, "limite API"


# ---------------------------------------------------------------- analisi (pura, testabile)
def analizza(mercato, candele, adesso):
    """candele: {simbolo: df grezzo o None}. Ritorna dict con 'titoli' (stato di ogni titolo),
    'seduta' (ultima seduta chiusa del mercato), 'manca_oggi' (titoli senza la candela di oggi)."""
    titoli = []
    for sym, iid, gruppo, mic in TITOLI[mercato]:
        raw = candele.get(sym)
        attesa = ultima_seduta_chiusa(mic, adesso)
        df = togli_seduta_in_corso(raw, mic, adesso) if raw is not None else None
        t = {"simbolo": sym, "iid": iid, "gruppo": gruppo, "mic": mic, "valuta": VALUTE[mic],
             "seduta": attesa, "candele": 0 if df is None else len(df), "df": None,
             "manca_oggi": True, "mancanti": [], "usabile": False}
        if df is not None and len(df):
            t["manca_oggi"] = df.time.iloc[-1] != attesa
            t["mancanti"] = mancanti_recenti(df, mic, attesa)
            if len(df) >= R2.SMA_LEN + 30:
                t["df"] = R2.indicatori(df)
                t["usabile"] = True
        titoli.append(t)
    seduta = max(t["seduta"] for t in titoli)
    manca = [t["simbolo"] for t in titoli if t["seduta"] == seduta and t["manca_oggi"] and t["candele"]]
    errori = [t["simbolo"] for t in titoli if not t["candele"]]
    return {"titoli": titoli, "seduta": seduta, "manca_oggi": manca, "errori": errori}


def segnali_di(analisi):
    """Segnali alla seduta di oggi (per titolo), dal RSI(2) piu' basso. Segna i dati incompleti."""
    out = []
    for t in analisi["titoli"]:
        df = t["df"]
        if df is None or t["manca_oggi"] or t["seduta"] != analisi["seduta"]:
            continue
        last = df.iloc[-1]
        if not bool(last.segnale):
            continue
        out.append({"simbolo": t["simbolo"], "iid": t["iid"], "gruppo": t["gruppo"], "mic": t["mic"],
                    "valuta": t["valuta"], "rsi": float(last.rsi2), "close": float(last.close),
                    "dist": R2.K_ATR * float(last.atr20), "data": last.time,
                    "incompleti": list(t["mancanti"])})
    return sorted(out, key=lambda s: s["rsi"])


def ids_usa():
    """instrumentId delle posizioni RSI(2) USA (tabella_simboli.csv, codici normali e .RTH)."""
    ids = set()
    for riga in R2.leggi_tabella().values():
        ids |= R2.id_per_ticker(riga)
    return ids


def piano(mercato, analisi, segnali, conto, id_usa):
    """Decisione per ogni segnale (APRI/SALTA) e azioni per le posizioni aperte del mercato.
    Il tetto conta le posizioni RSI(2) di tutti i mercati. Contiene dati del conto: solo per Telegram."""
    inizio_usa = pd.Timestamp(R2.INIZIO_DEMO).date()
    tutti = {iid: (m, sym, mic) for m, lst in TITOLI.items() for sym, iid, _, mic in lst}
    per_sym = {t["simbolo"]: t for t in analisi["titoli"]}
    mie, espo = [], 0.0
    for p in conto["positions"]:
        iid = int(p.get("instrumentID") or 0)
        base = bool(p.get("isBuy")) and int(p.get("leverage") or 1) == 1 and int(p.get("mirrorID") or 0) == 0
        importo = float(p.get("amount") or 0)
        if not base:
            continue
        if iid in tutti:
            m, sym, mic = tutti[iid]
            d = data_locale(p, mic)
            if d is None or d < INIZIO[iid]:
                continue
            espo += importo
            if m != mercato:
                continue
            t = per_sym.get(sym)
            sed = None
            if t is not None and t["df"] is not None:
                n = int((t["df"].time >= d).sum())
                sed = n if n > 0 else None
            entrata, sl = float(p.get("openRate") or 0), float(p.get("stopLossRate") or 0)
            c = float(t["df"].close.iloc[-1]) if t is not None and t["df"] is not None else None
            R = (c - entrata) / (entrata - sl) if (c is not None and entrata > sl > 0) else None
            avvisi = []
            if p.get("isNoStopLoss") or sl <= 0:
                avvisi.append("SL NON impostato")
            if p.get("isNoTakeProfit") or float(p.get("takeProfitRate") or 0) <= 0:
                avvisi.append("TP NON impostato")
            if sed is None:
                azione = "sedute non calcolabili (dati mancanti): controllare a mano"
            elif sed >= MAX_SEDUTE:
                azione = f"CHIUDERE all'apertura: {MAX_SEDUTE}a seduta già passata"
            elif sed == MAX_SEDUTE - 1:
                ch = chiusura_dopo(mic, t["seduta"]).tz_convert(ROMA)
                azione = f"CHIUDERE domani prima della chiusura ({ch:%H:%M} ora italiana, {MAX_SEDUTE}a seduta)"
            else:
                azione = "Mantenere (SL e TP impostati)"
            if R2.avviso_importo(importo):
                avvisi.append(R2.avviso_importo(importo))
            mie.append({"simbolo": sym, "sedute": sed, "R": R, "importo": importo, "azione": azione,
                        "avvisi": avvisi})
        elif iid in id_usa:
            try:
                d = pd.Timestamp(str(p.get("openDateTime") or ""))
                d = (d.tz_localize("UTC") if d.tzinfo is None else d).tz_convert(R2.NY).date()
            except (ValueError, TypeError):
                d = None
            if d is not None and d >= inizio_usa:
                espo += importo
    investito = sum(float(p.get("amount") or 0) for p in conto["positions"])
    valore = conto["credit"] + investito
    tetto = valore * TETTO_PCT / 100
    espo_prima, liquidita = espo, conto["credit"]
    aperti = {x["simbolo"] for x in mie}
    azioni = []
    for s in segnali:
        a = dict(s)
        a["sltp_usd"] = IMPORTO_FISSO * s["dist"] / s["close"]
        if s["incompleti"]:
            a["azione"], a["motivo"] = "SALTA", "dati incompleti (manca la candela del " + \
                ", ".join(f"{d:%d/%m}" for d in s["incompleti"]) + ")"
        elif s["simbolo"] in aperti:
            a["azione"], a["motivo"] = "SALTA", "posizione RSI(2) già aperta"
        elif espo + IMPORTO_FISSO > tetto:
            a["azione"], a["motivo"] = "SALTA", f"tetto del {TETTO_PCT:g}% del conto raggiunto"
        elif liquidita < IMPORTO_FISSO:
            a["azione"], a["motivo"] = "SALTA", "liquidità insufficiente"
        else:
            a["azione"], a["motivo"] = "APRI", ""
            espo += IMPORTO_FISSO
            liquidita -= IMPORTO_FISSO
            aperti.add(s["simbolo"])
        azioni.append(a)
    return {"azioni": azioni, "mie": mie,
            "riepilogo": {"valore": valore, "liquidita": conto["credit"], "tetto": tetto,
                          "espo_prima": espo_prima, "espo_dopo": espo, "ordini": conto.get("ordini", 0)}}


def testo(mercato, analisi, pn, adesso, conto_ok, motivo_conto="", in_ritardo=False):
    """Messaggio Telegram (privato). Contiene importi del conto: NON va nel log."""
    nm = NOME_MERCATO[mercato]
    usabili = sum(t["usabile"] for t in analisi["titoli"])
    r = [f"Segnali RSI(2) {nm} v{VERSIONE} — chiusura del {analisi['seduta']:%d/%m/%Y}",
         f"Importo fisso {fmt(IMPORTO_FISSO, 0)} $ · tetto RSI(2) {TETTO_PCT:g}% del conto (tutti i mercati)",
         f"Titoli analizzati: {usabili}/{len(analisi['titoli'])}"]
    if analisi["manca_oggi"]:
        r.append("ATTENZIONE: candela di oggi mancante su eToro per " + ", ".join(analisi["manca_oggi"])
                 + ": nessun segnale calcolato per questi titoli.")
    if analisi["errori"]:
        r.append("ATTENZIONE: dati non scaricati da eToro per " + ", ".join(analisi["errori"])
                 + " (vedere il log).")
    r.append("")
    if in_ritardo:
        r += ["ATTENZIONE: messaggio IN RITARDO, l'apertura è già passata. Se il prezzo attuale è lontano "
              "dall'entrata indicata, saltare il segnale.", ""]
    az = pn["azioni"]
    if az:
        ap = apertura_dopo(az[0]["mic"], analisi["seduta"]).tz_convert(ROMA)
        r.append(f"NUOVI SEGNALI ({len(az)}), dal RSI(2) più basso — apertura di {ap:%d/%m} "
                 f"({ap:%H:%M} ora italiana):")
        for k, a in enumerate(az):
            v = SIMBOLO_VALUTA[a["valuta"]]
            b = f"{k + 1}. {a['azione']} {a['simbolo']} RSI {fmt(a['rsi'], 1)}"
            if a["azione"] == "APRI":
                b += (f": {fmt(IMPORTO_FISSO, 0)} $ · entrata ~{fmt(a['close'])} {v} · SL {fmt(a['close'] - a['dist'])} {v}"
                      f" · TP {fmt(a['close'] + a['dist'])} {v} · SL/TP in $ su eToro: ±{fmt(a['sltp_usd'])}")
            else:
                b += f": {a['motivo']}"
            r.append(b)
        r.append("Se il prezzo eseguito è diverso, tenere le stesse distanze di SL e TP in $.")
        if NOTA_ENTRATA[mercato]:
            r.append(NOTA_ENTRATA[mercato])
    else:
        r.append("Nessun nuovo segnale da eseguire.")
    r.append("")
    if not conto_ok:
        r.append(f"CONTO DEMO NON LETTO ({motivo_conto}): istruzioni senza controllo del conto. "
                 "Verificare a mano posizioni già aperte, tetto e liquidità.")
    else:
        rp = pn["riepilogo"]
        perc = fmt(100 * rp["espo_prima"] / rp["valore"], 0) if rp["valore"] else "-"
        r.append("CONTO DEMO (solo lettura, valori stimati senza P/L):")
        r.append(f"Valore ~{fmt(rp['valore'], 0)} $ · liquidità {fmt(rp['liquidita'], 0)} $ · RSI(2) tutti i mercati "
                 f"{fmt(rp['espo_prima'], 0)} $ ({perc}%) → dopo i nuovi {fmt(rp['espo_dopo'], 0)} $ · "
                 f"tetto {TETTO_PCT:g}% = {fmt(rp['tetto'], 0)} $")
        if rp["ordini"]:
            r.append(f"Ordini in attesa: {rp['ordini']} (non conteggiati nel tetto: controllare a mano)")
        r.append(f"Posizioni RSI(2) {nm} aperte: {len(pn['mie'])}")
        for x in sorted(pn["mie"], key=lambda x: -(x["sedute"] or 0)):
            sed = "?" if x["sedute"] is None else f"{x['sedute']}/{MAX_SEDUTE}"
            Rt = "" if x["R"] is None else f" · R {'+' if x['R'] >= 0 else ''}{fmt(x['R'], 2)}"
            av = (" · " + ", ".join(x["avvisi"])) if x["avvisi"] else ""
            r.append(f"- {x['simbolo']}: seduta {sed}{Rt} · {fmt(x['importo'], 0)} $ · {x['azione']}{av}")
    r += ["", PREZZI_RIGA, BACKTEST_RIGA, "Strategia NON validata: solo conto demo."]
    return "\n".join(r)


def fogli_excel(analisi, segnali):
    """Solo dati di mercato e regole: nessun dato del conto (il report e' pubblico)."""
    S = pd.DataFrame([{
        "Simbolo eToro": s["simbolo"], "instrumentId": s["iid"], "Gruppo": s["gruppo"], "Borsa": s["mic"],
        "Valuta": s["valuta"], "Data segnale": f"{s['data']:%d/%m/%Y}", "RSI(2)": round(s["rsi"], 1),
        "Entrata indicativa (chiusura)": round(s["close"], 2), "SL": round(s["close"] - s["dist"], 2),
        "TP": round(s["close"] + s["dist"], 2), "Distanza %": round(100 * s["dist"] / s["close"], 1),
        "SL/TP in $ su eToro (1.000 $)": round(IMPORTO_FISSO * s["dist"] / s["close"], 2),
        "Dati incompleti": ", ".join(f"{d:%d/%m}" for d in s["incompleti"]) or "no",
        "Azione": "vedere il messaggio Telegram (APRI/SALTA dipende dal conto)"} for s in segnali]) \
        if segnali else pd.DataFrame([{"Simbolo eToro": "Nessun segnale"}])
    C = pd.DataFrame([{
        "Simbolo eToro": t["simbolo"], "Gruppo": t["gruppo"], "Borsa": t["mic"], "Candele": t["candele"],
        "Ultima seduta chiusa": f"{t['seduta']:%d/%m/%Y}",
        "Candela di oggi": "MANCANTE" if t["manca_oggi"] else "ok",
        f"Mancanti ultime {ULTIME_SEDUTE} sedute": ", ".join(f"{d:%d/%m}" for d in t["mancanti"]) or "nessuna",
        "Usato": "sì" if t["usabile"] else "NO", "Messaggio": t.get("msg", "")} for t in analisi["titoli"]])
    regole = pd.DataFrame(R2.REGOLE_TESTO, columns=["Voce", "Regola"])
    regole.loc[regole.Voce == "3. Entrata", "Regola"] = "acquisto all'apertura locale del giorno dopo"
    regole.loc[len(regole)] = ["Dati", f"candele eToro; titolo SALTA se manca una delle ultime {ULTIME_SEDUTE} sedute"]
    regole.loc[len(regole)] = ["Versione EU/HK", f"segnali_eu_hk.py v{VERSIONE}"]
    return {"Segnali": S, "Dati caricati": C, "Regole": regole}


# ---------------------------------------------------------------- run
def run(mercato):
    adesso = datetime.now(timezone.utc)
    log(f"SEGNALI RSI(2) {NOME_MERCATO[mercato]} v{VERSIONE} — {adesso.astimezone(ROMA):%d/%m/%Y %H:%M} (Roma)")
    candele, msg = {}, {}
    for k, (sym, iid, _, _) in enumerate(TITOLI[mercato]):
        if k:
            time.sleep(PAUSA)
        candele[sym], msg[sym] = etoro_candele(iid)
    an = analizza(mercato, candele, adesso)
    for t in an["titoli"]:
        t["msg"] = msg[t["simbolo"]]
        log(f"  {t['simbolo']:8s} {t['msg']} · candele {t['candele']} · "
            f"oggi {'MANCANTE' if t['manca_oggi'] else 'ok'} · mancanti recenti {len(t['mancanti'])}")
    if not any(t["usabile"] for t in an["titoli"]):
        raise SystemExit("Nessun titolo utilizzabile: controllare chiavi eToro e log.")
    seduta = an["seduta"]
    stato = os.environ.get("STATO_FILE", "")
    pianificato = os.environ.get("EVENTO") == "schedule"
    if pianificato and stato and os.path.exists(stato):
        with open(stato, encoding="utf-8") as f:
            if f.read().strip() == f"{seduta:%Y-%m-%d}":
                log(f"Segnali della chiusura del {seduta:%d/%m/%Y} già inviati: nessun nuovo invio.")
                return
    mic0 = TITOLI[mercato][0][3]
    prossima_apertura = apertura_dopo(mic0, seduta)
    ultimo = (os.environ.get("ULTIMO_TENTATIVO", "").lower() == "true"
              or pd.Timestamp(adesso) >= prossima_apertura - pd.Timedelta(hours=2))
    if (an["manca_oggi"] or an["errori"]) and pianificato and not ultimo:
        log(f"Candela del {seduta:%d/%m/%Y} mancante per {len(an['manca_oggi'])} titoli, "
            f"dati non scaricati per {len(an['errori'])}: "
            "nessun invio, si riprova al prossimo tentativo.")
        return
    in_ritardo = pd.Timestamp(adesso) >= prossima_apertura

    sg = segnali_di(an)
    conto, motivo = R2.leggi_conto()
    conto_ok = conto is not None
    pn = piano(mercato, an, sg, conto if conto_ok else {"credit": float("inf"), "positions": []}, ids_usa())

    os.makedirs(OUT_DIR, exist_ok=True)
    out = os.path.join(OUT_DIR, f"Segnali_RSI2_{mercato.upper()}_{adesso.astimezone(ROMA):%Y%m%d_%H%M}.xlsx")
    R2.scrivi_excel(out, fogli_excel(an, sg))
    log(f"Report: {out}")
    # log pubblico: nessun importo ne' posizione del conto
    log(f"Seduta {seduta:%d/%m/%Y} · segnali {len(sg)} ({', '.join(s['simbolo'] for s in sg) or 'nessuno'})"
        f" · candela di oggi mancante: {len(an['manca_oggi'])} · non scaricati: {len(an['errori'])} · in ritardo: {'sì' if in_ritardo else 'no'}")
    log("Conto demo: " + ("letto" if conto_ok else f"NON letto ({motivo})"))
    R2.telegram(testo(mercato, an, pn, adesso, conto_ok, motivo, in_ritardo), out)
    if stato:
        os.makedirs(os.path.dirname(stato) or ".", exist_ok=True)
        with open(stato, "w", encoding="utf-8") as f:
            f.write(f"{seduta:%Y-%m-%d}")


# ---------------------------------------------------------------- selftest (nessuna rete)
def selftest():
    ok = True

    def check(nome, cond):
        nonlocal ok
        ok &= bool(cond)
        log(f"{'OK' if cond else 'KO'}  {nome}")

    utc = timezone.utc
    T = pd.Timestamp
    # 0. tabella condivisa: esattamente i 26 titoli approvati il 19/12 (stessi codici eToro)
    attesi = {"eu": [("ASML.NV", 4509), ("SAP.DE", 1202), ("SIE.DE", 1200), ("ALV.DE", 1204), ("DTE.DE", 1207),
                     ("MC.PA", 1253), ("OR.PA", 1256), ("SAN.PA", 1262), ("TTE.PA", 1246), ("AIR.PA", 1234),
                     ("SU.PA", 1265), ("NESN.ZU", 1400), ("IBE.MC", 1330), ("ISP.MI", 1288), ("IFX.DE", 1221),
                     ("BNP.PA", 1238), ("ITX.MC", 1332), ("SAN.MC", 7615), ("ENEL.MI", 1282), ("ENI.MI", 1283),
                     ("UCG.MI", 1307)],
              "hk": [("0700.HK", 2339), ("9988.HK", 2402), ("1299.HK", 2334), ("0941.HK", 2342), ("1810.HK", 1180)]}
    check("tabella EU/HK = 26 titoli approvati (21 EU, 5 HK), stessi codici",
          {m: [(a, b) for a, b, _, _ in TITOLI[m]] for m in ("eu", "hk")} == attesi)
    check("data di inizio 19/12/2026 per tutti", set(INIZIO.values()) == {T("2026-12-19")})
    # 1. calendari (dicembre 2026; 24-25/12 Xetra chiusa)
    check("Xetra 18/12 ore 18:00 Roma -> 18/12",
          ultima_seduta_chiusa("XETR", datetime(2026, 12, 18, 17, 0, tzinfo=utc)) == T("2026-12-18"))
    check("Xetra 18/12 ore 12:00 Roma -> 17/12",
          ultima_seduta_chiusa("XETR", datetime(2026, 12, 18, 11, 0, tzinfo=utc)) == T("2026-12-17"))
    check("Xetra sabato 19/12 -> 18/12",
          ultima_seduta_chiusa("XETR", datetime(2026, 12, 19, 10, 0, tzinfo=utc)) == T("2026-12-18"))
    check("Hong Kong 18/12 ore 09:30 Roma -> 18/12",
          ultima_seduta_chiusa("XHKG", datetime(2026, 12, 18, 8, 30, tzinfo=utc)) == T("2026-12-18"))
    check("Hong Kong 18/12 ore 08:30 Roma -> 17/12",
          ultima_seduta_chiusa("XHKG", datetime(2026, 12, 18, 7, 30, tzinfo=utc)) == T("2026-12-17"))
    check("Xetra apertura dopo il 18/12 = lun 21/12 08:00 UTC",
          apertura_dopo("XETR", T("2026-12-18")) == T("2026-12-21 08:00", tz="UTC"))

    # 2. dati finti: 400 sedute Xetra fino al 18/12 con un calo finale (segnale RSI(2))
    sedute = cal("XETR").sessions_window(T("2026-12-18"), -400)
    n = len(sedute)
    close = [100 + 0.1 * i for i in range(n)]
    close[-3:] = [close[-4] - 1, close[-4] - 2, close[-4] - 3]
    df = pd.DataFrame({"time": sedute, "open": close, "high": [c + 1 for c in close],
                       "low": [c - 1 for c in close], "close": close})
    sera = datetime(2026, 12, 18, 17, 30, tzinfo=utc)
    oggi_in_corso = pd.concat([df, pd.DataFrame({"time": [T("2026-12-21")], "open": [1], "high": [1],
                                                 "low": [1], "close": [1]})], ignore_index=True)
    check("candela della seduta non chiusa tolta",
          len(togli_seduta_in_corso(oggi_in_corso, "XETR", datetime(2026, 12, 21, 10, 0, tzinfo=utc))) == n)
    gap = df.drop(index=n - 3).reset_index(drop=True)            # manca il 16/12
    check("mancanti ultime 5 sedute = 16/12", mancanti_recenti(gap, "XETR", T("2026-12-18")) == [T("2026-12-16")])
    vecchio = df.drop(index=n - 30).reset_index(drop=True)
    check("mancanza vecchia ignorata", mancanti_recenti(vecchio, "XETR", T("2026-12-18")) == [])

    candele = {sym: None for sym, *_ in TITOLI["eu"]}
    candele["SAP.DE"], candele["SIE.DE"], candele["ALV.DE"] = df, gap, df.iloc[:-1]
    an = analizza("eu", candele, sera)
    sg = segnali_di(an)
    check("seduta del mercato = 18/12", an["seduta"] == T("2026-12-18"))
    check("ALV.DE senza candela di oggi segnalato", an["manca_oggi"] == ["ALV.DE"])
    check("titoli senza dati tra gli errori, non tra le candele mancanti", "ASML.NV" in an["errori"])
    check("segnali: SAP.DE e SIE.DE (ALV.DE escluso)", sorted(s["simbolo"] for s in sg) == ["SAP.DE", "SIE.DE"])

    # 3. conto: USA (conta nel tetto), SAP gia' aperta, posizione EU vecchia (esclusa), altra posizione
    conto = {"credit": 5000.0, "ordini": 1, "positions": [
        {"instrumentID": 1001, "isBuy": True, "leverage": 1, "mirrorID": 0, "amount": 1000,
         "openDateTime": "2026-12-15T15:00:00Z"},                                      # AAPL, USA
        {"instrumentID": 1202, "isBuy": True, "leverage": 1, "mirrorID": 0, "amount": 1000,
         "openDateTime": "2026-12-21T08:05:00Z", "openRate": 100, "stopLossRate": 95,
         "takeProfitRate": 105},                                                         # SAP dal 21/12
        {"instrumentID": 1200, "isBuy": True, "leverage": 1, "mirrorID": 0, "amount": 1000,
         "openDateTime": "2026-12-01T08:05:00Z"},                                      # SIE prima dell'inizio
        {"instrumentID": 99999, "isBuy": True, "leverage": 1, "mirrorID": 0, "amount": 500,
         "openDateTime": "2026-12-15T15:00:00Z"},                                      # altra
    ]}
    sera2 = datetime(2027, 1, 6, 17, 30, tzinfo=utc)
    sedute2 = cal("XETR").sessions_window(T("2027-01-06"), -400)
    df2 = df.copy(); df2["time"] = sedute2
    c2 = {sym: None for sym, *_ in TITOLI["eu"]}
    c2["SAP.DE"], c2["DTE.DE"] = df2, df2
    an2 = analizza("eu", c2, sera2)
    sg2 = segnali_di(an2)
    pn = piano("eu", an2, sg2, conto, {1001, 8754})
    rp = pn["riepilogo"]
    check("tetto: valore 8.500, RSI(2) tutti i mercati 2.000 (AAPL + SAP)",
          abs(rp["valore"] - 8500) < 1e-9 and abs(rp["espo_prima"] - 2000) < 1e-9)
    acts = {a["simbolo"]: a["azione"] + " " + a["motivo"] for a in pn["azioni"]}
    check("SAP.DE SALTA (già aperta), DTE.DE APRI",
          acts.get("SAP.DE", "").startswith("SALTA posizione") and acts.get("DTE.DE", "").startswith("APRI"))
    sap = [x for x in pn["mie"] if x["simbolo"] == "SAP.DE"]
    check("SAP.DE: 9a seduta (21/12 -> 06/01, festività escluse) -> CHIUDERE domani",
          len(sap) == 1 and sap[0]["sedute"] == 9 and sap[0]["azione"].startswith("CHIUDERE domani"))
    conto_pieno = dict(conto, credit=0.0)
    pn2 = piano("eu", an2, sg2, conto_pieno, {1001, 8754})
    check("DTE.DE SALTA per tetto con conto quasi pieno",
          any(a["simbolo"] == "DTE.DE" and "tetto" in a["motivo"] for a in pn2["azioni"]))
    gap_sig = dict(sg2[0], incompleti=[T("2026-12-30")])
    pn3 = piano("eu", an2, [gap_sig], {"credit": 1e6, "positions": []}, set())
    check("dati incompleti -> SALTA", pn3["azioni"][0]["motivo"].startswith("dati incompleti"))

    # 4. messaggio e report
    tx = testo("eu", an2, pn, sera2, True)
    check("messaggio: APRI DTE.DE, € , apertura 07/01 09:00, ordini in attesa, posizioni EU",
          "APRI DTE.DE" in tx and "€" in tx and "apertura di 07/01 (09:00" in tx
          and "Ordini in attesa: 1" in tx and "- SAP.DE: seduta 9/10" in tx and "1.000 $ · CHIUDERE" in tx)
    txh = testo("hk", analizza("hk", {}, sera2), {"azioni": [], "mie": [], "riepilogo": {}}, sera2, False, "prova")
    check("messaggio HK senza conto e senza dati", "CONTO DEMO NON LETTO" in txh and "HONG KONG" in txh)
    fogli = fogli_excel(an2, sg2)
    pubblico = " ".join(fogli["Segnali"].astype(str).values.ravel()) + " ".join(fogli["Dati caricati"].astype(str).values.ravel())
    check("Excel senza dati del conto (8.500, 5.000, liquidità)",
          "8500" not in pubblico and "5000" not in pubblico and "liquidit" not in pubblico.lower())
    hk_ap = apertura_dopo("XHKG", T("2026-12-18")).tz_convert(ROMA)
    check("Hong Kong: apertura dopo il 18/12 = 21/12 02:30 ora italiana", f"{hk_ap:%d/%m %H:%M}" == "21/12 02:30")

    if not ok:
        raise SystemExit("SELFTEST EU/HK NON SUPERATO: non usare i segnali, inviare il log.")
    log("SELFTEST EU/HK SUPERATO")


def main():
    if len(sys.argv) > 1 and sys.argv[1].strip().lower() == "selftest":
        return selftest()
    mercato = (os.environ.get("MERCATO", "") or "").strip().lower()
    if mercato not in TITOLI:
        raise SystemExit("MERCATO deve essere 'eu' oppure 'hk'.")
    try:
        run(mercato)
    except BaseException as e:
        if not (isinstance(e, SystemExit) and e.code in (0, None)):
            R2.telegram(f"Segnali RSI(2) {NOME_MERCATO[mercato]}: run NON riuscito.\nErrore: {e}\n"
                        "Aprire il log su GitHub Actions.")
        raise


if __name__ == "__main__":
    main()
