"""Push notification on a gate: POST a short text to notify.url (an ntfy.sh topic works); empty url — off."""
import sys
import urllib.request

from . import config


def send(text):
    url = config.get("notify.url", "")
    if not url:
        return
    try:
        urllib.request.urlopen(urllib.request.Request(url, data=text.encode(), method="POST"), timeout=5).close()
    except Exception as e:  # a notification never fails the command
        print(f"notify: not sent ({type(e).__name__}), check notify.url", file=sys.stderr)  # its text may quote the url: a secret
