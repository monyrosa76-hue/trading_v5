# Strategia RSI(2) in trend — sistema semplice per il conto demo

Versione 1.0 · avviata il 30/11/2026 · Progetto Roadmap Trading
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

**Importo**: rischio 1% del capitale per trade = (capitale × 1%) / distanza SL × prezzo.
Esempio: capitale 100.000 $, prezzo 100 $, ATR 3 $ → distanza SL 6 $ → 1.000/6 = 166 azioni ≈ 16.600 $.

## 2. Universo (46 strumenti)

- **Azioni USA (35)**: AAPL, MSFT, NVDA, TSLA, AMZN, META, GOOGL, BAC, INTC, JPM, V, MA, PG, KO, BRK.B,
  AMD, AVGO, NFLX, CRM, ORCL, ADBE, COST, WMT, HD, MCD, UNH, JNJ, LLY, MRK, PFE, XOM, CVX, CAT, DIS, NKE
- **Azioni EU quotate USA (2)**: ASML, SAP
- **ETF indice (9)**: SPY, QQQ, DIA, IWM, EWG, EWU, EWQ, EWJ, FXI
- Tolto il simbolo "DAX" della v5: su Twelvedata quota ≈ 46 $, quindi è probabilmente un ETF e non l'indice.
  La Germania resta coperta da EWG.
- Disponibilità sul piano free di Twelvedata per i titoli e gli ETF nuovi: [DA VERIFICARE al primo run, foglio "Dati caricati"].

## 3. Cosa arriva su Telegram ogni sera (lun–ven, ~22:40)

1. **Nuovi segnali**: ticker, entrata indicativa, SL, TP, importo. Sono in ordine di RSI(2), dal più basso.
2. **Posizioni teoriche aperte**: quelle che il sistema terrebbe aperte, con l'azione da fare
   (per esempio "CHIUDERE domani" alla 10ª seduta).
3. **Esposizione totale**: se supera il capitale, non si possono aprire tutte senza leva.
   In quel caso hanno precedenza i segnali più in alto nell'elenco.
4. **Report Excel** allegato, con i fogli: Segnali operativi, Posizioni aperte, Chiusi ultimi 10 gg, Dati caricati, Regole.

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
- Molte posizioni possono aprirsi insieme nei cali di mercato: rischio concentrato.
- Nessuna proiezione di rendimento. Il drawdown indicativo è nel controllo storico.

## 7. Registro versioni

| Versione | Data | Modifica |
|---|---|---|
| 1.0 | 30/11/2026 | Prima versione. Sostituisce la pianificazione del forward test v5 (workflow `trading_v5.yml` ora solo manuale). |
