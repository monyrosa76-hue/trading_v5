#!/usr/bin/env python3
# segnali_rsi2.py — Strategia semplice "RSI(2) in trend" per il conto DEMO eToro.
# Versione 1.6 · 23/12/2026 · Progetto Roadmap Trading
#   1.1: rischio 0,5% per trade, massimo 12 posizioni aperte insieme (precedenza a RSI(2) più basso)
#   1.2: un solo invio per giornata di borsa (STATO_FILE), avviso di messaggio in ritardo, 'oggi'/'domani' corretti
#   1.3: (solo modalità segnali) importo FISSO per operazione (IMPORTO_FISSO, default 1000 $), nessun limite
#        di posizioni, tetto unico: posizioni RSI(2) <= TETTO_PCT (75%) del valore del conto.
#        Prima del messaggio legge il conto DEMO eToro (solo lettura, chiavi ETORO_API_KEY/ETORO_USER_KEY):
#        APRI / SALTA (già aperta, tetto, liquidità) per ogni segnale, CHIUDERE alla 10a seduta per le
#        posizioni RSI(2) aperte, elenco a parte delle altre posizioni. Controllo della chiusura con eToro
#        (.RTH): avviso se lo scarto supera SOGLIA_SCARTO_PCT. Dati del conto SOLO su Telegram: mai nel log
#        né nel report Excel (il repository è pubblico). La modalità storico resta quella della v1.2.
#   1.4: (solo modalità storico) RSI(2) al segnale e fascia per ogni trade; foglio "Frequenza TP per fascia"
#        (fasce fissate prima di guardare i dati: <2, 2-5, 5-10; primo 70% contro ultimo 30%). Segnali invariati.
#   1.5: nel messaggio dei segnali una riga fissa con le frequenze storiche complessive (STORICO_RIGA).
#        Le fasce di RSI(2) non hanno mostrato differenze (storico del 17/12/2026): nessun dato per fascia.
#   1.6: (solo modalità segnali) il tetto del 75% conta anche le posizioni RSI(2) di Europa e Hong Kong
#        (tabella_simboli_eu_hk.csv, condivisa con segnali_eu_hk.py; posizioni aperte da 'inizio_demo'),
#        elencate a parte e non più tra le "altre". Importo di ogni posizione RSI(2) nel messaggio, con
#        avviso se si scosta di oltre SOGLIA_IMPORTO_PCT (10%) dall'importo fisso. Regole invariate.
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

VERSIONE = "1.6"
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

# ---- v1.3: importo fisso e conto demo eToro (solo modalità segnali)
IMPORTO_FISSO = float(os.environ.get("IMPORTO_FISSO", "") or 1000)
TETTO_PCT = float(os.environ.get("TETTO_PCT", "") or 75)
INIZIO_DEMO = os.environ.get("INIZIO_DEMO", "") or "2026-12-09"  # posizioni aperte da qui = candidate RSI(2)
SOGLIA_SCARTO_PCT = 0.50                                          # chiusura Twelvedata vs eToro (approvata 16/12)
ETORO_BASE = "https://public-api.etoro.com"
# v1.5: frequenze storiche complessive (run "storico" del 17/12/2026, Storico_RSI2_20261217_1551.xlsx).
# Da aggiornare a mano dopo un nuovo run storico. Non è una previsione sul singolo segnale.
STORICO_RIGA = ("Storico della strategia (6.477 segnali, 2007-2026): TP raggiunto 40%, SL 32%, "
                "uscita a tempo 28% · chiusi in guadagno 55% · media +0,08 R (ultimi anni +0,05 R). "
                "Storico ottimistico, non è una previsione sul singolo segnale.")
TABELLA_SIMBOLI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tabella_simboli.csv")
TABELLA_EU_HK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tabella_simboli_eu_hk.csv")
SOGLIA_IMPORTO_PCT = 10.0   # v1.6: avviso se l'importo investito si scosta di oltre il 10% da IMPORTO_FISSO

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


# Fasce di RSI(2) fissate il 17/12/2026 PRIMA di guardare i risultati (niente scelte a posteriori).
FASCE_RSI = [(0.0, 2.0, "RSI < 2"), (2.0, 5.0, "RSI 2-5"), (5.0, RSI_SOGLIA, "RSI 5-10")]


def fascia_rsi(r):
    for lo, hi, nome in FASCE_RSI:
        if lo <= r < hi:
            return nome
    return "fuori fascia"


