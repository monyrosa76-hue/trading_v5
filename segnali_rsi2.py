#!/usr/bin/env python3
# segnali_rsi2.py — Strategia semplice "RSI(2) in trend" per il conto DEMO eToro.
# Versione 1.1 · 09/12/2026 · Progetto Roadmap Trading
#   1.1: rischio 0,5% per trade, massimo 12 posizioni aperte insieme (precedenza a RSI(2) più basso)
#   1.2: un solo invio per giornata di borsa (STATO_FILE), avviso di messaggio in ritardo, 'oggi'/'domani' corretti
#
# REGOLE (le stesse in segnali, storico e simulazione):
#   1. Trend:    chiusura di oggi > media mobile a 200 giorni (SMA200)
#   2. Segnale:  RSI a 2 periodi (Wilder) < 10 alla chiusura di oggi
#   3. Entrata:  acquisto all'apertura USA del giorno dopo
#   4. Ordini:   SL = entrata - 2 x ATR(20)   TP = entrata + 2 x ATR(20)   (1R = 2 x ATR20)
#   5. Tempo:    se dopo 10 sedute (la seduta d'ingresso conta come 1) non è uscita, si chiude
#                alla chiusura della 10a seduta
#   6. Una sola posizione per strumento; solo acquisti.
#   7. Al massimo MAX_POSIZIONI (12) posizioni aperte insieme su tutto il portafoglio: se i segnali
#      sono di più, si prendono quelli con RSI(2) più basso.
#   Stessa candela con SL e TP entrambi toccati: si assume SL (ipotesi prudente).
#   Apertura già oltre SL o TP (gap): uscita al prezzo di apertura.
#
# MODALITA' (variabile d'ambiente MODE oppure primo argomento):
#   segnali   -> segnali di oggi + posizioni teoriche aperte (run giornaliero)
#   storico   -> controllo storico delle regole su tutta la storia disponibile (~20 anni)
#   selftest  -> test di causalità e di simulazione su dati sintetici (nessuna chiamata API)
#
# Variabili d'ambiente: TWELVEDATA_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID (facoltativi),
# CAPITALE (default 100000 $), RISCHIO_PCT (default 0.5), MAX_POSIZIONI (default 12), OUT_DIR (default OUTPUT), EVENTO (schedule/...).
#
# ATTENZIONE: strategia NON validata. Serve per il test in demo, non per denaro reale.

import os, sys, time, zlib
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

VERSIONE = "1.2"
NY, ROMA = ZoneInfo("America/New_York"), ZoneInfo("Europe/Rome")

# ---- parametri della strategia (modificarli = nuova versione, da annotare in STRATEGIA_RSI2.md)
SMA_LEN, RSI_LEN, ATR_LEN = 200, 2, 20
RSI_SOGLIA = 10.0
K_ATR = 2.0          # distanza di SL e TP in multipli di ATR(20)
MAX_SEDUTE = 10
SPREAD_PCT = 0.10    # costo stimato andata+ritorno in % del prezzo [DA VERIFICARE su eToro]

CAPITALE = float(os.environ.get("CAPITALE", "") or 100000)
RISCHIO_PCT = float(os.environ.get("RISCHIO_PCT", "") or 0.5)
MAX_POSIZIONI = int(os.environ.get("MAX_POSIZIONI", "") or 12)
OUT_DIR = os.environ.get("OUT_DIR", "") or "OUTPUT"
API_KEY = (os.environ.get("TWELVEDATA_API_KEY") or "").strip()
URL = "https://api.twelvedata.com/time_series"
PAUSA_API = 8.0      # piano free: 8 chiamate al minuto

# ---- universo: nome -> (simbolo, borsa o None, classe)
#      borsa None = si chiede il titolo quotato negli Stati Uniti (parametro country)
UNIVERSO = {
    # azioni USA (già nel sistema v5)
    "Apple": ("AAPL", "NASDAQ", "Azione USA"), "Microsoft": ("MSFT", "NASDAQ", "Azione USA"),
    "NVIDIA": ("NVDA", "NASDAQ", "Azione USA"), "Tesla": ("TSLA", "NASDAQ", "Azione USA"),
    "Amazon": ("AMZN", "NASDAQ", "Azione USA"), "Meta": ("META", "NASDAQ", "Azione USA"),
    "Alphabet": ("GOOGL", "NASDAQ", "Azione USA"), "Bank of America": ("BAC", "NYSE", "Azione USA"),
    "Intel": ("INTC", "NASDAQ", "Azione USA"), "JPMorgan": ("JPM", "NYSE", "Azione USA"),
    "Visa": ("V", "NYSE", "Azione USA"), "Mastercard": ("MA", "NYSE", "Azione USA"),
    "Procter & Gamble": ("PG", "NYSE", "Azione USA"), "Coca-Cola": ("KO", "NYSE", "Azione USA"),
    "Berkshire B": ("BRK.B", "NYSE", "Azione USA"),
    # azioni europee quotate negli USA
    "ASML": ("ASML", "NASDAQ", "Azione EU (quotata USA)"), "SAP": ("SAP", "NYSE", "Azione EU (quotata USA)"),
    # nuove azioni USA (30/11/2026)
    "AMD": ("AMD", None, "Azione USA"), "Broadcom": ("AVGO", None, "Azione USA"),
    "Netflix": ("NFLX", None, "Azione USA"), "Salesforce": ("CRM", None, "Azione USA"),
    "Oracle": ("ORCL", None, "Azione USA"), "Adobe": ("ADBE", None, "Azione USA"),
    "Costco": ("COST", None, "Azione USA"), "Walmart": ("WMT", None, "Azione USA"),
    "Home Depot": ("HD", None, "Azione USA"), "McDonald's": ("MCD", None, "Azione USA"),
    "UnitedHealth": ("UNH", None, "Azione USA"), "Johnson & Johnson": ("JNJ", None, "Azione USA"),
    "Eli Lilly": ("LLY", None, "Azione USA"), "Merck": ("MRK", None, "Azione USA"),
    "Pfizer": ("PFE", None, "Azione USA"), "Exxon Mobil": ("XOM", None, "Azione USA"),
    "Chevron": ("CVX", None, "Azione USA"), "Caterpillar": ("CAT", None, "Azione USA"),
    "Disney": ("DIS", None, "Azione USA"), "Nike": ("NKE", None, "Azione USA"),
    # ETF sugli indici (sostituiscono gli indici non disponibili sul piano free)
    "ETF S&P 500": ("SPY", None, "ETF indice"), "ETF Nasdaq 100": ("QQQ", None, "ETF indice"),
    "ETF Dow Jones": ("DIA", None, "ETF indice"), "ETF Russell 2000": ("IWM", None, "ETF indice"),
    "ETF Germania": ("EWG", None, "ETF indice"), "ETF Regno Unito": ("EWU", None, "ETF indice"),
    "ETF Francia": ("EWQ", None, "ETF indice"), "ETF Giappone": ("EWJ", None, "ETF indice"),
    "ETF Cina large cap": ("FXI", None, "ETF indice"),
}


