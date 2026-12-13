"""Synthetic Match-V5-shaped fixtures. No records describe real players.

Use only from tests. The explicit _synthetic flag persists through the importer
so these observations can never be mistaken for collected Riot evidence.
"""
from __future__ import annotations
from copy import deepcopy

PUUID_ADC = "SYNTHETIC_PUUID_4"
PUUID_SUPPORT = "SYNTHETIC_PUUID_5"
START_MS = 1796000000000


def sample_match(match_id: str = "EUW1_900000001", *, duration: int = 1800,
                 start_ms: int = START_MS, queue: int = 420) -> dict:
    positions = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"] * 2
    names = ["Garen", "LeeSin", "Ahri", "Caitlyn", "Nautilus",
             "Darius", "Vi", "Orianna", "Ezreal", "Lux"]
    champion_ids = [86, 64, 103, 51, 111, 122, 254, 61, 81, 99]
    participants = []
    for i, position in enumerate(positions, 1):
        participants.append({
            "participantId": i, "puuid": f"SYNTHETIC_PUUID_{i}",
            "riotIdGameName": f"SYNTHETIC_NAME_{i}", "riotIdTagline": "TEST",
            "championName": names[i-1], "championId": champion_ids[i-1],
            "teamId": 100 if i <= 5 else 200, "teamPosition": position,
            "win": i <= 5, "kills": 2, "assists": 4, "deaths": 3,
            "totalMinionsKilled": 180 if position != "UTILITY" else 15,
            "neutralMinionsKilled": 5 if position != "UTILITY" else 0,
            "goldEarned": 11000 if position != "UTILITY" else 7500,
            "totalDamageDealtToChampions": 14000 if position != "UTILITY" else 5000,
            "visionScore": 22 if position != "UTILITY" else 55,
            "timeCCingOthers": 40, "totalHealsOnTeammates": 0,
            "totalDamageShieldedOnTeammates": 0,
            "damageDealtToObjectives": 6000, "damageDealtToTurrets": 1500,
        })
    return {
        "_synthetic": True,
        "metadata": {"matchId": match_id, "dataVersion": "2",
                     "participants": [p["puuid"] for p in participants]},
        "info": {"gameVersion": "16.24.123.456", "queueId": queue, "mapId": 11,
                 "gameStartTimestamp": start_ms,
                 "gameEndTimestamp": start_ms+duration*1000,
                 "gameDuration": duration, "participants": participants},
    }


def sample_timeline(match_id: str = "EUW1_900000001", *, timestamp: int = 900000) -> dict:
    frames = {}
    for i in range(1, 11):
        frames[str(i)] = {"participantId": i, "totalGold": 6000+(200 if i <= 5 else 0),
                          "minionsKilled": 110+(5 if i <= 5 else 0),
                          "jungleMinionsKilled": 2, "xp": 7000+(100 if i <= 5 else 0)}
    return {"metadata": {"matchId": match_id}, "info": {"frames": [
        {"timestamp": timestamp, "participantFrames": frames}
    ]}}


def clone(payload: dict) -> dict:
    return deepcopy(payload)



def service_with_test_profiles(data_dir):
    """Explicit, fictional empty profiles for integration tests only."""
    from botlane.app_service import AppService
    service = AppService(data_dir)
    players = {}
    for role, name in (("adc", "democarry"), ("support", "demosupport")):
        players[role + "_player"] = service.save_player({
            "display_name": name, "game_name": name, "tag_line": "TEST", "platform": "EUW1",
        })["id"]
    service.save_preferences({**players, "mode": "duo", "goal": "balanced",
                              "include_apc": False, "personalization": False,
                              "familiarity_priority": True})
    return service
