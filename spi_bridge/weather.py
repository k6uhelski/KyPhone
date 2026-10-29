"""weather.py — the temperature and sky for the lock screen (importable without hardware).

Kyle, 2026-10-29: the lock screen shows a weather line under the date, "52° CLOUDY · H 66° L 50°", fetched over Wi-Fi
only (never the SIM's 100 MB of data). The source is Open-Meteo: free, no account or key, one request of about 1 KB
for the current temperature, the sky and today's high and low. The place is a fixed home location (the phone has no
location fix yet; looking the Wi-Fi's address up said San Jose, 40 miles off).

fetch() never raises: no network, a timeout or an odd answer all read as "no new reading", and the phone keeps the
last one, which lock_field() marks with its age and drops once it is too old to be worth showing.
"""
import json
import time
import urllib.parse
import urllib.request

URL = 'https://api.open-meteo.com/v1/forecast'
HOME = {'name': 'Rockridge, Oakland', 'lat': 37.844, 'lon': -122.251}     # Kyle, 2026-10-29
TIMEOUT = 10                 # seconds for one request
EVERY = 30 * 60              # seconds between readings while on Wi-Fi
RETRY = 5 * 60               # ... and after a failed one, or with no Wi-Fi
HIDE_AFTER = 6 * 3600        # a reading older than this is not shown at all
SEP = '\xb7'                 # the wire's sub-field separator

# WMO weather codes (what Open-Meteo reports) -> one or two words for the panel, ASCII only.
_WORDS = [((0, 1), 'SUNNY', 'CLEAR'), ((2,), 'PARTLY CLOUDY', 'PARTLY CLOUDY'), ((3,), 'CLOUDY', 'CLOUDY'),
          ((45, 48), 'FOG', 'FOG'), (range(51, 58), 'DRIZZLE', 'DRIZZLE'), (range(61, 68), 'RAIN', 'RAIN'),
          (range(71, 78), 'SNOW', 'SNOW'), (range(80, 83), 'SHOWERS', 'SHOWERS'), ((85, 86), 'SNOW', 'SNOW'),
          (range(95, 100), 'STORM', 'STORM')]


def sky_word(code, is_day=True):
    """The word for a WMO weather code ('' for a code we do not know): SUNNY by day, CLEAR at night."""
    for codes, day, night in _WORDS:
        if code in codes:
            return day if is_day else night
    return ''


def fetch(lat, lon, opener=urllib.request.urlopen, now=time.time):
    """One reading for (lat, lon) as {'temp', 'sky', 'hi', 'lo', 'at'} (whole degrees F; 'at' = seconds since the
    epoch), or None when there is none to be had."""
    query = urllib.parse.urlencode({
        'latitude': '%.3f' % lat, 'longitude': '%.3f' % lon, 'current': 'temperature_2m,weather_code,is_day',
        'daily': 'temperature_2m_max,temperature_2m_min', 'temperature_unit': 'fahrenheit', 'timezone': 'auto',
        'forecast_days': 1})
    try:
        with opener(URL + '?' + query, timeout=TIMEOUT) as reply:
            data = json.loads(reply.read(64 * 1024).decode('utf-8'))
        current, daily = data['current'], data['daily']
        return {'temp': round(float(current['temperature_2m'])),
                'sky': sky_word(int(current['weather_code']), bool(current.get('is_day', 1))),
                'hi': round(float(daily['temperature_2m_max'][0])), 'lo': round(float(daily['temperature_2m_min'][0])),
                'at': now()}
    except Exception:                       # no network, a timeout, a server error, an answer of another shape
        return None


def valid(reading):
    """A reading as saved (data/weather.json) and sent: whole-number temperatures, a short ASCII word, a time."""
    if not isinstance(reading, dict):
        return False
    temps = [reading.get(k) for k in ('temp', 'hi', 'lo')]
    sky, at = reading.get('sky'), reading.get('at')
    return (all(isinstance(t, int) and not isinstance(t, bool) and -99 <= t <= 199 for t in temps)
            and isinstance(sky, str) and len(sky) <= 14 and all('A' <= c <= 'Z' or c == ' ' for c in sky)
            and isinstance(at, (int, float)) and not isinstance(at, bool))


def lock_field(reading, now):
    """The LOCK command's weather field: temp·sky·hi·lo·hours old, or '' (nothing drawn) with no reading worth
    showing. The panel draws "52° CLOUDY · H 66° L 50°" for a fresh one, "52° CLOUDY · 3 HR AGO" from an hour on."""
    if not valid(reading):
        return ''
    age = now - reading['at']
    if age > HIDE_AFTER or age < -300:      # too old, or from the future (the clock was wrong when it was taken)
        return ''
    hours = max(0, int(age // 3600))
    return SEP.join(str(v) for v in (reading['temp'], reading['sky'], reading['hi'], reading['lo'], hours))