def log(msg):
    print(msg, flush=True)


# =============================================================================
# DATI
# =============================================================================
def scarica(simbolo, borsa, n):
    """Candele giornaliere da Twelvedata, in ordine cronologico. Ritorna (df, messaggio)."""
    p = {"symbol": simbolo, "interval": "1day", "outputsize": n, "apikey": API_KEY,
         "order": "ASC", "timezone": "America/New_York", "format": "JSON"}
    if borsa:
        p["exchange"] = borsa
    else:
        p["country"] = "United States"
    for tentativo in range(2):
        try:
            j = requests.get(URL, params=p, timeout=30).json()
        except Exception as e:
            return None, f"RETE: {e}"
        if j.get("status") == "error" or "values" not in j:
            code = j.get("code", "?")
            if code == 429 and tentativo == 0:
                log("    limite al minuto raggiunto: attendo 65 s"); time.sleep(65); continue
            return None, f"ERRORE {code}: {str(j.get('message', ''))[:90]}"
        df = pd.DataFrame(j["values"])
        df["time"] = pd.to_datetime(df["datetime"]).dt.tz_localize(None)
        for c in ("open", "high", "low", "close"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
        df = df[["time", "open", "high", "low", "close"]].dropna()
        df = df.sort_values("time", kind="stable").drop_duplicates("time", keep="last")
        bad = (df.high < df.low) | (df.close <= 0) | (df.open > df.high) | (df.open < df.low) \
            | (df.close > df.high) | (df.close < df.low)
        df = df[~bad].reset_index(drop=True)
        return df, f"OK ({int(bad.sum())} candele incoerenti scartate)" if bad.any() else "OK"
    return None, "LIMITE API: nuovo tentativo non riuscito"


def togli_candela_in_corso(df, adesso_ny):
    """Se la borsa USA è ancora aperta, l'ultima candela di oggi non è definitiva: si toglie."""
    if df is None or df.empty:
        return df
    oggi = adesso_ny.date()
    chiusa = adesso_ny.hour * 60 + adesso_ny.minute >= 16 * 60 + 15
    if df.time.iloc[-1].date() == oggi and not chiusa:
        return df.iloc[:-1].reset_index(drop=True)
    return df


# =============================================================================
# INDICATORI (causali: il valore alla candela t usa solo dati fino a t)
# =============================================================================
def indicatori(df):
    df = df.copy()
    c = df.close
    df["sma200"] = c.rolling(SMA_LEN, min_periods=SMA_LEN).mean()
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / RSI_LEN, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / RSI_LEN, adjust=False).mean()
    rsi = 100 - 100 / (1 + up / dn)
    rsi = rsi.where(dn > 0, 100.0)                   # nessun calo -> RSI 100
    rsi.iloc[:10] = np.nan                           # avvio del calcolo
    df["rsi2"] = rsi
    pc = c.shift(1)
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    df["atr20"] = tr.ewm(alpha=1 / ATR_LEN, adjust=False).mean()
    df.loc[df.index < ATR_LEN, "atr20"] = np.nan
    df["trend"] = (c > df.sma200) & df.sma200.notna()
    df["valido"] = df.trend & df.rsi2.notna() & df.atr20.notna()
    df["segnale"] = df.valido & (df.rsi2 < RSI_SOGLIA)
    return df


# =============================================================================
# SIMULAZIONE
# =============================================================================
def simula(df, i):
    """Trade nato dal segnale alla chiusura di i. Ritorna un dizionario oppure None (nessuna candela i+1)."""
    e = i + 1
    if e >= len(df):
        return None
    O, H, L, C = (df[k].values for k in ("open", "high", "low", "close"))
    entrata, rischio = float(O[e]), K_ATR * float(df.atr20.values[i])
    if not (np.isfinite(rischio) and rischio > 0):
        return None
    sl, tp = entrata - rischio, entrata + rischio
    costo_R = SPREAD_PCT / 100 * entrata / rischio
    t = {"i": i, "e": e, "entrata": entrata, "sl": sl, "tp": tp, "rischio": rischio,
         "j": None, "uscita": None, "motivo": "APERTA"}
    for j in range(e, len(df)):
        if O[j] <= sl:
            px, why = O[j], "SL (gap)"
        elif O[j] >= tp:
            px, why = O[j], "TP (gap)"
        elif L[j] <= sl:
            px, why = sl, "SL"
        elif H[j] >= tp:
            px, why = tp, "TP"
        elif j - e + 1 >= MAX_SEDUTE:
            px, why = C[j], "10 sedute"
        else:
            continue
        t.update(j=j, uscita=float(px), motivo=why, R=(px - entrata) / rischio - costo_R)
        return t
    return t                                          # ancora aperta all'ultima candela


