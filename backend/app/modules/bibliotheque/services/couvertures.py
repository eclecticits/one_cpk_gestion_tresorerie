"""Images de couverture : contrôlées sur leur contenu, réencodées, servies par identifiant."""

from __future__ import annotations

import io
import os
import secrets
from pathlib import Path

from app.core.config import settings

from ..erreurs import invalide
from ..models import BiblioOuvrage

TAILLE_MAX_ENVOI = 5 * 1024 * 1024
PIXELS_MAX = 40_000_000
LARGEUR = 400
HAUTEUR_MAX = 800
POIDS_MAX = 100 * 1024
_RACINE_DEFAUT = Path(__file__).resolve().parents[3] / "uploads"


def _racine() -> Path:
    return Path(settings.upload_dir or _RACINE_DEFAUT).resolve()


def preparer(contenu: bytes) -> bytes:
    """JPEG de 400 px de large et 100 Ko au plus."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    if len(contenu) > TAILLE_MAX_ENVOI:
        raise invalide("IMAGE_TROP_LOURDE", "Image trop lourde : 5 Mo au plus.")
    try:
        # `formats` : le type se lit dans le contenu, jamais dans le nom du fichier.
        image = Image.open(io.BytesIO(contenu), formats=("JPEG", "PNG", "WEBP"))
        if image.width * image.height > PIXELS_MAX:
            raise invalide("IMAGE_TROP_GRANDE", "Image trop grande : réduisez-la avant l'envoi.")
        image = ImageOps.exif_transpose(image).convert("RGBA")
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as exc:
        raise invalide("IMAGE_ILLISIBLE", "Image illisible : JPEG, PNG ou WebP attendu.") from exc
    fond = Image.new("RGB", image.size, "white")
    fond.paste(image, mask=image.getchannel("A"))
    fond.thumbnail((LARGEUR, HAUTEUR_MAX))
    while True:
        for qualite in (85, 70, 55, 40):
            sortie = io.BytesIO()
            fond.save(sortie, format="JPEG", quality=qualite, optimize=True)
            if sortie.tell() <= POIDS_MAX:
                return sortie.getvalue()
        fond = fond.resize((max(1, fond.width * 3 // 4), max(1, fond.height * 3 // 4)))


def ecrire(organisation_id: int, ouvrage_id: int, image: bytes) -> str:
    """Écrit sous un nom neuf et rend le chemin relatif : l'ancienne reste valable jusqu'au commit."""
    relatif = f"bibliotheque/{organisation_id}/{ouvrage_id}-{secrets.token_hex(6)}.jpg"
    chemin = _racine() / relatif
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(image)
    return relatif


def chemin(relatif: str | None) -> Path | None:
    if not relatif:
        return None
    racine = _racine()
    fichier = (racine / relatif).resolve()
    return fichier if fichier.is_relative_to(racine / "bibliotheque") and fichier.is_file() else None


def supprimer(relatif: str | None) -> None:
    fichier = chemin(relatif)
    if fichier is not None:
        try:
            os.remove(fichier)
        except OSError:
            pass


def adresse(ouvrage: BiblioOuvrage, slug: str) -> str | None:
    """Adresse publique, sans le préfixe de l'API. `v` change avec l'image et déjoue les caches."""
    if not ouvrage.couverture_chemin:
        return None
    version = Path(ouvrage.couverture_chemin).stem.rsplit("-", 1)[-1]
    return f"/public/bibliotheque/{slug}/couvertures/{ouvrage.id}?v={version}"
