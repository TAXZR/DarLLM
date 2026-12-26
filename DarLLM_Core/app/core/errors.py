"""Failures that a screen can explain, raised by any engine or provider."""
from __future__ import annotations


class NoChatModel(RuntimeError):
    """No installed model can chat."""


class VisionUnavailable(RuntimeError):
    """No installed model can see the attached image."""


class RuntimeUnavailable(RuntimeError):
    """The engine that runs the model is not running."""


class ModelBusy(RuntimeError):
    """The model is in use, or another one is on its way."""


class ChatBusy(RuntimeError):
    """An answer is still being written."""


class NotAModel(ValueError):
    """The chosen files are not one whole model that the engine can run."""


class NoConnection(OSError):
    """The site cannot be reached, or it does not answer as it should."""


class DiskFull(OSError):
    """The disk has no room for the model."""


class ModelLoadFailed(RuntimeError):
    """The engine works, but it could not open this model."""
