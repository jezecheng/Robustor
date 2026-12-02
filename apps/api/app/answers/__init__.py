"""Independent answer-image recognition and saved-answer verification.

Pure helpers do not import the database, old subject prompts, or worker pools.
The canonical answer remains owned by the workflow service.
"""


def __getattr__(name: str):
    if name in {"run_recognition", "run_verification"}:
        from . import workers

        return getattr(workers, name)
    if name in {"install_registry", "enqueue_recognition", "enqueue_verification"}:
        from . import registry

        return getattr(registry, name)
    raise AttributeError(name)