def percorri(df, entra):
    """Una posizione alla volta. Ritorna (trade, segnale_pendente_all_ultima_candela)."""
    trade, libero_da, pendente = [], 0, False
    n = len(df)
    for i in range(n):
        if i < libero_da or not entra[i]:
            continue
        t = simula(df, i)
        if t is None:                                 # segnale sull'ultima candela: da eseguire domani
            pendente = True
            break
        trade.append(t)
        if t["j"] is None:
            break
        libero_da = t["j"]                            # nuovo segnale possibile dalla chiusura dell'uscita
    return trade, pendente


def portafoglio(dati, max_pos):
    """Tutti gli strumenti insieme, giorno per giorno. Alla chiusura di ogni giorno: posizioni aperte =
    quelle non ancora uscite (uscita dopo quel giorno). Tra i segnali degli strumenti liberi si prendono
    quelli con RSI(2) più basso fino a max_pos posizioni. Ritorna (trade, pendenti, scartati_oggi):
    pendenti = segnali dell'ultima candela presi (da eseguire domani), scartati_oggi = segnali
    dell'ultima candela esclusi dal limite."""
    idx = {n: dict(zip(df.time, range(len(df)))) for n, df in dati.items()}
    date = sorted(set().union(*[set(df.time) for df in dati.values()]))
    ultima = date[-1]
    aperte = {}                                        # nome -> trade non ancora uscito
    trade, pendenti, scartati = [], [], []
    for d in date:
        for n in [n for n, t in aperte.items() if t["uscita_data"] is not None and t["uscita_data"] <= d]:
            del aperte[n]
        cand = []
        for n, df in dati.items():
            i = idx[n].get(d)
            if i is None or n in aperte or not df.segnale.values[i]:
                continue
            cand.append((float(df.rsi2.values[i]), n, i))
        if not cand:
            continue
        cand.sort()
        liberi = max_pos - len(aperte)
        for k, (rsi, n, i) in enumerate(cand):
            df = dati[n]
            if k >= liberi:
                if d == ultima:
                    scartati.append({"nome": n, "i": i, "rsi": rsi})
                continue
            t = simula(df, i)
            if t is None:                              # segnale sull'ultima candela: da eseguire domani
                pendenti.append({"nome": n, "i": i, "rsi": rsi})
                continue
            t.update(nome=n, rsi=rsi, entrata_data=df.time.iloc[t["e"]],
                     uscita_data=None if t["j"] is None else df.time.iloc[t["j"]])
            trade.append(t)
            aperte[n] = t
    return trade, pendenti, scartati


def equity_portafoglio(trade, capitale_iniziale=1.0):
    """Capitale composto: ogni trade rischia RISCHIO_PCT del capitale al momento dell'ingresso."""
    ev = []
    for t in trade:
        if t["j"] is not None:
            ev.append((pd.Timestamp(t["entrata_data"]), 0, t)); ev.append((t["uscita_data"], 1, t))
    ev.sort(key=lambda x: (x[0], x[1]))
    eq, punti = capitale_iniziale, []
    for d, tipo, t in ev:
        if tipo == 0:
            t["_rischio_eq"] = eq * RISCHIO_PCT / 100
        else:
            eq += t["R"] * t["_rischio_eq"]
            punti.append((d, eq))
    return pd.Series([e for _, e in punti], index=[d for d, _ in punti])


def casuali(df, n_target, seme):
    """Controllo: ingressi casuali nei giorni in trend, stesse SL/TP/10 sedute, stesso n. di trade."""
    if n_target <= 0:
        return []
    u = np.random.default_rng(seme).random(len(df))
    amm = df.valido.values
    lo, hi, best = 0.0, 1.0, []
    for _ in range(25):
        p = (lo + hi) / 2
        tr = [t for t in percorri(df, amm & (u < p))[0] if t["j"] is not None]
        if not best or abs(len(tr) - n_target) < abs(len(best) - n_target):
            best = tr
        if len(tr) == n_target:
            break
        lo, hi = (p, hi) if len(tr) < n_target else (lo, p)
    return best


# =============================================================================
# STATISTICHE
# =============================================================================
def max_dd(R):
    eq = np.cumsum(R)
    return float((np.maximum.accumulate(np.r_[0.0, eq])[1:] - eq).max()) if len(eq) else 0.0


def serie_perdite(R):
    m = c = 0
    for r in R:
        c = c + 1 if r <= 0 else 0
        m = max(m, c)
    return m


def statistiche(R):
    R = np.asarray(R, float)
    if not len(R):
        return {"Trade": 0}
    w, l = R[R > 0], R[R <= 0]
    return {"Trade": len(R), "Vincenti %": round(100 * len(w) / len(R), 1),
            "Expectancy (R/trade)": round(R.mean(), 3),
            "Vincita media R": round(w.mean(), 2) if len(w) else 0,
            "Perdita media R": round(l.mean(), 2) if len(l) else 0,
            "Totale R": round(R.sum(), 1), "Max perdite di fila": serie_perdite(R),
            "Drawdown max R": round(max_dd(R), 1)}


