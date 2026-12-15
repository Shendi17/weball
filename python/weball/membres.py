"""Membres de Weball : connexion avec un compte WAO (INES), session signée, modérateurs.

Connexion unique WAO : INES est le fournisseur OpenID Connect (comme pour DIGITA, MultiProShop et
Tony Alpha). Flux « authorization code » + PKCE ; le navigateur passe par l'adresse publique
d'INES, l'échange du code et la lecture du profil passent par le réseau Docker interne, avec le
secret du client (pas de vérification de signature nécessaire, OIDC Core 3.1.3.7).

Weball ne garde aucun compte : la session (cookie signé, 30 jours) contient l'identifiant INES,
l'e-mail vérifié et le nom affiché. Les modérateurs sont les identifiants INES listés dans
WEBALL_MODERATEURS (séparés par des virgules).

Variables : INES_OIDC_CLIENT_ID, INES_OIDC_CLIENT_SECRET (sans elles, pas de bouton de
connexion), INES_OIDC_ISSUER (défaut https://ines.weballone.com/api/oidc), WEBALL_INES_API_URL
(interne), WEBALL_SECRET (signature des sessions).
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

COOKIE = "weball_session"
DUREE = 30 * 24 * 3600
_SECRET = (os.environ.get("WEBALL_SECRET") or secrets.token_hex(32)).encode()  # sans variable : sessions perdues au redémarrage


class SSOError(Exception):
    """Message affichable tel quel à la personne."""


# --- Session : JSON signé (HMAC-SHA256) dans un cookie HttpOnly -----------------------------

def _signe(charge: bytes) -> str:
    return hmac.new(_SECRET, charge, hashlib.sha256).hexdigest()


def lire_session(cookie: str | None) -> dict:
    try:
        charge, signature = (cookie or "").rsplit(".", 1)
        if not hmac.compare_digest(signature, _signe(charge.encode())):
            return {}
        donnees = json.loads(base64.urlsafe_b64decode(charge))
        return donnees if donnees.get("_exp", 0) > time.time() else {}
    except (ValueError, json.JSONDecodeError):
        return {}


def ecrire_session(reponse, session: dict, https: bool = True) -> None:
    if not session:
        reponse.delete_cookie(COOKIE, path="/")
        return
    charge = base64.urlsafe_b64encode(json.dumps({**session, "_exp": time.time() + DUREE}).encode()).decode()
    reponse.set_cookie(COOKIE, f"{charge}.{_signe(charge.encode())}", max_age=DUREE, httponly=True,
                       secure=https, samesite="lax", path="/")


def jeton_csrf(session: dict) -> str:
    session.setdefault("csrf", secrets.token_urlsafe(16))
    return session["csrf"]


def csrf_valide(session: dict, jeton: str) -> bool:
    return bool(session.get("csrf")) and hmac.compare_digest(session["csrf"], jeton or "")


def est_moderateur(membre: dict | None) -> bool:
    ids = {i.strip() for i in os.environ.get("WEBALL_MODERATEURS", "").split(",") if i.strip()}
    return bool(membre) and membre.get("sub") in ids


# --- « Se connecter avec INES » ---------------------------------------------------------

def sso_actif() -> bool:
    return bool(os.environ.get("INES_OIDC_CLIENT_ID") and os.environ.get("INES_OIDC_CLIENT_SECRET"))


def _issuer() -> str:
    return os.environ.get("INES_OIDC_ISSUER", "https://ines.weballone.com/api/oidc").rstrip("/")


def _interne() -> str:
    return os.environ.get("WEBALL_INES_API_URL", "http://ines-backend:8000").rstrip("/") + "/api/oidc"


def url_autorisation(session: dict, redirect_uri: str, suite: str = "/", creer: bool = False) -> str:
    """`creer` ouvre directement la création de compte WAO (prompt=create, OIDC)."""
    etat, verif = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    session["sso"] = {"etat": etat, "verif": verif, "redirect": redirect_uri, "suite": suite}
    defi = base64.urlsafe_b64encode(hashlib.sha256(verif.encode()).digest()).rstrip(b"=").decode()
    return _issuer() + "/authorize?" + urlencode({
        "client_id": os.environ.get("INES_OIDC_CLIENT_ID"), "redirect_uri": redirect_uri, "response_type": "code",
        "scope": "openid email profile", "state": etat, "code_challenge": defi, "code_challenge_method": "S256"} | ({"prompt": "create"} if creer else {}))


def identite(session: dict, params) -> tuple[dict, str]:
    """Au retour d'INES : vérifie l'état, échange le code, renvoie (membre, adresse de retour)."""
    attente = session.pop("sso", None)
    if params.get("error"):
        raise SSOError("Connexion annulée.")
    if not attente or not hmac.compare_digest(str(params.get("state", "")), attente["etat"]) or not params.get("code"):
        raise SSOError("La connexion a expiré. Merci de réessayer.")
    ident = f"{os.environ.get('INES_OIDC_CLIENT_ID', '')}:{os.environ.get('INES_OIDC_CLIENT_SECRET', '')}"
    try:
        corps = urlencode({"grant_type": "authorization_code", "code": params["code"],
                           "redirect_uri": attente["redirect"], "code_verifier": attente["verif"]}).encode()
        with urlopen(Request(_interne() + "/token", data=corps, headers={
                "Authorization": "Basic " + base64.b64encode(ident.encode()).decode(),
                "Content-Type": "application/x-www-form-urlencoded"}), timeout=10) as r:
            jeton = json.load(r)["access_token"]
        with urlopen(Request(_interne() + "/userinfo", headers={"Authorization": "Bearer " + jeton}), timeout=10) as r:
            info = json.load(r)
    except (URLError, KeyError, ValueError) as e:
        raise SSOError("INES ne répond pas pour le moment. Merci de réessayer.") from e
    if not info.get("sub") or not info.get("email") or info.get("email_verified") is not True:
        raise SSOError("Votre adresse e-mail WAO doit être vérifiée.")
    suite = attente.get("suite") or "/"
    membre = {"sub": info["sub"], "email": info["email"].strip().lower(),
              "nom": info.get("name") or info.get("preferred_username") or info["email"].split("@")[0]}
    return membre, suite if suite.startswith("/") and not suite.startswith("//") else "/"
