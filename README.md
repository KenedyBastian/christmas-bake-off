# Christmas Bake Off

The bake tent and cookie inspiration gallery now include a shared contest lineup
and voting. The host uses `/admin` to log in, photograph/name each cookie, and see
private Best Tasting and Best Decorated totals. Guests submit one final ballot
per guest name, choosing one cookie per category. Counts are never included
in the public API.

## Run locally

Requires Python 3.11+.

```powershell
python -m pip install -r requirements.txt
$env:BAKEOFF_ADMIN_PASSWORD = Read-Host 'Admin password'
python server.py
```

Enter your chosen admin password at the prompt. Configure the same password each
time you start the server. Passwords belong in the environment, never in Git.
Open `http://127.0.0.1:8000/` for the site and
`http://127.0.0.1:8000/admin` for the host dashboard.
Use this backend instead of `python -m http.server`; a static server cannot
authenticate hosts or save ballots.

To let guests on the **same trusted Wi-Fi network** access the site:

```powershell
python server.py --host 0.0.0.0
```

Guests use your computer's LAN IP address and port 8000. Allow the port only on
your private network if prompted by Windows Firewall. Your computer must stay on.
Camera/file selection is provided by the phone's browser; unsupported HEIC photos
must be converted to JPEG first.

## Data and privacy

Cookie photos, ballots, a private voter-name hashing key, and expiring admin sessions
persist in `data\bakeoff.sqlite3`, which is excluded from Git. Back up the entire
database while the server is stopped. Do not delete it during the contest:
losing it loses entries, votes, and duplicate-vote protection. `--data-dir` can
point to a different persistent directory.

Voter names are compared ignoring capitalization and extra spaces, so "Jane Doe"
and "jane  doe" count as the same voter. Only keyed hashes of names are stored.
Names are not verified: a guest could type a different name to vote again, or
type someone else's name first. This is honor-system duplicate prevention. The host password is required for uploads and vote counts; login
attempts are rate-limited and sessions expire after 12 hours. Uploaded photos are
decoded, resized, and re-encoded without EXIF/location metadata.

## Public hosting later

GitHub Pages alone cannot run this backend. The local Python HTTP server is for
the local preview/trusted-network event, not direct public internet exposure.
A public deployment needs a production HTTP server/reverse proxy, HTTPS,
persistent storage, secret configuration, and backups. Set
`BAKEOFF_SECURE_COOKIE=1` behind HTTPS. Consider stronger voter verification and additional
abuse protection before offering voting publicly.

## Tests

```powershell
python -m unittest discover -s tests -v
```