def frequenze(T):
    """Frequenza storica degli esiti per classe e fascia di RSI(2), con controllo di stabilità
    (primo 70% contro ultimo 30% del periodo). Esiti: TP (anche in gap), SL (anche in gap), uscita a tempo."""
    if T.empty:
        return pd.DataFrame()
    cut = T.Ingresso.min() + (T.Ingresso.max() - T.Ingresso.min()) * 0.7
    righe = []
    classi = ["Tutte"] + sorted(T.Classe.unique())
    fasce = [f[2] for f in FASCE_RSI] + ["Tutte le fasce"]
    for cl in classi:
        for fa in fasce:
            s = T if cl == "Tutte" else T[T.Classe == cl]
            s = s if fa == "Tutte le fasce" else s[s["Fascia RSI"] == fa]
            if s.empty:
                continue
            a, b = s[s.Ingresso < cut], s[s.Ingresso >= cut]
            tp = lambda x: round(100 * x.Motivo.str.startswith("TP").mean(), 1) if len(x) else None
            ex = lambda x: round(float(x.R.mean()), 3) if len(x) else None
            righe.append({"Classe": cl, "Fascia RSI": fa, "Casi": len(s), "TP %": tp(s),
                          "SL %": round(100 * s.Motivo.str.startswith("SL").mean(), 1),
                          "Uscita a tempo %": round(100 * (s.Motivo == f"{MAX_SEDUTE} sedute").mean(), 1),
                          "Vincenti %": round(100 * (s.R > 0).mean(), 1), "Expectancy R": ex(s),
                          "TP % primo 70%": tp(a), "TP % ultimo 30%": tp(b),
                          "Expectancy primo 70%": ex(a), "Expectancy ultimo 30%": ex(b),
                          "Casi ultimo 30%": len(b)})
    return pd.DataFrame(righe)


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
    ("7. Limite", f"nessun limite di posizioni; tetto unico: posizioni RSI(2) al massimo {TETTO_PCT:g}% del valore "
                  "del conto demo (il resto è riserva). Segnali in ordine di RSI(2), dal più basso"),
    ("Importo", f"fisso {fmt(IMPORTO_FISSO, 0)} $ per operazione (v1.3). Risultati valutati in R"),
    ("Storico", f"la modalità storico simula ancora la regola v1.2: rischio {RISCHIO_PCT:g}% e massimo "
                f"{MAX_POSIZIONI} posizioni"),
    ("Costi", f"spread stimato {SPREAD_PCT:g}% [DA VERIFICARE su eToro]; overnight fee non inclusa"),
    ("Limiti", "simulazione su prezzi giornalieri: slippage, gap e costi reali possono peggiorare i risultati"),
]


# =============================================================================
# CONTO DEMO eTORO (v1.3) — solo lettura. Nessun dato del conto nel log o nel report Excel.
# =============================================================================
def leggi_tabella(percorso=TABELLA_SIMBOLI):
    """ticker dei segnali -> riga di tabella_simboli.csv (instrument_id, simbolo_etoro, instrument_id_rth...)."""
    import csv
    with open(percorso, encoding="utf-8") as f:
        return {r["ticker_segnali"]: r for r in csv.DictReader(f)}


def leggi_tabella_eu_hk(percorso=TABELLA_EU_HK):
    """v1.6: titoli RSI(2) di Europa e Hong Kong (condivisa con segnali_eu_hk.py).
    Ritorna una lista di dict: simbolo, instrument_id (int), mercato, gruppo, borsa, inizio_demo (date)."""
    import csv
    with open(percorso, encoding="utf-8") as f:
        righe = list(csv.DictReader(f))
    out = []
    for r in righe:
        out.append({"simbolo": r["simbolo"].strip(), "instrument_id": int(r["instrument_id"]),
                    "mercato": r["mercato"].strip().lower(), "gruppo": r["gruppo"].strip(),
                    "borsa": r["borsa"].strip(), "inizio_demo": pd.Timestamp(r["inizio_demo"].strip()).date()})
    if len({r["instrument_id"] for r in out}) != len(out):
        raise SystemExit("tabella_simboli_eu_hk.csv: instrument_id ripetuti.")
    return out


def avviso_importo(importo):
    """v1.6: testo di avviso se l'importo si scosta di oltre SOGLIA_IMPORTO_PCT dall'importo fisso, altrimenti ''."""
    if IMPORTO_FISSO > 0 and abs(importo - IMPORTO_FISSO) > IMPORTO_FISSO * SOGLIA_IMPORTO_PCT / 100:
        return f"importo {fmt(importo, 0)} $ diverso da {fmt(IMPORTO_FISSO, 0)} $: controllare"
    return ""


def id_per_ticker(riga):
    """Tutti i codici eToro dello strumento (normale e .RTH)."""
    return {int(x) for x in (riga.get("instrument_id"), riga.get("instrument_id_rth")) if x}


def simbolo_operativo(riga):
    """Simbolo da usare su eToro: .RTH se esiste (orario regolare, coincide con Twelvedata), altrimenti normale."""
    if riga.get("instrument_id_rth"):
        return riga["simbolo_rth"], int(riga["instrument_id_rth"])
    return riga["simbolo_etoro"], int(riga["instrument_id"])


