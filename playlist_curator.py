import json
import os
import re
import time
from collections import defaultdict

import requests
import spotipy
from dotenv import load_dotenv
from ollama import Client
from spotipy.exceptions import SpotifyException
from spotipy.oauth2 import SpotifyOAuth

load_dotenv()

ARTISTS_TAGS_CACHE = "artists_tags.json"
LASTFM_BASE_URL = "https://ws.audioscrobbler.com/2.0/"
LASTFM_API_KEY = os.getenv("LASTFM_API_KEY")
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL")
MUSICBRAINZ_BASE_URL = "https://musicbrainz.org/ws/2"
MUSICBRAINZ_USER_AGENT = os.getenv("MUSICBRAINZ_USER_AGENT")

# fmt: off
GENRE_GROUPS = {
    "Hip-Hop & R&B": (
        "hip hop", "hip-hop", "rap", "r&b", "soul", "funk",
        "trap", "drill", "grime", "boom bap", "neo soul",
        "motown", "g-funk",
    ),
    "Rock & Metal": (
        "rock", "metal", "punk", "alternative", "shoegaze",
        "grunge", "emo", "hardcore", "new wave", "djent",
        "metalcore", "post-punk",
    ),
    "Electronic & Dance": (
        "electronic", "electro", "dance", "club", "bass",
        "beat", "house", "techno", "trance", "dubstep",
        "drum and bass", "dnb", "edm", "ambient", "idm",
        "synthwave", "vaporwave", "lo-fi", "downtempo",
        "hardstyle", "garage",
    ),
    "Jazz, Blues & Classical": (
        "jazz", "blues", "classical", "piano", "instrumental",
        "orchestra", "symphony", "baroque", "opera",
        "soundtrack", "score", "bebop", "swing", "bossa nova",
    ),
    "Folk, Country & World": (
        "country", "folk", "latin", "world", "african", "asian",
        "acoustic", "reggae", "reggaeton", "salsa", "afrobeats",
        "afropop", "k-pop", "j-pop", "chanson", "bluegrass",
        "americana", "celtic", "flamenco",
    ),
    "Pop & Indie": (
        "pop", "indie", "singer-songwriter", "boy band",
        "girl group", "europop", "bedroom pop",
    ),
}
# fmt: on


def print_groups(groups):
    print("--- Grouping Results ---")

    for name, tracks in groups.items():
        print(f"{name}: {len(tracks)} tracks")

        for track in tracks:
            print(f"  - {track['name']} - {', '.join(track['artists'])}")


