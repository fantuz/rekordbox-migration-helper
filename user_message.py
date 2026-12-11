"""A planned error whose English text is also a catalogue key, so the page can translate it (#196).

A message built from a catalogue key with a {kind} placeholder reads as the English text with the value filled in. The response
carries ``error_key`` and ``error_params`` (or ``message_key`` and ``message_params`` for a background
job), and the page looks the key up in ``static/locales.json``.
"""
from string import Formatter


class UserMessage(ValueError):
    def __init__(self, key, **params):
        names = {name for _, name, _, _ in Formatter().parse(key) if name}
        if names - set(params):
            raise TypeError('Missing message parameters: ' + ', '.join(sorted(names - set(params))))
        self.key = key
        self.params = {name: _plain(value) for name, value in params.items()}
        super().__init__(key.format_map(self.params))


def _plain(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else str(value)


def fields(error, prefix):
    """The catalogue key and parameters of ``error`` under ``prefix``; empty for any other error."""
    if not isinstance(error, UserMessage):
        return {}
    return {prefix + '_key': error.key, prefix + '_params': dict(error.params)}