def t_welch(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    if len(a) < 2 or len(b) < 2:
        return np.nan
    se = np.sqrt(a.var(ddof=1) / len(a) + b.var(ddof=1) / len(b))
    return float((a.mean() - b.mean()) / se) if se > 0 else np.nan


# =============================================================================
# EXCEL E TELEGRAM
# =============================================================================
def scrivi_excel(percorso, fogli):
    with pd.ExcelWriter(percorso, engine="openpyxl") as xw:
        for nome, df in fogli.items():
            df.to_excel(xw, sheet_name=nome[:31], index=False)
            ws = xw.sheets[nome[:31]]
            ws.freeze_panes = "A2"
            for col in ws.columns:
                larg = max(len(str(c.value)) if c.value is not None else 0 for c in col)
                ws.column_dimensions[col[0].column_letter].width = min(max(10, larg + 2), 80)


def telegram(testo, allegato=None):
    tok = "".join((os.environ.get("TELEGRAM_BOT_TOKEN") or "").split())
    chat = "".join((os.environ.get("TELEGRAM_CHAT_ID") or "").split())
    if not tok or not chat:
        log("Telegram non configurato: messaggio non inviato.")
        return
    base = f"https://api.telegram.org/bot{tok}"
    try:
        r = requests.post(f"{base}/sendMessage", data={"chat_id": chat, "text": testo[:4000],
                          "disable_web_page_preview": "true"}, timeout=30)
        log(f"Telegram messaggio: HTTP {r.status_code}")
        if allegato and os.path.exists(allegato):
            with open(allegato, "rb") as f:
                r = requests.post(f"{base}/sendDocument", data={"chat_id": chat},
                                  files={"document": f}, timeout=60)
            log(f"Telegram report: HTTP {r.status_code}")
    except Exception as e:                            # la notifica non deve far fallire il run
        log(f"Telegram non riuscito: {e}")


def fmt(x, d=2):
    return f"{x:,.{d}f}".replace(",", "X").replace(".", ",").replace("X", ".")


REGOLE_TESTO = [
    ("Strategia", f"RSI(2) in trend, versione {VERSIONE} — NON validata: solo conto demo"),
    ("1. Trend", "chiusura > media mobile a 200 giorni"),
    ("2. Segnale", f"RSI(2) < {RSI_SOGLIA:g} alla chiusura"),
    ("3. Entrata", "acquisto all'apertura USA del giorno dopo (15:30 ora italiana)"),
    ("4. Ordini", f"SL = entrata - {K_ATR:g} x ATR(20); TP = entrata + {K_ATR:g} x ATR(20). "
                  "Se il prezzo eseguito è diverso dalla chiusura, mantenere le stesse DISTANZE in $"),
    ("5. Tempo", f"se dopo {MAX_SEDUTE} sedute non è uscita, chiudere alla chiusura della {MAX_SEDUTE}a seduta"),
    ("6. Posizioni", "una sola per strumento; solo acquisti"),
    ("7. Limite", f"al massimo {MAX_POSIZIONI} posizioni aperte insieme; se i segnali sono di più, "
                  "si prendono quelli con RSI(2) più basso"),
    ("Importo", f"rischio {RISCHIO_PCT:g}% di {fmt(CAPITALE, 0)} $ = (capitale x rischio) / distanza SL x prezzo"),
    ("Costi", f"spread stimato {SPREAD_PCT:g}% [DA VERIFICARE su eToro]; overnight fee non inclusa"),
    ("Limiti", "simulazione su prezzi giornalieri: slippage, gap e costi reali possono peggiorare i risultati"),
]


# =============================================================================
# MODALITA'
# =============================================================================
def carica_tutto(n):
    dati, righe = {}, []
    for k, (nome, (sym, borsa, cls)) in enumerate(UNIVERSO.items()):
        if k:
            time.sleep(PAUSA_API)
        df, msg = scarica(sym, borsa, n)
        if df is not None:
            df = togli_candela_in_corso(df, datetime.now(NY))
        ok = df is not None and len(df) >= SMA_LEN + 30
        righe.append({"Strumento": nome, "Ticker": sym, "Classe": cls,
                      "Candele": 0 if df is None else len(df),
                      "Dal": "" if df is None or df.empty else f"{df.time.iloc[0]:%Y-%m-%d}",
                      "Al": "" if df is None or df.empty else f"{df.time.iloc[-1]:%Y-%m-%d}",
                      "Usato": "sì" if ok else "NO", "Messaggio": msg})
        log(f"  {sym:6s} {nome:22s} {'ok' if ok else 'NON USATO'} · {msg} · candele {righe[-1]['Candele']}")
        if ok:
            dati[nome] = indicatori(df)
    return dati, pd.DataFrame(righe)


def run_segnali():
    adesso = datetime.now(ROMA)
    log(f"SEGNALI RSI(2) v{VERSIONE} — {adesso:%d/%m/%Y %H:%M} (Roma) · {len(UNIVERSO)} strumenti")
    dati, caricati = carica_tutto(400)
    if not dati:
        raise SystemExit("Nessuno strumento caricato: controlla il foglio 'Dati caricati' e la API key.")
    ultima = max(df.time.iloc[-1] for df in dati.values()).date()
    stato = os.environ.get("STATO_FILE", "")
    if os.environ.get("EVENTO") == "schedule" and stato and os.path.exists(stato):
        with open(stato, encoding="utf-8") as f:
            if f.read().strip() == f"{ultima:%Y-%m-%d}":
                log(f"Segnali della chiusura del {ultima:%d/%m/%Y} già inviati: nessun nuovo invio.")
                return
    ora_ny = datetime.now(NY)
    dopo_chiusura = ora_ny.date() > ultima            # il run è partito dopo la mezzanotte USA
    weekend = ora_ny.weekday() >= 5
    in_ritardo = dopo_chiusura and not weekend and ora_ny.hour * 60 + ora_ny.minute >= 9 * 60 + 30
    quando = "del prossimo giorno di borsa" if weekend else ("di oggi" if dopo_chiusura else "di domani")

    rischio_usd = CAPITALE * RISCHIO_PCT / 100
    trade, pendenti, scartati = portafoglio(dati, MAX_POSIZIONI)
    aperte, chiusi = [], []
    for t in trade:
        nome = t["nome"]; df = dati[nome]; sym = UNIVERSO[nome][0]; n = len(df); last = df.iloc[-1]
        if t["j"] is None:
            sedute = n - t["e"]
            azione = (f"CHIUDERE domani prima della chiusura USA ({MAX_SEDUTE}a seduta)"
                      if sedute >= MAX_SEDUTE - 1 else "Mantenere (SL e TP già impostati)")
            aperte.append({"Strumento": nome, "Ticker": sym, "Data ingresso": f"{df.time.iloc[t['e']]:%d/%m/%Y}",
                           "Prezzo ingresso": round(t["entrata"], 2), "SL": round(t["sl"], 2),
                           "TP": round(t["tp"], 2), "Ultima chiusura": round(float(last.close), 2),
                           "R non realizzato": round((last.close - t["entrata"]) / t["rischio"], 2),
                           "Sedute trascorse": sedute,
                           "Importo $ (rischio 1R)": round(rischio_usd / t["rischio"] * t["entrata"], 0),
                           "Azione": azione})
        elif t["j"] >= n - 10:
            chiusi.append({"Strumento": nome, "Ticker": sym, "Data ingresso": f"{df.time.iloc[t['e']]:%d/%m/%Y}",
                           "Prezzo ingresso": round(t["entrata"], 2), "Data uscita": f"{df.time.iloc[t['j']]:%d/%m/%Y}",
                           "Prezzo uscita": round(t["uscita"], 2), "Motivo": t["motivo"], "R": round(t["R"], 2)})

    def riga_segnale(p, azione):
        df = dati[p["nome"]]; last = df.iloc[p["i"]]
        c, dist = float(last.close), K_ATR * float(last.atr20)
        imp = rischio_usd / dist * c
        return {"Strumento": p["nome"], "Ticker": UNIVERSO[p["nome"]][0], "Classe": UNIVERSO[p["nome"]][2],
                "Data segnale": f"{last.time:%d/%m/%Y}", "RSI(2)": round(p["rsi"], 1),
                "Entrata indicativa (chiusura)": round(c, 2), "SL": round(c - dist, 2), "TP": round(c + dist, 2),
                "Distanza SL/TP ($)": round(dist, 2), "Distanza %": round(100 * dist / c, 1),
                "Importo $ (rischio 1R)": round(imp, 0), "% del capitale": round(100 * imp / CAPITALE, 1),
                "Azione": azione}
    segnali = [riga_segnale(p, f"COMPRARE all'apertura USA {quando}; SL e TP alle distanze indicate")
               for p in sorted(pendenti, key=lambda x: x["rsi"])]
    esclusi = [riga_segnale(p, f"NON comprare: già {MAX_POSIZIONI} posizioni (limite)")
               for p in sorted(scartati, key=lambda x: x["rsi"])]
    S = pd.DataFrame(segnali + esclusi) if (segnali or esclusi) else \
        pd.DataFrame([{"Strumento": "Nessun segnale oggi", "Azione": "nessuna"}])
    A = pd.DataFrame(aperte) if aperte else pd.DataFrame([{"Strumento": "Nessuna posizione aperta"}])
    Cz = pd.DataFrame(chiusi) if chiusi else pd.DataFrame([{"Strumento": "Nessun trade chiuso negli ultimi 10 giorni"}])

    os.makedirs(OUT_DIR, exist_ok=True)
    out = os.path.join(OUT_DIR, f"Segnali_RSI2_{adesso:%Y%m%d_%H%M}.xlsx")
    scrivi_excel(out, {"Segnali operativi": S, "Posizioni aperte": A, "Chiusi ultimi 10 gg": Cz,
                       "Dati caricati": caricati,
                       "Regole": pd.DataFrame(REGOLE_TESTO, columns=["Voce", "Regola"])})
    log(f"Report: {out}")

    righe = [f"Segnali RSI(2) v{VERSIONE} — chiusura USA del {ultima:%d/%m/%Y}",
             f"Capitale {fmt(CAPITALE, 0)} $ · rischio {fmt(RISCHIO_PCT, 1)}% = {fmt(rischio_usd, 0)} $ per trade"
             f" · max {MAX_POSIZIONI} posizioni",
             f"Strumenti analizzati: {len(dati)}/{len(UNIVERSO)}", ""]
    if in_ritardo:
        righe += ["ATTENZIONE: messaggio IN RITARDO, l'apertura USA di oggi è già passata. "
                  "Il prezzo attuale può essere lontano dall'entrata indicata: se lo è, saltare il segnale.", ""]
    if segnali:
        righe.append(f"NUOVI SEGNALI ({len(segnali)}) — comprare all'apertura USA {quando} (15:30):")
        for k, r in enumerate(segnali):
            righe.append(f"{k + 1}. {r['Ticker']} ({r['Strumento']}): entrata ~{fmt(r['Entrata indicativa (chiusura)'])}"
                         f" · SL {fmt(r['SL'])} · TP {fmt(r['TP'])} · importo ~{fmt(r['Importo $ (rischio 1R)'], 0)} $")
        righe.append("Se il prezzo eseguito è diverso, tenere le stesse distanze di SL e TP (vedi report).")
    else:
        righe.append("Nessun nuovo segnale da eseguire.")
    if esclusi:
        righe.append(f"Esclusi per il limite di {MAX_POSIZIONI} posizioni: " + ", ".join(r["Ticker"] for r in esclusi))
    espo = sum(a["Importo $ (rischio 1R)"] for a in aperte) + sum(x["Importo $ (rischio 1R)"] for x in segnali)
    righe += ["", f"Posizioni aperte (sistema): {len(aperte)}/{MAX_POSIZIONI}"]
    for a in aperte:
        if a["Azione"].startswith("CHIUDERE"):
            righe.append(f"- {a['Ticker']}: {a['Azione']}")
    righe.append(f"Esposizione totale (aperte + nuovi): {fmt(espo, 0)} $ = {fmt(100 * espo / CAPITALE, 0)}% del capitale")
    if espo > CAPITALE:
        righe.append("ATTENZIONE: supera il capitale. Senza leva aprire solo i primi segnali dell'elenco.")
    righe += ["", "Strategia NON validata: solo conto demo."]
    testo = "\n".join(righe)
    log("\n" + testo)
    telegram(testo, out)
    if stato:
        os.makedirs(os.path.dirname(stato) or ".", exist_ok=True)
        with open(stato, "w", encoding="utf-8") as f:
            f.write(f"{ultima:%Y-%m-%d}")


def run_storico():
    adesso = datetime.now(ROMA)
    log(f"CONTROLLO STORICO RSI(2) v{VERSIONE} — {adesso:%d/%m/%Y %H:%M} (Roma)")
    dati, caricati = carica_tutto(5000)
    if not dati:
        raise SystemExit("Nessuno strumento caricato: controlla il foglio 'Dati caricati' e la API key.")
    righe, rnd = [], []
    for nome, df in dati.items():
        sym, _, cls = UNIVERSO[nome]
        trade, _ = percorri(df, df.segnale.values)
        chiusi = [t for t in trade if t["j"] is not None]
        for t in chiusi:
            righe.append({"Strumento": nome, "Ticker": sym, "Classe": cls,
                          "Ingresso": df.time.iloc[t["e"]], "Uscita": df.time.iloc[t["j"]],
                          "Prezzo ingresso": round(t["entrata"], 2), "SL": round(t["sl"], 2),
                          "TP": round(t["tp"], 2), "Prezzo uscita": round(t["uscita"], 2),
                          "Sedute": t["j"] - t["e"] + 1, "Motivo": t["motivo"], "R": round(t["R"], 3)})
        seme = zlib.crc32(f"rsi2|{sym}".encode())
        for t in casuali(df, len(chiusi), seme):
            rnd.append({"Classe": cls, "Uscita": df.time.iloc[t["j"]], "R": t["R"]})
    T = pd.DataFrame(righe).sort_values("Uscita", kind="stable").reset_index(drop=True)
    Rn = pd.DataFrame(rnd)

    # riepilogo
    rip = []
    for amb, filtro in [("Tutti", None), ("Azioni USA", "Azione USA"),
                        ("Azioni EU (quotate USA)", "Azione EU (quotata USA)"), ("ETF indice", "ETF indice")]:
        s = T if filtro is None else T[T.Classe == filtro]
        c = Rn if filtro is None or Rn.empty else Rn[Rn.Classe == filtro]
        if s.empty:
            continue
        st = statistiche(s.R.values)
        st["Durata media (sedute)"] = round(s.Sedute.mean(), 1)
        cut = s.Ingresso.min() + (s.Ingresso.max() - s.Ingresso.min()) * 0.7
        st["Expectancy ultimo 30% del periodo"] = round(s[s.Ingresso >= cut].R.mean(), 3)
        st["Expectancy ingressi casuali"] = round(c.R.mean(), 3) if len(c) else None
        st["t (strategia vs casuale)"] = round(t_welch(s.R.values, c.R.values), 2) if len(c) else None
        rip.append({"Ambito": amb, **st})
    RIP = pd.DataFrame(rip)

    # posizioni contemporanee e drawdown di portafoglio indicativo
    ev = pd.concat([pd.Series(1, index=T.Ingresso), pd.Series(-1, index=T.Uscita + pd.Timedelta(hours=1))]).sort_index()
    max_cont = int(ev.cumsum().max()) if len(ev) else 0

    perstr = []
    for (nome, sym, cls), s in T.groupby(["Strumento", "Ticker", "Classe"]):
        perstr.append({"Strumento": nome, "Ticker": sym, "Classe": cls, **statistiche(s.R.values)})
    PS = pd.DataFrame(perstr).sort_values("Expectancy (R/trade)", ascending=False)
    PA = T.groupby(T.Uscita.dt.year).agg(Trade=("R", "size"), **{"Totale R": ("R", "sum")},
                                         **{"Expectancy R": ("R", "mean")},
                                         **{"Vincenti %": ("R", lambda r: 100 * (r > 0).mean())}).round(2)
    PA = PA.reset_index().rename(columns={"Uscita": "Anno"})
    PM = T.groupby("Motivo").agg(Trade=("R", "size"), **{"R medio": ("R", "mean")}).round(3).reset_index()

    # ---- portafoglio realistico: limite di posizioni, capitale composto
    tp, _, _ = portafoglio(dati, MAX_POSIZIONI)
    tp_chiusi = sorted([t for t in tp if t["j"] is not None], key=lambda t: t["uscita_data"])
    eq = equity_portafoglio(tp_chiusi)
    anni = (eq.index[-1] - pd.Timestamp(min(t["entrata_data"] for t in tp_chiusi))).days / 365.25
    cagr = eq.iloc[-1] ** (1 / anni) - 1 if anni > 0 else np.nan
    dd_port = float((1 - eq / eq.cummax()).max())
    fine_anno = eq.groupby(eq.index.year).last()
    rend_anno = pd.concat([pd.Series([1.0], index=[fine_anno.index[0] - 1]), fine_anno]).pct_change().dropna()
    Rp = [t["R"] for t in tp_chiusi]
    PORT = pd.DataFrame([
        ("Regola", f"rischio {RISCHIO_PCT:g}% del capitale per trade, massimo {MAX_POSIZIONI} posizioni aperte, "
                   "precedenza a RSI(2) più basso, capitale composto"),
        ("Trade presi", len(tp_chiusi)),
        ("Segnali totali (senza limite)", len(T)),
        ("Vincenti %", round(100 * np.mean(np.asarray(Rp) > 0), 1)),
        ("Expectancy (R/trade)", round(float(np.mean(Rp)), 3)),
        ("Rendimento medio annuo %", round(100 * cagr, 1)),
        ("Drawdown massimo %", round(100 * dd_port, 1)),
        ("Peggior anno %", round(100 * rend_anno.min(), 1)),
        ("Anni negativi", f"{int((rend_anno < 0).sum())} su {len(rend_anno)}"),
        ("Max perdite di fila", serie_perdite(Rp)),
        ("Attenzione", "storico ottimistico (titoli scelti nel 2026); non è una previsione di rendimento"),
    ], columns=["Voce", "Valore"])
    PORT_ANNI = pd.DataFrame({"Anno": rend_anno.index, "Rendimento %": (100 * rend_anno.values).round(1)})

    tut = RIP.iloc[0]
    come = REGOLE_TESTO + [
        ("", ""),
        ("Come leggere", "Expectancy = guadagno medio per trade in R (1R = rischio del trade = 2 x ATR)."),
        ("Riepilogo", "qualità del SEGNALE: tutti i segnali, senza limite di posizioni, confrontati con ingressi casuali."),
        ("Ingressi casuali", "stesso numero di trade, comprati in giorni a caso del trend, con le stesse SL/TP/10 sedute. "
                             "Se la strategia non fa chiaramente meglio (t < 2) il segnale RSI(2) non aggiunge valore."),
        ("Portafoglio", f"risultato REALISTICO con il limite di {MAX_POSIZIONI} posizioni e il capitale composto."),
        ("Posizioni contemporanee", f"senza limite il massimo storico sarebbe {max_cont}."),
        ("Bias", "universo scelto nel 2026 (titoli sopravvissuti e cresciuti): i risultati storici sono ottimistici."),
        ("Perdita totale", "con rischio limitato per trade e SL sempre attivo la perdita totale del capitale richiederebbe "
                           "moltissime perdite con gap estremi: improbabile ma non impossibile [non stimabile con precisione]."),
    ]
    os.makedirs(OUT_DIR, exist_ok=True)
    out = os.path.join(OUT_DIR, f"Storico_RSI2_{adesso:%Y%m%d_%H%M}.xlsx")
    T2 = T.copy()
    T2["Ingresso"] = T2.Ingresso.dt.strftime("%Y-%m-%d"); T2["Uscita"] = T2.Uscita.dt.strftime("%Y-%m-%d")
    scrivi_excel(out, {"Portafoglio": PORT, "Portafoglio per anno": PORT_ANNI, "Riepilogo segnale": RIP,
                       "Per anno (R)": PA, "Per strumento": PS, "Per motivo di uscita": PM,
                       "Trade": T2, "Dati caricati": caricati,
                       "Regole e limiti": pd.DataFrame(come, columns=["Voce", "Testo"])})
    log(f"Report: {out}")
    log(RIP.to_string(index=False))
    log(PORT.to_string(index=False))
    testo = (f"Controllo storico RSI(2) v{VERSIONE} — {adesso:%d/%m/%Y}\n"
             f"Strumenti: {len(dati)}/{len(UNIVERSO)}\n\n"
             f"SEGNALE (tutti i {int(tut['Trade'])} trade):\n"
             f"Expectancy {fmt(tut['Expectancy (R/trade)'], 3)} R · casuali {fmt(tut['Expectancy ingressi casuali'], 3)} R"
             f" · t = {fmt(tut['t (strategia vs casuale)'], 2)}\n"
             f"Ultimo 30%: {fmt(tut['Expectancy ultimo 30% del periodo'], 3)} R\n\n"
             f"PORTAFOGLIO (rischio {fmt(RISCHIO_PCT, 1)}%, max {MAX_POSIZIONI} posizioni):\n"
             f"Trade presi: {len(tp_chiusi)} · vincenti {fmt(100 * np.mean(np.asarray(Rp) > 0), 1)}%\n"
             f"Rendimento medio annuo: {fmt(100 * cagr, 1)}% · Drawdown max: {fmt(100 * dd_port, 1)}%\n"
             f"Peggior anno: {fmt(100 * rend_anno.min(), 1)}% · anni negativi {int((rend_anno < 0).sum())}/{len(rend_anno)}\n"
             f"Storico ottimistico, non è una previsione.")
    log("\n" + testo)
    telegram(testo, out)


# =============================================================================
# SELFTEST: causalità degli indicatori e regole di simulazione (nessuna chiamata API)
# =============================================================================
def run_selftest():
    rng = np.random.default_rng(7)
    n = 1500
    c = 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.018, n)))
    o = c * np.exp(rng.normal(0, 0.006, n))
    h = np.maximum(o, c) * np.exp(np.abs(rng.normal(0, 0.008, n)))
    l = np.minimum(o, c) * np.exp(-np.abs(rng.normal(0, 0.008, n)))
    df = pd.DataFrame({"time": pd.bdate_range("2015-01-01", periods=n), "open": o, "high": h, "low": l, "close": c})
    full = indicatori(df)
    errori = 0
    for k in rng.integers(SMA_LEN + 20, n, 60):
        part = indicatori(df.iloc[: k + 1])
        for col in ("sma200", "rsi2", "atr20", "segnale"):
            a, b = full[col].iloc[k], part[col].iloc[k]
            if not ((pd.isna(a) and pd.isna(b)) or a == b or (isinstance(a, float) and abs(a - b) < 1e-9)):
                errori += 1
                log(f"  CAUSALITA' KO: {col} alla candela {k}: {a} vs {b}")
    log(f"Test causalità indicatori su 60 candele x 4 colonne: {'OK' if not errori else f'{errori} ERRORI'}")

    # RSI(2) di controllo calcolato a mano: chiusure 100,101,99,97,96 -> 9,09
    s = pd.DataFrame({"time": pd.bdate_range("2020-01-01", periods=5), "open": [100, 101, 99, 97, 96],
                      "high": [101, 102, 100, 98, 97], "low": [99, 100, 98, 96, 95], "close": [100, 101, 99, 97, 96]})
    d = s.close.diff()
    up = d.clip(lower=0).ewm(alpha=0.5, adjust=False).mean(); dn = (-d.clip(upper=0)).ewm(alpha=0.5, adjust=False).mean()
    r = float((100 - 100 / (1 + up / dn)).iloc[-1])
    ok_rsi = abs(r - 9.0909) < 0.01
    log(f"Test RSI(2) esempio (atteso 9,09): {r:.2f} {'OK' if ok_rsi else 'KO'}")

    # regole di simulazione su candele costruite a mano (ATR forzato = 1 -> SL/TP a +-2 $, cioè +-1R)
    def caso(barre):
        b = pd.DataFrame(barre, columns=["open", "high", "low", "close"])
        b["time"] = pd.bdate_range("2020-01-01", periods=len(b)); b["atr20"] = 1.0
        return simula(b, 0)
    casi = [
        ("TP nella seduta 2", [(100, 100, 100, 100), (100, 101, 99.5, 100.5), (100.5, 102.5, 100, 102)], "TP", 1.0),
        ("SL e TP stessa candela -> SL", [(100, 100, 100, 100), (100, 103, 97, 100)], "SL", -1.0),
        ("gap sotto SL", [(100, 100, 100, 100), (100, 100.5, 99.5, 100), (97, 97.5, 96, 97)], "SL (gap)", -1.5),
        ("uscita a 10 sedute", [(100, 100, 100, 100)] + [(100, 101, 99, 100.5)] * 10, "10 sedute", 0.25),
    ]
    ok_sim = True
    for nome, barre, mot, R_att in casi:
        t = caso(barre)
        Rlordo = (t["uscita"] - t["entrata"]) / t["rischio"]
        ok = t["motivo"] == mot and abs(Rlordo - R_att) < 1e-9
        ok_sim &= ok
        log(f"Test simulazione '{nome}': {t['motivo']} R={Rlordo:+.2f} {'OK' if ok else 'KO'}")
    b = df.iloc[: SMA_LEN + 300].copy()
    f = indicatori(b)
    entra = np.zeros(len(f), bool); entra[-1] = True          # segnale solo sull'ultima candela
    tr, pend = percorri(f, entra)
    pend = pend and not tr
    log(f"Test segnale sull'ultima candela -> da eseguire domani: {'OK' if pend else 'KO'}")
    # limite di portafoglio: 3 strumenti con segnale lo stesso giorno, limite 2 -> presi i 2 RSI più bassi
    base = indicatori(df.iloc[: SMA_LEN + 300])
    tre = {}
    for nome, rsi in (("A", 5.0), ("B", 1.0), ("C", 3.0)):
        x = base.copy(); x["segnale"] = False; x["rsi2"] = 50.0
        x.loc[x.index[-1], ["segnale", "rsi2"]] = [True, rsi]
        tre[nome] = x
    _, pend3, scart3 = portafoglio(tre, 2)
    ok_port = sorted(p["nome"] for p in pend3) == ["B", "C"] and [p["nome"] for p in scart3] == ["A"]
    log(f"Test limite posizioni (presi B, C; escluso A): {'OK' if ok_port else 'KO'}")
    if errori or not ok_rsi or not ok_sim or not pend or not ok_port:
        raise SystemExit("SELFTEST NON SUPERATO: non usare i segnali, inviare il log.")
    log("SELFTEST SUPERATO")


def main():
    mode = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("MODE", "") or "segnali").strip().lower()
    if mode == "selftest":
        return run_selftest()
    if not API_KEY:
        raise SystemExit("API key Twelvedata mancante (secret TWELVEDATA_API_KEY).")
    try:
        run_storico() if mode == "storico" else run_segnali()
    except BaseException as e:
        if not (isinstance(e, SystemExit) and e.code in (0, None)):
            telegram(f"Segnali RSI(2): run NON riuscito ({mode}).\nErrore: {e}\nAprire il log su GitHub Actions.")
        raise


if __name__ == "__main__":
    main()
