"""Presentation only: client phases, accessible names and restrained status colors."""
_STATES = {
    'waiting': ('Waiting for League', '#8e969c', 'Open League of Legends'),
    'connected': ('Client online', '#5aba98', 'Waiting for champion select'),
    'None': ('Client online', '#5aba98', 'Waiting for champion select'),
    'Lobby': ('In lobby', '#5aba98', 'Waiting for champion select'),
    'Matchmaking': ('In queue', '#72a9e3', 'Finding a match'),
    'ReadyCheck': ('Match found', '#e0b56b', 'Waiting for champion select'),
    'ChampSelect': ('Champion select', '#62ce99', 'Waiting for picks'),
    'GameStart': ('Loading', '#9d9de8', 'Loading match'),
    'InProgress': ('In game', '#9d9de8', 'Match in progress'),
    'Reconnect': ('Reconnecting', '#e0b56b', 'Reconnecting to match'),
    'WaitingForStats': ('End of game', '#72a9e3', 'Match ended'),
    'PreEndOfGame': ('End of game', '#72a9e3', 'Match ended'),
    'EndOfGame': ('End of game', '#72a9e3', 'Match ended'),
    'TerminatedInError': ('Match ended', '#e0b56b', 'Waiting for the client'),
    'unsupported': ('Draft unavailable', '#e0b56b', 'Unsupported mode or unavailable draft'),
    'error': ('Check connection', '#e18484', 'Check the connection in Settings'),
}

def client_status(key):
    label,color,empty=_STATES.get(key,_STATES['connected'])
    return {'label':label,'color':color,'empty':empty}
