"""Synthetic EMR performance and capacity engineering platform."""
from .config import Settings
from .service import EmrService

__all__ = ["EmrService", "Settings"]
__version__ = "1.0.0"
