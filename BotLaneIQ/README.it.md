# BotLane IQ

[English README](README.md) · [Architettura](docs/architecture.md) · [Sviluppo](docs/development.md)

Applicazione desktop locale per League of Legends, dedicata ai giocatori ADC e support. Segue automaticamente la champion select e propone i campioni più coerenti con il matchup e i pool personali. La panoramica mostra una proposta principale, due alternative e un pulsante per approfondire i motivi della scelta.

## Avvio dal codice sorgente

Su Windows x64, installa Python 3.13 e apri un terminale nella cartella del repository:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe desktop.py
```

Il repository non include l'eseguibile o il runtime Windows. Per crearli segui la [guida di sviluppo](docs/development.md). Per una prova grafica senza entrare in coda, apri **Impostazioni → App e dati → Preferenze del consiglio → Anteprima panoramica**.

## Configurazione e utilizzo

- **Profili e storico:** crea un profilo con Riot ID completo e server, salva il pool per ruolo e, se necessario, sincronizza la cronologia Solo/Duo con le timeline. Per limitare i candidati, attiva il filtro del pool e salva.
- **Pick:** seleziona il profilo ADC, il profilo support e la modalità desiderata (ADC, support o coppia). Il draft è sempre acquisito automaticamente dal client; il menu permette di correggere i due ruoli avversari.
- **App e dati:** il percorso del lockfile viene memorizzato. Se il collegamento automatico non individua League, selezionalo una volta in questa sezione. Non condividere il contenuto del file.
- **Panoramica:** compare nelle champion select Normal Draft, Ranked Solo/Duo e Ranked Flex. Dal menu sulla carta puoi correggere i ruoli, cambiare modalità, riagganciare o chiudere. Il pulsante MATCHUPS apre il dettaglio nell'app completa.
- **Rendimento:** consulta lo storico, la familiarità e l'indice personale. Non sono previste autovalutazioni manuali di bravura.
- **La tua coppia:** analizza le partite condivise. Le vecchie osservazioni senza informazione sulla squadra sono segnalate come non verificate.

Non serve una chiave Riot per leggere i pick locali. La chiave serve per le richieste alle API ufficiali, per esempio la sincronizzazione dello storico. Usa solo credenziali autorizzate e inseriscile localmente.

## Come interpretare i consigli

Il punteggio è un **indice su 100**, non una probabilità di vittoria. Il motore considera il piano di corsia, le interazioni fra abilità, i ban, la disponibilità e la familiarità. I pesi strategici non sono ancora validati su una popolazione reale. La sicurezza dell'assegnazione dei ruoli è euristica; se il draft è ambiguo puoi correggerla.

L'archivio di riferimento è separato dalle partite personali. La raccolta Riot è sperimentale, cumulativa e deduplicata; serve per costruire un campione di confronto. Non viene distribuito un modello addestrato. Prima di attivare il modello statistico occorrono dati sufficienti nella stessa patch e piattaforma, una verifica temporale positiva e adeguata copertura. Per la procedura e i limiti leggi [Dati e privacy](docs/data-and-privacy.md).

## Backup e aggiornamenti

Le partite e le preferenze si trovano fuori dalla cartella del programma, in `%LOCALAPPDATA%\BotLaneIQ`. L'export SQLite salva l'archivio dei profili, **non** gli archivi matchup separati. Per una copia completa, chiudi l'app e salva tutta la cartella dati in un luogo privato.

Il repository contiene soltanto sorgenti, asset statici e test sintetici: nessun account reale preconfigurato, nessuno storico personale, nessuna chiave e nessun report privato. Non importare questi dati in Git.

## Stato del progetto

Versione 0.5.5, sviluppo. La pubblicazione del codice non equivale all'approvazione Riot o alla scelta di una licenza open source. Prima di una distribuzione pubblica vanno completati i controlli indicati in [Licenze e attribuzioni](THIRD_PARTY_NOTICES.md) e nella [guida di sviluppo](docs/development.md). BotLane IQ è un progetto indipendente, non approvato o sponsorizzato da Riot Games.
