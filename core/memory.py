"""Mémoire du processus, pour les petites machines (1 Go).

La libc garde pour elle la mémoire libérée, dans une réserve par thread : après la lecture
de quelques grosses réponses (43 Mo pour SpaceX), des centaines de Mo resteraient occupés
pendant que le navigateur ou `claude` démarre. Sans effet hors Linux / glibc."""
import ctypes
import gc

_M_ARENA_MAX = -8                       # malloc.h


def _libc(name: str, *args: int):
    try:
        getattr(ctypes.CDLL(None), name)(*args)
    except (AttributeError, OSError, TypeError):
        pass


def limit():
    """Une seule réserve pour tous les threads. À appeler avant d'en créer."""
    _libc("mallopt", _M_ARENA_MAX, 1)


def release():
    """Rend au système la mémoire libérée."""
    gc.collect()
    _libc("malloc_trim", 0)
