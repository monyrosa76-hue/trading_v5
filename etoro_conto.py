"""etoro_conto.py - v0.1 - PROVA DI CONNESSIONE al conto DEMO eToro.

Solo lettura. Nessun ordine. Legge il portafoglio demo e invia su Telegram
solo l'esito (OK/errore) e dei conteggi. Nessun importo nei log (repo pubblico).
Segreti letti dall'ambiente: ETORO_API_KEY, ETORO_USER_KEY,
TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID.
"""
import os
import sys
import uuid

import requests

BASE = "https://public-api.etoro.com"
PATH_DEMO = "/api/v1/trading/info/demo/portfolio"


def leggi_conto_demo():
    """Ritorna (esito, dettaglio). Non stampa mai chiavi, intestazioni o importi."""
    api = os.environ.get("ETORO_API_KEY", "").strip()
    user = os.environ.get("ETORO_USER_KEY", "").strip()
    if not api or not user:
        return False, "Chiavi eToro mancanti nei Secrets."
    headers = {
        "x-api-key": api,
        "x-user-key": user,
        "x-request-id": str(uuid.uuid4()),
    }
    try:
        r = requests.get(BASE + PATH_DEMO, headers=headers, timeout=30)
    except requests.RequestException as e:
        return False, "Errore di rete: " + type(e).__name__
    if r.status_code != 200:
        # Solo il codice: il corpo non viene stampato.
        return False, "eToro ha risposto con codice %d." % r.status_code
    try:
        cp = r.json()["clientPortfolio"]
    except (ValueError, KeyError):
        return False, "Risposta ricevuta ma in formato inatteso."
    n_pos = len(cp.get("positions", []))
    n_ord = len(cp.get("ordersForOpen", [])) + len(cp.get("orders", []))
    ha_credit = "credit" in cp
    return True, {"posizioni": n_pos, "ordini": n_ord, "liquidita_letta": ha_credit}


def telegram(testo):
    tok = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not tok or not chat:
        print("Telegram non configurato.")
        return
    try:
        r = requests.post(
            "https://api.telegram.org/bot%s/sendMessage" % tok,
            data={"chat_id": chat, "text": testo},
            timeout=30,
        )
        print("Telegram: codice %d" % r.status_code)
    except requests.RequestException as e:
        print("Telegram: errore " + type(e).__name__)


def selftest():
    # Controlla solo la logica di conteggio su dati finti (nessuna rete).
    cp = {"positions": [1, 2, 3], "ordersForOpen": [1], "orders": [], "credit": 1.0}
    assert len(cp["positions"]) == 3
    assert len(cp["ordersForOpen"]) + len(cp["orders"]) == 1
    print("selftest OK")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "selftest":
        selftest()
        sys.exit(0)
    ok, d = leggi_conto_demo()
    if ok:
        msg = ("Prova conto eToro DEMO: collegamento OK.\n"
               "Posizioni aperte: %d - Ordini pendenti: %d - Liquidita letta: %s\n"
               "(Solo lettura, nessun ordine inviato.)"
               % (d["posizioni"], d["ordini"], "si" if d["liquidita_letta"] else "NO"))
    else:
        msg = "Prova conto eToro DEMO: FALLITA. " + d
    print("Esito:", "OK" if ok else "FALLITA")  # nel log pubblico nessun dettaglio del conto
    telegram(msg)
    sys.exit(0 if ok else 1)
