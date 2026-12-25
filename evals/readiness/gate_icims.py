"""Keep iCIMS read-only until a distinct, non-submitting write has been verified."""

CONTROL = 'false'


def write(request, origin):
    return False
