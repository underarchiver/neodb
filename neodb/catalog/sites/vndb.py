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

    # top-level VNDB genre categories # (at most two are)
    # (not used/is used inline as literal list instead)
    TAG_TO_VNDB_GENRE_MAP = {
         'Drama': 'Drama',
         'Romance': 'Romance',
         'Horror': 'Horror',
         'Science Fiction': 'Science Fiction',
         'Comedy': 'Comedy',
         'Action': 'Action',
         'Fantasy': 'Fantasy',
         'Mystery': 'Mystery',
         'Educational': 'Educational',
         'Thriller': 'Thriller',
    }

    # map used to determine a specific Japanese VN genre from tags
    # (note yuri and  yaoi/bara are used unspecifically and as genre, not content warning tag)
    TAG_TO_JVN_GENRE_MAP = {
         'Utsuge': 'Utsuge', # plot/type
         'Nakige': 'Nakige', # plot/type
         'Denpa': 'Denpa', # theme/horror/psychological
         'Hero': 'Otomege', # char
         'Otome Game': 'Otomege', # char/protag/traits/gender/female, theme/romance, plot/type
         'Otoge': 'Otomege',
         'Otomege': 'Otomege',
         'GxB Romance': 'Otomege',
         'Girl x Boy Romance': 'Otomege',
         'Nukige': 'Nukige', # plot/type/high sex content, theme/sex/"implementation of sex content/"high sex content" 
         'Protagonist from a Different World': 'Isekai',
         'Hero from a Different World': 'Isekai',
         'Heroine from a Different World': 'Isekai',
         'Lesbian Sex': 'Yuri', # theme/sex/"sex content by participants"/"sex acts by participant's gender"
         'Lesbian Sex Only': 'Yuri', # theme/sex/"sex content by participants"/"sex acts by participant's gender"/"Lesbian Sex"
         # TODO: 'Lesbian Rape': 'Yuri',
         'Lesbian NTR': 'Yuri', # theme/sex/"sex content by participants"/"sex acts by participant's gender"/"Lesbian Sex"
         # TODO: 'Lesbian Domination'
         # TODO: 'Lesbian Lolicon'
         'Girl-on-girl Sex': 'Yuri',
         'Girl x Girl Sex': 'Yuri',
         'Female on Female Sex': 'Yuri',
         'GxG Sex': 'Yuri',
         'Yuri': 'Yuri',
         'Girl x Girl Romance': 'Yuri', # theme/romance
         'Girls Love': 'Yuri', 
         'GxG Romance': 'Yuri',
         'Shoujo Ai': 'Yuri',
         'Yuri Romance': 'Yuri',
         'Sister/Sister Romance': 'Yuri', # note these are subtags of Incest in VNDB but treated differently here
         'Clothed Female Naked Female': 'Yuri', # theme/sex/sex content by activity
         'Male on Male Sex': 'Yaoi', # theme/sex/sex contents by participants/sex acts by participant's gender/
         'Boy on Boy Sex': 'Yaoi',
         'Boy x Boy Sex': 'Yaoi',
         'BxB Sex': 'Yaoi',
         'Gay Sex': 'Yaoi',
         'MSM Sex': 'Yaoi',
         'Man-on-Man Sex': 'Yaoi',
         'Men with Men Sex': 'Yaoi',
         'Yaoi': 'Yaoi',
         'Boys Love': 'Yaoi',
         'BxB Romance': 'Yaoi',
         'Shounen Ai': 'Yaoi',
         'Yaoi Romance': 'Yaoi',
         'Male on Male Sex Only': 'Yaoi',
         'Bara Only': 'Yaoi',
         'Boy on Boy Sex Only': 'Yaoi',
         'Boy x Boy Sex Only': 'Yaoi',
         'BxB Sex Only': 'Yaoi',
         'Yaoi Only': 'Yaoi',
         'Gay Male Domination': 'Yaoi', # theme/sex/sex content by activity/bdsm, theme/sex/sex content by paricipants/...by paricipant's gender/Male on Male Sex
         # TODO: change "BxB" to to Yaoi/Bara'? (Yaoi = produced for women, Bara = for men) 

         'Guro': 'Guro', # theme/sex/Darker Sexual Content, Theme/Other Elements/Violence/Graphic Violence/Gore, theme/Other Elements/Bloody Scenes/Gore,
         # NO: (classifies Kara no Shojo a Nukige) 'Spontaneous Sex Scenes': 'Nukige', # theme/sex/implementation of sexual content
         # NO: (speculative) 'Poor Excuses for Sex': 'Nukige',
         # NO: (speculative) 'Random Sex Scenes': 'Nukige',
    }

    # content warnings to be supplied as additional genre tags
    # top ero content flags would be
    # lolicon, shotacon (subgenre of yaoi/bara),
    # siscon, guro, ryona/gyaku-ryona/bdsm, ntr,
    # ecchi/softcore, chican, LGTBQIA (also used in Japanese) and BDSM
    # top non-ero content warning: jumpscares, Gore, suicide/homicide,
    # note this embodies an attempt to classify protag/hero orientation
    # (unspecific content warning about any kind of non-straight romance)
    TAG_TO_CONTENT_WARNING_MAP = {
         #'Sexual Content': 'Eroge', # handled special only when not implied by an ero genre (Yao, Yuri, Nukige, Otomege, Guro) 
         #'High Sexual Content': 'Eroge', # theme/sex/implementation of sexual content
         #deleted: 'Very High Sexual Content': 'Eroge', # theme/sex/implementation of sexual content/High Sexual Content
         'Gore': 'Gore', # Theme/Other Elements/Violence/Graphic Violence, theme/Other Elements/Bloody Scenes,
         'Jumpscares': 'Jumpscares',
         'Suicide': 'Suicide',
         'Homicide': 'Homicide',
         'Siscon Protagonist': 'Siscon',
         'Siscon Hero': 'Siscon',
         'Protagonist\'s Sister as a Heroine': 'Siscon',
         'Brother/Sister Romance': 'Siscon',
         'Incest Romance': 'Incest',
         'Blood-related Incest': 'Incest',
         'Brother/Sister Incest': 'Incest',
         'Blood-related Brother/Sister Incest': 'Incest',
         'Non-blood-related Incest': 'Incest',
         'Non-blood-related Brother/Sister Incest': 'Incest',
         'Blood-related Father/Daughter Incest': 'Incest',
         'Blood-related Mother/Son Incest': 'Incest',
         'Twincest': 'Incest',
         'Non-blood-related Mother/Son Incest': 'Incest',
         'Cousin Incest': 'Incest',
         'Blood-related Mother/Daughter Incest': 'Incest',
         'Non-blood-related Father/Daughter Incest': 'Incest',
         'Blood-related Aunt/Nephew Incest': 'Incest',
         'Blood-related Grandmother/Grandson Incest': 'Incest',
         'Blood-related Uncle/Niece Incest': 'Incest',
         'Non-blood-related Mother/Daughter Incest': 'Incest',
         'Blood-related Father/Son Incest': 'Incest',
         'Blood-related Brother/Brother Incest': 'Incest',
         'Father/Daughter Incest': 'Incest',
         'Mother/Daughter Incest': 'Incest',
         'Mother/Son Incest': 'Incest',
         'Uncle/Niece Incest': 'Incest',
         'Aunt/Nephew Incest': 'Incest',
         'Grandmother/Grandson Incest': 'Incest',
         'Father/Son Incest': 'Incest',
         'Grandfather/Granddaughter Incest': 'Incest',
         'Non-blood-related Brother/Brother Incest': 'Incest',
         'Uncle/Nephew Incest': 'Incest',
         'Grandfather/Grandson Incest': 'Incest',
         'Non-blood-related Uncle/Niece Incest': 'Incest',
         'Non-blood-related Father/Son Incest': 'Incest',
         'Aunt/Niece Incest': 'Incest',
         'Blood-related Cousin Incest': 'Incest',
         'In-law Incest': 'Incest',
         'Mother/Daughter Romance': 'Incest',
         'Brother/Brother Incest': 'Incest',
         'Unbeknown Incest': 'Incest',
         'Shimaidon with Twins': 'Incest',
         'Protagonist\'s Older Brother as a Hero': 'Incest',
         'Inbreeding': 'Incest',
         'Sexual Child Abuse': 'Child Abuse',
         'Sex Involving Children': 'Child Abuse',
         # handled special: 'Gender and Sexuality related': 'Gender-related',
         # TODO: 'Sex Change': 'Gender-related',
         'Lolicon': 'Lolicon',
         'Lolita Complex': 'Lolicon',
         'Rorikon': 'Lolicon',
         'Straight Lolicon': 'Lolicon',
         'High School Girl Heroine': 'Lolicon',
         'High School Student Heroine': 'Lolicon',
         'Shotacon': 'Shotacon',
         'Straight Shotacon': 'Shotacon',
         'Gay Shotacon': 'Shotacon',
         'Rape by Shota': 'Shotacon',
         'Netorare': 'NTR',
         'Reverse Netorare': 'NTR',
         'Netori': 'NTR',
         'Netorase': 'NTR',
         'Hitodzuma Heroine': 'NTR',
         'Hitozuma Heroine': 'NTR',
         'Wife Heroine': 'NTR',
         'Netorare Type A': 'NTR',
         'Netorare Type B': 'NTR',
         'Netorare Type C': 'NTR',
         'Unavoidable Netorare': 'NTR',
         'Reverse Netorase': 'NTR',

         #TODO: 'Male Homosexual NTR': ?
         'Chikan': 'Chikan',
         'Chikan Heroine': 'Chikan',
         'Frotteurism': 'Chikan',
         'Molestation on Public Transport': 'Chikan',

         #TODO:
         # "BDSM": ...
         # "Femdom": ...
         # 'Musume-type Heroine': ...
         # 'Text-only Sexual Content': ... (not Only text-only Sexual Content)

         #TODO:
         #'Battle Royale': 'Homicide'
         #'Game of Murder': 'Homicide'
         'Ryona': 'Ryona',
         'Brocon Protagonist': 'Incest',

         #TODO: 'Bisexual Hero': 'LGTBQIA',
         #TODO: 'Only Same-Sex Sexual Content': 'LGTBQIA',

         'Transwomen on Male': 'Futa/Transgender',
         'Male on Transman': 'Futa/Transgender',
         'Transwoman on Female': 'Futa/Transgender',
         'Transwoman on Transwoman': 'Futa/Transgender',
         'Sex Involving Gender Non-conforming Individuals': 'Futa/Transgender',
         'Sex Involving Transgender Individuals': 'Futa/Transgender',
         'Sex Involving Non-binary Individuals': 'Futa/Transgender',
         'Sex Involving Intersex Individuals': 'Futa/Transgender',
         'Sex Involving Genderqueer Individuals': 'Futa/Transgender',
         'Sex Involving Futanari': 'Futa/Transgender',
         'Sex Involving Dickgirls': 'Futa/Transgender',
         'Sex Between a Female and a Gender Non-conforming Individual': 'Futa/Transgender',
         'Sex Between a Female and a Transgender Individual': 'Futa/Transgender',
         'Sex Between a Female and a Non-binary Individual': 'Futa/Transgender',
         'Sex Between a Female and a Intersex Individual': 'Futa/Transgender',
         'Sex Between a Female and a Genderqueer Individual': 'Futa/Transgender',
         'Sex Between a Female and a Futanari': 'Futa/Transgender',
         'Sex Between a Female and a Dickgirl': 'Futa/Transgender',
         'Sex Between a Male and a Gender Non-conforming Individual': 'Futa/Transgender',
         'Sex Between a Male and a Transgender Individual': 'Futa/Transgender',
         'Sex Between a Male and a Non-binary Individual': 'Futa/Transgender',
         'Sex Between a Male and a Intersex Individual': 'Futa/Transgender',
         'Sex Between a Male and a Genderqueer Individual': 'Futa/Transgender',
         'Sex Between a Male and a Futanari': 'Futa/Transgender',
         'Sex Between a Male and a Dickgirl': 'Futa/Transgender',
         'Sex Between Gender Non-conforming Individuals': 'Futa/Transgender',
         'Sex Between Transgender Individuals': 'Futa/Transgender',
         'Sex Between Non-binary Individuals': 'Futa/Transgender',
         'Sex Between Intersex Individuals': 'Futa/Transgender',
         'Sex Between Genderqueer Individuals': 'Futa/Transgender',
         'Sex Between Futanari': 'Futa/Transgender',
         'Sex Between Dickgirls': 'Futa/Transgender',
         'Group Sex Involving Gender Non-conforming Individuals': 'Futa/Transgender',
         'Group Sex Involving Transgender Individuals': 'Futa/Transgender',
         'Group Sex Involving Non-binary Individuals': 'Futa/Transgender',
         'Group Sex Involving Intersex Individuals': 'Futa/Transgender',
         'Group Sex Involving Genderqueer Individuals': 'Futa/Transgender',
         'Group Sex Involving Futanari': 'Futa/Transgender',
         'Group Sex Involving Dickgirls': 'Futa/Transgender',
         'Group Sex Involving a Mix of Males, Females, and Gender Non-Conforming Individuals': 'Futa/Transgender',
         'Group Sex of One Female and Multiple Gender Non-conforming Individuals': 'Futa/Transgender',
         'Group Sex of One Female and Several Gender Non-conforming Individuals': 'Futa/Transgender',
         'Group Sex of One Male and Multiple Gender Non-conforming Individuals': 'Futa/Transgender',
         'Group Sex of One Male and Several Gender Non-conforming Individuals': 'Futa/Transgender',
         'Group Sex of Multiple Females and at Least One Gender Non-Conforming Individual': 'Futa/Transgender',
         'Group Sex of Several Females and at Least One Gender Non-Conforming Individual': 'Futa/Transgender',
         'Group Sex of Multiple Gender Non-conforming Individuals': 'Futa/Transgender',
         'Group Sex of Multiple Males and at Least One Gender Non-Conforming Individual': 'Futa/Transgender',
         'Group Sex of Several Males and at Least One Gender Non-Conforming Individual': 'Futa/Transgender',
         'Dickgirl on Female': 'Futa/Transgender',
         'Male on Dickgirl': 'Futa/Transgender',
         'Dickgirl on Male': 'Futa/Transgender',
         'Dickgirl Protagonist': 'Futa/Transgender',
         'Dickgirl Heroine': 'Futa/Transgender',
         'Hermaphrodite Heroine': 'Futa/Transgender',

         'Bestiality': 'Bestiality'
    }

    #TODO: add a tag for "optional explicit sexual content" including availability of censored releases
    #"Only Avoidable Sexual Content" -> 'Optional Explicit Content'
    # "IMPORTANT NOTE: This tag is # for *in-game* avoidance ONLY.
    # *Do not* tag visual novels with a \"no sexual content patch\", \"all-ages version patch\", etc.
    # - those are to be specified in the releases section of a visual novel only!**"
    #'In-game Sexual Content Toggle': 'Optional Explici Content',
    #'Detached Sexual Content': 'Optional Explicit Content',
    #'Off Screen Sex Only': 'Optional Explicit Content'
    #'Text-only Sexual Content Only': 'Optional Explicit Content'

    # TODO:
    # 'AI-generated Art'
    # 'Artifical Intelligence Art'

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

    def determine_genre(self, tags, olang):
        # TODO: remove tags with rating less than 1.0

        genre_name = ""

        # if the tags "LGTBQ issues" or "Gender and Sexuality related" are present
        # we assume this is a work not targeted at a romantic preference group/fetish
        if "LGTBQ issues" in tags or "Gender and Sexuality related" in tags:
            return "LGTBQIA"

        # if a tag for a specific Japanese genre (Nakige, Yurige, etc.) is present in tags,
        # this will be chosen as genre
        for tag in tags:
            tag_name = tag.get("name", "")
            genre_name = self.TAG_TO_JVN_GENRE_MAP.get(tag_name)
            if genre_name:
                return genre_name

        # otherwise if Sexual Content is tagged and it's a JVN, classify as generic Eroge
        if olang and olang == "ja" and "Sexual Content" in tags:
            return "Eroge"

        # otherwise, the genre is determined by vndb's major content tags categories
        num_tagged_top_level_genres = sum(1 for tag in ['Drama', 'Romance', 'Horror', 'Science Fiction', 'Comedy', 'Action', 'Fantasy', 'Mystery', 'Educational', 'Thriller'] if tag in tags)

        if num_tagged_top_level_genres == 1:
            return next(tag for tag in ['Drama', 'Romance', 'Horror', 'Science Fiction', 'Comedy', 'Action', 'Fantasy', 'Mystery', 'Educational', 'Thriller'] if tag in tags)

        # otherwise remove all but first two top-level genre tags from tags:
        if num_taggged_top_level_genres > 2:
            genre_tag_no = 0
            for t in [tag for tag in tags if tag in ['Drama', 'Romance', 'Horror', 'Science Fiction', 'Comedy', 'Action', 'Fantasy', 'Mystery', 'Educational', 'Thriller']]:
                genre_tag_no = genre_tag_no + 1
                if genre_tag_no > 2:
                    del tags[t]

            # aggregate two categories into a well-known genre hybrid:
            # (cf https://en.wikipedia.org/wiki/Hybrid_genre)
            if all(tag in tags for tag in ["Romance", "Comedy"]):
                return "Romantic Comedy"
            elif all(tag in tags for tag in ["Action", "Drama"]):
                return "Action Comedy"
            elif all(tag in tags for tag in ["Action", "Horror"]):
                return "Action Horror"
            elif all(tag in tags for tag in ["Comedy", "Drama"]):
                return "Comedy Drama"
            elif all(tag in tags for tag in ["Comedy", "Thriller"]):
                return "Comedy Thriller"
            elif all(tag in tags for tag in ["Comedy", "Horror"]):
                return "Comedy Horror"
            elif all(tag in tags for tag in ["Comedy", "Fantasy"]):
                return "Comic Fantasy"
            elif all(tag in tags for tag in ["Comedy", "Science Ficion"]):
                return "Comic Sci Fi"
            elif all(tag in tags for tag in ["Science Fiction", "Action"]):
                return "Sci Fi Action"
            elif all(tag in tags for tag in ["Science Fiction", "Fantasy"]):
                return "Science Fantasy"
            elif all(tag in tags for tag in ["Horror", "Fantasy"]):
                return "Dark Fantasy"
            elif all(tag in tags for tag in ["Romance", "Fantasy"]):
                return "Romantic Fantasy"
            elif all(tag in tags for tag in ["Mystery", "Drama"]):
                return "Mystery Drama"
            elif all(tag in tags for tag in ["Mystery", "Fantasy"]):
                return "Mystery Fantasy"
            
            return None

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

        genre_name = self.determine_genre(vn.get("tags"), vn.get("olang"))
        if genre_name:
            genres.append(genre_name)

        # Add a tag for default release age rating (std game metadata doesn't have a rating field when it should have)
        if "minage" in release_data:
            genres.append("R" + str(release_data["minage"]))

        # add content warnings
        for tag in vn.get("tags"):
            tag_name = tag.get("name", "")
            genre_name = self.TAG_TO_CONTENT_WARNING_MAP.get(tag_name)
            if genre_name:
                genres.append(genre_name)
            if len(genres) == 5:
                break;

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

        #if _self.other_lookup_ids[IdType.WikiData]:
        #if "other_lookup_ids" in self.__dict__ and self.__dict__["other_lookup_ids"][IdType.WikiData]:
        #    pd.lookup_ids[idType.WikiData] = _self.__dict["other_lookup_ids"][IdType.WikiData]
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
        #return False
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

    # override get_resource_ready() to enfore ignore_existing_content=False
    # (otherwise delegating to super method)
    def get_resource_ready(
        self,
        auto_save=True,
        auto_create=True,
        auto_link=True,
        preloaded_content=None,
        ignore_existing_content=False,
    ) -> ExternalResource | None:
        logger.info("get_resource_ready() called: ignore_existing_content=" + str(ignore_existing_content))
        return super().get_resource_ready(
            auto_save=auto_save,
            auto_create=auto_create,
            auto_link=auto_link,
            preloaded_content=preloaded_content,
            #ignore_existing_content=False,
            ignore_existing_content=ignore_existing_content,
        )
