"""
Exceptions the package raises on purpose.

Everything that can go wrong for a reason outside the code (a rejected key, a
broken file, Garmin saying no) is raised as a subclass of
``KarooToGarminError``. The command line catches that one type and prints its
message in an error panel. Anything else that escapes is a bug and keeps its
traceback.
"""


class KarooToGarminError(Exception):
    """
    Base class for every failure this package reports deliberately.

    The message is written for the person at the terminal, not for a log. It
    is shown as it is, so it has to say what happened in plain words.
    """


class IntervalsError(KarooToGarminError):
    """
    intervals.icu could not be reached, or answered with an error.

    ``status_code`` is the HTTP status of the answer, or None when there was no
    answer at all, e.g. without a network connection.
    """

    def __init__(self, message: str, status_code: int | None = None) -> None:
        """
        Keep the HTTP status next to the message.

        The status is stored on its own so a caller can react to it, e.g. tell
        a rejected key from a server error, without reading the text. It stays
        None for a failure that produced no answer.
        """
        super().__init__(message)
        self.status_code = status_code


class IntervalsAuthError(IntervalsError):
    """
    intervals.icu rejected the API key with HTTP 401 or 403.

    It is its own class so the command line can add where the key is found,
    which is the one useful thing to say about this failure.
    """


class FitError(KarooToGarminError):
    """
    A FIT file could not be read, or its rewritten copy did not pass the check.

    This concerns one ride only. The command line reports that ride as skipped
    and carries on with the others instead of ending the run.
    """


class GarminError(KarooToGarminError):
    """
    Garmin Connect could not be reached, or refused an upload.

    Unlike a ``FitError`` this ends the run. Whatever stopped one upload will
    most likely stop the next one too, and every further attempt is a request
    Garmin may count against the account.
    """


class GarminAuthError(GarminError):
    """
    The Garmin login did not succeed.

    Either Garmin rejected the credentials, or there was nothing to log in
    with: no saved token, and no terminal to ask for a password or a one-time
    code.
    """


class GarminRateLimitError(GarminError):
    """
    Garmin answered HTTP 429 and is blocking the account for a while.

    It is kept apart from ``GarminAuthError`` because the reaction is the
    opposite. A failed token login is followed by a password login. A rate
    limit must not be followed by anything, since each further attempt
    prolongs the block.
    """