class BaseCurator:
    """Shared Spotify auth, playlist selection, track fetching, sync and printing."""

    def __init__(self):
        auth = SpotifyOAuth(
            client_id=os.getenv("SPOTIFY_CLIENT_ID"),
            client_secret=os.getenv("SPOTIFY_CLIENT_SECRET"),
            redirect_uri=os.getenv("SPOTIPY_REDIRECT_URI"),
            scope="playlist-read-private playlist-read-collaborative playlist-modify-private",
            cache_path=".spotify_cache",
        )

        self.sp = spotipy.Spotify(auth_manager=auth)
        self.session = requests.Session()  # For Last.fm API requests

        if os.path.exists(ARTISTS_TAGS_CACHE):
            with open(ARTISTS_TAGS_CACHE, "r", encoding="utf-8") as file:
                self.artists_tags = json.load(file)
        else:
            self.artists_tags = {}

        self.user_known_playlists = []

    def save_cache(self):
        with open(ARTISTS_TAGS_CACHE, "w", encoding="utf-8") as file:
            json.dump(self.artists_tags, file, indent=2)

    def get_user_playlist(self):
        """List owned and followed playlists and let the user select one."""
        # Reset (multiple call case) and populate the user known playlists variable
        self.user_known_playlists = []
        page = self.sp.current_user_playlists(limit=50)
        while page:
            self.user_known_playlists.extend(page["items"])
            page = self.sp.next(page) if page["next"] else None
        if not self.user_known_playlists:
            raise RuntimeError("No playlists found.")

        print("--- Your Spotify Playlists ---")

        for index, playlist in enumerate(self.user_known_playlists, 1):
            owner = playlist["owner"].get("display_name") or "Unknown"
            print(f"{index}. {playlist['name']} — {owner}")

        choice = int(input("\nSelect a playlist number: ")) - 1
        return self.user_known_playlists[choice]

    def get_playlist_track_uris(self, playlist_id):
        """Return the set of track URIs currently in the playlist."""
        uris = set()
        page = self.sp.playlist_items(playlist_id, limit=100)

        while page:
            for entry in page["items"]:
                raw = entry.get("item")
                if raw and raw.get("type") == "track" and raw.get("uri"):
                    uris.add(raw["uri"])
            page = self.sp.next(page) if page["next"] else None

        return uris

    def fetch_all_tracks(self, playlist_id):
        """Fetch the playlist tracks (uri/name/artists/album). Categorization is left to subclasses."""
        tracks = []

        page = self.sp.playlist_items(playlist_id, limit=100)

        while page:
            for entry in page["items"]:
                raw = entry.get("item")

                # TODO: Check if all these are necessary
                if not raw or raw.get("type") != "track" or raw.get("is_local"):
                    continue

                tracks.append(
                    {
                        "uri": raw["uri"],
                        "name": raw["name"],
                        "artists": [art["name"] for art in raw["artists"]],
                        "album": raw["album"]["name"],
                    }
                )

            page = self.sp.next(page) if page["next"] else None

        return tracks

    def sync_playlist(self, name, tracks):
        """Add missing tracks to the existing playlist, or create it if absent."""
        name = name.casefold()[:100]
        try:
            new_track_uris = [track["uri"] for track in tracks]
            # During creation of new playlists, they are not added to the list used here
            # Cause we don't add two times the same.
            existing_playlist = next(
                (p for p in self.user_known_playlists if p["name"].casefold() == name),
                None,
            )

            if existing_playlist:
                existing_uris = self.get_playlist_track_uris(existing_playlist["id"])
                missing = [uri for uri in new_track_uris if uri not in existing_uris]

                if not missing:
                    print(f"Up to date: {name} ({len(new_track_uris)} tracks)")
                    return

                for index in range(0, len(missing), 100):
                    self.sp.playlist_add_items(
                        existing_playlist["id"], missing[index : index + 100]
                    )

                print(f"Updated: {name} (+{len(missing)} tracks)")
                return

            playlist = self.sp.current_user_playlist_create(name=name, public=False)

            for index in range(0, len(new_track_uris), 100):
                self.sp.playlist_add_items(
                    playlist["id"], new_track_uris[index : index + 100]
                )

            print(f"Created: {name} ({len(tracks)} tracks)")
        except SpotifyException as e:
            print(f"Error syncing playlist: HTTP {e.http_status} - {e.msg}")
        except KeyError as e:
            print(f"Missing key {e} in track dict")


