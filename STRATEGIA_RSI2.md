# Strategia RSI(2) in trend — sistema semplice per il conto demo

Versione 1.5 · 17/12/2026 (avviata il 30/11/2026) · Progetto Roadmap Trading
Script: `segnali_rsi2.py` · Workflow: `.github/workflows/segnali_rsi2.yml`

> **Strategia NON validata.** Serve per il test sul conto **demo** eToro. Il demo è la verifica.

---

## 1. Regole (6 righe)

| # | Regola |
|---|---|
| 1 | **Trend**: chiusura di oggi sopra la media mobile a 200 giorni |
| 2 | **Segnale**: RSI a 2 periodi sotto 10 alla chiusura (2–3 giorni di calo forte) |
| 3 | **Entrata**: acquisto all'apertura USA del giorno dopo (15:30 ora italiana) |
| 4 | **Ordini**: SL = entrata − 2 × ATR(20) · TP = entrata + 2 × ATR(20) (rapporto 1:1) |
| 5 | **Tempo**: se dopo 10 sedute non è uscita, si chiude alla chiusura della 10ª seduta |
| 6 | Una sola posizione per strumento, solo acquisti |
| 7 | **Nessun limite di posizioni** (v1.3). Tetto unico: posizioni RSI(2) al massimo **75% del valore del conto**, il resto è riserva. Segnali in ordine di RSI(2), dal più basso |

**Importo (v1.3)**: **fisso 1.000 $** per operazione (variabile GitHub `IMPORTO_FISSO`; tetto `TETTO_PCT`).
SL e TP restano a 2 × ATR(20): il messaggio li dà come prezzo e come importo in $ per eToro.
Esempio: prezzo 100 $, ATR 3 $ → distanza 6 $ → 10 azioni, SL 94 $, TP 106 $, SL/TP su eToro ±60 $.
Perché non 100 $: la commissione osservata sul demo è 1 $ a posizione; con 100 $ costerebbe circa 0,44 R a operazione
e nasconderebbe il risultato della strategia. I risultati si valutano **in R**.
La modalità **storico** simula ancora la regola v1.2 (rischio 0,5%, massimo 12 posizioni).

## 2. Universo (46 strumenti)

- **Azioni USA (35)**: AAPL, MSFT, NVDA, TSLA, AMZN, META, GOOGL, BAC, INTC, JPM, V, MA, PG, KO, BRK.B,
  AMD, AVGO, NFLX, CRM, ORCL, ADBE, COST, WMT, HD, MCD, UNH, JNJ, LLY, MRK, PFE, XOM, CVX, CAT, DIS, NKE
- **Azioni EU quotate USA (2)**: ASML, SAP
- **ETF indice (9)**: SPY, QQQ, DIA, IWM, EWG, EWU, EWQ, EWJ, FXI
- Tolto il simbolo "DAX" della v5: su Twelvedata quota ≈ 46 $, quindi è probabilmente un ETF e non l'indice.
  La Germania resta coperta da EWG.
- Disponibilità sul piano free di Twelvedata per i titoli e gli ETF nuovi: [DA VERIFICARE al primo run, foglio "Dati caricati"].

## 3. Cosa arriva su Telegram ogni sera (lun–ven, di solito ~22:40)

