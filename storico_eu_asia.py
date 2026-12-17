"""storico_eu_asia.py - v0.1 - BACKTEST RSI(2) su titoli di Europa e Hong Kong con candele eToro.

Solo lettura, solo dati di mercato. Nessun dato del conto, nessun ordine.
Regole e calcoli: quelli di segnali_rsi2.py, caricato dal file nello stesso repository (indicatori,
simulazione, ingressi casuali, statistiche). Il backtest usa quindi ESATTAMENTE le regole in produzione.

Approvato da Mony il 17/12/2026 (criteri fissati PRIMA di vedere i risultati):
  Ambito di giudizio: tutti i 26 titoli insieme, costi base 0,20% (spread 0,10% + commissione 1 $ su 1.000 $).
  - Soddisfa:             expectancy > 0 e maggiore degli ingressi casuali
  - Chiaramente positivo: come sopra e t (strategia vs casuale) >= 2
  - Non soddisfa:         altrimenti -> se ne parla prima del demo Europa/Asia
  Risultati per titolo solo informativi (non si scelgono titoli in base al backtest).
Controlli aggiuntivi: costi prudenti 0,40% (cambio [DA VERIFICARE]); senza i trade che toccano un
giorno mancante nei dati eToro; 46 titoli USA (Twelvedata) sullo STESSO periodo.

Segreti: ETORO_API_KEY, ETORO_USER_KEY, TWELVEDATA_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID.
Uso: python storico_eu_asia.py            -> backtest
     python storico_eu_asia.py selftest   -> controlli su dati finti (nessuna rete)
"""
import importlib.util
import os
import sys
import time
import uuid
import zlib
from datetime import datetime, timezone

import exchange_calendars as xcals
import numpy as np
import pandas as pd
import requests

VERSIONE = "0.1"
CARTELLA = os.path.dirname(os.path.abspath(__file__))


