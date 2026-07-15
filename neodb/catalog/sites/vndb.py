import re
from typing import Any
from urllib.parse import urlparse

import requests
from django.core.cache import cache

from catalog.common import *
from catalog.models import *
from common.models.lang import detect_language
from common.models.misc import uniq

@SiteManager.register
class Vndb(AbstractSite):
    SITE_NAME = SiteName.Vndb
    ID_TYPE = IdType.Vndb
    URL_PATTERNS = [
        r"^https?://vndb\.org/(v\d+).*",
    ]
    WIKI_PROPERTY_ID = ""
    DEFAULT_MODEL = Game

    API_URL = "https://api.vndb.org/kana"

    VNDB_PLATFORM_MAP = {
        'win': 'Windows',
        'lin': 'Linux',
        'mac': 'macOS',
        'and': 'Android',
        'ios': 'iOS',
        'web': 'Web',
        'psv': 'PS Vita',
        'ps3': 'PS3',
        'ps4': 'PS4',
        'ps5': 'PS5',
        'psp': 'PSP',
        'swi': 'Nintendo Switch',
        'n3d': 'Nintendo 3DS',
        'nds': 'Nintendo DS',
        'xb1': 'Xbox One',
        'xbs': 'Xbox Series X/S',
        'xb3': 'Xbox 360',
        'drc': 'Dreamcast',
    }

    VNDB_STATUS_MAP = {
        0: 'Finished',
        1: 'In development',
        2: 'Cancelled',
    }

    VNDB_FILTERED_TAG_PREFIXES = [
        'Sexual', 'Sex ', 'Rape', 'Nukige', 'Anal', 'Oral', 'Bestiality',
        'Shotacon', 'Lolicon', 'Incest', 'Yaoi', 'Yuri', 'Hentai',
        'Gay ', 'Lesbian ', 'Masturbation', 'Blowjob', 'Anilingus',
    ]

    TAG_TO_GENRE_MAP = {
        'visual-novel': 'Visual Novel',
        'rpg': 'RPG',
        'puzzle': 'Puzzle',
        'platformer': 'Platformer',
        'adventure': 'Adventure',
        'action': 'Action',
        'simulation': 'Simulation',
        'strategy': 'Strategy',
        'horror': 'Horror',
        'survival': 'Survival',
        'shooter': 'Shooter',
        'racing': 'Racing',
        'sports': 'Sports',
        'fighting': 'Fighting',
        'rhythm': 'Rhythm',
        'music': 'Music',
        'card-game': 'Card Game',
        'roguelike': 'Roguelike',
        'roguelite': 'Roguelite',
        'metroidvania': 'Metroidvania',
        'sandbox': 'Sandbox',
        'dating-sim': 'Dating Sim',
        'otome': 'Otome',
        'pixel-art': 'Pixel Art',
        '2d': '2D',
        '3d': '3D',
        'co-op': 'Co-op',
        'multiplayer': 'Multiplayer',
        'singleplayer': 'Single-player',
    }

    @classmethod
    def url_to_id(cls, url: str) -> str | None:
        m = re.search(r"vndb\.org/(v\d+)", url)
        return m.group(1) if m else None

    @classmethod
    def id_to_url(cls, id_value: str) -> str:
        return f"https://vndb.org/{id_value}"

    def _api_request(self, endpoint: str, data: dict[str, Any]) -> dict[str, Any]:
        resp = requests.post(f"{self.API_URL}/{endpoint}", json=data, timeout=10)
        resp.raise_for_status()
        return resp.json()

    def scrape(self) -> ExternalResource:
        vn_id = self.id_value
        if not vn_id:
            raise ParseError(self, "vn_id")

        # Fetch VN data
        vn_data = self._api_request("vn", {
            "filters": ["id", "=", vn_id],
            "fields": "title, alttitle, titles{lang,title}, olang, released, languages, platforms, image{url}, description, devstatus, developers{name}, extlinks{url,label}, tags{name,rating}",
        })

        if not vn_data.get("results"):
            raise ParseError(self, "vn_data")

        vn = vn_data["results"][0]

        # Fetch release data
        release_data = None
        try:
            release_resp = self._api_request("release", {
                "filters": ["vn", "=", ["id", "=", vn_id]],
                "fields": "title, released, producers{name,developer,publisher}, images{url,type}",
            })
            if release_resp.get("results"):
                release_data = release_resp["results"][0]
        except Exception:
            pass

        # Developers and publishers
        developers = [d["name"] for d in vn.get("developers", [])]
        publishers = []
        if release_data and "producers" in release_data:
            for p in release_data["producers"]:
                if p.get("developer") and p["developer"] not in developers:
                    developers.append(p["developer"])
                if p.get("publisher"):
                    publishers.append(p["publisher"])
        if not publishers:
            publishers = developers

        # Platforms
        platforms = []
        for p in vn.get("platforms", []):
            p_name = self.VNDB_PLATFORM_MAP.get(p)
            if p_name:
                platforms.append(p_name)
            else:
                platforms.append(p.upper())
        platforms = list(set(platforms))

        # Localized titles
        localized_titles = []
        if vn.get("title"):
            localized_titles.append({"lang": vn.get("olang", "en"), "text": vn["title"]})
        if vn.get("alttitle") and vn["alttitle"] != vn["title"]:
            localized_titles.append({"lang": "ja", "text": vn["alttitle"]})
        for t in vn.get("titles", []):
            if t.get("title") and not any(lt["text"] == t["title"] for lt in localized_titles):
                localized_titles.append({"lang": t.get("lang", "en"), "text": t["title"]})

        # Cover image
        cover_image = vn.get("image", {}).get("url") if vn.get("image") else None
        if not cover_image and release_data and release_data.get("images"):
            cover_image = release_data["images"][0].get("url")

        # External links
        external_links = {}
        if vn.get("extlinks"):
            for link in vn["extlinks"]:
                if link.get("label") and link.get("url"):
                    external_links[link["label"].lower()] = link["url"]
        external_links["vndb"] = f"https://vndb.org/{vn_id}"

        # Tags / Genres
        tags = []
        for tag in vn.get("tags", []):
            tag_name = tag.get("name", "")
            if not any(tag_name.startswith(prefix) for prefix in self.VNDB_FILTERED_TAG_PREFIXES):
                tags.append(tag_name)

        genres = ["Visual Novel"]
        for tag_name in tags:
            # Check if tag maps to a genre
            genre_name = self.TAG_TO_GENRE_MAP.get(tag_name.lower())
            if genre_name:
                genres.append(genre_name)
            else:
                # If not in map, just use it as a tag if it's not already a genre
                # However, the metadata schema for genre might expect genres.
                # The JS code was: genres: ['Visual Novel', ...filteredTags]
                # So I should probably just add all filtered tags to genres if they are not already there.
                if tag_name not in genres:
                    genres.append(tag_name)

        genres = list(set(genres))

        # Description
        description = vn.get("description", "")

        # Release date
        release_date = vn.get("released")

        # Status
        status = self.VNDB_STATUS_MAP.get(vn.get("devstatus"))

        pd = ResourceContent(
            metadata={
                "title": vn.get("title", ""),
                "localized_title": localized_titles,
                "brief": description,
                "developer": developers,
                "publisher": publishers,
                "release_date": release_date,
                "genre": genres,
                "platform": platforms,
                "cover_image_url": cover_image,
                "official_site": f"https://vndb.org/{vn_id}",
                "languages": vn.get("languages", []),
                "status": status,
            }
        )
        pd.lookup_ids[IdType.Vndb] = vn_id
        return pd
