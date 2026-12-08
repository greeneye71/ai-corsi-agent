# Piano di implementazione per Conflavoro Classroom

Il primo traguardo è un percorso verificabile dal login manuale alla lezione successiva, con arresto davanti a un test. L’analisi IA illustra le schermate inattese e si integra dopo aver verificato il flusso ordinario. I requisiti e i risultati attesi sono nelle [specifiche](SPECIFICHE.md).

## 1. Verificare l’avvio sul sistema di destinazione

- Creare il progetto Python con `pyproject.toml`, un ambiente virtuale e dipendenze esplicite per Playwright, CustomTkinter e i test. Tenere il profilo del browser, i token e la configurazione personale fuori dal repository.
- Verificare prima una finestra CustomTkinter e un Chromium visibile aperto da Playwright con un profilo dedicato. Il workspace usa Fedora 45 e Python 3.15. Il modulo Tkinter manca. Fedora va collaudata subito perché la documentazione Playwright elenca Debian e Ubuntu tra le distribuzioni Linux supportate. [Requisiti di Playwright](https://playwright.dev/python/docs/intro#system-requirements)
- Definire un comando di avvio e uno per i test, per esempio `python -m ai_corsi_agent` e `python -m pytest`. Documentare i comandi effettivi dopo la prova in un ambiente pulito.

**Esito atteso.** Il pannello e il browser si aprono sul sistema di destinazione. È possibile raggiungere la pagina di accesso di Classroom e usare il browser a mano.

## 2. Riconoscere le schermate dagli HTML salvati

- Usare `dati da studiare/1.html`–`7.html` come esempi di test. Caricarli in un ambiente locale isolato dalle richieste a Classroom e Vimeo. Riprodurre nei test solo le variazioni di stato necessarie.
- Leggere il tipo e il titolo del modulo, il player, la quota vista del portale, i dialoghi e lo stato di «Prossimo modulo». Cercare i controlli per ruolo, testo e contesto. Ricavare i link dalla pagina, evitando identificativi fissi di iscrizione e modulo.
- Coprire con test i due pulsanti «OK» nei rispettivi dialoghi, gli avvisi simili, il link disabilitato, la dispensa con link disponibile e un dialogo inatteso. Preparare una schermata di test simulata per collaudare l’arresto. Appena disponibile, integrare anche un esempio reale dell’ingresso alla prova.

**Esito atteso.** I sette esempi vengono riconosciuti e i controlli assenti, non abilitati o ambigui producono un’attesa verificabile.

## 3. Collegare browser, pannello e sessione

- Avviare Chromium in modalità visibile dal pannello. Lasciare all’utente il login e la scelta della lezione. Quando preme «Avvia», associare il controllo alla scheda del corso aperta.
- Tenere il ciclo di CustomTkinter nel thread principale e creare Playwright in un solo thread di lavoro. Scambiare comandi e aggiornamenti fra i due. Le attese del browser hanno un limite e il controllore rivaluta pausa e arresto prima di ogni nuova azione. [Playwright e thread](https://playwright.dev/python/docs/library#threading)
- Gestire login scaduto, chiusura della scheda e ripresa manuale. Tracciare le azioni con il nome del modulo e il risultato, in modo da poter spiegare cosa ha fermato la sessione.

**Esito atteso.** Login e navigazione manuale funzionano nella stessa finestra. «Pausa» e «Ferma» restano disponibili durante un caricamento e impediscono azioni successive.

## 4. Automatizzare il percorso video e verificare lo stop

- Provare presto l’interazione con l’iframe Vimeo di una lezione reale. Usare l’API documentata del player o i suoi controlli visibili, secondo quanto verificato sul portale. Leggere avvio, pausa e fine del video. In caso di autoplay bloccato, indicare il clic da fare nel player. [Vimeo Player SDK](https://github.com/vimeo/player.js)
- Gestire il dialogo di presenza una volta per comparsa. Alla fine del video confermare il dialogo di completamento quando presente, attendere la chiusura e il link abilitato, quindi aprire il modulo seguente. Verificare il cambio di modulo prima di avviare altre azioni. Applicare la stessa regola di navigazione alle dispense con link abilitato.
- Controllare il tipo del modulo prima di fare clic, quando è disponibile nella pagina, e subito dopo averlo aperto. La rilevazione di un test o questionario conclude la sessione automatica. Provare anche gli aggiornamenti ripetuti, una pausa mentre compare un dialogo e un passaggio senza esito entro il tempo previsto.

**Esito atteso.** Il percorso video, presenza, completamento e modulo successivo è riproducibile con l’IA spenta. Davanti a un test l’utente conserva il controllo della scheda.

## 5. Aggiungere l’IA sulle schermate inattese

- Definire una richiesta breve con i soli elementi pertinenti della pagina e una risposta con stato candidato e riscontri. Validare la risposta in Python. Prima di ogni azione verificare che la pagina sia ancora quella analizzata e che il controllo rispetti le regole locali.
- Provare per primo «Accedi con ChatGPT» con il piano Plus. Integrare l’autorizzazione ufficiale nel browser, la gestione locale dei token e una chiamata di classificazione alla Responses API. Verificare separatamente il consenso all’uso della quota e una risposta completata. [Guida a Sign in with ChatGPT](https://developers.openai.com/siwc/token-sharing-open-source)
- Aggiungere OpenRouter come alternativa selezionabile, con chiave e modello configurabili. Verificare risposta valida, timeout, quota esaurita e risposta tardiva dopo navigazione o pausa. Un errore del provider restituisce il controllo all’utente per la schermata incerta. [Primo uso dell’API OpenRouter](https://learn.openrouter.ai/courses/first-request/make-a-request)

**Esito atteso.** Almeno un provider classifica un caso di prova. Un suggerimento IA, anche se ben formato, produce un’azione solo dopo le verifiche locali.

Per il ripasso e i questionari, dopo la prova di connessione si propone di estrarre il testo dalle dispense locali, trovare le pagine pertinenti e verificare una risposta con riferimenti. Il ripasso si prova nel pannello con domande di esempio. Per la compilazione sul portale si parte da un questionario di prova per riconoscere domanda e opzioni, mostrare la bozza all’utente e verificare l’inserimento delle opzioni approvate. Questo è un flusso avviato dall’utente a partire dal punto di arresto del test.

## 6. Collaudare e preparare la consegna

1. Eseguire i test locali di riconoscimento, transizione, arresto e risposte tardive.
2. Sul portale, verificare una sessione dal login manuale fino ad almeno due popup di presenza, al completamento del video e all’avvio del successivo. Verificare separatamente l’arresto all’ingresso di un questionario o test e la ripresa da una lezione aperta a mano.
3. Ripetere l’avvio da un ambiente pulito e documentare installazione, comandi, recupero dopo sessione scaduta e configurazione del provider effettivamente collaudato.

La prima versione è pronta quando passa il collaudo locale e sono stati osservati sul portale sia il passaggio a un secondo video sia lo stop alla prova. Restano da verificare la configurazione grafica su Fedora, il comportamento del player e dei popup dal vivo, i segnali reali della schermata d’ingresso al test e l’abilitazione del piano Plus per la classificazione. Queste prove si fanno nei passaggi indicati e permettono di iniziare subito lo sviluppo con gli HTML disponibili.
