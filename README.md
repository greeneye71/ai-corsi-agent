# Corsi Conflavoro

Applicazione locale in Python. Apre Chromium per il login manuale su Classroom. Il pannello permette di avviare, mettere in pausa e fermare il flusso delle lezioni. Durante un test, l’assistente può proporre risposte a partire dalle dispense del corso.

## Installazione, aggiornamento e avvio

Serve una sessione desktop con Bash e una versione di Python compatibile con `pyproject.toml`. Su una nuova macchina clona il repository GitHub con il tuo account oppure estrai l’archivio del progetto. Dalla cartella ottenuta esegui:

```bash
./install.sh
./run.sh
```

`install.sh` crea `.venv`, installa le dipendenze dichiarate in `pyproject.toml` e verifica che il Chromium richiesto da Playwright si avvii. Su Fedora propone l’installazione di `python3-tkinter` tramite DNF se il modulo manca. Su sistemi senza DNF, Tkinter va installato tramite la distribuzione di Python. Chiudi l’app e rilancia `./install.sh` per aggiornare i pacchetti Python e il browser.

Per aggiornare una copia clonata da GitHub, esegui `git pull --ff-only` prima di rilanciare l’installer. Al primo avvio su ciascuna macchina, accedi a Classroom nel browser aperto dall’app. Il profilo, le dispense scaricate, i log e le pagine HTML registrate sono dati locali.

`run.sh` usa Python da `.venv` e inoltra gli argomenti all’applicazione. `./run.sh --check` verifica le dipendenze Python. L’app conserva il profilo di Chromium nella directory dati dell’utente. `./run.sh --profile /percorso/profilo` usa un profilo separato per le prove.

## Versione e dispense

La versione compare in alto nel pannello e si legge anche con `./run.sh --version`. Quando incontra un modulo file, l’app salva le dispense associate prima di proseguire. Riutilizza i file già presenti e segnala eventuali errori di download nel pannello.

Le dispense sono organizzate per corso e modulo in `~/.local/share/ai-corsi-agent/dispense`, o sotto `XDG_DATA_HOME` se impostata. «Copia cartella dispense» copia il percorso. `./run.sh --dispense /percorso/dispense` permette di scegliere un’altra directory.

## Impostazioni IA

Apri l’ingranaggio accanto alla versione e premi **Continua con ChatGPT**. Accedi e autorizza l’uso del piano nella nuova scheda del browser predefinito. Il pannello mostra l’account collegato e carica i modelli resi disponibili da OpenAI. Scegli un **Modello** per salvare la preferenza e usa **Aggiorna elenco** per ricaricare il catalogo. L’analisi delle lezioni è descritta nel [piano](PIANO_IMPLEMENTAZIONE.md).

L’app conserva la configurazione in `~/.config/ai-corsi-agent/ia/chatgpt.json`, o sotto `XDG_CONFIG_HOME` se impostata. Il file è riservato all’utente locale. **Disconnetti** rimuove i token dalla configurazione e chiede a OpenAI di revocare la sessione. Puoi poi ricollegare lo stesso account o sceglierne un altro. [Sign in with ChatGPT](https://developers.openai.com/siwc/token-sharing-open-source)

## Assistenza sul test

Seleziona un modello in **Impostazioni IA**, poi apri il test e premi **Analizza il test con ChatGPT**. L’app invia le domande, le opzioni e passaggi pertinenti estratti dalle dispense locali del corso. Per i PDF serve `pdftotext`, incluso su Fedora nel pacchetto `poppler-utils`. Sono supportati anche i file TXT.

Controlla le proposte e le relative citazioni, poi premi **Compila selezionate**. Se le dispense non bastano, ChatGPT può proporre una risposta basata sulle sue conoscenze e motivarla. Queste proposte sono indicate come **Da verificare** e vanno selezionate a mano. L’app compila i campi ancora vuoti. Per consegnare, usa **Consegna Test** in Classroom.

## Registro diagnostico

All’avvio l’app crea `~/.local/state/ai-corsi-agent/diagnostica.log`. Se `XDG_STATE_HOME` è impostata, usa quella directory di stato. Il pulsante «Copia percorso log» nel pannello copia il percorso del file da condividere. Il log registra stati del modulo e del player, comandi e azioni.

Quando l’automazione si blocca, «Blocco automazione» registra il motivo e lo stato rilevato. Le righe «Dettaglio avviso» riportano il titolo, un estratto del messaggio e i pulsanti dei dialoghi. Il registro maschera URL, email e segreti riconoscibili nei messaggi ed esclude il sorgente HTML e i valori dei campi di input.

## Verifica

```bash
.venv/bin/python -m unittest discover -s tests -v
```

I test possono usare gli HTML salvati localmente in `dati da studiare/`. Una copia pulita del progetto usa gli esempi sintetici in `tests/fixtures/`. [Specifiche](SPECIFICHE.md)
