#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
screening_cloud.py - v1.1 - SCREENING TITOLI MENSILE (versione GitHub Actions)

Deriva da screening_paniere_v4.py: PARAMETRI, metriche, filtri e scelta del paniere sono identici.
Cambia solo il contorno, per non dipendere piu' dal PC:
  - candidati letti da candidati.csv (non piu' scritti dentro il codice);
  - chiavi lette dall'ambiente (Secrets di GitHub), mai scritte nel log;
  - fonti in ordine: Twelvedata (solo titoli USA) -> Yahoo -> eToro;
  - si usano solo sedute CHIUSE (esclusa la data di oggi, fuso Europe/Rome);
  - se i dati sono insufficienti i CSV precedenti NON vengono toccati e stato.json dice ok = false.

ATTENZIONE, prezzi eToro: NON rettificati per dividendi e azioni gratuite (esempio reale: Air Liquide,
1 azione gratuita ogni 10 nel giugno 2026 -> performance 12 mesi 19% invece di 38%).
Per questo eToro e' solo la riserva, e i titoli che la usano sono elencati in stato.json.

OSSERVAZIONE (v1.1): in candidati.csv la colonna "stato" vale "attivo" oppure "osservazione".
  - attivo escluso dai filtri per 2 mesi di fila -> stato.json lo propone per l'osservazione;
  - in osservazione: non entra nel paniere, ma viene misurato ogni mese con gli stessi filtri;
    appena li supera, stato.json lo propone per il ripescaggio tra gli attivi dal mese dopo.
  Lo script propone soltanto: la colonna la cambia l'attivita' mensile di Claude (o Mony a mano).

Uso:  python screening_cloud.py auto      primo martedi' del mese (o domenica/lunedi' prima); altrimenti esce
      python screening_cloud.py manuale   esegue subito
      python screening_cloud.py selftest  controlli della logica, senza rete