class GenreCurator(BaseCurator):
    """Last.fm tag-based genre classification (fetch + cache + manual completion)."""

    def __init__(self):
        super().__init__()
        self._checked_this_run = set()

    def fetch_artist_tags(self, artist):
        """LastFM API lookup for artist tags.
        ! Caution: The lastfm api went behind a yearly paywall during development of this app...
        ! Alternative is developped under.
        """
        lookups = [
            ## Rarely return anything sadly so instead of per-track tags,
            ## We save artist tags only
            # ("track.getTopTags", {"artist": artist, "track": title}),
            # ("album.getTopTags", {"artist": artist, "album": album}),
            ("artist.getTopTags", {"artist": artist})
        ]

        for method, params in lookups:
            try:
                response = self.session.get(
                    "https://ws.audioscrobbler.com/2.0/",
                    params={
                        "method": method,
                        "api_key": LASTFM_API_KEY,
                        "format": "json",
                        "autocorrect": 1,
                        **params,
                    },
                    timeout=10,
                )

                response.raise_for_status()
                data = response.json()
            except (requests.RequestException, ValueError) as _:
                # print(f"Last.fm error ({artist}): {error}") # replace _ by error if uncomment
                continue

            if data.get("error"):
                continue

            tags = data.get("toptags", {}).get("tag", [])

            if isinstance(tags, dict):
                tags = [tags]

            return [tag["name"] for tag in tags if tag.get("name")]

        return None

    def fetch_artist_tags_musicbrainz(self, artist, retries=0):
        """Fetch artist tags from MusicBrainz. Returns list of tag names, or None on failure."""
        # Retry cause musicBrainz api gives a lot of 503 even with lots of delay between requests
        if retries == 10:
            return None
        try:
            time.sleep(1)  # Slow spam of MusicBrainz API
            search = self.session.get(
                f"{MUSICBRAINZ_BASE_URL}/artist/",
                params={"query": f'artist:"{artist}"', "fmt": "json", "limit": 1},
                headers={"User-Agent": MUSICBRAINZ_USER_AGENT},
                timeout=10,
            )
            search.raise_for_status()
            artists = search.json().get("artists", [])
            if not artists:
                return None

            artist_id = artists[0]["id"]

            detail = self.session.get(
                f"{MUSICBRAINZ_BASE_URL}/artist/{artist_id}",
                params={"inc": "tags", "fmt": "json"},
                headers={"User-Agent": MUSICBRAINZ_USER_AGENT},
                timeout=10,
            )
            detail.raise_for_status()
            tags = detail.json().get("tags", [])
            return [t["name"] for t in tags if t.get("name")]
        except (requests.RequestException, ValueError, KeyError) as error:
            if retries == 9:
                print(f"MusicBrainz error ({artist}): {error}")
            return self.fetch_artist_tags_musicbrainz(artist, retries + 1)

    def get_artist_tags(self, artist, retry=False):
        """Tags from the cache, or from Last.fm + MusicBrainz (then cached)."""
        key = artist.casefold()

        if (key not in self.artists_tags or not self.artists_tags[key]) or (
            retry and key not in self._checked_this_run
        ):
            self._checked_this_run.add(key)
            tags = self.fetch_artist_tags(artist) or []
            mb_tags = self.fetch_artist_tags_musicbrainz(artist) or []
            # Existing (Last.fm) tags first, then MusicBrainz, deduped
            merged = list(dict.fromkeys(tags + mb_tags))
            if not merged:
                return []
            # In case of retry, take the old values and merge them
            merged = list(dict.fromkeys(self.artists_tags.get(key, []) + merged))
            self.artists_tags[key] = merged

        return self.artists_tags[key]

    @staticmethod
    def categorize_tag(tag):
        """Return the category of the first lastfm tag that matches the bigger genre groups or Unknown."""
        tag = tag.casefold().strip()
        return next(
            (
                category
                for category, keywords in GENRE_GROUPS.items()
                if any(keyword in tag for keyword in keywords)
            ),
            "Unknown",
        )

    def categorize_music(self, tags):
        """Return the category of the first tag that matches a group."""
        return next(
            (cat for tag in tags if (cat := self.categorize_tag(tag)) != "Unknown"),
            "Unknown",
        )

    def categorize_track(self, track):
        """Category of the first artist (in credit order) whose tags match a group."""
        return next(
            (
                category
                for artist in track["artists"]
                if (category := self.categorize_music(self.get_artist_tags(artist)))
                != "Unknown"
            ),
            "Unknown",
        )

    def categorize_tracks(self, tracks):
        try:
            for track in tracks:
                track["category"] = self.categorize_track(track)
        finally:
            self.save_cache()

    def complete_missing_tags(self, tracks):
        """Offer to tag the still-unclassified artists and cache the answers."""
        unknown = set()
        for track in tracks:
            if track["category"] == "Unknown":
                unknown.add(track["artists"][0])

        if not unknown:
            return

        answer = (
            input(
                f"\n{len(unknown)} artists are still unclassified. Add tags for them now? (y/n): "
            )
            .strip()
            .casefold()
        )

        if answer not in ("y", "yes"):
            return

        print("--- Classify Unknown Artists (Enter = skip, q = stop) ---")

        try:
            for artist in unknown:
                print(f"\n{artist}?:")

                answer = input("Enter tags (comma-separated): ").strip()
                if answer == "q":
                    break

                tags = [tag.strip() for tag in answer.split(",") if tag.strip()]

                if tags:
                    key = artist.casefold()
                    # New tags first so they take priority over existing ones
                    self.artists_tags[key] = list(
                        dict.fromkeys(tags + self.artists_tags.get(key, []))
                    )
        finally:
            self.save_cache()

        for track in tracks:
            track["category"] = self.categorize_track(track)

    def group_by_genre(self, tracks):
        """Group tracks using their previously calculated categories."""
        groups = defaultdict(list)

        for track in tracks:
            groups[track["category"]].append(track)

        return dict(groups)