def etoro_get(path):
    """GET all'API pubblica eToro con le chiavi demo in sola lettura. Ritorna (json, None) o (None, motivo).
    Non stampa mai chiavi, intestazioni o corpo della risposta."""
    api = (os.environ.get("ETORO_API_KEY") or "").strip()
    user = (os.environ.get("ETORO_USER_KEY") or "").strip()
    if not api or not user:
        return None, "chiavi eToro mancanti"
    import uuid
    try:
        r = requests.get(ETORO_BASE + path, headers={"x-api-key": api, "x-user-key": user,
                                                     "x-request-id": str(uuid.uuid4())}, timeout=30)
    except requests.RequestException as e:
        return None, "rete: " + type(e).__name__
    if r.status_code != 200:
        return None, f"codice {r.status_code}"
    try:
        return r.json(), None
    except ValueError:
        return None, "risposta non leggibile"


def leggi_conto():
    """Ritorna ({'credit': float, 'positions': [...]}, None) oppure (None, motivo)."""
    j, err = etoro_get("/api/v1/trading/info/demo/portfolio")
    if err:
        return None, err
    try:
        cp = j["clientPortfolio"]
        return {"credit": float(cp.get("credit") or 0.0), "positions": list(cp.get("positions") or []),
                "ordini": len(cp.get("ordersForOpen") or []) + len(cp.get("orders") or [])}, None
    except (KeyError, TypeError, ValueError):
        return None, "formato inatteso"


def chiusura_etoro(instrument_id, data):
    """Chiusura giornaliera eToro dello strumento nel giorno 'data' (date). Ritorna (float, None) o (None, motivo)."""
    j, err = etoro_get(f"/api/v1/market-data/instruments/{instrument_id}/history/candles/desc/OneDay/7")
    if err:
        return None, err
    try:
        blocchi = j["candles"]
        for c in (blocchi[0]["candles"] if blocchi else []):
            if c["fromDate"][:10] == f"{data:%Y-%m-%d}":
                return float(c["close"]), None
    except (KeyError, TypeError, ValueError, IndexError):
        return None, "formato inatteso"
    return None, "giorno non presente"


def data_apertura_ny(pos):
    """Giorno di borsa (ora di New York) in cui la posizione è stata aperta."""
    s = str(pos.get("openDateTime") or "")
    try:
        t = pd.Timestamp(s)
        t = t.tz_localize("UTC") if t.tzinfo is None else t
        return t.tz_convert(NY).date()
    except (ValueError, TypeError):
        return None


