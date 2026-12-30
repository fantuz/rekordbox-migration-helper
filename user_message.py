"""A planned error whose English text is also a catalogue key, so the page can translate it (#196).

A message built from a catalogue key with a {kind} placeholder reads as the English text with the value filled in. The response
carries ``error_key`` and ``error_params`` (or ``message_key`` and ``message_params`` for a background
job), and the page looks the key up in ``static/locales.json``. ``UserText`` does the same for the
progress text of a background job, such as a count of checked files.
"""
from string import Formatter


class UserMessage(ValueError):
    def __init__(self, key, **params):
        self.key = key
        self.params = _checked(key, params)
        super().__init__(key.format_map(self.params))


class UserText(str):
    """A progress or status text whose English wording is also a catalogue key with values.

    It is an ordinary string, so code that reads or joins progress text keeps working, and a job's
    status also names the key and values, so the page can show the text in the chosen language.
    """

    def __new__(cls, key, **params):
        values = _checked(key, params)
        text = super().__new__(cls, key.format_map(values))
        text.key = key
        text.params = values
        return text

    @classmethod
    def prefixed(cls, prefix, message):
        """Keep a format label such as XML separate from the translated progress text."""
        text = str.__new__(cls, prefix + str(message))
        text.prefix = prefix
        text.key = getattr(message, 'key', str(message))
        text.params = getattr(message, 'params', {})
        return text


def _checked(key, params):
    names = {name for _, name, _, _ in Formatter().parse(key) if name}
    if names - set(params):
        raise TypeError('Missing message parameters: ' + ', '.join(sorted(names - set(params))))
    return {name: _plain(value) for name, value in params.items()}


def _plain(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else str(value)


def fields(error, prefix):
    """The catalogue key and parameters of ``error`` under ``prefix``; empty for any other error or text."""
    if not isinstance(error, (UserMessage, UserText)):
        return {}
    values = {prefix + '_key': error.key, prefix + '_params': dict(error.params)}
    if getattr(error, 'prefix', None):
        values[prefix + '_prefix'] = error.prefix
    return values
