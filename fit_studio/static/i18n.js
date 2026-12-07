"use strict";
// Interface language. English is the source text; Italian is looked up by the English string.
// t("…{n}…", { n }) translates sentences built in code. Static and rendered text whose whole
// content is a known string is translated as it enters the page (see observe() below).

(function () {
  const stored = localStorage.getItem("fit-studio-lang");
  const lang = stored === "it" || stored === "en" ? stored : (navigator.language || "").toLowerCase().startsWith("it") ? "it" : "en";
  window.FIT_LANG = lang;
  document.documentElement.lang = lang;

  const IT = {
    // Navigation and frame
    "Library": "Archivio", "Plan": "Piano", "Diary": "Diario", "Export": "Esporta", "Local": "Locale",
    "(01) Library": "(01) Archivio", "(02) Plan": "(02) Piano", "(03) Diary": "(03) Diario", "(04) Export": "(04) Esporta",
    "Main navigation": "Navigazione principale", "FIT Studio, home": "FIT Studio, inizio",
    "Your training, your call": "Dati tuoi, decidi tu",
    "Saved locally": "Salvato in locale", "Your library is stored on this computer and kept between restarts.": "L'archivio resta su questo computer e si conserva tra un avvio e l'altro.",
    "Running locally": "In esecuzione in locale", "Switch language": "Cambia lingua", "by Matteo Masitto ↗": "di Matteo Masitto ↗",

    // Library
    "Workouts": "Allenamenti", "Import FIT and JSON files, check the data and export sessions.": "Importa file FIT e JSON, controlla i dati ed esporta le sessioni.",
    "Load example": "Carica esempio", "Import files": "Importa file", "Import workouts": "Importa allenamenti",
    "Import files or folders": "Importa file o cartelle", "Drag files here or choose a folder.": "Trascina qui i file o scegli una cartella.",
    "Choose folder": "Scegli cartella", "Importing…": "Importazione…", "Active time": "Tempo attivo", "Distance": "Distanza", "Sports": "Sport",
    "Imported sessions": "Sessioni importate", "Recorded distances": "Distanze registrate", "Excludes pauses, if recorded": "Pause escluse, se registrate",
    "Imported sports": "Sport importati", "Active time as reported by the source": "Tempo attivo come indicato dalla fonte",
    "Summary charts": "Grafici di riepilogo", "Distance per session": "Distanza per sessione", "Time by sport": "Tempo per sport",
    "Sessions": "Sessioni", "Search sessions": "Cerca sessioni", "Filter by sport": "Filtra per sport", "All sports": "Tutti gli sport",
    "Dates": "Date", "From": "Da", "To": "A", "Clear filters": "Azzera filtri", "Select all filtered sessions": "Seleziona tutte le sessioni filtrate",
    "SESSION": "SESSIONE", "DISTANCE": "DISTANZA", "TIME": "TEMPO", "DATA": "DATI",
    "No workouts yet": "Ancora nessun allenamento", "Import files or load the example data.": "Importa dei file o carica i dati di esempio.",
    "No sessions match the filters.": "Nessuna sessione corrisponde ai filtri.", "Waiting for your first workout": "In attesa del primo allenamento",
    "Show more": "Mostra altro", "Workout details": "Dettagli allenamento", "Select a workout": "Seleziona un allenamento",
    "Metrics, charts and laps.": "Metriche, grafici e giri.", "Select the sessions to export.": "Seleziona le sessioni da esportare.",
    "Check data": "Controlla dati", "Summary": "Riepilogo", "Available": "Disponibile", "EXAMPLE": "ESEMPIO",
    "Running": "Corsa", "Cycling": "Ciclismo", "Swimming": "Nuoto", "Walking": "Camminata", "Hiking": "Escursione", "Training": "Allenamento",
    "Transition": "Transizione", "Gym": "Palestra", "Other": "Altro", "Strength": "Forza",
    "Avg HR": "FC media", "Chart": "Grafico", "HR": "FC", "Pace": "Passo", "Speed": "Velocità", "Power": "Potenza",
    "Data quality": "Qualità dei dati", "No issues reported.": "Nessun problema segnalato.", "Original file": "File originale",
    "Remove from library": "Rimuovi dall'archivio", "Imported source": "Fonte importata",
    "1 km splits": "Parziali da 1 km", "Laps from source": "Giri dalla fonte", "Laps / sets from source": "Vasche / serie dalla fonte",
    "LAP": "GIRO", "SPLIT": "PARZIALE", "METRES": "METRI", "/KM": "/KM", "BPM": "BPM", "/100 M": "/100 M",
    "First 10 and last shown. The export includes all of them.": "Mostrati i primi 10 e l'ultimo. L'esportazione li comprende tutti.",
    "Source samples · time in minutes": "Campioni della fonte · tempo in minuti",
    "Lap averages from source · not instantaneous samples": "Medie per giro dalla fonte · non campioni istantanei",
    "No data series available.": "Nessuna serie di dati disponibile.", "This metric is not in the samples or laps.": "Questa metrica non è nei campioni né nei giri.",
    "No distances available.": "Nessuna distanza disponibile.", "No durations available.": "Nessuna durata disponibile.",
    "Check the files that were not imported": "Controlla i file non importati", "Close import summary": "Chiudi il riepilogo",
    "Workout removed.": "Allenamento rimosso.", "You can import more files. Your original files are unchanged.": "Puoi importare altri file. I tuoi file originali non sono cambiati.",
    "Workout removed from your local library.": "Allenamento rimosso dall'archivio locale.",
    "Please wait for the current import to finish.": "Attendi la fine dell'importazione in corso.",
    "No FIT, JSON or JSONL files in the selection.": "Nessun file FIT, JSON o JSONL nella selezione.",
    "Exceeds the 32 MB per-file limit.": "Supera il limite di 32 MB per file.", "Preparing example data…": "Preparo i dati di esempio…",
    "The example sessions are already in your library.": "Le sessioni di esempio sono già nell'archivio.",
    "Local server not reachable. Start FIT Studio and reload the page.": "Server locale non raggiungibile. Avvia FIT Studio e ricarica la pagina.",
    "{n} in library": "{n} in archivio", "Includes example data · {n} in library": "Include dati di esempio · {n} in archivio",
    "{n} sessions with distance": "{n} sessioni con distanza", "{n} sessions with duration": "{n} sessioni con durata",
    "{shown} of {total} sessions · {selected} selected in library": "{shown} di {total} sessioni · {selected} selezionate in archivio",
    "Last 8 · ": "Ultime 8 · ", " · {n} without distance": " · {n} senza distanza", " · {n} without duration": " · {n} senza durata",
    "… {n} more in between …": "… altri {n} in mezzo …", "Importing {i} of {n} · {file}": "Importo {i} di {n} · {file}",
    "{n} workouts imported": "{n} allenamenti importati", "1 workout imported": "1 allenamento importato",
    "{n} duplicates skipped": "{n} duplicati saltati", "1 duplicate skipped": "1 duplicato saltato",
    "{n} unsupported files ignored": "{n} file non supportati ignorati", "1 unsupported file ignored": "1 file non supportato ignorato",
    "{n} files not imported": "{n} file non importati", "1 file not imported": "1 file non importato",
    "{n} synthetic sessions added. No personal data.": "{n} sessioni sintetiche aggiunte. Nessun dato personale.",
    "Could not read folder: {message}": "Impossibile leggere la cartella: {message}", "Request failed ({status}).": "Richiesta non riuscita ({status}).",

    // Export and backup
    "Choose the format and the data to include.": "Scegli il formato e i dati da includere.", "← Back to library": "← Torna all'archivio",
    "Selection": "Selezione", "Select workouts in the library.": "Seleziona gli allenamenti nell'archivio.", "Change selection": "Cambia selezione",
    "Detail level": "Livello di dettaglio", "Compact for AI": "Compatto per l'AI", "Sessions, laps, units and data quality.": "Sessioni, giri, unità e qualità dei dati.",
    "Detailed": "Dettagliato", "Adds samples and decoded source data.": "Aggiunge campioni e dati della fonte decodificati.",
    "Format and content": "Formato e contenuto", "One single file": "Un unico file", "One session per line": "Una sessione per riga",
    "Include GPS coordinates": "Includi coordinate GPS", "When present in the selected data.": "Se presenti nei dati selezionati.",
    "Include identifiers": "Includi identificativi", "File names, UUIDs and other known identifying fields.": "Nomi file, UUID e altri campi identificativi noti.",
    "Leaving these fields out does not make the data anonymous.": "Escludere questi campi non rende anonimi i dati.",
    "EXPORT PREVIEW": "ANTEPRIMA ESPORTAZIONE", "Select at least one session": "Seleziona almeno una sessione",
    "Preview of the exported file": "Anteprima del file esportato", "Preview shortened. The download contains the full file.": "Anteprima accorciata. Il download contiene il file completo.",
    "Downloads directly to your computer": "Scarica direttamente sul tuo computer", "Download export": "Scarica esportazione", "0 workouts": "0 allenamenti",
    "No sessions selected": "Nessuna sessione selezionata", "Select at least one session in the library.": "Seleziona almeno una sessione nell'archivio.",
    "Preparing preview…": "Preparo l'anteprima…", "Preview unavailable. Try again or check the selection.": "Anteprima non disponibile. Riprova o controlla la selezione.",
    "Export ready. The download has started.": "Esportazione pronta. Il download è iniziato.",
    "{n} sessions · {distance} recorded": "{n} sessioni · {distance} registrati", " · includes synthetic examples": " · include esempi sintetici",
    "{n} workouts": "{n} allenamenti", "1 workout": "1 allenamento", "compact summary": "riepilogo compatto", "detailed data": "dati dettagliati",
    "{n} sessions · {profile} · UTF-8": "{n} sessioni · {profile} · UTF-8",
    "LIBRARY BACKUP": "BACKUP DELL'ARCHIVIO", "Back up everything": "Salva tutto", "Download backup": "Scarica backup", "Restore a backup": "Ripristina un backup",
    "One file with all workouts, original uploads, goal, plan, suggestions and diary. Keep it somewhere safe; restoring it replaces the current library, which is saved first in the":
      "Un file con tutti gli allenamenti, i file originali, obiettivo, piano, suggerimenti e diario. Conservalo in un posto sicuro; il ripristino sostituisce l'archivio attuale, che viene prima salvato nella cartella",
    "folder next to it.": "accanto.",
    "Replace your library with “{file}”? The current library is saved first in the backups folder.": "Sostituire l'archivio con «{file}»? L'archivio attuale viene prima salvato nella cartella backups.",
    "Backup restored: {n} workouts. The previous library was saved.": "Backup ripristinato: {n} allenamenti. L'archivio precedente è stato salvato.",
    "Watching “{name}”": "Cartella «{name}» sorvegliata", "{n} imported automatically. ": "{n} importati in automatico. ",
    "Last: {file}": "Ultimo: {file}", "Waiting for new files.": "In attesa di nuovi file.", " · {n} not imported": " · {n} non importati",

    // Plan
    "Goal and plan": "Obiettivo e piano", "Your assistant can read them and suggest changes.": "Il tuo assistente può leggerli e proporre modifiche.",
    "Nothing changes until you approve it.": "Niente cambia finché non approvi.", "Suggestions to review": "Suggerimenti da rivedere", "Refresh": "Aggiorna",
    "Earlier decisions": "Decisioni precedenti", "Weeks": "Settimane",
    "No suggestions waiting. When an assistant proposes a change over MCP, it appears here for you to approve or reject.":
      "Nessun suggerimento in attesa. Quando un assistente propone una modifica via MCP, compare qui e puoi approvarla o rifiutarla.",
    "Goal": "Obiettivo", "Keep": "Tieni", "Session": "Sessione", "Field": "Campo", "Now": "Ora", "Suggested": "Proposto",
    "New": "Nuova", "Removed": "Rimossa", "Changed": "Modificata", "Target date": "Data obiettivo", "Hours per week": "Ore a settimana", "Notes": "Note",
    "Untick a change to approve only the others.": "Togli la spunta a una modifica per approvare solo le altre.",
    "Note for the assistant": "Nota per l'assistente", "(optional, it can read it)": "(facoltativa, l'assistente la legge)",
    "e.g. Keep the long run on Sunday.": "es. Tieni il lungo di domenica.", "I have reviewed these changes": "Ho controllato queste modifiche",
    "Approve": "Approva", "Reject": "Rifiuta", "Approve {kept} of {n}": "Approva {kept} di {n}",
    "Keep at least one change, or reject the suggestion.": "Tieni almeno una modifica, oppure rifiuta il suggerimento.",
    "Approved. The change is now current.": "Approvato. La modifica è ora attiva.", "Approved {kept} of {n} changes.": "Approvate {kept} di {n} modifiche.",
    "Rejected. Nothing changed.": "Rifiutato. Niente è cambiato.",
    "Approved": "Approvato", "Rejected": "Rifiutato", "Out of date": "Superato", "Expired": "Scaduto",
    "Based on 1 workout": "Basato su 1 allenamento", "Based on {n} workouts": "Basato su {n} allenamenti", "Expires {when}": "Scade {when}",
    "Version {v} · changed by you on {when}": "Versione {v} · modificata da te il {when}",
    "Version {v} · suggested by {author}, approved by you on {when}": "Versione {v} · proposta da {author}, approvata da te il {when}",
    "Edit": "Modifica", "Add goal": "Aggiungi obiettivo", "Add sessions": "Aggiungi sessioni", "No goal yet.": "Ancora nessun obiettivo.",
    "No planned sessions yet.": "Ancora nessuna sessione pianificata.", "Date": "Data", "Sport": "Sport", "Time": "Tempo", "Actual": "Fatto",
    "Done": "Fatto", "Different": "Diverso", "Missed": "Saltato", "Upcoming": "In programma", "Open": "Apri",
    "Longer than planned by {n} min.": "Più lungo del previsto di {n} min.", "Shorter than planned by {n} min.": "Più corto del previsto di {n} min.",
    "Duration not recorded.": "Durata non registrata.", "Not in the plan:": "Fuori piano:",
    "{done} of {past}|past sessions done ({pct}%) · planned {planned} min, recorded {actual} min": "{done} di {past}|sessioni passate fatte ({pct}%) · previsti {planned} min, registrati {actual} min",
    " · {n} off by more than {pct}%": " · {n} fuori di oltre il {pct}%",
    "Matched by sport and day. “Different” means the duration is more than {pct}% away from the plan.":
      "Abbinati per sport e giorno. «Diverso» vuol dire che la durata si discosta dal piano di oltre il {pct}%.",
    "No workouts or planned sessions in the last 8 weeks.": "Nessun allenamento o sessione pianificata nelle ultime 8 settimane.",
    "Recorded min": "Min registrati", "Planned min": "Min previsti", "Minutes per week, recorded and planned": "Minuti a settimana, registrati e previsti",
    "Monday-to-Sunday weeks in local time. Distance sums only workouts that recorded one.": "Settimane da lunedì a domenica, ora locale. La distanza somma solo gli allenamenti che la registrano.",
    " The assistant reads the same totals with get_weekly_summary.": " L'assistente legge gli stessi totali con get_weekly_summary.",
    "Edit goal": "Modifica obiettivo", "Edit plan": "Modifica piano", "e.g. Run a 10K under 50 minutes": "es. Correre una 10 km sotto i 50 minuti",
    "Save goal": "Salva obiettivo", "Save plan": "Salva piano", "Cancel": "Annulla", "Add session": "Aggiungi sessione", "No sessions.": "Nessuna sessione.",
    "Remove session": "Rimuovi sessione", "Goal saved.": "Obiettivo salvato.", "Plan saved.": "Piano salvato.",
    "The {target} changed while you were editing (now version {v}). Saving is blocked so that change is not lost: cancel to see it, then edit again.":
      "{target} è cambiato mentre lo modificavi (ora versione {v}). Il salvataggio è bloccato per non perdere quella modifica: annulla per vederla, poi modifica di nuovo.",
    "The {target} changed while you were editing. Your draft is still open: cancel to see the current version, then edit again.":
      "{target} è cambiato mentre lo modificavi. La tua bozza è ancora aperta: annulla per vedere la versione attuale, poi modifica di nuovo.",
    "goal": "L'obiettivo", "plan": "Il piano",
    "Connect an assistant (MCP)": "Collega un assistente (MCP)",
    "Add this server to an MCP client that runs on this computer, such as Claude Desktop. The assistant can read your workouts, goal and plan, and propose changes. GPS coordinates and known identifiers are left out. Only connect assistants you trust with your training data.":
      "Aggiungi questo server a un client MCP che gira su questo computer, come Claude Desktop. L'assistente può leggere allenamenti, obiettivo e piano, e proporre modifiche. Coordinate GPS e identificativi noti restano fuori. Collega solo assistenti a cui affidi i tuoi dati di allenamento.",
    "MCP client configuration": "Configurazione del client MCP", "Copy configuration": "Copia configurazione",
    "Configuration copied.": "Configurazione copiata.", "Select the text and copy it manually.": "Seleziona il testo e copialo a mano.",
    "Could not load the plan: {message}": "Impossibile caricare il piano: {message}",

    // Diary and comparable sessions
    "Questions about your training, the workouts that answer them, and your own conclusions.": "Domande sul tuo allenamento, gli allenamenti che rispondono e le tue conclusioni.",
    "New question": "Nuova domanda", "What do you want to find out?": "Cosa vuoi scoprire?",
    "e.g. Is my heart rate lower at the same easy pace than in October?": "es. La mia FC è più bassa allo stesso passo facile rispetto a ottobre?",
    "Any": "Qualsiasi", "Optional": "Facoltativo", "Add question": "Aggiungi domanda",
    "Add workouts as evidence from the workout detail in the Library. Assistants can read the diary over MCP but cannot write it.":
      "Aggiungi allenamenti come prove dal dettaglio nell'Archivio. Gli assistenti leggono il diario via MCP ma non possono scriverlo.",
    "Comparable sessions": "Sessioni comparabili", "Looking for comparable sessions…": "Cerco sessioni comparabili…",
    "Same sport, earlier, distance within ±{pct}%.": "Stesso sport, precedenti, distanza entro ±{pct}%.",
    "No earlier session matches. Rule: {rule}": "Nessuna sessione precedente corrisponde. Regola: {rule}",
    "pace {value}": "passo {value}", "HR {value} bpm": "FC {value} bpm", "Comparable sessions unavailable: {message}": "Sessioni comparabili non disponibili: {message}",
    "Diary question": "Domanda del diario", "Add as evidence": "Aggiungi come prova", "Added to the diary question.": "Aggiunto alla domanda del diario.",
    "No open question left to add this workout to.": "Nessuna domanda aperta a cui aggiungere questo allenamento.", "No diary questions yet.": "Ancora nessuna domanda nel diario.",
    "Open the diary": "Apri il diario", "closed": "chiusa", "Closed": "Chiusa",
    "{sport}version {v} · updated {when}": "{sport}versione {v} · aggiornata {when}", "Evidence ({n})": "Prove ({n})",
    "No workouts yet. Open a workout in the Library and choose “Add as evidence”.": "Ancora nessun allenamento. Apri un allenamento nell'Archivio e scegli «Aggiungi come prova».",
    "Your conclusion": "La tua conclusione", "What do these workouts tell you?": "Cosa ti dicono questi allenamenti?",
    "Save conclusion": "Salva conclusione", "Save and close": "Salva e chiudi", "Reopen": "Riapri", "Remove": "Rimuovi",
    "Workout removed from the library": "Allenamento rimosso dall'archivio", "(removed from the evidence on the next save)": "(tolto dalle prove al prossimo salvataggio)",
    "No questions yet. Ask something you want your workouts to answer, then collect the sessions that answer it.":
      "Ancora nessuna domanda. Chiedi qualcosa a cui i tuoi allenamenti possono rispondere, poi raccogli le sessioni che rispondono.",
    "Question added.": "Domanda aggiunta.", "Could not load the diary: {message}": "Impossibile caricare il diario: {message}",
  };

  Object.assign(IT, {
    "Saved splits": "Parziali salvati", "1 mile": "1 miglio", "Custom…": "Personalizza…", "Split length": "Lunghezza dei parziali",
    "Length": "Lunghezza", "Unit": "Unità", "Apply": "Applica", "Splits": "Parziali", "Calculating…": "Calcolo…",
    "Splits every {length}": "Parziali ogni {length}", "No saved splits for this workout.": "Nessun parziale salvato per questo allenamento.",
    "Some values are estimated from the original laps.": "Alcuni valori sono stimati dai giri originali.",
    "{n} splits have no time: not enough samples.": "{n} parziali senza tempo: campioni insufficienti.",
    "Calculated from the recorded data; the saved splits and the export do not change.": "Calcolati dai dati registrati; i parziali salvati e l'esportazione non cambiano.",
    "Enter a length greater than zero.": "Inserisci una lunghezza maggiore di zero.",
    "Choose a split length in metres or in seconds.": "Scegli una lunghezza dei parziali in metri o in secondi.",
    "Swimming keeps the laps recorded by the source.": "Il nuoto mantiene le vasche registrate dalla fonte.",
    "This workout has no distance to split.": "Questo allenamento non ha una distanza da dividere.",
    "Time splits need a distance time series and known pauses; this file does not have them.": "I parziali a tempo richiedono una serie della distanza e le pause note; questo file non le ha.",
  });

  Object.assign(IT, {
    "Earlier versions": "Versioni precedenti", "Hide earlier versions": "Nascondi versioni precedenti", "{n} h/week": "{n} h/settimana",
    "No sessions": "Nessuna sessione", "{n} sessions · {from} – {to} · {minutes} min": "{n} sessioni · {from} – {to} · {minutes} min",
    "Loading…": "Caricamento…", "Version {v}": "Versione {v}", "you": "tu", "Current": "Attuale", "Restore": "Ripristina",
    "Bring back version {v}? It becomes the current {target} as a new version; nothing is deleted.": "Ripristinare la versione {v}? Diventerà quella attuale, salvata come nuova versione; non viene cancellato nulla.",
    "Version {v} restored as version {new}.": "Versione {v} ripristinata come versione {new}.",
    "version must be a positive integer.": "version deve essere un intero positivo.",
  });

  Object.assign(IT, {
    "Listed workouts": "Ha elencato gli allenamenti", "Opened a workout": "Ha aperto un allenamento", "Asked for splits": "Ha chiesto i parziali",
    "Read goal and plan": "Ha letto obiettivo e piano", "Read plan versus actual": "Ha letto piano e realtà", "Read weekly totals": "Ha letto i totali settimanali",
    "Checked a suggestion": "Ha controllato un suggerimento", "Compared workouts": "Ha confrontato allenamenti", "Read the diary": "Ha letto il diario",
    "Proposed a change": "Ha proposto una modifica", "Assistant activity": "Attività dell'assistente",
    "No assistant has connected yet.": "Nessun assistente si è ancora collegato.", "Last call {when} from {client}": "Ultima chiamata {when} da {client}",
    "FIT Studio records which tools were called and with which arguments, not what the assistant received. The last {n} calls are kept.":
      "FIT Studio registra quali strumenti sono stati chiamati e con quali argomenti, non cosa ha ricevuto l'assistente. Vengono conservate le ultime {n} chiamate.",
  });

  Object.assign(IT, {
    "FOR ANY AI CHAT": "PER QUALSIASI CHAT AI", "Context pack": "Pacchetto di contesto",
    "Goal, plan versus actual, weekly totals, recent sessions and your diary in one Markdown text. Paste it into a chat that is not connected over MCP. Summaries only: no samples, GPS or identifiers.":
      "Obiettivo, piano e realtà, totali settimanali, sessioni recenti e diario in un unico testo Markdown. Incollalo in una chat non collegata via MCP. Solo riepiloghi: niente campioni, GPS o identificativi.",
    "Period": "Periodo", "4 weeks": "4 settimane", "8 weeks": "8 settimane", "12 weeks": "12 settimane", "26 weeks": "26 settimane",
    "Copy as text": "Copia come testo", "Context pack text": "Testo del pacchetto di contesto", "Download .md": "Scarica .md",
    "Context pack copied: {n} characters. Paste it into your AI chat.": "Pacchetto copiato: {n} caratteri. Incollalo nella tua chat AI.",
  });

  Object.assign(IT, {
    "Heart-rate zones": "Zone di frequenza cardiaca", "Your maximum heart rate": "La tua frequenza cardiaca massima", "Show zones": "Mostra le zone",
    "The highest value in your library is {n} bpm. A value from a maximal test is better; it is used for every workout.":
      "Il valore più alto nel tuo archivio è {n} bpm. Meglio un valore da un test massimale; vale per tutti gli allenamenti.",
    "Used for every workout. A value from a maximal test is best.": "Vale per tutti gli allenamenti. Il valore migliore viene da un test massimale.",
    "max {n} bpm": "max {n} bpm", "Change": "Modifica", "Maximum heart rate saved.": "Frequenza cardiaca massima salvata.",
    "Share of maximum heart rate: under 65%, 65–80%, 80–88%, 88–95%, 95% and over. {basis}.":
      "Quota della frequenza cardiaca massima: sotto 65%, 65–80%, 80–88%, 88–95%, 95% e oltre. {basis}.",
    "Active time only": "Solo tempo attivo", "Pauses unknown: recorded time": "Pause sconosciute: tempo registrato",
  });

  // Messages from the server: import problems, data-quality notes and API errors.
  Object.assign(IT, {
    "Workout not found.": "Allenamento non trovato.", "No original file is stored for this workout.": "Per questo allenamento non è salvato il file originale.",
    "Invalid file name.": "Nome file non valido.", "File too large: the limit is 32 MB per file.": "File troppo grande: il limite è 32 MB per file.",
    "The file is empty.": "Il file è vuoto.", "Invalid export options.": "Opzioni di esportazione non valide.",
    "Select at least one workout.": "Seleziona almeno un allenamento.", "One of the selected workouts is no longer available.": "Uno degli allenamenti selezionati non è più disponibile.",
    "Invalid privacy options.": "Opzioni di privacy non valide.", "Request body too large.": "Richiesta troppo grande.", "Invalid JSON body.": "Corpo JSON non valido.",
    "Send approve: true or false.": "Invia approve: true o false.", "The note must be text.": "La nota deve essere testo.",
    "accepted must be a list of change numbers.": "accepted deve essere un elenco di numeri di modifica.", "The backup is larger than 2 GB.": "Il backup supera i 2 GB.",
    "Send expected_version from the question you edited.": "Invia expected_version della domanda che hai modificato.",
    "Inconsistent table in the source data: fields cannot be filtered safely.": "Tabella incoerente nei dati di origine: i campi non si possono filtrare in sicurezza.",
    "Invalid export profile or format.": "Profilo o formato di esportazione non valido.",
    "Question not found.": "Domanda non trovata.", "This question changed in the meantime. Reload it and try again.": "Questa domanda è cambiata nel frattempo. Ricaricala e riprova.",
    "Some evidence workouts are not in the library.": "Alcuni allenamenti indicati come prova non sono nell'archivio.",
    "Some evidence workout ids are not in the library.": "Alcuni allenamenti indicati come prova non sono nell'archivio.",
    "Target must be 'goal' or 'plan'.": "La destinazione deve essere 'goal' o 'plan'.", "Proposal not found.": "Suggerimento non trovato.",
    "These changes depend on each other (same day and sport). Keep them together or reject the suggestion.":
      "Queste modifiche dipendono l'una dall'altra (stesso giorno e sport). Tienile insieme o rifiuta il suggerimento.",
    "This request_key was already used for a different proposal.": "Questa request_key è già stata usata per un altro suggerimento.",
    "base_version must be a non-negative integer.": "base_version deve essere un intero non negativo.",
    "The reason must be text.": "Il motivo deve essere testo.", "Explain the reason for the change.": "Spiega il motivo della modifica.",
    "The reason is limited to 1000 characters.": "Il motivo è limitato a 1000 caratteri.",
    "The session summary is not a JSON object.": "Il riepilogo della sessione non è un oggetto JSON.",
    "Missing or invalid start time: the session cannot be identified.": "Ora di inizio mancante o non valida: la sessione non si può identificare.",
    "Invalid time series.": "Serie temporale non valida.", "metric_units must be an object.": "metric_units deve essere un oggetto.",
    "The session has no valid start time.": "La sessione non ha un'ora di inizio valida.", "No workout session found.": "Nessuna sessione di allenamento trovata.",
    "Invalid lap, record or length messages.": "Messaggi di lap, record o vasche non validi.",
    "Multisport FIT: session time ranges are incomplete; sessions are not merged automatically.": "FIT multisport: gli intervalli delle sessioni sono incompleti; le sessioni non vengono unite automaticamente.",
    "Unrecognised JSON format: expected a workout with sport and session.": "Formato JSON non riconosciuto: serve un allenamento con sport e sessione.",
    "The JSON must contain a workout or a list of workouts.": "Il JSON deve contenere un allenamento o un elenco di allenamenti.",
    "Unreadable FIT file or CRC check failed. The original file is not modified.": "File FIT illeggibile o controllo CRC non superato. Il file originale non viene modificato.",
    "Unsupported format. Choose .fit, .json or .jsonl files.": "Formato non supportato. Scegli file .fit, .json o .jsonl.",
    "The file contains no workouts.": "Il file non contiene allenamenti.",
    "Invalid JSON or unsupported structure. No data from the file was imported.": "JSON non valido o struttura non supportata. Nessun dato del file è stato importato.",
    "This is not a FIT Studio backup.": "Questo non è un backup di FIT Studio.", "This backup comes from a newer FIT Studio. Update the app first.": "Questo backup viene da una versione più recente di FIT Studio. Aggiorna prima l'app.",
    "The backup file is damaged.": "Il file di backup è danneggiato.", "The backup file is damaged: a stored value is not valid.": "Il file di backup è danneggiato: un valore salvato non è valido.",
    "Skipped: empty or larger than 32 MB.": "Saltato: vuoto o più grande di 32 MB.",
    // Data-quality notes
    "Some session metrics are not available; they stay null in the export.": "Alcune metriche della sessione non sono disponibili; nell'esportazione restano null.",
    "Pool length not available.": "Lunghezza della vasca non disponibile.",
    "The file contains summaries only, with no time series to display.": "Il file contiene solo riepiloghi, senza serie temporali da mostrare.",
    "The sum of lap distances differs from the session distance.": "La somma delle distanze dei lap è diversa dalla distanza della sessione.",
    "The source does not declare the session pace unit; it is not guessed.": "La fonte non dichiara l'unità del passo della sessione; non viene indovinata.",
    "Older compact export: some zeros in laps may mean missing measurements.": "Esportazione compatta meno recente: alcuni zeri nei lap possono indicare misure mancanti.",
    "The source reports partial heart rate coverage.": "La fonte segnala una copertura parziale della frequenza cardiaca.",
    "1,000 m splits. Some metrics are estimated from the original laps; the method is described in the export.":
      "Parziali da 1.000 m. Alcune metriche sono stimate dai lap originali; il metodo è descritto nell'esportazione.",
    "Some split times are not available: there are not enough samples or lap durations.": "Alcuni tempi dei parziali non sono disponibili: mancano campioni o durate dei lap.",
    "The rebuilt split duration differs from the session; times have not been rescaled.": "La durata ricostruita dei parziali differisce dalla sessione; i tempi non sono stati riscalati.",
  });
  const TARGETS = { goal: "l'obiettivo", plan: "il piano" };
  const TARGET_NAMES = { goal: "Obiettivo", plan: "Piano" };
  const THE_TARGET = { goal: "L'obiettivo", plan: "Il piano" };
  // Server sentences with a variable part: [pattern, Italian builder].
  const PATTERNS = [
    [/^Invalid (goal|plan): (.*)$/s, (m) => `${TARGET_NAMES[m[1]]} non valido: ${m[2]}`],
    [/^Invalid question: (.*)$/s, (m) => `Domanda non valida: ${m[1]}`],
    [/^Choose changes by number, from 0 to (\d+)\.$/, (m) => `Scegli le modifiche per numero, da 0 a ${m[1]}.`],
    [/^Evidence must be at most (\d+) workout ids\.$/, (m) => `Le prove possono essere al massimo ${m[1]} allenamenti.`],
    [/^(\d+) suggestions are already waiting for review\..*$/s, (m) => `${m[1]} suggerimenti aspettano già la tua revisione. Decidi prima di chiederne altri.`],
    [/^The proposed (goal|plan) is identical to the current one\.$/, (m) => `${THE_TARGET[m[1]]} proposto è identico a quello attuale.`],
    [/^This proposal is already (\w+)\.$/, (m) => `Questo suggerimento è già ${({ approved: "approvato", rejected: "rifiutato", stale: "superato", expired: "scaduto" })[m[1]] || m[1]}.`],
    [/^The (goal|plan) changed after this proposal was made\..*$/s, (m) => `${THE_TARGET[m[1]]} è cambiato dopo questo suggerimento, che è stato segnato come superato: chiedine uno nuovo all'assistente.`],
    [/^The (goal|plan) is now at version (\d+), not (\d+)\..*$/s, (m) => `${THE_TARGET[m[1]]} ora è alla versione ${m[2]}, non ${m[3]}. Rileggilo e basa la modifica sulla versione attuale.`],
    [/^Invalid (\w+) header\.$/, (m) => `Intestazione ${m[1]} non valida.`],
    [/^Duplicate or too many (\w+) columns\.$/, (m) => `Colonne ${m[1]} duplicate o troppe.`],
    [/^The (\w+) rows do not match the declared columns\.$/, (m) => `Le righe ${m[1]} non corrispondono alle colonne dichiarate.`],
    [/^Invalid negative value: (.+)\.$/, (m) => `Valore negativo non valido: ${m[1]}.`],
    [/^The library is limited to ([\d,]+) workouts\.$/, (m) => `L'archivio è limitato a ${m[1].replace(/,/g, ".")} allenamenti.`],
    [/^The backup has more than ([\d,]+) workouts\.$/, (m) => `Il backup ha più di ${m[1].replace(/,/g, ".")} allenamenti.`],
    [/^The heart rate series has (\d+) gaps of more than 30 seconds without samples\.$/, (m) => `La serie della frequenza cardiaca ha ${m[1]} vuoti di oltre 30 secondi senza campioni.`],
    [/^Example of partial heart rate coverage: (\d+)% of active time\.$/, (m) => `Esempio di copertura parziale della frequenza cardiaca: ${m[1]}% del tempo attivo.`],
    [/^Cannot read the (folder|file): (.*)$/s, (m) => `Impossibile leggere ${m[1] === "folder" ? "la cartella" : "il file"}: ${m[2]}`],
    [/^([\d,]+) files found; only the newest ([\d,]+) are watched\.$/, (m) => `${m[1].replace(/,/g, ".")} file trovati; vengono controllati solo i ${m[2].replace(/,/g, ".")} più recenti.`],
    [/^The split length must be between (\d+) m and (\d+) km\.$/, (m) => `La lunghezza dei parziali deve essere tra ${m[1]} m e ${m[2]} km.`],
    [/^The split time must be between (\d+) seconds and (\d+) hours\.$/, (m) => `La durata dei parziali deve essere tra ${m[1]} secondi e ${m[2]} ore.`],
    [/^That would make more than (\d+) splits\. Choose a longer (length|time)\.$/, (m) => `Verrebbero più di ${m[1]} parziali. Scegli ${m[2] === "time" ? "una durata" : "una lunghezza"} maggiore.`],
    [/^There is no (goal|plan) version (\d+)\.$/, (m) => `Non esiste la versione ${m[2]} ${m[1] === "goal" ? "dell'obiettivo" : "del piano"}.`],
    [/^Version (\d+) is the same as the current (goal|plan)\.$/, (m) => `La versione ${m[1]} è uguale ${m[2] === "goal" ? "all'obiettivo" : "al piano"} attuale.`],
    [/^Restored version (\d+)$/, (m) => `Ripristinata la versione ${m[1]}`],
    [/^Maximum heart rate must be between (\d+) and (\d+) bpm\.$/, (m) => `La frequenza cardiaca massima deve essere tra ${m[1]} e ${m[2]} bpm.`],
    [/^Unexpected error: (.*)$/s, (m) => `Errore imprevisto: ${m[1]}`],
  ];

  const table = lang === "it" ? IT : {};
  function lookup(text) {
    if (text in table) return table[text];
    if (lang === "en" || typeof text !== "string") return text;
    for (const [pattern, build] of PATTERNS) {
      const match = pattern.exec(text);
      if (match) return build(match);
    }
    return text;
  }
  window.t = (text, vars = {}) => String(lookup(text)).replace(/\{(\w+)\}/g, (match, key) => key in vars ? vars[key] : match);

  // Translate text nodes and attributes whose whole (trimmed) content is a known string.
  const ATTRIBUTES = ["placeholder", "aria-label", "title"];
  function translate(root) {
    if (lang === "en") return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    for (let node = root; node; node = walker.nextNode()) {
      if (node.nodeType === Node.TEXT_NODE) {
        const key = node.data.trim();
        if (key && table[key] && !node.parentElement?.closest("pre, [data-user]")) node.data = node.data.replace(key, table[key]);
      } else if (node.nodeType === Node.ELEMENT_NODE) {
        for (const name of ATTRIBUTES) {
          const value = node.getAttribute(name);
          if (value && table[value]) node.setAttribute(name, table[value]);
        }
      }
    }
  }
  window.translateTree = translate;
  if (lang !== "en") {
    new MutationObserver((records) => {
      for (const record of records) for (const node of record.addedNodes) translate(node);
    }).observe(document.documentElement, { childList: true, subtree: true });
    document.addEventListener("DOMContentLoaded", () => translate(document.body));
  }

  document.addEventListener("DOMContentLoaded", () => {
    const toggle = document.getElementById("lang-switch");
    if (!toggle) return;
    toggle.textContent = lang === "it" ? "EN" : "IT";
    toggle.setAttribute("aria-label", lang === "it" ? "Switch to English" : "Passa all'italiano");
    toggle.addEventListener("click", () => {
      localStorage.setItem("fit-studio-lang", lang === "it" ? "en" : "it");
      location.reload();
    });
  });
})();
