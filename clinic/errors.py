"""The one error type whose message may be shown to the user."""


class InputError(Exception):
    """A problem with the input. Its message never contains patient data, so it is safe to print."""