class MoodCurator(BaseCurator):
    """LLM mood classification via Ollama. Uses only cached artist tags (never fresh Last.fm calls)."""

    LLM_BATCH_SIZE = 20

    def __init__(self):
        super().__init__()
        self.llm_client = Client(host=OLLAMA_BASE_URL)

    def _extra_context(self, track):
        """Hook for future context sources (NLP, audio analysis). Return extra keys to merge into context."""
        return {}

    def get_track_context(self, track, index):
        """Build the context dict for one track. Extra sources plug in via _extra_context."""
        tags = ""
        for artist in track["artists"]:
            tags_temp = self.artists_tags.get(artist.casefold())
            if tags_temp:
                tags += ", ".join(tags_temp)

        new_track = {}
        new_track["index"] = index
        # # artists changes from an array to a string for llm query
        # track["artists"] = ", ".join(track["artists"]) if track["artists"] else "Unknown"
        new_track["artists"] = track["artists"]
        new_track["name"] = track["name"]
        new_track["album"] = track["album"]
        new_track["tags"] = tags if tags else "Unknown"
        new_track.update(self._extra_context(track))
        return new_track

    @staticmethod
    def parse_llm_response(raw, tracks):
        """Parse the LLM's JSON response into {mood: [tracks]}, validating indices."""
        text = raw.strip()

        fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
        if fence:
            text = fence.group(1)

        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return {}

        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return {}

        if not isinstance(data, dict):
            return {}

        groups = defaultdict(list)
        for mood, indices in data.items():
            if not isinstance(indices, list):
                continue
            for idx in indices:
                try:
                    i = int(idx)
                except (TypeError, ValueError):
                    continue
                if 0 <= i < len(tracks):
                    groups[str(mood)].append(tracks[i])

        return dict(groups)

    def group_by_llm(self, tracks):
        """Groups tracks by mood using Ollama, batching requests to stay within context limits."""
        print("\nAnalyzing moods using Ollama...")

        if not tracks:
            return {}

        groups = defaultdict(list)

        for start in range(0, len(tracks), self.LLM_BATCH_SIZE):
            batch = tracks[start : start + self.LLM_BATCH_SIZE]
            print(
                f"Processing batch {start // self.LLM_BATCH_SIZE + 1} ({len(batch)} tracks)..."
            )

            batch_groups = self.query_llm_batch(batch, start, tracks)
            for mood, grouped in batch_groups.items():
                groups[mood].extend(grouped)

        # Safety net: any track the LLM never assigned (e.g. parse failures) goes to "Out of category"
        assigned = {id(t) for grouped in groups.values() for t in grouped}
        for track in tracks:
            if id(track) not in assigned:
                groups["Out of category"].append(track)

        return dict(groups)

    def query_llm_batch(self, batch_tracks, start, all_tracks):
        """Groups tracks by mood using an Ollama llm."""
        if not batch_tracks:
            return {}

        context_list = [
            self.get_track_context(t, start + i) for i, t in enumerate(batch_tracks)
        ]
        print("context_list", json.dumps(context_list, ensure_ascii=False))

        moods = [
            "Melancholic",
            "Intense",
            "Energetic",
            "Feel-good",
            "Dreamy",
            "Romantic",
            "Groovy",
            "Orchestral",
            "Out of category",
        ]

        prompt = f"""
        Group these songs into mood/vibe categories.

        Categories:
        - Melancholic: Emotional, sadness, nostalgia, introspection, vulnerability, loneliness, personal struggles
        - Intense: Dark, dark atmosphere, anger, rebellion, tension, raw energy, aggression
        - Energetic: Euphoric, happiness, adrenaline, motivation, empowerment, confidence, feeling unstoppable, positive, excitement
        - Feel-good: Carefree, summer, freedom, relaxation, dancing, playful energy, good vibes, enjoyment
        - Dreamy: Atmospheric, hypnotic, immersive, experimental, ethereal, mysterious, otherworldly
        - Romantic: Intimate, love, desire, tenderness, sensuality, emotional connection
        - Groovy: Cool, swagger, rhythm, groove, smoothness, effortless confidence, catchy beats
        - Orchestral: Cinematic, epic, symphonic, dramatic, soundtrack, grand
        - Out of category: If a song doesn't feel like any of the category

        Rules:
        - Assign every song to exactly one category.
        - Use only the provided categories.
        - Use original track indices.
        - Never invent indices.
        - Return only the valid JSON object.

        Songs:
        {json.dumps(context_list, ensure_ascii=False)}
        """

        schema = {
            "type": "object",
            "properties": {
                mood: {"type": "array", "items": {"type": "integer"}} for mood in moods
            },
            "required": moods,
            "additionalProperties": False,
        }

        try:
            response = self.llm_client.chat(
                model=OLLAMA_MODEL,
                messages=[
                    {
                        "role": "system",
                        "content": "You are a music mood classification assistant. Return strictly valid JSON.",
                    },
                    {"role": "user", "content": prompt},
                ],
                format=schema,
                options={"temperature": 0.2, "top_p": 0.9, "num_predict": 8192},
                think="low",
                stream=False,
            )

            raw_response = response.message.content
            print("raw_response", raw_response)

            return self.parse_llm_response(raw_response, all_tracks)

        except (requests.RequestException, ValueError, KeyError) as e:
            print(f"LLM Error: {e}")
            return {}


