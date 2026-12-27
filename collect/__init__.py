"""Module 2 — récupération des offres d'une page carrières.

* `collect.ats`        : identification de l'API (ATS) et connecteurs ;
* `collect.tracker`    : contrôle d'une entreprise suivie (API mémorisée,
  redétection, source alternative, apprentissage par navigateur) ;
* `collect.ai_fallback`: repli IA quand aucune API n'est reconnue ;
* `collect/learn/`     : script Playwright de l'apprentissage par navigateur.

Entrée : une entreprise (dict de `core.company_store`).
Sortie : une liste de `core.models.Job`."""


def configure(cfg: dict) -> None:
    """Applique la section `collect` de config.yaml aux connecteurs (réseau,
    apprentissage, plafonds d'offres par ATS). À appeler une fois au démarrage."""
    from collect.ats import base, learned
    from collect.ats.registry import PROVIDERS, _load_providers
    import sys

    net = cfg.get("network") or {}
    base.TIMEOUT = net.get("timeout_seconds", base.TIMEOUT)
    base.RETRIES = net.get("retries", base.RETRIES)
    base.RETRIES_429 = net.get("retries_429", base.RETRIES_429)
    base.MAX_RETRY_AFTER = net.get("max_retry_after_seconds", base.MAX_RETRY_AFTER)
    base.MIN_INTERVAL = net.get("min_interval_seconds", base.MIN_INTERVAL)
    if net.get("slow_domains") is not None:
        base.SLOW_DOMAINS.clear()
        base.SLOW_DOMAINS.update(net["slow_domains"])
    learned.CAPTURE_TIMEOUT = (cfg.get("learning") or {}).get("capture_timeout_seconds", learned.CAPTURE_TIMEOUT)

    _load_providers()
    for name, limit in (cfg.get("max_jobs") or {}).items():
        provider = PROVIDERS.get(name)
        module = sys.modules.get(type(provider).__module__) if provider else None
        if provider is not None and "MAX_JOBS" in type(provider).__dict__:
            provider.MAX_JOBS = int(limit)             # plafond propre au connecteur (big tech)
        elif module is not None and hasattr(module, "MAX_JOBS"):
            module.MAX_JOBS = int(limit)
        else:
            raise ValueError(f"config.yaml : collect.max_jobs.{name} — ATS inconnu ou sans plafond réglable "
                             f"(réglables : {', '.join(sorted(_capped(PROVIDERS)))})")


def _capped(providers) -> list[str]:
    import sys
    return [n for n, p in providers.items()
            if "MAX_JOBS" in type(p).__dict__ or hasattr(sys.modules.get(type(p).__module__), "MAX_JOBS")]