GitHub può ritardare o saltare i run pianificati: il workflow fa 4 tentativi a notte (22:37, 00:07, 02:17, 04:17 ora italiana d'inverno) e il messaggio parte **una sola volta** per giornata di borsa. Se arriva dopo l'apertura USA del giorno dopo, porta l'avviso **IN RITARDO**.

Dalla v1.3, prima di scrivere il messaggio il sistema **legge il conto demo eToro** (solo lettura):

1. **Nuovi segnali**, dal RSI(2) più basso: per ognuno **APRI** (1.000 $, quantità, SL, TP, SL/TP in $ per eToro, simbolo `.RTH`)
   oppure **SALTA** con il motivo: posizione già aperta · tetto del 75% raggiunto · liquidità insufficiente.
   Ogni strumento con segnale alla chiusura di oggi è proposto: decide il conto reale, non il portafoglio teorico.
2. **Avviso prezzo**: se la chiusura eToro (`.RTH`) differisce da Twelvedata più dello 0,5%, controllare prima di comprare.
3. **Conto demo**: valore stimato (importi investiti + liquidità, senza P/L), liquidità, quota RSI(2) e tetto.
4. **Posizioni RSI(2) aperte** (strumento dell'universo, acquisto senza leva, aperta dal 09/12/2026): seduta x/10, R attuale,
   azione (Mantenere / **CHIUDERE domani** alla 10ª seduta) e avviso se mancano SL o TP.
5. **Altre posizioni**: solo il numero, nessuna istruzione.
6. **Report Excel**: segnali, posizioni e chiusi *teorici*, dati caricati, regole. Il report **non contiene dati del conto**
   (è un artifact del repository pubblico); i dati del conto sono solo nel messaggio Telegram.

Se il conto non si legge, il messaggio lo dice e propone tutti i segnali come APRI: controllare a mano.

## 4. Come operare in demo

1. Sera: leggi il messaggio.
2. Giorno dopo, dopo le 15:30: compra a mercato. Imposta **SL e TP alle distanze in $ indicate**,
   applicate al **prezzo eseguito** (non alla chiusura della sera prima).
3. Annota ogni trade: data, ticker, prezzo eseguito, SL, TP, uscita, motivo, risultato.
   Annota anche i segnali **non presi** e il perché.
4. Alla 10ª seduta, se la posizione è ancora aperta, chiudila a mano prima della chiusura USA.

## 5. Revisione

- **Ogni 10 trade chiusi**: confronto rapido demo ↔ report (prezzi eseguiti, SL e TP colpiti).
- **Dopo 30 trade chiusi**: percentuale di vincenti, R medio, perdite di fila e differenze dal sistema.
  Le eventuali correzioni si decidono qui, una alla volta. Ogni correzione = **nuova versione**,
  annotata nella sezione 7.
- 30 trade bastano per accorgersi se qualcosa non va, non per dimostrare che la strategia funziona.

## 6. Limiti noti

- Strategia non validata. Il controllo storico confronta la strategia con ingressi casuali:
  se non fa chiaramente meglio, il segnale non aggiunge valore.
- Universo scelto nel 2026: titoli sopravvissuti e cresciuti, quindi la storia è ottimistica.
- Spread stimato 0,10% [DA VERIFICARE su eToro]. Overnight fee non inclusa: vale per CFD e posizioni con leva [DA VERIFICARE].
- Molte posizioni possono aprirsi insieme nei cali di mercato: rischio concentrato (2008 e 2022 negativi nello storico).
- Vantaggio sugli ingressi casuali al limite (t = 1,93 nel controllo del 09/12/2026).
- Nessuna proiezione di rendimento. Il drawdown indicativo è nel controllo storico.

## 7. Registro versioni

| Versione | Data | Modifica |
|---|---|---|
| 1.5 | 17/12/2026 | Riga fissa nel messaggio serale con le frequenze storiche complessive: TP 40%, SL 32%, uscita a tempo 28%, chiusi in guadagno 55%, +0,08 R (ultimi anni +0,05 R), da 6.477 segnali. Esito dello storico v1.4: **le fasce di RSI(2) non differiscono** (TP 41,5 / 40,7 / 40,3%), quindi nessun dato per fascia. Vantaggio sugli ingressi casuali t = 2,74 (era 1,93 il 09/12: misura fragile). Regole invariate. |
| 1.4 | 17/12/2026 | Solo modalità storico: per ogni trade RSI(2) al segnale e fascia; nuovo foglio "Frequenza TP per fascia" (TP %, SL %, uscita a tempo %, vincenti %, R medio, casi, per classe), con controllo di stabilità primo 70% / ultimo 30%. **Fasce fissate prima di vedere i dati: RSI < 2, 2–5, 5–10.** Serve a mostrare nel messaggio una frequenza storica per gruppo di segnali, mai una previsione sul singolo titolo. Segnali e regole invariati. |
| 1.3 | 17/12/2026 | Importo fisso 1.000 $, nessun limite di posizioni, tetto 75% del conto. Lettura del conto demo eToro prima del messaggio (APRI / SALTA / CHIUDERE), controllo della chiusura con eToro `.RTH` (soglia 0,5%). Segnali proposti in base al conto reale. Dati del conto solo su Telegram. Regole di ingresso e uscita invariate. |
| 1.0 | 30/11/2026 | Prima versione. Sostituisce la pianificazione del forward test v5 (workflow `trading_v5.yml` ora solo manuale). |
| 1.2 | 10/12/2026 | Solo esecuzione: 4 tentativi pianificati a notte con invio unico (il run delle 21:37 UTC del 09/12 non era partito), avviso "IN RITARDO", "oggi/domani" corretti nel messaggio. Regole di trading invariate. |
| 1.1 | 09/12/2026 | Rischio 0,5% (era 1%) e massimo 12 posizioni insieme, precedenza a RSI(2) più basso. Motivo: controllo storico v1.0 del 09/12 con 34 posizioni contemporanee e drawdown 63,6 R senza limite. Simulazione con il limite: ≈ 7%/anno, drawdown ≈ 21% (storico ottimistico). Vantaggio sugli ingressi casuali al limite (t = 1,93). Il report "storico" ora include il foglio Portafoglio. |