def piano_conto(segnali, conto, tabella, sedute_di, chiusura_di, scarti_prezzo=None, eu_hk=None):
    """Logica pura (testabile senza rete).
    segnali: lista di dict {ticker, nome, rsi, close, dist} già ordinata per RSI(2) crescente.
    conto: {'credit', 'positions'} letto da eToro. tabella: leggi_tabella().
    sedute_di(ticker, data_apertura) -> sedute trascorse (la seduta d'ingresso conta come 1) o None.
    chiusura_di(ticker) -> ultima chiusura Twelvedata o None.
    scarti_prezzo: {ticker: scarto % eToro vs Twelvedata} (facoltativo).
    eu_hk: leggi_tabella_eu_hk() (v1.6). Le posizioni RSI(2) di Europa e Hong Kong contano nel tetto.
    Ritorna dict con 'azioni' (una per segnale), 'rsi2' (posizioni RSI(2) USA nel conto), 'eu_hk', 'altre', 'riepilogo'."""
    scarti_prezzo = scarti_prezzo or {}
    tab_eu = {r["instrument_id"]: r for r in (eu_hk or [])}
    eu_hk_pos = []
    id2tic = {}
    for tic, riga in tabella.items():
        for i in id_per_ticker(riga):
            id2tic[i] = tic
    inizio = pd.Timestamp(INIZIO_DEMO).date()
    rsi2, altre = [], []
    for p in conto["positions"]:
        iid = int(p.get("instrumentID") or 0)
        tic = id2tic.get(iid)
        if iid in tab_eu:                                  # v1.6: posizione Europa / Hong Kong
            r = tab_eu[iid]
            try:
                t = pd.Timestamp(str(p.get("openDateTime") or ""))
                d_eu = (t.tz_localize("UTC") if t.tzinfo is None else t).date()
            except (ValueError, TypeError):
                d_eu = None
            if (bool(p.get("isBuy")) and int(p.get("leverage") or 1) == 1 and int(p.get("mirrorID") or 0) == 0
                    and d_eu is not None and d_eu >= r["inizio_demo"]):
                imp = float(p.get("amount") or 0)
                eu_hk_pos.append({"simbolo": r["simbolo"], "mercato": r["mercato"], "importo": imp,
                                  "avviso": avviso_importo(imp)})
                continue
        d_ap = data_apertura_ny(p)
        sistema = (tic is not None and bool(p.get("isBuy")) and int(p.get("leverage") or 1) == 1
                   and int(p.get("mirrorID") or 0) == 0 and d_ap is not None and d_ap >= inizio)
        if not sistema:
            altre.append({"instrumentID": iid, "ticker": tic, "importo": float(p.get("amount") or 0)})
            continue
        entrata, sl = float(p.get("openRate") or 0), float(p.get("stopLossRate") or 0)
        sed = sedute_di(tic, d_ap)
        c = chiusura_di(tic)
        R = (c - entrata) / (entrata - sl) if (c is not None and entrata > sl > 0) else None
        avvisi = []
        if p.get("isNoStopLoss") or sl <= 0:
            avvisi.append("SL NON impostato")
        if p.get("isNoTakeProfit") or float(p.get("takeProfitRate") or 0) <= 0:
            avvisi.append("TP NON impostato")
        if avviso_importo(float(p.get("amount") or 0)):
            avvisi.append(avviso_importo(float(p.get("amount") or 0)))
        if sed is None:
            azione = "sedute non calcolabili (dati mancanti): controllare a mano"
        elif sed >= MAX_SEDUTE:
            azione = f"CHIUDERE all'apertura: {MAX_SEDUTE}a seduta già passata"
        elif sed == MAX_SEDUTE - 1:
            azione = f"CHIUDERE domani prima della chiusura USA ({MAX_SEDUTE}a seduta)"
        else:
            azione = "Mantenere (SL e TP impostati)"
        rsi2.append({"ticker": tic, "instrumentID": iid, "data": d_ap, "sedute": sed, "R": R,
                     "importo": float(p.get("amount") or 0), "azione": azione, "avvisi": avvisi})

    investito_tot = sum(float(p.get("amount") or 0) for p in conto["positions"])
    valore = conto["credit"] + investito_tot              # stima: importi investiti, senza P/L non realizzato
    tetto = valore * TETTO_PCT / 100
    espo = sum(x["importo"] for x in rsi2) + sum(x["importo"] for x in eu_hk_pos)
    espo_iniziale = espo
    liquidita = conto["credit"]
    aperti = {x["ticker"] for x in rsi2}
    azioni = []
    for s in segnali:
        riga = tabella.get(s["ticker"])
        a = dict(s)
        a["simbolo"], a["instrument_id"] = simbolo_operativo(riga) if riga else (s["ticker"], None)
        a["quantita"] = IMPORTO_FISSO / s["close"]
        a["sltp_usd"] = IMPORTO_FISSO * s["dist"] / s["close"]
        a["scarto"] = scarti_prezzo.get(s["ticker"])
        if riga is None:
            a["azione"], a["motivo"] = "SALTA", "strumento non presente in tabella_simboli.csv"
        elif s["ticker"] in aperti:
            a["azione"], a["motivo"] = "SALTA", "posizione RSI(2) già aperta"
        elif espo + IMPORTO_FISSO > tetto:
            a["azione"], a["motivo"] = "SALTA", f"tetto del {TETTO_PCT:g}% del conto raggiunto"
        elif liquidita < IMPORTO_FISSO:
            a["azione"], a["motivo"] = "SALTA", "liquidità insufficiente"
        else:
            a["azione"], a["motivo"] = "APRI", ""
            espo += IMPORTO_FISSO
            liquidita -= IMPORTO_FISSO
            aperti.add(s["ticker"])
        azioni.append(a)
    riep = {"valore": valore, "liquidita": conto["credit"], "tetto": tetto,
            "espo_attuale": espo_iniziale, "espo_dopo": espo,
            "n_apri": sum(a["azione"] == "APRI" for a in azioni)}
    return {"azioni": azioni, "rsi2": rsi2, "eu_hk": eu_hk_pos, "altre": altre, "riepilogo": riep}