Simulazione didattica: non e' un consiglio di investimento.
"""
import csv, datetime as dt, json, math, os, re, shutil, sys, time, traceback, uuid
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

VERSIONE = "1.1"

# ----------- PARAMETRI (identici alla v4: non modificarli per far entrare un titolo) -----------
MAX_VOL         = 30.0
MAX_DD          = -25.0
HYPE_DIST_SMA50 = 12.0
HYPE_RSI        = 75.0
TOP_N           = 6
MAX_PER_SECTOR  = 2
MAX_CORR        = 0.70
STOP_SIGMA      = 2.0
STOP_MIN, STOP_MAX = 6.0, 20.0
RISK_EUR        = 10.0
COOLDOWN_DAYS   = 28
MESI_ESCLUSO    = 2      # mesi consecutivi di esclusione dai filtri prima dell'osservazione
MAX_OSSERVAZIONE = 15

# ----------- parametri tecnici -----------
MIN_PUNTI    = 230      # sedute minime per usare una fonte (come v4)
MIN_COPERTI  = 0.60     # sotto il 60% di candidati con dati il run e' considerato fallito
MAX_ETA_DATI = 7        # giorni: una serie ferma da piu' tempo viene scartata
TD_SLEEP, POLY_SLEEP = 8, 13
TD_URL   = "https://api.twelvedata.com/time_series"
POLY_URL = "https://api.polygon.io/v2/aggs/ticker/{t}/range/1/day/{a}/{b}"
ETORO    = "https://public-api.etoro.com"
CHIAVI   = ("TWELVEDATA_API_KEY", "POLYGON_API_KEY", "ETORO_API_KEY", "ETORO_USER_KEY",
            "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")

QUI       = os.path.dirname(os.path.abspath(__file__))
RISULTATI = os.path.join(QUI, "risultati")
ARCHIVIO  = os.path.join(QUI, "archivio")
OGGI      = dt.datetime.now(ZoneInfo("Europe/Rome")).date()
START     = OGGI - dt.timedelta(days=420)
RIGHE_LOG = []


def env(nome):
    return os.environ.get(nome, "").strip()


def pulisci(testo):
    """Toglie le chiavi da qualsiasi testo: il log finisce in un repository pubblico."""
    testo = str(testo)
    for n in CHIAVI:
        v = env(n)
        if v:
            testo = testo.replace(v, "***")
    return testo


def log(m=""):
    m = pulisci(m)
    RIGHE_LOG.append(m)
    print(m, flush=True)


# ----------- CANDIDATI -----------
def leggi_candidati(percorso):
    with open(percorso, encoding="utf-8-sig", newline="") as f:
        righe = [{k: (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(f)]
    return controlla_candidati(righe)


def controlla_candidati(righe):
    errori, visti = [], set()
    for i, r in enumerate(righe, 2):
        s = r.get("simbolo", "")
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,14}", s):
            errori.append("riga %d: simbolo non valido" % i)
        if s in visti:
            errori.append("riga %d: %s ripetuto" % (i, s))
        visti.add(s)
        if not r.get("settore"):
            errori.append("riga %d: settore mancante" % i)
        for c in ("twelvedata", "polygon"):
            if r.get(c) and not re.fullmatch(r"[A-Z0-9.\-]{1,15}", r[c]):
                errori.append("riga %d: %s non valido" % (i, c))
        if r.get("etoro_id") and not r["etoro_id"].isdigit():
            errori.append("riga %d: etoro_id deve essere un numero" % i)
        r["stato"] = r.get("stato") or "attivo"
        if r["stato"] not in ("attivo", "osservazione"):
            errori.append("riga %d: stato deve essere attivo oppure osservazione" % i)
    attivi = sum(r["stato"] == "attivo" for r in righe)
    if not 5 <= attivi <= 25:
        errori.append("servono da 5 a 25 candidati attivi, trovati %d" % attivi)
    if len(righe) - attivi > MAX_OSSERVAZIONE:
        errori.append("massimo %d titoli in osservazione, trovati %d" % (MAX_OSSERVAZIONE, len(righe) - attivi))
    if errori:
        raise ValueError("candidati.csv: " + "; ".join(errori))
    return righe


# ----------- FONTI DATI -----------
def rifinisci(s, nome):
    """Solo sedute chiuse, giorni feriali, finestra di 420 giorni; None se la serie non basta."""
    if s is None or not len(s):
        return None
    s = s[~s.index.duplicated(keep="last")].sort_index()
    s = s[(s.index >= pd.Timestamp(START)) & (s.index < pd.Timestamp(OGGI)) & (s.index.dayofweek < 5)]
    s = s[s > 0].dropna()
    if len(s) <= MIN_PUNTI:
        log("    %s: solo %d sedute, non bastano" % (nome, len(s)))
        return None
    if (OGGI - s.index[-1].date()).days > MAX_ETA_DATI:
        log("    %s: dati fermi al %s, scartati" % (nome, s.index[-1].date()))
        return None
    return s


def da_twelvedata(symbol):
    if not symbol or not env("TWELVEDATA_API_KEY"):
        return None
    for tentativo in range(2):
        try:
            j = requests.get(TD_URL, params={"symbol": symbol, "interval": "1day",
                             "start_date": START.isoformat(), "end_date": OGGI.isoformat(),
                             "outputsize": 5000, "apikey": env("TWELVEDATA_API_KEY")}, timeout=30).json()
            if j.get("code") == 429 and tentativo == 0:
                log("    Twelvedata: limite al minuto, attendo 65 s")
                time.sleep(65)
                continue
            time.sleep(TD_SLEEP)
            if j.get("status") == "error" or "values" not in j:
                log("    Twelvedata: errore %s" % j.get("code", "?"))
                return None
            df = pd.DataFrame(j["values"])
            s = pd.Series(df["close"].astype(float).values, index=pd.to_datetime(df["datetime"]))
            return rifinisci(s, "Twelvedata")
        except Exception as e:
            log("    Twelvedata: " + type(e).__name__)
            return None
    return None


def da_yahoo(symbol):
    import yfinance as yf
    for tentativo in range(3):
        try:
            df = yf.download(symbol, start=START.isoformat(), end=(OGGI + dt.timedelta(days=1)).isoformat(),
                             progress=False, auto_adjust=True, threads=False)
            if df is not None and not df.empty:
                c = df["Close"]
                s = (c.iloc[:, 0] if isinstance(c, pd.DataFrame) else c).dropna().astype(float)
                s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
                time.sleep(2)
                return rifinisci(s, "Yahoo")
            motivo = "nessun dato"
        except Exception as e:
            motivo = type(e).__name__
        if tentativo < 2:
            time.sleep(15 * (tentativo + 1))
    log("    Yahoo: %s per %s dopo 3 tentativi" % (motivo, symbol))
    return None


def da_etoro(iid):
    if not iid or not env("ETORO_API_KEY") or not env("ETORO_USER_KEY"):
        return None
    url = ETORO + "/api/v1/market-data/instruments/%d/history/candles/desc/OneDay/330" % int(iid)
    for tentativo in range(3):
        try:
            r = requests.get(url, timeout=60, headers={"x-api-key": env("ETORO_API_KEY"),
                             "x-user-key": env("ETORO_USER_KEY"), "x-request-id": str(uuid.uuid4())})
            if r.status_code == 429 and tentativo < 2:
                time.sleep(61)
                continue
            if r.status_code != 200:
                log("    eToro: codice %d" % r.status_code)
                return None
            lista = r.json()["candles"][0]["candles"]
            s = pd.Series([float(c["close"]) for c in lista],
                          index=pd.to_datetime([c["fromDate"][:10] for c in lista]))
            time.sleep(1)
            return rifinisci(s, "eToro")
        except Exception as e:
            if tentativo == 2:
                log("    eToro: " + type(e).__name__)
            else:
                time.sleep(5)
    return None


def da_polygon(symbol):
    if not symbol or not env("POLYGON_API_KEY"):
        return None
    try:
        r = requests.get(POLY_URL.format(t=symbol, a=START.isoformat(), b=OGGI.isoformat()),
                         params={"adjusted": "true", "sort": "asc", "limit": 50000,
                                 "apiKey": env("POLYGON_API_KEY")}, timeout=30)
        time.sleep(POLY_SLEEP)
        if r.status_code != 200:
            log("    Polygon: codice %d" % r.status_code)
            return None
        lista = r.json().get("results") or []
        if not lista:
            return None
        s = pd.Series([float(x["c"]) for x in lista],
                      index=pd.to_datetime([x["t"] for x in lista], unit="ms").normalize())
        return rifinisci(s, "Polygon")
    except Exception as e:
        log("    Polygon: " + type(e).__name__)
        return None


# ----------- METRICHE (identiche alla v4) -----------
def rsi14(s):
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    return float((100 - 100 / (1 + up / dn)).iloc[-1])


def metrics(s):
    y = s.iloc[-252:] if len(s) >= 252 else s
    lr = np.log(y / y.shift(1)).dropna()
    vol = float(lr.std() * math.sqrt(252) * 100)
    sma50, sma200 = float(s.rolling(50).mean().iloc[-1]), float(s.rolling(200).mean().iloc[-1])
    last = float(s.iloc[-1])
    mom_12_1 = float(y.iloc[-22] / y.iloc[0] - 1) * 100 if len(y) > 30 else np.nan
    return {"perf_12m_%": float(y.iloc[-1] / y.iloc[0] - 1) * 100,
            "mom_12_1_%": mom_12_1,
            "max_drawdown_%": float((y / y.cummax() - 1).min()) * 100,
            "vol_annua_%": vol, "sma50": sma50, "sma200": sma200, "ultimo": last,
            "dist_sma50_%": (last / sma50 - 1) * 100, "rsi14": rsi14(s)}


def stop_pct(vol_annua):
    return float(np.clip(STOP_SIGMA * vol_annua / math.sqrt(12), STOP_MIN, STOP_MAX))


def leggi_cooldown(percorso):
    if not os.path.exists(percorso):
        return {}
    df = pd.read_csv(percorso)
    out = {}
    for t, d in zip(df["ticker"], df["data"]):          # vale lo stop piu' recente
        t, d = str(t).strip(), pd.to_datetime(d).date()
        out[t] = max(d, out.get(t, d))
    return out


# ----------- FILTRI E PANIERE (identici alla v4) -----------
def esito_filtri(m, sym, cool):
    if m["perf_12m_%"] <= 0:
        return "ESCLUSO: crescita 12m non positiva"
    if not (m["ultimo"] > m["sma200"] and m["sma50"] > m["sma200"]):
        return "ESCLUSO: trend non confermato (SMA50/SMA200)"
    if m["vol_annua_%"] > MAX_VOL:
        return f"ESCLUSO: volatilità {m['vol_annua_%']:.0f}% > {MAX_VOL:.0f}%"
    if m["max_drawdown_%"] < MAX_DD:
        return f"ESCLUSO: drawdown {m['max_drawdown_%']:.0f}% oltre {MAX_DD:.0f}%"
    if sym in cool and (OGGI - cool[sym]).days < COOLDOWN_DAYS:
        return f"ESCLUSO: cooldown dopo stop del {cool[sym]}"
    if m["dist_sma50_%"] > HYPE_DIST_SMA50 or m["rsi14"] > HYPE_RSI:
        return "IN ATTESA: prezzo esteso (attendere un ritracciamento)"
    return "IDONEO"


def escluso_dai_filtri(esito):
    """Vero solo per i filtri su prezzo e trend: cooldown, settore, correlazione e attesa non contano."""
    return str(esito).startswith("ESCLUSO") and "cooldown" not in str(esito)


def mesi_esclusi(sym, esito_oggi, mese, archivio):
    """Quanti mesi di fila, compreso questo, il titolo e' escluso dai filtri (un mese senza archivio interrompe)."""
    if not escluso_dai_filtri(esito_oggi):
        return 0
    n, (a, m) = 1, map(int, mese.split("-"))
    while n < 24:
        a, m = (a - 1, 12) if m == 1 else (a, m - 1)
        try:
            prec = pd.read_csv(os.path.join(archivio, "%d-%02d" % (a, m), "risultati_screening.csv")).set_index("ticker")
        except (OSError, ValueError, KeyError):
            break
        if sym not in prec.index or not escluso_dai_filtri(prec.loc[sym, "esito"]):
            break
        n += 1
    return n


