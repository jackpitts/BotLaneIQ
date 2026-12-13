"""Presentation only: client phases, accessible names and restrained status colors."""
_STATES = {
    'waiting': ('In attesa di League', '#8e969c', 'Apri League of Legends'),
    'connected': ('Client online', '#5aba98', 'In attesa della champion select'),
    'None': ('Client online', '#5aba98', 'In attesa della champion select'),
    'Lobby': ('In lobby', '#5aba98', 'In attesa della champion select'),
    'Matchmaking': ('In coda', '#72a9e3', 'Ricerca partita'),
    'ReadyCheck': ('Partita trovata', '#e0b56b', 'In attesa della champion select'),
    'ChampSelect': ('Champion select', '#62ce99', 'In attesa dei pick'),
    'GameStart': ('Caricamento', '#9d9de8', 'Caricamento partita'),
    'InProgress': ('In partita', '#9d9de8', 'Partita in corso'),
    'Reconnect': ('Riconnessione', '#e0b56b', 'Riconnessione alla partita'),
    'WaitingForStats': ('Fine partita', '#72a9e3', 'Partita terminata'),
    'PreEndOfGame': ('Fine partita', '#72a9e3', 'Partita terminata'),
    'EndOfGame': ('Fine partita', '#72a9e3', 'Partita terminata'),
    'TerminatedInError': ('Partita terminata', '#e0b56b', 'In attesa del client'),
    'unsupported': ('Draft non disponibile', '#e0b56b', 'Modalità non supportata o draft non disponibile'),
    'error': ('Connessione da verificare', '#e18484', 'Controlla il collegamento in Impostazioni'),
}

def client_status(key):
    label,color,empty=_STATES.get(key,_STATES['connected'])
    return {'label':label,'color':color,'empty':empty}
