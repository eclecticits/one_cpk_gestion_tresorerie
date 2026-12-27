"""Le module est-il ouvert dans cette organisation ?"""

from __future__ import annotations


def module_actif(modules_config: dict | None) -> bool:
    """Même règle que l'interface : une configuration qui ignore le module le laisse fermé."""
    if modules_config is None:
        return True
    return bool((modules_config.get("bibliotheque") or {}).get("enabled", False))