def osserva(data, fonte, sector, cool):
    """Titoli in osservazione: stessi filtri degli attivi, ma mai nel paniere."""
    rows = []
    for sym, s in data.items():
        m = metrics(s)
        esito = esito_filtri(m, sym, cool)
        m.update(ticker=sym, settore=sector[sym], fonte=fonte[sym], ultima_seduta=str(s.index[-1].date()), esito=esito,
                 ripescabile="si" if esito == "IDONEO" or esito.startswith("IN ATTESA") else "no")
        rows.append(m)
    return pd.DataFrame(rows, columns=["ticker", "ripescabile", "esito", "settore", "fonte", "perf_12m_%", "mom_12_1_%",
                                       "max_drawdown_%", "vol_annua_%", "dist_sma50_%", "rsi14", "ultimo", "sma50",
                                       "sma200", "ultima_seduta"]).set_index("ticker")


def seleziona(data, fonte, sector, cool):
    rows = []
    for sym, s in data.items():
        m = metrics(s)
        m.update(ticker=sym, fonte=fonte[sym], settore=sector[sym], ultima_seduta=str(s.index[-1].date()))
        m["esito"] = esito_filtri(m, sym, cool)
        m["score_rischio_rend"] = m["mom_12_1_%"] / m["vol_annua_%"] if m["vol_annua_%"] > 0 else np.nan
        rows.append(m)
    df = pd.DataFrame(rows).set_index("ticker").sort_values("score_rischio_rend", ascending=False)

    rets = pd.DataFrame({k: np.log(v / v.shift(1)) for k, v in data.items()}).iloc[-126:]
    chosen = []
    for sym in df[df["esito"] == "IDONEO"].index:
        if len(chosen) >= TOP_N:
            df.loc[sym, "esito"] = f"IDONEO (fuori dai primi {TOP_N})"; continue
        if sum(sector[c] == sector[sym] for c in chosen) >= MAX_PER_SECTOR:
            df.loc[sym, "esito"] = f"SCARTATO: già {MAX_PER_SECTOR} titoli nel settore"; continue
        cm = [rets[[sym, c]].dropna().corr().iloc[0, 1] for c in chosen]
        if cm and max(cm) > MAX_CORR:
            df.loc[sym, "esito"] = f"SCARTATO: correlazione {max(cm):.2f} con un titolo già scelto"; continue
        chosen.append(sym); df.loc[sym, "esito"] = "PANIERE"

    for sym in df.index:
        sp = stop_pct(df.loc[sym, "vol_annua_%"])
        sig_m = df.loc[sym, "vol_annua_%"] / math.sqrt(12) / 100
        p = df.loc[sym, "ultimo"]
        df.loc[sym, "stop_%"] = round(sp, 1)
        df.loc[sym, "prezzo_stop"] = round(p * (1 - sp / 100), 4)
        df.loc[sym, "esposizione_€"] = round(RISK_EUR / (sp / 100), 0)
        df.loc[sym, "range68_30gg"] = f"{p*math.exp(-sig_m):.2f} – {p*math.exp(sig_m):.2f}"
        df.loc[sym, "range95_30gg"] = f"{p*math.exp(-2*sig_m):.2f} – {p*math.exp(2*sig_m):.2f}"
    return df, chosen


