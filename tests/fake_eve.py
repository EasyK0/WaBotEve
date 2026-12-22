"""EVE's login and ESI for tests: signed tokens and characters whose place a test sets."""

import base64
import json
from functools import lru_cache
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

CLIENT = "test-client-id"
SECRET = "test-client-secret"
KINO, NIARJA, JITA = 30001372, 30003504, 30000142
LESHAK, HELIOS = 47271, 11172
NAMES = {KINO: "Kino", NIARJA: "Niarja", JITA: "Jita", LESHAK: "Leshak", HELIOS: "Helios"}


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


@lru_cache(maxsize=2)
def key(number: int = 0):
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def signed(claims: dict, private=None) -> str:
    parts = [b64(json.dumps(p).encode()) for p in ({"alg": "RS256", "kid": "k1"}, claims)]
    text = ".".join(parts)
    signature = (private or key(0)).sign(text.encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{text}.{b64(signature)}"


class FakeEve:
    """Put in place of Esi.http. `pilots` maps a character ID to what EVE knows of it."""

    def __init__(self, clock):
        self.clock = clock
        self.pilots: dict[int, dict] = {}
        self.refused: set[int] = set()  # characters whose login was taken back on EVE's site
        self.scopes: list[str] | None = None  # None: what the login page asked for
        self.claims: dict = {}  # put over the token's own
        self.private = None  # another key signs the tokens
        self.published = 0  # the key EVE shows to everyone
        self.broken: dict[int, int] = {}  # character -> the status of every answer about it
        self.status: int | None = None  # every ESI answer about a character
        self.headers: dict = {}
        self.asked: list[str] = []
        self.revoked: list[str] = []
        self.login: tuple = (0, [])  # who logs in on EVE's page next, and the scopes asked

    def pilot(self, number: int, name: str, **known) -> int:
        self.pilots[number] = {
            "name": name,
            "online": True,
            "system": KINO,
            "ship": LESHAK,
            "last_login": "2026-12-22T14:10:00Z",
            "birthday": "2015-01-01T00:00:00Z",
            "corporation": 9801,
            "alliance": 9901,
            **known,
        }
        return number

    def opened(self, url: str, number: int) -> dict:
        """The person logs in as `number` on the page at `url`; what EVE sends back."""
        query = parse_qs(urlsplit(url).query)
        self.login = (number, query["scope"][0].split())
        return {"code": f"code-{number}", "state": query["state"][0]}

    def token(self, number: int, scopes: list[str]) -> dict:
        claims = {
            "sub": f"CHARACTER:EVE:{number}",
            "name": self.pilots[number]["name"],
            "owner": self.pilots[number].get("owner", f"owner-{number}"),
            "iss": "https://login.eveonline.com",
            "aud": [CLIENT, "EVE Online"],
            "exp": self.clock() + 1200,
            "scp": scopes if self.scopes is None else self.scopes,
            **self.claims,
        }
        return {
            "access_token": signed(claims, self.private),
            "refresh_token": f"refresh-{number}-{'+'.join(scopes)}",
            "expires_in": 1199,
        }

    async def http(self, method, url, **options):
        path = urlsplit(url).path
        self.asked.append(path)
        if path == "/oauth/jwks":
            numbers = key(self.published).public_key().public_numbers()
            size = (numbers.n.bit_length() + 7) // 8
            return (
                200,
                {},
                {
                    "keys": [
                        {
                            "kid": "k1",
                            "kty": "RSA",
                            "n": b64(numbers.n.to_bytes(size)),
                            "e": b64(numbers.e.to_bytes(3)),
                        }
                    ]
                },
            )
        if path.startswith("/v2/oauth/"):
            login = base64.b64encode(f"{CLIENT}:{SECRET}".encode()).decode()
            if options["headers"]["Authorization"] != "Basic " + login:
                return 401, {}, {"error": "invalid_client"}
            form = options["data"]
            if path.endswith("/revoke"):
                self.revoked.append(form["token"])
                return 200, {}, None
            if form["grant_type"] == "authorization_code":
                number, scopes = self.login
                return 200, {}, self.token(number, scopes)
            _, number, scopes = form["refresh_token"].split("-", 2)
            if int(number) in self.refused:
                return 400, {}, {"error": "invalid_grant"}
            return 200, {}, self.token(int(number), scopes.split("+"))
        if path == "/latest/universe/ids/":
            known = {"Night Shift": 9801, "Our Alliance": 9901}
            rows = [{"id": known[n], "name": n} for n in options["json"] if n in known]
            return 200, {}, {"corporations": rows}
        number, *what = path.removeprefix("/latest/characters/").strip("/").split("/")
        pilot = self.pilots[int(number)]
        if self.status is not None:
            return self.status, self.headers, {"error": "test"}
        if not what:
            return (
                200,
                {},
                {
                    "name": pilot["name"],
                    "birthday": pilot["birthday"],
                    "corporation_id": pilot["corporation"],
                    "alliance_id": pilot["alliance"],
                },
            )
        if int(number) in self.refused:
            return 401, {}, {"error": "token refused"}
        if int(number) in self.broken:
            return self.broken[int(number)], {}, {"error": "test"}
        return (
            200,
            {},
            {
                "online": {"online": pilot["online"], "last_login": pilot["last_login"]},
                "location": {"solar_system_id": pilot["system"]},
                "ship": {"ship_type_id": pilot["ship"], "ship_name": "secret name"},
            }[what[0]],
        )