def testo_conto(piano, quando, conto_ok, motivo_conto=""):
    """Righe del messaggio Telegram (privato). Contiene importi del conto: NON va nel log."""
    righe = []
    az = piano["azioni"] if piano else []
    if az:
        righe.append(f"NUOVI SEGNALI ({len(az)}), dal RSI(2) più basso — apertura USA {quando} (15:30):")
        for k, a in enumerate(az):
            base = f"{k + 1}. {a['azione']} {a['simbolo']} ({a['nome']}) RSI {fmt(a['rsi'], 1)}"
            if a["azione"] == "APRI":
                base += (f": {fmt(IMPORTO_FISSO, 0)} $ (~{fmt(a['quantita'], 2)} az. a ~{fmt(a['close'])})"
                         f" · SL {fmt(a['close'] - a['dist'])} · TP {fmt(a['close'] + a['dist'])}"
                         f" · SL/TP in $ su eToro: ±{fmt(a['sltp_usd'])}")
            else:
                base += f": {a['motivo']}"
            if a.get("scarto") is not None and abs(a["scarto"]) > SOGLIA_SCARTO_PCT:
                base += f" · ATTENZIONE prezzo eToro diverso del {fmt(a['scarto'], 2)}%: controllare"
            righe.append(base)
        righe.append("Se il prezzo eseguito è diverso, tenere le stesse distanze di SL e TP in $.")
    else:
        righe.append("Nessun nuovo segnale da eseguire.")
    righe.append("")
    if not conto_ok:
        righe.append(f"CONTO DEMO NON LETTO ({motivo_conto}): istruzioni senza controllo del conto. "
                     "Verificare a mano posizioni già aperte e liquidità.")
        return righe
    rp = piano["riepilogo"]
    righe.append("CONTO DEMO (solo lettura, valori stimati senza P/L):")
    righe.append(f"Valore ~{fmt(rp['valore'], 0)} $ · liquidità {fmt(rp['liquidita'], 0)} $ · "
                 f"RSI(2) tutti i mercati {fmt(rp['espo_attuale'], 0)} $ ({fmt(100 * rp['espo_attuale'] / rp['valore'], 0) if rp['valore'] else '-'}%)"
                 f" → dopo i nuovi {fmt(rp['espo_dopo'], 0)} $ · tetto {TETTO_PCT:g}% = {fmt(rp['tetto'], 0)} $")
    righe.append(f"Posizioni RSI(2) USA aperte: {len(piano['rsi2'])}")
    for x in sorted(piano["rsi2"], key=lambda x: -(x["sedute"] or 0)):
        sed = "?" if x["sedute"] is None else f"{x['sedute']}/{MAX_SEDUTE}"
        Rt = "" if x["R"] is None else f" · R {'+' if x['R'] >= 0 else ''}{fmt(x['R'], 2)}"
        av = (" · " + ", ".join(x["avvisi"])) if x["avvisi"] else ""
        righe.append(f"- {x['ticker']}: seduta {sed}{Rt} · {fmt(x['importo'], 0)} $ · {x['azione']}{av}")
    eh = piano.get("eu_hk") or []
    righe.append(f"Posizioni RSI(2) Europa/Hong Kong: {len(eh)}"
                 + (f" ({fmt(sum(x['importo'] for x in eh), 0)} $, istruzioni nei messaggi Europa e Hong Kong)" if eh else ""))
    for x in eh:
        righe.append(f"- {x['simbolo']}: {fmt(x['importo'], 0)} $" + (f" · {x['avviso']}" if x["avviso"] else ""))
    righe.append(f"Altre posizioni (non RSI(2), nessuna istruzione): {len(piano['altre'])}")
    return righe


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

    # v1.3: nessun limite di posizioni -> tutti i segnali dell'ultima chiusura sono "pendenti"
    trade, pendenti, _ = portafoglio(dati, 10 ** 6)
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
                           "Sedute trascorse": sedute, "Azione (teorica)": azione})
        elif t["j"] >= n - 10:
            chiusi.append({"Strumento": nome, "Ticker": sym, "Data ingresso": f"{df.time.iloc[t['e']]:%d/%m/%Y}",
                           "Prezzo ingresso": round(t["entrata"], 2), "Data uscita": f"{df.time.iloc[t['j']]:%d/%m/%Y}",
                           "Prezzo uscita": round(t["uscita"], 2), "Motivo": t["motivo"], "R": round(t["R"], 2)})

    # segnali di oggi, dal RSI(2) più basso. v1.3: decide il conto reale, non il portafoglio teorico:
    # ogni strumento con segnale all'ultima chiusura è proposto; se è già nel conto diventa SALTA.
    oggi_sig = [{"nome": n, "i": len(df) - 1, "rsi": float(df.rsi2.values[-1])}
                for n, df in dati.items() if df.time.iloc[-1].date() == ultima and bool(df.segnale.values[-1])]
    segnali = []
    for p in sorted(oggi_sig, key=lambda x: x["rsi"]):
        df = dati[p["nome"]]; last = df.iloc[p["i"]]
        segnali.append({"ticker": UNIVERSO[p["nome"]][0], "nome": p["nome"], "classe": UNIVERSO[p["nome"]][2],
                        "rsi": float(p["rsi"]), "close": float(last.close), "dist": K_ATR * float(last.atr20),
                        "data": last.time})

    # controllo della chiusura con eToro (solo dati di mercato, solo per gli strumenti con segnale)
    tabella = leggi_tabella()
    scarti, err_prezzi = {}, 0
    for s in segnali:
        riga = tabella.get(s["ticker"])
        if not riga:
            continue
        _, iid = simbolo_operativo(riga)
        ce, err = chiusura_etoro(iid, s["data"].date())
        if err:
            err_prezzi += 1
            continue
        scarti[s["ticker"]] = 100 * (ce - s["close"]) / s["close"]

    # conto demo (solo lettura)
    tic2nome = {v[0]: k for k, v in UNIVERSO.items()}

    def sedute_di(tic, d):
        df = dati.get(tic2nome.get(tic))
        if df is None or d is None:
            return None
        n = int((df.time.dt.date >= d).sum())
        return n if n > 0 else None

    def chiusura_di(tic):
        df = dati.get(tic2nome.get(tic))
        return None if df is None else float(df.close.iloc[-1])

    conto, motivo_conto = leggi_conto()
    conto_ok = conto is not None
    piano = piano_conto(segnali, conto if conto_ok else {"credit": float("inf"), "positions": []},
                        tabella, sedute_di, chiusura_di, scarti, leggi_tabella_eu_hk())

    # report Excel: solo dati di mercato e regole (nessun dato del conto: il report è un artifact pubblico)
    S = pd.DataFrame([{
        "Strumento": a["nome"], "Ticker": a["ticker"], "Simbolo eToro": a["simbolo"], "Classe": a["classe"],
        "Data segnale": f"{a['data']:%d/%m/%Y}", "RSI(2)": round(a["rsi"], 1),
        "Entrata indicativa (chiusura)": round(a["close"], 2), "SL": round(a["close"] - a["dist"], 2),
        "TP": round(a["close"] + a["dist"], 2), "Distanza SL/TP ($)": round(a["dist"], 2),
        "Distanza %": round(100 * a["dist"] / a["close"], 1), "Importo $": round(IMPORTO_FISSO, 0),
        "Quantità indicativa": round(a["quantita"], 4), "SL/TP in $ su eToro": round(a["sltp_usd"], 2),
        "Scarto chiusura eToro %": None if a["scarto"] is None else round(a["scarto"], 2),
        "Azione": f"COMPRARE all'apertura USA {quando} se il messaggio Telegram dice APRI"}
        for a in piano["azioni"]]) if piano["azioni"] else \
        pd.DataFrame([{"Strumento": "Nessun segnale oggi", "Azione": "nessuna"}])
    A = pd.DataFrame(aperte) if aperte else pd.DataFrame([{"Strumento": "Nessuna posizione teorica aperta"}])
    Cz = pd.DataFrame(chiusi) if chiusi else pd.DataFrame([{"Strumento": "Nessun trade chiuso negli ultimi 10 giorni"}])

    os.makedirs(OUT_DIR, exist_ok=True)
    out = os.path.join(OUT_DIR, f"Segnali_RSI2_{adesso:%Y%m%d_%H%M}.xlsx")
    scrivi_excel(out, {"Segnali operativi": S, "Posizioni teoriche": A, "Chiusi ultimi 10 gg": Cz,
                       "Dati caricati": caricati,
                       "Regole": pd.DataFrame(REGOLE_TESTO, columns=["Voce", "Regola"])})
    log(f"Report: {out}")

    testa = [f"Segnali RSI(2) v{VERSIONE} — chiusura USA del {ultima:%d/%m/%Y}",
             f"Importo fisso {fmt(IMPORTO_FISSO, 0)} $ · tetto RSI(2) {TETTO_PCT:g}% del conto",
             f"Strumenti analizzati: {len(dati)}/{len(UNIVERSO)}", ""]
    if in_ritardo:
        testa += ["ATTENZIONE: messaggio IN RITARDO, l'apertura USA di oggi è già passata. "
                  "Il prezzo attuale può essere lontano dall'entrata indicata: se lo è, saltare il segnale.", ""]
    testo = "\n".join(testa + testo_conto(piano, quando, conto_ok, motivo_conto)
                      + ["", STORICO_RIGA, "Strategia NON validata: solo conto demo."])
    # log pubblico: nessun importo né posizione del conto
    log("\n".join(testa))
    log(f"Segnali: {len(segnali)} ({', '.join(s['ticker'] for s in segnali) or 'nessuno'})")
    log(f"Controllo prezzi eToro: {len(scarti)} confrontati, {err_prezzi} non disponibili, "
        f"{sum(abs(v) > SOGLIA_SCARTO_PCT for v in scarti.values())} oltre {SOGLIA_SCARTO_PCT:g}%")
    log("Conto demo: " + ("letto" if conto_ok else f"NON letto ({motivo_conto})"))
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
            rsi_sig = float(df.rsi2.values[t["i"]])
            righe.append({"Strumento": nome, "Ticker": sym, "Classe": cls,
                          "RSI(2) al segnale": round(rsi_sig, 2), "Fascia RSI": fascia_rsi(rsi_sig),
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
    FQ = frequenze(T)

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
                       "Frequenza TP per fascia": FQ,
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
             f"Storico ottimistico, non è una previsione.\n\n"
             "FREQUENZA TP per fascia RSI(2), tutte le classi (TP% · vincenti% · R medio · casi):\n"
             + "\n".join(f"{r['Fascia RSI']}: {fmt(r['TP %'], 1)}% · {fmt(r['Vincenti %'], 1)}% · "
                         f"{fmt(r['Expectancy R'], 3)} R · {int(r['Casi'])}"
                         for _, r in FQ[FQ.Classe == "Tutte"].iterrows()))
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
    # v1.4: fasce di RSI(2) e tabella delle frequenze su trade finti
    Tf = pd.DataFrame({"Classe": ["Azione USA"] * 4 + ["ETF indice"] * 2,
                       "Fascia RSI": [fascia_rsi(x) for x in (1.0, 1.5, 3.0, 7.0, 1.0, 9.9)],
                       "Ingresso": pd.to_datetime(["2010-01-01", "2012-01-01", "2014-01-01", "2016-01-01",
                                                   "2018-01-01", "2020-01-01"]),
                       "Motivo": ["TP", "SL", "TP (gap)", f"{MAX_SEDUTE} sedute", "TP", "SL (gap)"],
                       "R": [1.0, -1.0, 1.2, 0.3, 1.0, -1.4]})
    F = frequenze(Tf)
    g = F[(F.Classe == "Tutte") & (F["Fascia RSI"] == "RSI < 2")].iloc[0]
    ok_fq = (fascia_rsi(1.99) == "RSI < 2" and fascia_rsi(2.0) == "RSI 2-5" and fascia_rsi(9.99) == "RSI 5-10"
             and int(g["Casi"]) == 3 and abs(g["TP %"] - 66.7) < 0.05 and abs(g["Vincenti %"] - 66.7) < 0.05
             and int(F[(F.Classe == "Tutte") & (F["Fascia RSI"] == "Tutte le fasce")].iloc[0]["Casi"]) == 6)
    ok_fq = ok_fq and "6.477" in STORICO_RIGA and "non è una previsione" in STORICO_RIGA
    log(f"Test fasce RSI e frequenze TP: {'OK' if ok_fq else 'KO'}")

    # v1.3: logica del conto su un conto finto (nessuna chiamata API)
    ok_conto = True
    try:
        tab = leggi_tabella()
        ok_tab = len(tab) == 46 and tab["CVX"]["instrument_id"] == "1014" and simbolo_operativo(tab["HD"]) == ("HD.RTH", 8772)
        log(f"Test tabella simboli (46 righe, CVX=1014, HD->HD.RTH): {'OK' if ok_tab else 'KO'}")
        ok_conto &= ok_tab
        jnj = {"instrumentID": 2877, "isBuy": True, "leverage": 1, "mirrorID": 0, "openDateTime": "2026-12-11T14:30:04Z",
               "openRate": 255.0, "stopLossRate": 242.46, "takeProfitRate": 267.54, "amount": 6226.0}
        ko_vecchia = {"instrumentID": 1024, "isBuy": True, "leverage": 5, "mirrorID": 0,
                      "openDateTime": "2026-07-08T11:39:39Z", "openRate": 85.1, "stopLossRate": 76.6, "amount": 100.0}
        aapl_vecchia = {"instrumentID": 1001, "isBuy": True, "leverage": 1, "mirrorID": 0,
                        "openDateTime": "2026-09-16T18:07:57Z", "openRate": 333.9, "stopLossRate": 267.4, "amount": 50.0}
        sg = [{"ticker": "JNJ", "nome": "Johnson & Johnson", "rsi": 2.0, "close": 260.0, "dist": 12.0},
              {"ticker": "COST", "nome": "Costco", "rsi": 3.0, "close": 1000.0, "dist": 40.0},
              {"ticker": "CVX", "nome": "Chevron", "rsi": 4.0, "close": 200.0, "dist": 8.0},
              {"ticker": "ZZZ", "nome": "Sconosciuto", "rsi": 5.0, "close": 10.0, "dist": 1.0}]
        sed = lambda tic, d: 9 if (tic == "JNJ" and str(d) == "2026-12-11") else None
        chi = lambda tic: 260.0 if tic == "JNJ" else None
        # 1) conto capiente: JNJ già aperta, COST e CVX APRI, ZZZ non in tabella
        p1 = piano_conto(sg, {"credit": 33000.0, "positions": [jnj, ko_vecchia, aapl_vecchia]}, tab, sed, chi, {"COST": 0.8})
        az1 = [(a["ticker"], a["azione"]) for a in p1["azioni"]]
        r = p1["rsi2"][0] if p1["rsi2"] else {}
        ok1 = (az1 == [("JNJ", "SALTA"), ("COST", "APRI"), ("CVX", "APRI"), ("ZZZ", "SALTA")]
               and len(p1["rsi2"]) == 1 and len(p1["altre"]) == 2 and r.get("azione", "").startswith("CHIUDERE domani")
               and abs(r.get("R", 0) - 5 / 12.54) < 1e-9 and p1["azioni"][1]["simbolo"] == "COST.RTH"
               and abs(p1["azioni"][1]["quantita"] - 1.0) < 1e-9 and abs(p1["azioni"][2]["sltp_usd"] - 40.0) < 1e-9)
        log(f"Test conto 1 (già aperta, APRI, posizioni vecchie a parte, 9a seduta, R): {'OK' if ok1 else 'KO'} {az1}")
        # 2) liquidità per un solo acquisto (conto grande ma investito in vecchie posizioni: il tetto non scatta)
        p2 = piano_conto(sg[1:3], {"credit": 1500.0, "positions": [dict(ko_vecchia, amount=20000.0)]}, tab, sed, chi)
        ok2 = [a["azione"] for a in p2["azioni"]] == ["APRI", "SALTA"] and "liquidità" in p2["azioni"][1]["motivo"]
        log(f"Test conto 2 (liquidità insufficiente per il secondo): {'OK' if ok2 else 'KO'}")
        # 3) tetto 75%: 6.226 $ già investiti su un conto da 7.226 $ -> nessun nuovo acquisto
        p3 = piano_conto(sg[1:2], {"credit": 1000.0, "positions": [jnj]}, tab, sed, chi)
        ok3 = p3["azioni"][0]["azione"] == "SALTA" and "tetto" in p3["azioni"][0]["motivo"]
        log(f"Test conto 3 (tetto {TETTO_PCT:g}% raggiunto): {'OK' if ok3 else 'KO'}")
        # 5) v1.6: conto 2.300 $, tetto 1.725 $: con SAP.DE (1.000 $) nel tetto COST va SALTA; senza tabella EU sarebbe APRI
        eu = leggi_tabella_eu_hk()
        ok_eu_tab = (len(eu) == 26 and sum(r["mercato"] == "eu" for r in eu) == 21
                     and sum(r["mercato"] == "hk" for r in eu) == 5)
        sap_de = {"instrumentID": 1202, "isBuy": True, "leverage": 1, "mirrorID": 0, "amount": 1000.0,
                  "openDateTime": "2026-12-21T08:05:00Z"}
        sie_vecchia = {"instrumentID": 1200, "isBuy": True, "leverage": 1, "mirrorID": 0, "amount": 100.0,
                       "openDateTime": "2026-12-01T08:05:00Z"}
        p5 = piano_conto(sg[1:2], {"credit": 1200.0, "positions": [sap_de, sie_vecchia]}, tab, sed, chi, None, eu)
        p5b = piano_conto(sg[1:2], {"credit": 1200.0, "positions": [sap_de, sie_vecchia]}, tab, sed, chi)
        ok5 = (ok_eu_tab and len(p5["eu_hk"]) == 1 and p5["eu_hk"][0]["simbolo"] == "SAP.DE" and len(p5["altre"]) == 1
               and abs(p5["riepilogo"]["espo_attuale"] - 1000) < 1e-9 and p5["azioni"][0]["azione"] == "SALTA"
               and "tetto" in p5["azioni"][0]["motivo"] and p5b["azioni"][0]["azione"] == "APRI")
        log(f"Test conto 5 (v1.6: tabella EU/HK 26 titoli, SAP.DE nel tetto, SIE.DE vecchia tra le altre): "
            f"{'OK' if ok5 else 'KO'}")
        t5 = "\n".join(testo_conto(p5, "di domani", True))
        ok6 = ("Posizioni RSI(2) Europa/Hong Kong: 1" in t5 and "- SAP.DE: 1.000 $" in t5
               and avviso_importo(6226.0).startswith("importo 6.226 $ diverso") and avviso_importo(1080.0) == ""
               and avviso_importo(1150.0) != "" and "6.226 $ diverso" in "\n".join(testo_conto(p1, "di domani", True)))
        log(f"Test conto 6 (v1.6: riga Europa/Hong Kong, avviso importo oltre {SOGLIA_IMPORTO_PCT:g}%): {'OK' if ok6 else 'KO'}")
        ok_conto &= ok5 and ok6
        t = "\n".join(testo_conto(p1, "di domani", True))
        ok4 = "APRI COST.RTH" in t and "ATTENZIONE prezzo eToro" in t and "CHIUDERE domani" in t
        log(f"Test testo del messaggio: {'OK' if ok4 else 'KO'}")
        ok_conto &= ok1 and ok2 and ok3 and ok4
    except Exception as e:
        ok_conto = False
        log(f"Test conto: ERRORE {type(e).__name__}: {e}")
    if errori or not ok_rsi or not ok_sim or not pend or not ok_port or not ok_conto or not ok_fq:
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