COLS = ["esito", "settore", "fonte", "perf_12m_%", "mom_12_1_%", "max_drawdown_%", "vol_annua_%",
        "dist_sma50_%", "rsi14", "score_rischio_rend", "ultimo", "stop_%", "prezzo_stop",
        "esposizione_€", "range68_30gg", "range95_30gg", "sma50", "sma200", "ultima_seduta"]


# ----------- CALENDARIO E STATO -----------
def bersaglio(giorno):
    """Primo martedi' del mese se cade oggi o entro 2 giorni (run di riserva della domenica); altrimenti None."""
    mar = giorno + dt.timedelta(days=(1 - giorno.weekday()) % 7)
    return mar if mar.day <= 7 and (mar - giorno).days <= 2 else None


def gia_fatto(stato, giorno, mar):
    """Martedi' vale solo un run di martedi'; prima basta un qualsiasi run riuscito per quel mese."""
    if not stato.get("ok") or stato.get("mese") != mar.strftime("%Y-%m"):
        return False
    return giorno != mar or stato.get("data_run") == mar.isoformat()


def leggi_stato():
    try:
        with open(os.path.join(RISULTATI, "stato.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def scrivi_stato(st):
    os.makedirs(RISULTATI, exist_ok=True)
    with open(os.path.join(RISULTATI, "stato.json"), "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)


def scrivi_log():
    os.makedirs(RISULTATI, exist_ok=True)
    with open(os.path.join(RISULTATI, "log_ultimo_run.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(RIGHE_LOG) + "\n")


def telegram(testo):
    if not env("TELEGRAM_BOT_TOKEN") or not env("TELEGRAM_CHAT_ID"):
        return
    try:
        requests.post("https://api.telegram.org/bot%s/sendMessage" % env("TELEGRAM_BOT_TOKEN"),
                      data={"chat_id": env("TELEGRAM_CHAT_ID"), "text": pulisci(testo)}, timeout=30)
    except requests.RequestException as e:
        log("Telegram: " + type(e).__name__)


# ----------- ESECUZIONE -----------
def esegui(mese, tipo):
    cand = leggi_candidati(os.path.join(QUI, "candidati.csv"))
    log("Screening %s | versione %s | run %s | oggi %s (Europe/Rome)" % (mese, VERSIONE, tipo, OGGI))
    log("Finestra dati: %s -> ultima seduta chiusa prima di oggi" % START)
    log("Chiavi presenti: " + ", ".join(n for n in CHIAVI[:4] if env(n)) + "\n")

    data, fonte, mancanti = {}, {}, []
    for i, r in enumerate(cand, 1):
        sym = r["simbolo"]
        log("[%2d/%d] %s" % (i, len(cand), sym))
        for nome, f, arg in (("TwelveData", da_twelvedata, r.get("twelvedata")),
                             ("yfinance", da_yahoo, sym), ("eToro", da_etoro, r.get("etoro_id"))):
            s = f(arg) if arg else None
            if s is not None:
                data[sym], fonte[sym] = s, nome
                log("    %s: %d sedute fino al %s" % (nome, len(s), s.index[-1].date()))
                break
        else:
            mancanti.append(sym)
            log("    [ESCLUSO] nessuna fonte disponibile")
    attivi = [r["simbolo"] for r in cand if r["stato"] == "attivo"]
    in_oss = [r["simbolo"] for r in cand if r["stato"] == "osservazione"]
    data_oss = {s: data.pop(s) for s in in_oss if s in data}
    if len(data) < MIN_COPERTI * len(attivi):
        raise RuntimeError("dati per soli %d candidati attivi su %d" % (len(data), len(attivi)))

    sector = {r["simbolo"]: r["settore"] for r in cand}
    cool = leggi_cooldown(os.path.join(QUI, "storico_stop.csv"))
    df, chosen = seleziona(data, fonte, sector, cool)
    oss = osserva(data_oss, fonte, sector, cool)
    esclusi = {s: mesi_esclusi(s, df.loc[s, "esito"], mese, ARCHIVIO) for s in df.index}
    esclusi = {s: n for s, n in esclusi.items() if n}
    da_osservare = [s for s, n in esclusi.items() if n >= MESI_ESCLUSO]
    da_ripescare = oss.index[oss["ripescabile"] == "si"].tolist()
    pan = df.loc[chosen, COLS]
    log("\n=== SCREENING (ordinato per rendimento/rischio) ===")
    log(df[["esito", "fonte", "perf_12m_%", "max_drawdown_%", "vol_annua_%", "dist_sma50_%", "rsi14"]]
        .round(1).to_string())
    log("\n=== PANIERE FINALE (%d titoli) ===" % len(chosen))
    if len(chosen) < TOP_N:
        log("(!) Solo %d titoli superano tutti i filtri: il paniere NON viene completato con titoli scartati."
            % len(chosen))
    if chosen:
        log(pan[["settore", "stop_%", "prezzo_stop", "esposizione_€", "range95_30gg"]].to_string())
    log("\nesposizione_€ = importo da investire SENZA LEVA per perdere circa %.0f € allo stop." % RISK_EUR)
    log("range95_30gg = oscillazione 'normale' a 30 giorni (drift zero): NON è una previsione.")

    log("\n=== CANDIDATI: OSSERVAZIONE E RIPESCAGGIO ===")
    log("Mesi di fila di esclusione dai filtri: " + (", ".join("%s %d" % x for x in esclusi.items()) or "nessuno"))
    log("Proposti per l'osservazione (%d mesi o piu'): %s" % (MESI_ESCLUSO, ", ".join(da_osservare) or "nessuno"))
    if len(oss):
        log(oss[["ripescabile", "esito", "perf_12m_%", "vol_annua_%", "dist_sma50_%"]].round(1).to_string())
    log("Proposti per il ripescaggio dal mese prossimo: " + (", ".join(da_ripescare) or "nessuno"))

    bench = {}
    for nome, f, sim in (("yfinance", da_yahoo, "IWDA.AS"), ("yfinance", da_yahoo, "URTH"),
                         ("TwelveData", da_twelvedata, "URTH")):
        bs = f(sim)
        if bs is None:
            continue
        bm = metrics(bs)
        ultimi6 = bs.iloc[-126:]
        bench = {"simbolo": sim, "fonte": nome, "perf_12m_%": round(bm["perf_12m_%"], 1),
                 "perf_6m_%": round(float(ultimi6.iloc[-1] / ultimi6.iloc[0] - 1) * 100, 1),
                 "vol_annua_%": round(bm["vol_annua_%"], 1), "max_drawdown_%": round(bm["max_drawdown_%"], 1)}
        if chosen:
            bench["paniere_media_12m_%"] = round(float(pan["perf_12m_%"].mean()), 1)
            bench["paniere_media_6m_%"] = round(float(np.mean(
                [data[c].iloc[-1] / data[c].iloc[-126] - 1 for c in chosen])) * 100, 1)
        break
    log("\nBenchmark MSCI World: " + (json.dumps(bench, ensure_ascii=False) if bench
                                      else "non disponibile [DATO NON VERIFICABILE]"))
    log("Le medie del paniere sono performance PASSATE dei titoli scelti oggi: non sono il risultato "
        "del paniere e non sono una previsione.")

    log("\n=== CROSS-VALIDAZIONE PANIERE (2a e 3a fonte) ===")
    riga = {r["simbolo"]: r for r in cand}
    xr = []
    for sym in chosen:
        rec = {"ticker": sym, "fonte_primaria": fonte[sym],
               "perf_primaria_%": round(df.loc[sym, "perf_12m_%"], 2),
               "dd_primario_%": round(df.loc[sym, "max_drawdown_%"], 2), "seconda_fonte": "", "esito": "",
               "delta_perf_pp": None, "delta_dd_pp": None, "delta_polygon_pp": None}
        alt = None
        if fonte[sym] == "TwelveData":
            rec["seconda_fonte"], alt = "yfinance", da_yahoo(sym)
        if alt is None and fonte[sym] != "eToro":
            rec["seconda_fonte"], alt = "eToro", da_etoro(riga[sym].get("etoro_id"))
        if alt is None:
            rec["seconda_fonte"], rec["esito"] = "", "2a fonte non disponibile"
        else:
            m2 = metrics(alt)
            rec["delta_perf_pp"] = round(abs(rec["perf_primaria_%"] - m2["perf_12m_%"]), 2)
            rec["delta_dd_pp"] = round(abs(rec["dd_primario_%"] - m2["max_drawdown_%"]), 2)
            rec["esito"] = "DISCREPANZA RILEVANTE" if max(rec["delta_perf_pp"], rec["delta_dd_pp"]) > 2 else "ok"
        p = da_polygon(riga[sym].get("polygon"))
        if p is not None:
            rec["delta_polygon_pp"] = round(abs(rec["perf_primaria_%"] - metrics(p)["perf_12m_%"]), 2)
        xr.append(rec)
        log("%-9s %s | 2a fonte %s | Δ perf %s pp | Δ DD %s pp | Δ Polygon %s pp" % (
            sym, rec["esito"], rec["seconda_fonte"] or "-", rec["delta_perf_pp"], rec["delta_dd_pp"],
            rec["delta_polygon_pp"]))
    log("Nota: Yahoo e' rettificato per dividendi e azioni gratuite, eToro no. Differenze di alcuni punti sui "
        "titoli ad alto dividendo sono attese.")

    os.makedirs(RISULTATI, exist_ok=True)
    df[COLS].round(2).to_csv(os.path.join(RISULTATI, "risultati_screening.csv"))
    pan.round(2).to_csv(os.path.join(RISULTATI, "paniere_finale.csv"))
    oss.round(2).to_csv(os.path.join(RISULTATI, "osservazione.csv"))
    pd.DataFrame(xr, columns=["ticker", "fonte_primaria", "seconda_fonte", "perf_primaria_%", "dd_primario_%",
                              "esito", "delta_perf_pp", "delta_dd_pp", "delta_polygon_pp"]
                 ).to_csv(os.path.join(RISULTATI, "cross_validazione.csv"), index=False)
    return {"ok": True, "mese": mese, "tipo": tipo, "data_run": OGGI.isoformat(),
            "ora_fine": dt.datetime.now(ZoneInfo("Europe/Rome")).strftime("%Y-%m-%d %H:%M"),
            "versione": VERSIONE, "ultima_seduta": str(df["ultima_seduta"].max()),
            "candidati": len(attivi), "con_dati": len(data), "senza_dati": mancanti,
            "in_osservazione": in_oss, "mesi_esclusi": esclusi,
            "proposti_osservazione": da_osservare, "proposti_ripescaggio": da_ripescare,
            "prezzi_non_rettificati": [s for s in fonte if fonte[s] == "eToro"],
            "paniere": chosen, "in_attesa": df[df["esito"].str.startswith("IN ATTESA")].index.tolist(),
            "benchmark": bench}


def main(modo):
    mar = bersaglio(OGGI)
    if modo == "auto":
        if mar is None:
            print("Non e' il primo martedi' del mese: niente da fare."); return 0
        if gia_fatto(leggi_stato(), OGGI, mar):
            print("Screening gia' riuscito per questo turno: niente da fare."); return 0
    mese = (mar or OGGI).strftime("%Y-%m")
    try:
        st = esegui(mese, modo)
        log("\nQuesta è una simulazione didattica e non costituisce un consiglio di investimento.")
        log("Fine %s" % st["ora_fine"])
        scrivi_stato(st)
        scrivi_log()
        dest = os.path.join(ARCHIVIO, mese)
        os.makedirs(dest, exist_ok=True)
        for n in ("risultati_screening.csv", "paniere_finale.csv", "cross_validazione.csv", "osservazione.csv", "stato.json",
                  "log_ultimo_run.txt"):
            shutil.copy(os.path.join(RISULTATI, n), dest)
        shutil.copy(os.path.join(QUI, "candidati.csv"), dest)
        return 0
    except Exception as e:
        motivo = pulisci("%s: %s" % (type(e).__name__, e))[:300]
        log("\nERRORE " + motivo)
        for riga in traceback.format_tb(e.__traceback__)[-2:]:
            log(riga.rstrip())
        prec = leggi_stato()
        if prec.get("ok") and prec.get("mese") == mese:     # resta valido il run riuscito prima
            prec["ultimo_errore"] = "%s %s" % (OGGI, motivo)
            scrivi_stato(prec)
        else:
            scrivi_stato({"ok": False, "mese": mese, "tipo": modo, "data_run": OGGI.isoformat(),
                          "versione": VERSIONE, "errore": motivo})
        scrivi_log()
        telegram("Screening mensile %s: run %s non riuscito.\n%s\nDettagli: GitHub > Actions > Screening mensile."
                 % (mese, modo, motivo))
        return 1


# ----------- SELFTEST (nessuna rete) -----------
def selftest():
    global OGGI, START
    vero = (OGGI, START)
    d = dt.date
    assert bersaglio(d(2027, 1, 5)) == d(2027, 1, 5) and bersaglio(d(2027, 1, 3)) == d(2027, 1, 5)
    assert bersaglio(d(2027, 1, 12)) is None and bersaglio(d(2027, 1, 6)) is None
    assert bersaglio(d(2027, 1, 31)) == d(2027, 2, 2)           # domenica nel mese prima
    mar = d(2027, 1, 5)
    ris = {"ok": True, "mese": "2027-01", "data_run": "2027-01-03"}
    assert not gia_fatto(ris, mar, mar) and gia_fatto(ris, d(2027, 1, 4), mar)
    assert gia_fatto(dict(ris, data_run="2027-01-05"), mar, mar) and not gia_fatto({}, mar, mar)

    os.environ["POLYGON_API_KEY"], prima = "chiave-di-prova", os.environ.get("POLYGON_API_KEY")
    assert "chiave-di-prova" not in pulisci("url?apiKey=chiave-di-prova")
    if prima is None: del os.environ["POLYGON_API_KEY"]
    else: os.environ["POLYGON_API_KEY"] = prima

    leggi_candidati(os.path.join(QUI, "candidati.csv"))
    buone = [{"simbolo": "T%d" % i, "settore": "S"} for i in range(5)]
    for guasto in ({"simbolo": "T0", "settore": "S"}, {"simbolo": "a b", "settore": "S"},
                   {"simbolo": "OK", "settore": ""}, {"simbolo": "OK", "settore": "S", "etoro_id": "x"}):
        try:
            controlla_candidati(buone + [guasto])
        except ValueError:
            continue
        raise AssertionError("candidato errato accettato: %s" % guasto)

    OGGI, START = d(2027, 1, 5), d(2027, 1, 5) - dt.timedelta(days=420)
    idx = pd.date_range(START, OGGI, freq="B")
    s = pd.Series(np.linspace(100, 130, len(idx)), index=idx)
    assert rifinisci(s, "t").index[-1].date() == d(2027, 1, 4)   # la seduta di oggi e' esclusa
    assert rifinisci(s.iloc[-100:], "t") is None and rifinisci(s.iloc[:-15], "t") is None

    rng = np.random.default_rng(1)
    def serie(annuo, vol):
        x = rng.normal(0, vol / math.sqrt(252), len(idx)); x = x - x.mean() + annuo / 252
        return pd.Series(100 * np.exp(np.cumsum(x)), index=idx)
    base = serie(.20, .15)
    dati = {"A": base, "GEMELLO": base * 2, "B": serie(.20, .15), "C": serie(.20, .15), "D": serie(.20, .15),
            "GIU": serie(-.3, .15), "MOSSO": serie(.6, .60)}
    sett = {k: ("X" if k in "BCD" else k) for k in dati}
    df, scelti = seleziona(dati, {k: "t" for k in dati}, sett, {})
    assert df.loc["GIU", "esito"].startswith("ESCLUSO") and df.loc["MOSSO", "esito"].startswith("ESCLUSO")
    assert not {"A", "GEMELLO"} <= set(scelti) and sum(c in "BCD" for c in scelti) <= MAX_PER_SECTOR
    if scelti:
        df2, sc2 = seleziona(dati, {k: "t" for k in dati}, sett, {scelti[0]: OGGI - dt.timedelta(days=5)})
        assert "cooldown" in df2.loc[scelti[0], "esito"] and scelti[0] not in sc2
    # osservazione e ripescaggio
    o = osserva({"GIU": dati["GIU"], "SU": serie(.15, .12)}, {"GIU": "t", "SU": "t"}, {"GIU": "X", "SU": "X"}, {})
    assert o.loc["GIU", "ripescabile"] == "no" and o.loc["SU", "ripescabile"] == "si"
    assert len(osserva({}, {}, {}, {})) == 0
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        for me, es in (("2026-10", "ESCLUSO: trend"), ("2026-12", "ESCLUSO: trend")):
            os.makedirs(os.path.join(t, me))
            pd.DataFrame({"ticker": ["Z"], "esito": [es]}).to_csv(os.path.join(t, me, "risultati_screening.csv"), index=False)
        assert mesi_esclusi("Z", "ESCLUSO: crescita", "2027-01", t) == 2      # novembre manca: il conto si ferma
        assert mesi_esclusi("Z", "IDONEO", "2027-01", t) == 0 and mesi_esclusi("NUOVO", "ESCLUSO: x", "2027-01", t) == 1
        assert mesi_esclusi("Z", "ESCLUSO: cooldown dopo stop", "2027-01", t) == 0
    for guasto in ([{"simbolo": "OK", "settore": "S", "stato": "boh"}],
                   [{"simbolo": "Q%d" % i, "settore": "S", "stato": "osservazione"} for i in range(16)]):
        try:
            controlla_candidati(buone + guasto)
        except ValueError:
            continue
        raise AssertionError("stato errato accettato")
    OGGI, START = vero
    RIGHE_LOG.clear()
    print("SELFTEST OK")


if __name__ == "__main__":
    modo = sys.argv[1] if len(sys.argv) > 1 else ""
    if modo == "selftest":
        selftest()
    elif modo in ("auto", "manuale"):
        sys.exit(main(modo))
    else:
        sys.exit("Uso: python screening_cloud.py auto | manuale | selftest")