if __name__ == "__main__":
    print("Choose grouping method:")
    print("1. LLM Mood Analysis")
    print("2. Genre Merging")
    choice = input("Enter 1 or 2: ").strip().casefold()

    curator = MoodCurator() if choice == "1" else GenreCurator()

    try:
        playlist = curator.get_user_playlist()

        print(f"Selected: {playlist['name']}")
        print("Fetching tracks...")

        tracks = curator.fetch_all_tracks(playlist["id"])

    except (RuntimeError, SpotifyException) as error:
        raise SystemExit(f"Error: {error}")

    if not tracks:
        raise SystemExit("No supported tracks found.")

    print(f"Retrieved {len(tracks)} tracks.")

    # Future work:
    # - Add licensed lyric/review context to improve mood classification.
    # - Analyze user-owned or licensed audio for sentiment and tempo: Download 30s via modifying the mp3_song_download.py file to be able to download temproally a part, analyse and delete after.
    # - Add mood-based grouping using independently sourced data.

    if choice == "1":
        groups = curator.group_by_llm(tracks)
    else:
        curator.categorize_tracks(tracks)
        curator.complete_missing_tags(tracks)
        groups = curator.group_by_genre(tracks)

    print_groups(groups)

    create_now = (
        input("\nCreate/Update these playlists on Spotify? (y/n): ").strip().casefold()
    )

    if create_now in ("y", "yes"):
        print("\nSyncing playlists...")
        for name, group in groups.items():
            if name != "Unknown":
                curator.sync_playlist(name, group)
    else:
        print("No playlists created.")
