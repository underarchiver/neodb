import re
from typing import Any
from urllib.parse import urlparse

import requests
from django.core.cache import cache

from catalog.common import *
from catalog.models import *
from common.models.lang import detect_language
from common.models.misc import uniq

from loguru import logger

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

    #VNDB_ROLE_MAP = {
    #    'scenario': 'author',
    #    'director': 'director',
    #    'chardesign': 'artist',
    #    'art': 'artist',
    #    'music': 'composer',
    #    'songs': '',
    #    'translator': 'translator',
    #    'editor': 'crew',
    #    'qa': 'crew',
    #    'staff': 'crew',
    #}
    # author (scenario writer) is mapped to developer
    # and neither composer and vocalist nor voice actors can't be mapped
    # with the "game" item class only having designer, artist, developer, and publisher
    # as metadata fields/mapped in CREDIT_FIELD_MAPPING
    VNDB_ROLE_MAP = {
        'scenario': 'developer',
        'chardesign': 'designer',
        'art': 'artist',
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
         # top-level VNDB genre categories
         'Drama': 'Drama',
         'Romance': 'Romance',
         'Horror': 'Horror',
         'Science Fiction': 'Science Fiction',
         'Comedy': 'Comedy',
         'Acion': 'Action',
         'Fantasy': 'Fantasy',
         'Mystery': 'Mystery',
         'Educational': 'Educational',
         'Thriller': 'Thriller',
         # well-known VN genres (subgroups of the above) reprented in VN tags
         'Utsuge': 'Utsuge',
         'Nakige': 'Nakige',
         'Denpa': 'Denpa',
         'Hero': 'Otomege',
         'Otome Game': 'Otomege',
         'Otoge': 'Otomege',
         'Otomege': 'Otomege',
         'GxB Romance': 'Otomege',
         'Girl x Boy Romance': 'Otomege',
         'Protagonist from a Different World': 'Isekai',
         'Hero from a Different World': 'Isekai',
         'Heroine from a Different World': 'Isekai',
         # content warnings as genres
         'Sexual Content': 'Sexual Content',
         'Gore': 'Gore',
         'Jumpscares': 'Jumpscares',
         'Suicide': 'Suicide',
         'Homicide': 'Homicide',
         'Gender and Sexually related': 'Gender/Sex related',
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

    @staticmethod
    def soundex(token):
        token = token.upper()
        soundex = ""
        soundex += token[0]
        dictionary = {
            "BFPV": "1",
            "CGJKQSXZ": "2",
            "DT": "3",
            "L": "4",
            "MN": "5",
            "R": "6",
            "AEIOUHWY": ".",
        }
        for char in token[1:]:
            for key in dictionary.keys():
                if char in key:
                    code = dictionary[key]
                    if code != ".":
                        if code != soundex[-1]:
                            soundex += code
        soundex = soundex[:7].ljust(7, "0")
        return soundex

    def scrape(self) -> ExternalResource:
        vn_id = self.id_value
        if not vn_id:
            raise ParseError(self, "vn_id")

        # Fetch VN data
        vn_data = self._api_request("vn", {
            "filters": ["id", "=", vn_id],
            "fields": "title, alttitle, titles.lang, titles.title, olang, released, languages, platforms, image.url, description, devstatus, developers.name, extlinks.url, extlinks.name, staff.role, staff.eid, staff.note, staff.id, staff.aid, staff.ismain, staff.name, staff.original, staff.lang, staff.gender, staff.description, tags.name",
        })

        if not vn_data.get("results"):
            raise ParseError(self, "vn_data")

        vn = vn_data["results"][0]

        # Fetch release data
        release_data = None
        try:
            release_resp = self._api_request("release", {
                "filters": ["vn", "=", ["id", "=", vn_id]],
                "fields": "title, released, producers{name,developer,publisher}, images{url,type}, minage",
            })
            if release_resp.get("results"):
                release_data = release_resp["results"][0]
        except Exception as e:
            logger.warning(f"Error fetching (main) release data: {e}")

        # logger.info(f"(languages before processing patch releases): " + ' '.join(str, vn.get("languages")))

        localized_titles = []

        # re-fetch patch releases (needs extra request with patch = 1 filter
        # necessary to obtain translation patches)
        try:
            patch_release_resp = self._api_request("release", {
                "filters": ["and", ["vn", "=", ["id", "=", vn_id]], ["patch", "=", "1"]],
                "fields": "title, released, languages{lang,title,mtl,main}, producers{name,developer,publisher}, images{url,type}, minage",
            })
            logger.info(f"patch release response: {patch_release_resp}")
            if patch_release_resp.get("results"):
                for patch_release in patch_release_resp["results"]:
                    logger.info(f" patch release: {patch_release}")
                    if patch_release.get("languages"):
                        for patch_release_lang in patch_release["languages"]:
                            logger.info(f"  patch_release_lang: {patch_release_lang}")
                            if patch_release_lang.get("lang"):
                                if vn.get("languages"):
                                    if patch_release_lang["lang"] not in vn["languages"]:
                                        vn["languages"].append(patch_release_lang["lang"])
                                        logger.info("   patch_release_lang_lang=" + patch_release_lang["lang"] + ", _title=" + patch_release_lang.get("title"))
                                        # set localized_title from translation patch
                                        # (won't be reported in titles when querying /vn endpoint!)
                                        if localized_titles == [] and patch_release_lang["lang"] == "en" and patch_release_lang.get("title"):
                                            logger.info("Vndb.scrape: setting localized_titles from translation patch")
                                            #localized_titles = []
                                            localized_titles.append({"lang": "en", "text": patch_release_lang["title"]})
                                else:
                                    vn["languages"] = [ patch_release_lang["lang"] ]
        except Exception as e:
            logger.warning(f"Error fetching (patch) release data: {e}")

        # logger.info(f"(languages after processing patch releases): " + ' '.join(str, vn.get("languages")))

        # note: developer (studio) mapped to neodb's publishers such that
        # neodb's developers will contain the scenario writer/author
        publishers = []
        if release_data and "producers" in release_data:
            for p in release_data["producers"]:
                if p.get("developer") or p.get("publisher"):
                    publishers.append(p.get("name"))

        # other roles
        developers = []
        designers = []
        artists = []
        related_resources = []
        for s in vn.get("staff", []):
            mapped = False
            match self.VNDB_ROLE_MAP.get(s.get("role")):
               case "developer":
                  developers.append(s.get("name"))
                  mapped = True
               case "designer":
                  designers.append(s.get("name"))
                  mapped = True
               case "artist":
                  artists.append(s.get("name"))
                  mapped = True
            if ExternalResource.objects.filter(id_type="vndb", id_value=s.get("id")).exists():
                continue
            if mapped:
                try:
                    #person = People.create_from_external_resource(
                    #    {"metadata": {"model": "People", "id_type": "vndb", "id_value": s.get("id"), "name": s.get("name")}}
                    #)
                    person = People.objects.create(
                        people_type="person",
                        title=s.get("name"),
                    )
                    person.metadata = {
                        #"metadata": {"model": "People", "id_type": "vndb", "id_value": s.get("id"), "name": s.get("name")},
                        #"content": {"model": "People", "id_type": "vndb", "id_value": s.get("id"), "name": s.get("name")},
                        "model": "People", "id_type": "vndb", "id_value": s.get("id"), "name": s.get("name"),
                    }
                    if s.get("lang"):
                        person.localized_name = [{"lang": s.get("lang"), "text": s.get("name")}]
                    person.primary_lookup_id_type = "vndb"
                    person.primary_lookup_id_value = s.get("id")
                    person.save()
                    #FYI: for setting props on create: 
                    #movie = Movie.objects.create(
                    #    metadata={
                    #        "localized_title": [
                    #            {"lang": "en", "text": "Stub Movie"},
                    #        ],
                    #        "director": ["Bryan Cranston"],
                    #    },
                    #    primary_lookup_id_type=IdType.TMDB_Movie,
                    #    primary_lookup_id_value="99999",
                    #)
                    #FYI: to create credits manually rather than relying on fetch_linked_reources post-processing:
                    #ItemCredit.objects.create(
                    #    item=movie,
                    #    role=CreditRole.Director,
                    #    name="Bryan Cranston",
                    #    order=0,
                    #)
                    resource = ExternalResource.objects.create(
                        item=person,
                        id_type="vndb",
                        id_value=s.get("id"),
                        url="https://vndb.org/" + s.get("id"),
                        metadata={
                            #"localized_title": [{"lang": "en", "text": "Stub Movie"}],
                            #"director": ["Bryan Cranston"],
                            #"related_resources": related_resources,
                            "related_resources": {
                                "model": "People", "id_type": "vndb", "id_value": s.get("id"),
                                "content": {"metadata": {"model": "People", "id_type": "vndb", "id_value": s.get("id")}},
                            },
                        },
                    )
                    logger.info("vndb.py: scrape(): created people item with lookup_id_value " + s.get("id"))
                    #TODO: staff.note, staff.id, staff.aid, staff.ismain, staff.name, staff.original, staff.lang, staff.gender, staff.description
                    related_resources.append({
                        "model": "People", "id_type": "vndb", "id_value": s.get("id"),
                        "content": { "metadata": {"model": "People", "id_type": "vndb", "id_value": s.get("id")}},
                    })
                except Exception as e:
                    logger.error(f"Error creating/saving people item: {e}")
                    return {}

        # Platforms
        platforms = []
        for p in vn.get("platforms", []):
            p_name = self.VNDB_PLATFORM_MAP.get(p)
            if p_name:
                platforms.append(p_name)
            else:
                platforms.append(p.upper())
        platforms = list(set(platforms))

        # prefer EN version of title stored in vn["titles"] eg "Kara no Shojo" = official EN title to
        # vn["title"] = "Kara no Shoujo" = vndb/AniDB-romanized title (and also prefer titles
        # of patch_releases/translation patches to it, see next section)
        # (though the newer EN title "The Shell" isn't even in releases?)
        for t in vn.get("titles", []):
            if t.get("lang") != "en":
                continue;
            logger.info("adding EN localized_titles from vn.titles: t.title=" + t.get("title") + ", t.lang=" + t.get("lang"))
            if t.get("title") and not any(lt["lang"] == "en" for lt in localized_titles):
                localized_titles.append({"lang": t.get("lang", "en"), "text": t["title"]})

        if vn.get("title"):
            if localized_titles != []:
                # add VNDB title only if not similar to a title from a patch release/translation
                #logger.info(f"checking similarity for {localized_titles} vs title in {vn}")
                logger.info("checking similarity of " + localized_titles[0].get("text") + " vs " + vn["title"])
                if Vndb.soundex(localized_titles[0].get("text")) != Vndb.soundex(vn["title"]):
                    localized_titles = [{"lang": localized_titles[0].get("lang"), "text": localized_titles[0].get("text") + " - " + vn["title"]}]
            else:
                logger.info("setting localized_titles[0].text to " + vn["title"])
                localized_titles = [{"lang": "en", "text": vn["title"]}]
        if vn.get("alttitle") and vn["alttitle"] != vn.get("title") and vn.get("olang") and vn["olang"] != "en":
            localized_titles.append({"lang": vn["olang"], "text": vn["alttitle"]})
        for t in vn.get("titles", []):
            logger.info("adding localized_titles from vn.titles: t.title=" + t.get("title") + ", t.lang=" + t.get("lang"))
            if t.get("title") and not any(lt["text"] == t["title"] for lt in localized_titles):
                localized_titles.append({"lang": t.get("lang", "en"), "text": t["title"]})

        logger.info(f"localized_titles set to {localized_titles}")

        localized_desc = []
        if vn.get("description"):
            localized_desc.append({"lang": "en", "text": vn["description"]})

        # Cover image
        cover_image = vn.get("image", {}).get("url") if vn.get("image") else None
        if not cover_image and release_data and release_data.get("images"):
            cover_image = release_data["images"][0].get("url")

        # Populate other_lookup_ids from External links eg.
        # pd.lookup_ids[IdType.WikiData] = wikidata_id
        # from
        #"extlinks": [
        # {
        #  "name": "jawiki",
        #  "url": "https://ja.wikipedia.org/wiki/紙の上の魔法使い"
        # },
        # {
        #  "name": "wikidata",
        #  "url": "https://www.wikidata.org/wiki/Q28693365"
        # }
        #],
        self.__dict__["other_lookup_ids"] = {}
        if vn.get("extlinks"):
            for link in vn["extlinks"]:
                if link.get("name") == "wikidata" and link.get("url"):
                    self.__dict__["other_lookup_ids"][IdType.WikiData] = str(link.get("url")).split("/")[-1]

        genres = ["Visual Novel"]
        genres = list(set(genres))

        # Genres/tags and content warnings
        for tag in vn.get("tags", []):
            tag_name = tag.get("name", "")
            genre_name = self.TAG_TO_GENRE_MAP.get(tag_name)
            if genre_name and genre_name not in genres:
                genres.append(genre_name)

        # Add a tag for default release age rating (std game metadata doesn't have a rating field when it should have)
        if "minage" in release_data:
            genres.append("R" + str(release_data["minage"]))

        # Description
        description = vn.get("description", "")

        # Release date
        release_date = vn.get("released")

        # Status
        status = self.VNDB_STATUS_MAP.get(vn.get("devstatus"))

        # TODO: poeple
        # from douban.py:
        # No id_type/id_value -- SiteManager.get_site_by_url HEAD-resolves
        # the redirect to https://www.douban.com/personage/<pid>/ (which
        # maps to DoubanPersonage). Tag with model=People so the backfill
        # filter keeps these entries.
        #resources.append({"model": "People", "url": url, "title": name})
        # from wikidata.py:
        #def _extract_people_metadata(self, entity_data, data):
        #"""Extract People-specific metadata"""
        ## People uses localized_name/localized_bio instead of localized_title/localized_description
        #data.metadata["localized_name"] = data.metadata.pop("localized_title", [])
        #data.metadata["localized_bio"] = data.metadata.pop("localized_description", [])
        ## Determine people_type from entity types
        #instance_types = set(
        #    self._extract_entity_types(entity_data, WikidataProperties.P31)
        #)
        #if instance_types & self._ORGANIZATION_TYPES:
        #    data.metadata["people_type"] = "organization"
        #data.metadata["birth_date"] = self._extract_date(
        #    entity_data, WikidataProperties.P569
        #)
        #data.metadata["death_date"] = self._extract_date(
        #    entity_data, WikidataProperties.P570
        #)
        #data.metadata["official_site"] = self._extract_url(
        #    entity_data, WikidataProperties.P856
        #)
        # from goodreads.py:
        #pd = ResourceContent(
        #    metadata={
        #        "title": name,
        #        "localized_name": [{"lang": lang, "text": name}],
        #        "localized_bio": ([{"lang": lang, "text": bio}] if bio else []),
        #        "birth_date": born,
        #        "death_date": died,
        #        "official_site": website,
        #        "cover_image_url": cover_url,
        #    }
        #)

        #from test_model.py:
        #person = People.objects.create(
        #    people_type="person",
        #    title="Jane Director",
        #)
        #person.localized_name = [{"lang": "en", "text": "Jane Director"}]
        #person.save()
        #m = self._make_movie()
        #m.director = [f"{prefix}{person.uuid}"]
        #m.save()
        #m.sync_credits_from_metadata()
        #credit = m.credits.get(role=CreditRole.Director)

        pd = ResourceContent(
            metadata={
                "title": vn.get("title", ""),
                "localized_title": localized_titles,
                "localized_description": localized_desc,
                "brief": description,
                "developer": developers,
                "publisher": publishers,
                "designer": designers,
                "artist": artists,
                "release_date": release_date,
                "genre": genres,
                "platform": platforms,
                "cover_image_url": cover_image,
                "official_site": f"https://vndb.org/{vn_id}",
                "languages": vn.get("languages", []),
                "status": status,
                "related_resources": related_resources,
                #"other_lookup_ids": self.other_lookup_ids, # note this is stored but won't make SiteManager create WikiData items/UI show WikiData link
            },
            #other_lookup_ids={
            #    IdType.WikiData: lookup_ids[IdType.WikiData]
            #}
            # -> "unexpected keyword argument: 'other_lookup_ids'
        )
        pd.lookup_ids[IdType.Vndb] = vn_id

        #pd.lookup_ids[IdType.WikiData] = lookup_ids[IdType.WikiData]
        # note adding the WikiData lookup ID here will eventually result in the Steam (!)
        # key overwriting vndb as primary_lookup_id_type and eg description text
        # being overwritten by empty text or at least it shows up empty
        # (as of merge_data_from_external_resource in catalog/models/item.py)
        # which is most definitely not what we want, hence leaving it out

        return pd

    # disabled; while this does work to get WikiData links ino the UI,
    # the catalog entry is "merged" with WikiData and Steam catalog items,
    # resulting in the Stream ID becoming the primary lookup id type for
    # the item, and the text description to become empty/not displayed
    # (same as described above when supplying WikiData ID via pd.lookup_ids)!
    def scrape_additional_data(self) -> bool:
        return False
        logger.info("scrape_additional_data called")
        if "other_lookup_ids" in self.__dict__:
            logger.info("Updating other_lookup_ids with Wikidata ID")
            if hasattr(self.resource, "other_lookup_ids"):
                self.resource.other_lookup_ids[IdType.WikiData] = self.__dict__["other_lookup_ids"][IdType.WikiData]
                self.resource.save(update_fields=["other_lookup_ids"])
            else:
                logger.info("resource has no other_lookup_ids field")
            return True
        else:
            logger.info("No other_lookup_ids")
        return False