def _carica_regole():
    """Carica segnali_rsi2.py dal file (funziona anche con python -I)."""
    spec = importlib.util.spec_from_file_location("segnali_rsi2", os.path.join(CARTELLA, "segnali_rsi2.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


R2 = _carica_regole()
ETORO = "https://public-api.etoro.com"
CANDELE = 1000
COSTO_BASE, COSTO_PRUDENTE = 0.20, 0.40      # % del prezzo, andata + ritorno
OUT_DIR = os.environ.get("OUT_DIR", "") or "OUTPUT"

# (simbolo eToro, instrumentId, gruppo, borsa MIC) - 26 titoli con storico di circa 4 anni (inventario 17/12)
TITOLI = [
    ("ASML.NV", 4509, "Europa", "XAMS"), ("SAP.DE", 1202, "Europa", "XETR"),
    ("SIE.DE", 1200, "Europa", "XETR"), ("ALV.DE", 1204, "Europa", "XETR"),
    ("DTE.DE", 1207, "Europa", "XETR"), ("MC.PA", 1253, "Europa", "XPAR"),
    ("OR.PA", 1256, "Europa", "XPAR"), ("SAN.PA", 1262, "Europa", "XPAR"),
    ("TTE.PA", 1246, "Europa", "XPAR"), ("AIR.PA", 1234, "Europa", "XPAR"),
    ("SU.PA", 1265, "Europa", "XPAR"), ("NESN.ZU", 1400, "Europa", "XSWX"),
    ("IBE.MC", 1330, "Europa", "XMAD"), ("ISP.MI", 1288, "Europa", "XMIL"),
    ("IFX.DE", 1221, "Riserva EU", "XETR"), ("BNP.PA", 1238, "Riserva EU", "XPAR"),
    ("ITX.MC", 1332, "Riserva EU", "XMAD"), ("SAN.MC", 7615, "Riserva EU", "XMAD"),
    ("ENEL.MI", 1282, "Riserva EU", "XMIL"), ("ENI.MI", 1283, "Riserva EU", "XMIL"),
    ("UCG.MI", 1307, "Riserva EU", "XMIL"),
    ("0700.HK", 2339, "Hong Kong", "XHKG"), ("9988.HK", 2402, "Hong Kong", "XHKG"),
    ("1299.HK", 2334, "Hong Kong", "XHKG"), ("0941.HK", 2342, "Hong Kong", "XHKG"),
    ("1810.HK", 1180, "Hong Kong", "XHKG"),
]


def log(m):
    print(m, flush=True)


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


def togli_seduta_in_corso(df, mic, adesso):
    cal = xcals.get_calendar(mic, start="2020-01-01")
    oggi = adesso.astimezone(cal.tz).strftime("%Y-%m-%d")
    if len(df) and df.time.iloc[-1].strftime("%Y-%m-%d") == oggi and cal.is_session(oggi) \
            and pd.Timestamp(adesso) < cal.session_close(oggi):
        return df.iloc[:-1].reset_index(drop=True)
    return df


def sedute_mancanti(df, mic):
    cal = xcals.get_calendar(mic, start="2020-01-01")
    sedute = cal.sessions_in_range(df.time.iloc[0], df.time.iloc[-1])
    return set(sedute.tz_localize(None) if sedute.tz is not None else sedute) - set(df.time)


# ---------------------------------------------------------------- trade
def con_costo(t, costo_pct):
    """R del trade con un costo diverso da quello di segnali_rsi2 (SPREAD_PCT)."""
    return t["R"] + (R2.SPREAD_PCT - costo_pct) / 100 * t["entrata"] / t["rischio"]


def trade_titolo(nome, gruppo, df, mancanti=frozenset()):
    """Trade chiusi di un titolo (strategia e casuali) con le R per i due costi."""
    tr, _ = R2.percorri(df, df.segnale.values)
    chiusi = [t for t in tr if t["j"] is not None]
    righe, rnd = [], []
    for t in chiusi:
        da = df.time.iloc[max(t["i"] - 2, 0)]
        a = df.time.iloc[t["j"]]
        buco = any(da <= m <= a for m in mancanti)
        righe.append({"Gruppo": gruppo, "Titolo": nome, "Segnale": df.time.iloc[t["i"]],
                      "Ingresso": df.time.iloc[t["e"]], "Uscita": a,
                      "RSI(2)": round(float(df.rsi2.values[t["i"]]), 2),
                      "Prezzo ingresso": round(t["entrata"], 4), "SL": round(t["sl"], 4), "TP": round(t["tp"], 4),
                      "Prezzo uscita": round(t["uscita"], 4), "Sedute": t["j"] - t["e"] + 1,
                      "Motivo": t["motivo"], "Tocca giorno mancante": "si" if buco else "no",
                      "R base": con_costo(t, COSTO_BASE), "R prudente": con_costo(t, COSTO_PRUDENTE)})
    seme = zlib.crc32(f"rsi2|{nome}".encode())
    for t in R2.casuali(df, len(chiusi), seme):
        rnd.append({"Gruppo": gruppo, "Titolo": nome, "Ingresso": df.time.iloc[t["e"]],
                    "R base": con_costo(t, COSTO_BASE), "R prudente": con_costo(t, COSTO_PRUDENTE)})
    return righe, rnd


def riga_stat(ambito, scenario, s, c, col):
    st = R2.statistiche(s[col].values)
    if not len(s):
        return {"Ambito": ambito, "Scenario": scenario, **st}
    st["Expectancy ingressi casuali"] = round(c[col].mean(), 3) if len(c) else None
    st["t (strategia vs casuale)"] = round(R2.t_welch(s[col].values, c[col].values), 2) if len(c) > 1 else None
    st["Durata media (sedute)"] = round(s.Sedute.mean(), 1)
    return {"Ambito": ambito, "Scenario": scenario, **st}


def esito_criteri(st):
    e, ec, t = st.get("Expectancy (R/trade)"), st.get("Expectancy ingressi casuali"), st.get("t (strategia vs casuale)")
    if e is None or ec is None or not st.get("Trade"):
        return "NON VALUTABILE"
    if e > 0 and e > ec:
        return "CHIARAMENTE POSITIVO" if (t is not None and t >= 2) else "SODDISFA"
    return "NON SODDISFA"


def riepilogo(T, Rn):
    rip = []
    ambiti = [("Tutti EU + HK", T.Gruppo != "USA"), ("Europa", T.Gruppo == "Europa"),
              ("Riserve EU", T.Gruppo == "Riserva EU"), ("Hong Kong", T.Gruppo == "Hong Kong"),
              ("USA stesso periodo", T.Gruppo == "USA")]
    for amb, filtro in ambiti:
        s = T[filtro]
        c = Rn[Rn.Gruppo != "USA"] if amb == "Tutti EU + HK" else Rn[Rn.Gruppo == s.Gruppo.iloc[0]] \
            if len(s) else Rn.iloc[0:0]
        rip.append(riga_stat(amb, "costi base 0,20%", s, c, "R base"))
        rip.append(riga_stat(amb, "costi prudenti 0,40%", s, c, "R prudente"))
        if amb != "USA stesso periodo":
            rip.append(riga_stat(amb, "base, senza giorni mancanti", s[s["Tocca giorno mancante"] == "no"],
                                 c, "R base"))
    return pd.DataFrame(rip)


# ---------------------------------------------------------------- main
def main():
    adesso = datetime.now(timezone.utc)
    log("BACKTEST RSI(2) Europa/Hong Kong v%s (regole segnali_rsi2 v%s)" % (VERSIONE, R2.VERSIONE))
    righe, rnd, caricati, inizio_validi = [], [], [], []
    for nome, iid, gruppo, mic in TITOLI:
        time.sleep(0.6)
        df, msg = etoro_candele(iid)
        usato = df is not None and len(df) >= R2.SMA_LEN + 30
        if usato:
            df = togli_seduta_in_corso(df, mic, adesso)
            manc = sedute_mancanti(df, mic)
            dfi = R2.indicatori(df)
            inizio_validi.append(dfi.time[dfi.valido].min())
            r, c = trade_titolo(nome, gruppo, dfi, manc)
            righe += r
            rnd += c
        caricati.append({"Titolo": nome, "Gruppo": gruppo, "Fonte": "eToro %d" % iid,
                         "Candele": 0 if df is None else len(df),
                         "Dal": "" if df is None else f"{df.time.iloc[0]:%Y-%m-%d}",
                         "Al": "" if df is None else f"{df.time.iloc[-1]:%Y-%m-%d}",
                         "Usato": "si" if usato else "NO", "Messaggio": msg})
        log("  %-8s %s · %s" % (nome, "ok" if usato else "NON USATO", msg))
    if not righe:
        raise SystemExit("Nessun trade Europa/HK: controlla il foglio 'Dati caricati'.")
    inizio = min(inizio_validi)
    fine = max(r["Uscita"] for r in righe)

    log("Controllo USA sullo stesso periodo (Twelvedata, circa 6 minuti)...")
    dati_usa, car_usa = R2.carica_tutto(1400)
    for nome, df in dati_usa.items():
        r, c = trade_titolo(nome, "USA", df)
        righe += [x for x in r if x["Ingresso"] >= inizio]
        rnd += [x for x in c if x["Ingresso"] >= inizio]
    car_usa = car_usa.rename(columns={"Strumento": "Titolo", "Classe": "Gruppo", "Ticker": "Fonte"})
    car_usa["Fonte"] = "Twelvedata " + car_usa["Fonte"]
    caricati = pd.concat([pd.DataFrame(caricati), car_usa], ignore_index=True)

    T = pd.DataFrame(righe).sort_values("Uscita", kind="stable").reset_index(drop=True)
    Rn = pd.DataFrame(rnd)
    RIP = riepilogo(T, Rn)
    base_tutti = RIP[(RIP.Ambito == "Tutti EU + HK") & (RIP.Scenario == "costi base 0,20%")].iloc[0].to_dict()
    esito = esito_criteri(base_tutti)

    eu = T[T.Gruppo != "USA"]
    PS = pd.DataFrame([{"Titolo": n, "Gruppo": g, **R2.statistiche(s["R base"].values)}
                       for (n, g), s in eu.groupby(["Titolo", "Gruppo"])]).sort_values("Expectancy (R/trade)")
    PA = T.assign(Anno=T.Uscita.dt.year, Area=np.where(T.Gruppo == "USA", "USA", "EU + HK")) \
        .groupby(["Area", "Anno"]).agg(Trade=("R base", "size"), Expectancy_R=("R base", "mean"),
                                       Vincenti_pct=("R base", lambda r: 100 * (r > 0).mean())).round(3).reset_index()
    PM = T.assign(Area=np.where(T.Gruppo == "USA", "USA", "EU + HK")).groupby(["Area", "Motivo"]) \
        .agg(Trade=("R base", "size"), R_medio=("R base", "mean")).round(3).reset_index()

    criteri = pd.DataFrame([
        ("Esito (criteri approvati il 17/12, prima dei risultati)", esito),
        ("Ambito di giudizio", "Tutti EU + HK, costi base 0,20%"),
        ("Soddisfa", "expectancy > 0 e maggiore degli ingressi casuali"),
        ("Chiaramente positivo", "come sopra e t >= 2"),
        ("Non soddisfa", "altrimenti: se ne parla prima del demo Europa/Asia"),
        ("Periodo", "ingressi dal %s al %s" % (f"{inizio:%Y-%m-%d}", f"{fine:%Y-%m-%d}")),
        ("Regole", "segnali_rsi2.py v%s (trend SMA200, RSI(2) < %g, SL/TP 2 x ATR20, %d sedute)" % (
            R2.VERSIONE, R2.RSI_SOGLIA, R2.MAX_SEDUTE)),
        ("Dati", "EU e HK: candele eToro (asta di chiusura probabilmente esclusa, chiusure +-0,1-0,3% "
                 "dalla borsa, a volte di piu'); USA: Twelvedata"),
        ("Limiti", "circa 3 anni di dati: risultato poco affidabile; titoli scelti nel 2026 (storico "
                   "ottimistico); per titolo solo informativo; non e' una previsione di rendimento"),
    ], columns=["Voce", "Valore"])

    os.makedirs(OUT_DIR, exist_ok=True)
    out = os.path.join(OUT_DIR, f"Storico_EU_Asia_{adesso:%Y%m%d_%H%M}.xlsx")
    T2 = T.copy()
    for c in ("Segnale", "Ingresso", "Uscita"):
        T2[c] = pd.to_datetime(T2[c]).dt.strftime("%Y-%m-%d")
    T2[["R base", "R prudente"]] = T2[["R base", "R prudente"]].round(3)
    R2.scrivi_excel(out, {"Esito": criteri, "Riepilogo": RIP, "Per anno": PA, "Per titolo (EU+HK)": PS,
                          "Per motivo di uscita": PM, "Trade": T2, "Dati caricati": caricati})
    log("Report: " + out)
    log(RIP.to_string(index=False))

    def r(amb, sc="costi base 0,20%"):
        x = RIP[(RIP.Ambito == amb) & (RIP.Scenario == sc)]
        if x.empty or not x.iloc[0].get("Trade"):
            return "%s: nessun trade" % amb
        x = x.iloc[0]
        return "%s: %d trade · %s R · casuali %s R · t %s" % (
            amb, x["Trade"], R2.fmt(x["Expectancy (R/trade)"], 3),
            R2.fmt(x["Expectancy ingressi casuali"], 3), R2.fmt(x["t (strategia vs casuale)"], 2))

    testo = "\n".join([
        "Backtest RSI(2) Europa/Hong Kong v%s · %s" % (VERSIONE, f"{adesso:%d/%m/%Y}"),
        "Periodo ingressi: %s → %s" % (f"{inizio:%d/%m/%Y}", f"{fine:%d/%m/%Y}"),
        "", "ESITO (criteri pre-registrati): " + esito, "",
        "Costi base 0,20%:", r("Tutti EU + HK"), r("Europa"), r("Riserve EU"), r("Hong Kong"),
        r("USA stesso periodo"), "",
        "Costi prudenti 0,40%: " + r("Tutti EU + HK", "costi prudenti 0,40%"),
        "Senza giorni mancanti: " + r("Tutti EU + HK", "base, senza giorni mancanti"),
        "", "Circa 3 anni di dati: risultato poco affidabile. Storico ottimistico, non è una previsione."])
    log("\n" + testo)
    R2.telegram(testo, out)
    return 0


# ---------------------------------------------------------------- selftest
def selftest():
    assert len(TITOLI) == 26 and len({t[1] for t in TITOLI}) == 26
    # dati finti: random walk con trend, 600 sedute
    rng = np.random.default_rng(1)
    c = 100 * np.exp(np.cumsum(rng.normal(0.0006, 0.015, 600)))
    o = c * (1 + rng.normal(0, 0.003, 600))
    df = pd.DataFrame({"time": pd.bdate_range("2023-01-02", periods=600), "open": o,
                       "high": np.maximum(o, c) * 1.006, "low": np.minimum(o, c) * 0.994, "close": c})
    dfi = R2.indicatori(df)
    righe, rnd = trade_titolo("PROVA", "Europa", dfi, {pd.Timestamp("2023-06-01")})
    assert righe and len(rnd) > 0
    tr = [t for t in R2.percorri(dfi, dfi.segnale.values)[0] if t["j"] is not None]
    assert len(tr) == len(righe)
    # costo: con lo stesso costo di segnali_rsi2 la R e' identica; con costo maggiore e' piu' bassa
    t0 = tr[0]
    assert abs(con_costo(t0, R2.SPREAD_PCT) - t0["R"]) < 1e-12
    assert righe[0]["R prudente"] < righe[0]["R base"] < t0["R"]
    attesa = t0["R"] - (COSTO_BASE - R2.SPREAD_PCT) / 100 * t0["entrata"] / t0["rischio"]
    assert abs(righe[0]["R base"] - attesa) < 1e-12
    # criteri pre-registrati
    assert esito_criteri({"Trade": 10, "Expectancy (R/trade)": 0.05, "Expectancy ingressi casuali": 0.01,
                          "t (strategia vs casuale)": 1.2}) == "SODDISFA"
    assert esito_criteri({"Trade": 10, "Expectancy (R/trade)": 0.05, "Expectancy ingressi casuali": 0.01,
                          "t (strategia vs casuale)": 2.0}) == "CHIARAMENTE POSITIVO"
    assert esito_criteri({"Trade": 10, "Expectancy (R/trade)": 0.05, "Expectancy ingressi casuali": 0.06,
                          "t (strategia vs casuale)": -0.2}) == "NON SODDISFA"
    assert esito_criteri({"Trade": 10, "Expectancy (R/trade)": -0.01, "Expectancy ingressi casuali": -0.05,
                          "t (strategia vs casuale)": 1.0}) == "NON SODDISFA"
    # giorni mancanti e seduta in corso
    d = pd.DataFrame({"time": pd.to_datetime(["2026-12-07", "2026-12-08", "2026-12-10", "2026-12-11"])})
    assert sedute_mancanti(d, "XETR") == {pd.Timestamp("2026-12-09")}
    d2 = pd.DataFrame({"time": pd.to_datetime(["2026-12-16", "2026-12-17"]), "close": [1, 1]})
    assert len(togli_seduta_in_corso(d2, "XETR", datetime(2026, 12, 17, 12, tzinfo=timezone.utc))) == 1
    assert len(togli_seduta_in_corso(d2, "XETR", datetime(2026, 12, 17, 17, tzinfo=timezone.utc))) == 2
    # riepilogo su dati finti
    T = pd.DataFrame(righe)
    RIP = riepilogo(T, pd.DataFrame(rnd))
    assert set(RIP.Scenario) >= {"costi base 0,20%", "costi prudenti 0,40%"}
    log("selftest OK (regole segnali_rsi2 v%s)" % R2.VERSIONE)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "selftest":
        selftest()
        sys.exit(0)
    sys.exit(main())
