"""OTP helpers: generate, hash, verify and send (email or SMS)."""
import base64
import hashlib
import hmac
import json
import re
import secrets
import time
import urllib.parse
import urllib.request

from django.conf import settings
from django.core.mail import send_mail


def generate_otp():
    """Cryptographically secure numeric code (length from settings.OTP_LENGTH)."""
    length = settings.OTP_LENGTH
    return ''.join(secrets.choice('0123456789') for _ in range(length))


def hash_otp(otp):
    """Keyed hash so the plain code is never stored in the session."""
    return hmac.new(settings.SECRET_KEY.encode(), otp.encode(), hashlib.sha256).hexdigest()


def check_otp(otp, otp_hash):
    return hmac.compare_digest(hash_otp(otp), otp_hash)


def normalize_phone(phone):
    """Return E.164 number. 10-digit numbers are treated as Indian (+91)."""
    digits = re.sub(r'\D', '', phone)
    if phone.strip().startswith('+'):
        return '+' + digits
    if len(digits) == 10:
        return '+91' + digits
    if len(digits) == 12 and digits.startswith('91'):
        return '+' + digits
    return '+' + digits


def mask(channel, target):
    if channel == 'email':
        name, _, domain = target.partition('@')
        return name[:2] + '***@' + domain
    return target[:3] + '*' * max(len(target) - 5, 0) + target[-2:]


def send_email_otp(email, otp):
    send_mail(
        subject='Your AgroCycle verification code',
        message=(f'Your AgroCycle verification code is {otp}.\n\n'
                 f'It is valid for {settings.OTP_EXPIRY_MINUTES} minutes. '
                 'Do not share this code with anyone.'),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[email],
        fail_silently=False,
    )


def send_sms_otp(phone, otp):
    """Send SMS through Twilio's REST API (no extra package needed).

    If Twilio is not configured and DEBUG is on, the code is printed to the
    server console so you can test locally.
    """
    body = (f'Your AgroCycle verification code is {otp}. '
            f'Valid for {settings.OTP_EXPIRY_MINUTES} minutes.')
    sid, token, sender = (settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN,
                          settings.TWILIO_FROM_NUMBER)
    if not (sid and token and sender):
        if settings.DEBUG:
            print(f'[DEV SMS to {phone}] {body}')
            return
        raise RuntimeError('SMS provider is not configured.')

    url = f'https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json'
    data = urllib.parse.urlencode({'To': phone, 'From': sender, 'Body': body}).encode()
    req = urllib.request.Request(url, data=data, method='POST')
    auth = base64.b64encode(f'{sid}:{token}'.encode()).decode()
    req.add_header('Authorization', f'Basic {auth}')
    with urllib.request.urlopen(req, timeout=15) as resp:
        json.load(resp)


def start_otp(request, channel, target, pending, key='pending_registration', send=True):
    """Create + send an OTP and store the pending registration in the session.

    `pending` is the (JSON-serialisable) registration data to save after
    verification. Raises on send failure (nothing is stored in that case).
    """
    otp = generate_otp()
    if send:   # send=False is used for unknown accounts (no message goes out)
        if channel == 'email':
            send_email_otp(target, otp)
        else:
            send_sms_otp(target, otp)

    now = int(time.time())
    request.session[key] = {
        'data': pending,
        'channel': channel,
        'target': target,
        'otp_hash': hash_otp(otp),
        'expires_at': now + settings.OTP_EXPIRY_MINUTES * 60,
        'last_sent': now,
        'attempts': 0,
        'resends': 0,
    }
    request.session.modified = True
