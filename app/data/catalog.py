"""Default games, ranks, servers and player-ID formats.

Used only to seed a game the first time it is missing. After that the database
is the source of truth and admins edit it from the admin panel.

Ranks are what each game shows its players. Users pick their own rank; the bot
never checks it against the game. Every game also gets an "Unranked" choice.
Names are shown as-is (not translated), they are the games' own terms.
"""

from __future__ import annotations

from dataclasses import dataclass, field

UNRANKED = "Unranked / not sure"

# Riot ID: "Name#TAG" (name 3-16 chars, tag 3-5 letters/digits).
_RIOT_ID = r"[^#]{3,16}#[A-Za-z0-9]{3,5}"


@dataclass(frozen=True)
class GameSeed:
    slug: str
    name: str
    emoji: str
    id_label: str
    id_pattern: str
    id_example: str
    ranks: tuple[str, ...]
    servers: tuple[str, ...]
    sort_order: int = 0


GAMES: tuple[GameSeed, ...] = (
    GameSeed(
        slug="pubg-mobile",
        name="PUBG Mobile",
        emoji="🪖",
        id_label="Character ID",
        id_pattern=r"\d{8,12}",
        id_example="5123456789",
        ranks=("Bronze", "Silver", "Gold", "Platinum", "Diamond", "Crown", "Ace", "Ace Master",
               "Ace Dominator", "Conqueror"),
        servers=("Asia", "Europe", "North America", "South America", "Middle East"),
    ),
    GameSeed(
        slug="mlbb",
        name="Mobile Legends: Bang Bang",
        emoji="⚔️",
        id_label="User ID (Zone ID)",
        id_pattern=r"\d{6,12} \(\d{3,5}\)",
        id_example="12345678 (1234)",
        ranks=("Warrior", "Elite", "Master", "Grandmaster", "Epic", "Legend", "Mythic",
               "Mythical Honor", "Mythical Glory", "Mythical Immortal"),
        servers=("Southeast Asia", "Asia", "Europe", "Americas", "Middle East"),
    ),
    GameSeed(
        slug="brawl-stars",
        name="Brawl Stars",
        emoji="💥",
        id_label="Player Tag",
        id_pattern=r"#[0289PYLQGRJCUV]{3,15}",
        id_example="#2PP0Q8L",
        ranks=("Bronze", "Silver", "Gold", "Diamond", "Mythic", "Legendary", "Masters", "Pro"),
        servers=("Global",),
    ),
    GameSeed(
        slug="standoff-2",
        name="Standoff 2",
        emoji="🔫",
        id_label="Player ID",
        id_pattern=r"\d{6,12}",
        id_example="12345678",
        ranks=("Bronze", "Silver", "Gold", "Phoenix", "Ranger", "Champion", "Master", "Elite",
               "The Legend"),
        servers=("Global",),
    ),
    GameSeed(
        slug="free-fire",
        name="Free Fire",
        emoji="🔥",
        id_label="Player ID",
        id_pattern=r"\d{8,12}",
        id_example="123456789",
        ranks=("Bronze", "Silver", "Gold", "Platinum", "Diamond", "Heroic", "Elite Heroic",
               "Master", "Grandmaster"),
        servers=("India", "Brazil", "Southeast Asia", "Middle East & North Africa", "Europe",
                 "Latin America", "Other"),
    ),
    GameSeed(
        slug="cod-mobile",
        name="Call of Duty: Mobile",
        emoji="🎖️",
        id_label="UID",
        id_pattern=r"\d{8,20}",
        id_example="6742301823410962817",
        ranks=("Rookie", "Veteran", "Elite", "Pro", "Master", "Grandmaster", "Legendary"),
        servers=("Global",),
    ),
    GameSeed(
        slug="valorant",
        name="Valorant",
        emoji="🎯",
        id_label="Riot ID",
        id_pattern=_RIOT_ID,
        id_example="Player#EUW1",
        ranks=("Iron", "Bronze", "Silver", "Gold", "Platinum", "Diamond", "Ascendant",
               "Immortal", "Radiant"),
        servers=("Europe", "North America", "Asia Pacific", "Korea", "Brazil", "Latin America"),
    ),
    GameSeed(
        slug="cs2",
        name="Counter-Strike 2",
        emoji="💣",
        id_label="Steam Friend Code or SteamID64",
        id_pattern=r"(7656119\d{10}|\d{7,10})",
        id_example="76561198012345678",
        ranks=("Silver", "Gold Nova", "Master Guardian", "Distinguished Master Guardian",
               "Legendary Eagle", "Legendary Eagle Master", "Supreme Master First Class",
               "Global Elite"),
        servers=("Europe West", "Europe East", "North America", "South America", "Asia",
                 "Oceania", "Middle East"),
    ),
    GameSeed(
        slug="fortnite",
        name="Fortnite",
        emoji="🏗️",
        id_label="Epic display name",
        id_pattern=r"[A-Za-z0-9 _.\-]{3,16}",
        id_example="PlayerName",
        ranks=("Bronze", "Silver", "Gold", "Platinum", "Diamond", "Elite", "Champion", "Unreal"),
        servers=("Europe", "NA-East", "NA-West", "Brazil", "Asia", "Oceania", "Middle East"),
    ),
    GameSeed(
        slug="roblox",
        name="Roblox",
        emoji="🧱",
        id_label="Roblox username",
        id_pattern=r"[A-Za-z0-9_]{3,20}",
        id_example="Builder_123",
        # Roblox has no official ranks, so this is a self-described skill level.
        ranks=("Casual", "Experienced", "Veteran"),
        servers=("Global",),
    ),
    GameSeed(
        slug="league-of-legends",
        name="League of Legends",
        emoji="🛡️",
        id_label="Riot ID",
        id_pattern=_RIOT_ID,
        id_example="Summoner#EUW",
        ranks=("Iron", "Bronze", "Silver", "Gold", "Platinum", "Emerald", "Diamond", "Master",
               "Grandmaster", "Challenger"),
        servers=("EUW", "EUNE", "NA", "KR", "JP", "BR", "LAN", "LAS", "OCE", "TR", "RU"),
    ),
    GameSeed(
        slug="dota-2",
        name="Dota 2",
        emoji="🗡️",
        id_label="Friend ID",
        id_pattern=r"\d{6,10}",
        id_example="123456789",
        ranks=("Herald", "Guardian", "Crusader", "Archon", "Legend", "Ancient", "Divine", "Immortal"),
        servers=("Europe West", "Europe East", "Russia", "Southeast Asia", "US East", "US West",
                 "South America", "Australia", "Dubai", "India", "Japan"),
    ),
)
