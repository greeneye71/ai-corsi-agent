# Specifiche dell’applicazione per Conflavoro Classroom

## Obiettivo della prima versione

L’applicazione apre Conflavoro Classroom in un browser visibile. L’utente accede al portale, sceglie il corso e avvia l’automazione dalla lezione aperta. L’app gestisce il video, i popup di presenza e completamento e il passaggio al modulo successivo. All’arrivo di un questionario o di un test restituisce il controllo all’utente. [Conflavoro Classroom](https://classroom.conflavoro.it/)

## Browser e pannello di controllo

- L’app gira in locale in Python. Playwright apre Chromium con un profilo dedicato, che conserva la sessione finché Classroom la considera valida. L’utente inserisce le credenziali direttamente nella pagina del portale. [Playwright per Python](https://playwright.dev/python/docs/api/class-browsertype#browser-type-launch-persistent-context)
- Il pannello desktop usa CustomTkinter. Mostra la versione dell’app, il modulo corrente, lo stato della sessione, la quota di video vista quando il portale la espone e un breve registro delle azioni. Offre «Avvia», «Pausa» o «Riprendi» e «Ferma». [Widget di CustomTkinter](https://customtkinter.tomschimansky.com/documentation/widgets/)
- L’automazione riguarda la scheda del corso da cui è stata avviata. «Pausa» sospende le nuove azioni finché l’utente sceglie «Riprendi». «Ferma» conclude l’automazione e lascia il browser disponibile per l’uso manuale. I controlli restano utilizzabili durante le attese del browser e dell’IA.

## Riproduzione e avanzamento

1. **Avvio del video.** L’app attende il player e usa il suo pulsante «Riproduci» quando è disponibile. Mostra «Video in riproduzione» quando il tempo del video avanza. Se il player esce dalla pausa ma il tempo resta fermo durante l’avvio, l’app prova una sola sequenza di pausa e riproduzione. Se serve un gesto per consentire l’autoplay o il tentativo fallisce, il pannello indica come intervenire nel player. [Riproduzione automatica in Chromium](https://developer.chrome.com/blog/autoplay)
2. **Controllo presenza.** L’app riconosce il dialogo «Controllo presenza» e preme il suo pulsante «OK» una volta per comparsa. Se la conferma chiude il popup e il video rimane in pausa a causa del dialogo, l’app lo riprende dalla posizione corrente. Una pausa scelta dall’utente richiede il suo comando di ripresa.
3. **Completamento.** Quando appare «Bene!» con il messaggio che il video è stato visionato per intero, l’app conferma con «OK» e attende la chiusura del dialogo. L’avanzamento richiede il link «Prossimo modulo» abilitato, con una destinazione valida sul portale. La destinazione viene letta dalla pagina corrente e aperta al massimo una volta per passaggio.
4. **Modulo seguente.** L’app attende il caricamento del nuovo modulo e ne riconosce il tipo. Se è un video, lo avvia. Se è un modulo file, salva le dispense locali per corso e modulo, poi prosegue quando «Prossimo modulo» è abilitato. Una dispensa già salvata viene riutilizzata. Un errore di download mette in pausa l’avanzamento e mostra il problema nel pannello.
5. **Fine del corso.** Quando Classroom segnala la fine del corso, l’app conclude la sessione automatica. Se l’avanzamento è ancora in attesa, il pannello mostra quale segnale del portale sta aspettando.

## Arresto su questionari e test

Se il portale identifica il prossimo modulo come questionario, quiz o test prima della navigazione, l’app si ferma sul modulo corrente. Se il tipo si riconosce solo dopo l’apertura, l’app si ferma sulla schermata d’ingresso. In entrambi i casi il pannello mostra «Questionario o test raggiunto» e lascia all’utente l’avvio della prova, le risposte e l’invio. Questa regola ha precedenza su ogni azione automatica, anche quando l’IA suggerisce di proseguire. L’utente può riattivare l’automazione da una successiva lezione video.

## Riconoscimento delle schermate e IA a runtime

Le regole locali riconoscono i casi noti dal tipo di modulo, dal titolo e dal messaggio dei dialoghi e dal nome e dallo stato dei controlli. Se, terminato il caricamento, lo stato resta incerto, l’app può inviare all’IA solo titoli, messaggi pertinenti e stato dei controlli. Il modello restituisce uno stato candidato e gli elementi a supporto. Prima di ogni azione l’app verifica le condizioni previste sulla pagina corrente. Se manca un riscontro o la risposta arriva dopo un cambio di pagina, l’app attende un intervento. Le schermate note funzionano anche con l’IA disattivata.

- **ChatGPT Plus.** Prima scelta da verificare. L’utente autorizza «Accedi con ChatGPT» nel browser. Il classificatore chiama direttamente la Responses API con il token autorizzato. Le richieste idonee usano la quota del piano. La prova iniziale è una classificazione di esempio con l’account dell’utente. [Uso del piano ChatGPT nelle app locali](https://developers.openai.com/siwc/token-sharing-open-source)
- **OpenRouter.** Alternativa selezionabile dall’utente, con una chiave dedicata e un modello configurabile. Un modello gratuito può servire per le prime prove. Se un provider è indisponibile o raggiunge il proprio limite, il pannello lo segnala e l’utente decide se cambiare. [Piani OpenRouter](https://openrouter.ai/pricing)

### Proposta per il ripasso e i questionari

Su un test a scelta singola, l’utente apre l’assistente dal pannello. L’app cerca i passaggi pertinenti nelle dispense del corso e mostra le risposte candidate con la citazione, il documento e la pagina. Se le dispense non bastano, l’app può mostrare una proposta motivata basata sulle conoscenze del modello. Queste proposte sono indicate come da verificare e iniziano deselezionate. L’utente rivede e seleziona le proposte da inserire. La compilazione riguarda i campi ancora vuoti e verifica che la pagina del test sia la stessa. L’avvio e la consegna della prova spettano all’utente.

## Gestione delle attese

Se il popup resta aperto dopo la conferma, il player non risponde, la connessione cade o la sessione scade, l’app mostra il motivo dell’attesa. Dopo l’intervento, «Riprendi» rilegge la pagina aperta prima di agire. La navigazione, l’avvio del video e ogni conferma sono verificati sul modulo corrente, così aggiornamenti ripetuti della pagina e risposte tardive non ripetono un’azione già eseguita.

## Evidenze e collaudo

| Caso | Risultato atteso |
| --- | --- |
| Login manuale e avvio | L’app apre Classroom. L’utente accede, sceglie la lezione e avvia l’automazione dal pannello. |
| `dati da studiare/1.html` e `2.html` | Riconosce il modulo video Vimeo, il 28% visto e «Prossimo modulo» disabilitato. |
| `3.html` e `6.html` | Riconosce i link abilitati e legge la destinazione di ciascuno. `3.html` mostra il 100% visto. |
| `4.html` e `5.html` | Distingue «Controllo presenza» da «Bene!» e individua l’«OK» nel dialogo giusto. Un avviso con testo diverso richiede un intervento. |
| `7.html` | Riconosce il modulo file «DISPENSE_Radiazioni ottiche artificiali e laser», salva la sua dispensa e attiva «Prossimo modulo» dopo il salvataggio. |
| Due richieste di presenza in una lezione reale | Conferma ogni comparsa una volta. Il video continua o riprende dalla posizione corrente. |
| Fine di una lezione reale seguita da un video | Chiude il dialogo di completamento se appare, attende il link abilitato, apre il modulo seguente e avvia il video appena possibile. |
| Questionario o test | L’automazione si ferma prima dell’avvio della prova. |
| Pausa durante un’attesa o una risposta IA | Il pannello resta reattivo. Le azioni automatiche ripartono solo dopo «Riprendi». |
| IA spenta, indisponibile o senza riscontri | I casi noti funzionano. Per uno stato incerto il pannello indica che serve un intervento. |

Gli HTML sono sufficienti per il riconoscimento iniziale. Il collaudo sul portale comprende il comportamento del player, dei popup e dell’assistente sul test. L’esempio locale `8-test.html` rappresenta la pagina delle domande del test finale. La prova con ChatGPT Plus richiede il consenso dell’utente durante l’accesso.

L’ordine di lavoro è descritto nel [piano di implementazione](PIANO_IMPLEMENTAZIONE.md).
