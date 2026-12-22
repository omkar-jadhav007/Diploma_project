import base64
import json
import os
import re
import time
import uuid
from datetime import datetime
from decimal import Decimal
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.hashers import check_password, make_password
from django.core.files.storage import default_storage
from django.db import IntegrityError, transaction
from django.db.models import Case, Count, F, IntegerField, Q, Sum, Value, When
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from django.utils import timezone

from . import otp as otp_utils
from .models import (Admin, Company, CompanyFertilizer, CompanyPayoutRequest,
                     FarmWaste, Farmer, FarmerReview, FertilizerOrder,
                     FertilizerRequest, HireRequest, Supplier,
                     WastePricing, WastePurchase)

try:
    import google.generativeai as genai
except ImportError:  # chatbot disabled if package missing
    genai = None

# ==================================================
# GEMINI CHATBOT SETUP
# ==================================================

gemini_model = None
if genai and settings.GOOGLE_API_KEY and settings.GOOGLE_API_KEY != 'your_api_key_here':
    genai.configure(api_key=settings.GOOGLE_API_KEY)
    gemini_model = genai.GenerativeModel(
        model_name='gemini-2.5-flash',
        generation_config={
            'temperature': 0.7, 'top_p': 0.95, 'top_k': 40, 'max_output_tokens': 8192,
        },
        system_instruction=(
            "You are Agro Assistant, an AI expert in agriculture, crop management, farming, "
            "fertilizers, and farm waste management. Be helpful, concise, and friendly. If a "
            "user asks a question completely unrelated to agriculture, politely steer them "
            "back to farming topics."
        ),
    )


# ==================================================
# HELPERS
# ==================================================

def login_required(role):
    """Only allow users logged in with the given role ('farmer'/'company'/'admin')."""
    def wrapper(func):
        @wraps(func)
        def decorated(request, *args, **kwargs):
            if request.session.get('role') != role:
                messages.error(request, 'Please login to access this page.')
                return redirect('login')
            return func(request, *args, **kwargs)
        return decorated
    return wrapper


def allowed_file(filename):
    return ('.' in filename and
            filename.rsplit('.', 1)[1].lower() in settings.ALLOWED_IMAGE_EXTENSIONS)


def pending_first(field='status'):
    """ORDER BY status='Pending' DESC (pending rows first)."""
    return Case(When(**{field: 'Pending'}, then=Value(0)), default=Value(1),
                output_field=IntegerField())


# ==================================================
# PUBLIC PAGES / LOGIN / LOGOUT
# ==================================================

def home(request):
    reviews = []
    try:
        for r in FarmerReview.objects.select_related('farmer').order_by('-created_at')[:6]:
            rating = max(0, min(5, r.rating or 0))
            reviews.append({
                'rating': rating,
                'review_text': r.review_text,
                'farmer_name': r.farmer.name if r.farmer else 'Farmer',
                'filled': range(rating),
                'empty': range(5 - rating),
            })
    except Exception as e:  # DB not ready etc.
        print(f'Error fetching reviews: {e}')
    return render(request, 'index.html', {'reviews': reviews})


def login_view(request):
    if request.session.get('role'):
        return redirect(f"{request.session['role']}_dashboard")

    if request.method == 'POST':
        role = request.POST.get('role')
        identifier = request.POST.get('email', '').strip()
        password = request.POST.get('password', '')

        model = {'farmer': Farmer, 'company': Company, 'admin': Admin,
                 'supplier': Supplier}.get(role)
        if model is None:
            messages.error(request, 'Invalid role selected.')
            return redirect('login')

        if role == 'admin':
            user = Admin.objects.filter(
                Q(email__iexact=identifier) | Q(username__iexact=identifier)
            ).first()
        else:
            user = model.objects.filter(
                Q(email__iexact=identifier) | Q(phone=identifier)
            ).first()

        if user and check_password(password, user.password):
            request.session['user_id'] = user.id
            request.session['role'] = role
            request.session['user_name'] = (
                getattr(user, 'name', None) or getattr(user, 'company_name', None) or 'Admin')
            return redirect(f'{role}_dashboard')
        messages.error(request, 'Invalid email or password')

    return render(request, 'login.html')


def logout_view(request):
    request.session.flush()
    messages.success(request, 'You have been logged out.')
    return redirect('login')


def _validate_supplier(request):
    """Validate supplier registration inputs. Returns (clean_data, channel) or (None, error_msg)."""
    p = request.POST
    name = p.get('name', '').strip()
    email = p.get('email', '').strip().lower()
    supplier_id = p.get('supplier_id', '').strip()
    phone = p.get('phone', '').strip()
    vehicle_type = p.get('vehicle_type', '').strip()
    vehicle_number = p.get('vehicle_number', '').strip()
    location = p.get('location', '').strip()
    licence_number = p.get('licence_number', '').strip()
    password = p.get('password', '')
    channel = p.get('verify_via', 'email')

    if not all([name, email, supplier_id, phone, vehicle_type, vehicle_number, location, licence_number, password]):
        return None, 'Please fill in all required supplier fields.'
    if not re.fullmatch(r'[0-9+\- ]{10,15}', phone):
        return None, 'Enter a valid mobile number (10-15 digits).'
    if len(password) < 6:
        return None, 'Password must be at least 6 characters.'
    if channel not in ('email', 'mobile'):
        return None, 'Choose where to receive the verification code.'
    try:
        capacity = int(p.get('vehicle_capacity', ''))
        price = Decimal(p.get('price_per_km', ''))
        if capacity <= 0 or price <= 0:
            raise ValueError
    except (ValueError, ArithmeticError):
        return None, 'Vehicle capacity and price per km must be positive numbers.'
    if Supplier.objects.filter(email__iexact=email).exists():
        return None, 'A supplier with this email is already registered.'
    if Supplier.objects.filter(supplier_id=supplier_id).exists():
        return None, 'This supplier ID is already registered.'

    licence_image = request.FILES.get('licence_image')
    if not licence_image:
        return None, 'Please upload your driving/transport licence document.'
    if not allowed_file(licence_image.name):
        return None, 'Licence photo must be a PNG, JPG or GIF image.'
    ext = licence_image.name.rsplit('.', 1)[1].lower()
    filename = f'licences/{uuid.uuid4().hex}.{ext}'
    licence_image_path = default_storage.save(filename, licence_image)

    return {
        'role': 'supplier',
        'name': name,
        'email': email,
        'supplier_id': supplier_id,
        'phone': phone,
        'vehicle_type': vehicle_type,
        'vehicle_number': vehicle_number,
        'vehicle_capacity': capacity,
        'location': location,
        'licence_number': licence_number,
        'licence_image': licence_image_path,
        'price_per_km': str(price),
        'password': make_password(password),
    }, channel


def _validate_farmer_company(p, role):
    """Validate the farmer/company form. Returns (clean_data, error)."""
    name = p.get('name', '').strip()
    email = p.get('email', '').strip().lower()
    phone = p.get('phone', '').strip()
    address = p.get('address', '').strip()
    password = p.get('password', '')
    channel = p.get('verify_via', 'email')

    if role not in ('farmer', 'company'):
        return None, 'Please select a role.'
    if not all([name, email, phone, address, password]):
        return None, 'Please fill in all required fields.'
    if not re.fullmatch(r'[0-9+\- ]{10,15}', phone):
        return None, 'Enter a valid mobile number (10-15 digits).'
    if len(password) < 6:
        return None, 'Password must be at least 6 characters.'
    if channel not in ('email', 'mobile'):
        return None, 'Choose where to receive the verification code.'

    land_size = p.get('land_size', '').strip() or None
    crop_type = p.get('crop_type', '').strip() or None
    if role == 'farmer':
        if not land_size or not crop_type:
            return None, 'Please fill in all farm profile fields (Land Size and Crop Type).'
        try:
            val = Decimal(land_size)
            if val <= 0:
                raise ValueError
        except (ValueError, ArithmeticError):
            return None, 'Land size must be a valid positive number.'

    model = Farmer if role == 'farmer' else Company
    if model.objects.filter(email__iexact=email).exists():
        return None, 'This email is already registered.'

    return {
        'role': role, 'name': name, 'email': email, 'phone': phone, 'address': address,
        'land_size': land_size if role == 'farmer' else None,
        'crop_type': crop_type if role == 'farmer' else None,
        'password': make_password(password),   # hashed before it touches the session
    }, channel


def register(request):
    if request.method == 'POST':
        role = request.POST.get('role')

        if role == 'supplier':
            data, result = _validate_supplier(request)
        else:
            data, result = _validate_farmer_company(request.POST, role)

        if data is None:
            messages.error(request, result)
            return render(request, 'register.html', {'posted': request.POST})

        channel = result
        if channel == 'email':
            target = data['email']
        else:
            target = otp_utils.normalize_phone(data['phone'])

        try:
            otp_utils.start_otp(request, channel, target, data)
        except Exception as e:
            print(f'OTP send error: {e}')
            messages.error(request, 'Could not send the verification code. '
                                    'Please check your details and try again.')
            return render(request, 'register.html', {'posted': request.POST})

        messages.success(request, f'Verification code sent to '
                                  f'{otp_utils.mask(channel, target)}.')
        return redirect('verify_otp')
    return render(request, 'register.html')


def verify_otp(request):
    """Step 2 of registration: check the code, then create the account."""
    pending = request.session.get('pending_registration')
    if not pending:
        messages.error(request, 'Your registration session has expired. Please register again.')
        return redirect('register')

    ctx = {'masked': otp_utils.mask(pending['channel'], pending['target']),
           'channel': pending['channel'],
           'otp_length': settings.OTP_LENGTH,
           'cooldown': max(0, pending['last_sent'] + settings.OTP_RESEND_COOLDOWN - int(time.time()))}

    if request.method == 'POST':
        code = request.POST.get('otp', '').strip()

        if time.time() > pending['expires_at']:
            request.session.pop('pending_registration', None)
            messages.error(request, 'The code has expired. Please register again.')
            return redirect('register')

        if not (code.isdigit() and otp_utils.check_otp(code, pending['otp_hash'])):
            pending['attempts'] += 1
            if pending['attempts'] >= settings.OTP_MAX_ATTEMPTS:
                request.session.pop('pending_registration', None)
                messages.error(request, 'Too many wrong attempts. Please register again.')
                return redirect('register')
            request.session['pending_registration'] = pending
            left = settings.OTP_MAX_ATTEMPTS - pending['attempts']
            messages.error(request, f'Incorrect code. {left} attempt(s) left.')
            return render(request, 'verify_otp.html', ctx)

        # ---- code is correct: create the account ----
        d = pending['data']
        try:
            with transaction.atomic():
                if d['role'] == 'farmer':
                    Farmer.objects.create(name=d['name'], email=d['email'], phone=d['phone'],
                                          address=d['address'], land_size=d['land_size'],
                                          crop_type=d['crop_type'], password=d['password'],
                                          points=0)
                elif d['role'] == 'supplier':
                    Supplier.objects.create(
                        name=d['name'], email=d['email'], supplier_id=d['supplier_id'],
                        phone=d['phone'], vehicle_type=d['vehicle_type'],
                        vehicle_number=d.get('vehicle_number', ''),
                        vehicle_capacity=d['vehicle_capacity'], location=d['location'],
                        licence_number=d['licence_number'],
                        licence_image=d.get('licence_image'),
                        price_per_km=Decimal(str(d['price_per_km'])),
                        password=d['password'])
                else:
                    Company.objects.create(company_name=d['name'], email=d['email'],
                                           phone=d['phone'], address=d['address'],
                                           password=d['password'])
        except IntegrityError:
            request.session.pop('pending_registration', None)
            messages.error(request, 'This email or ID is already registered.')
            return redirect('register')

        request.session.pop('pending_registration', None)
        messages.success(request, 'Verified! Registration successful - you can log in now.')
        return redirect('login')

    return render(request, 'verify_otp.html', ctx)


@require_POST
def resend_otp(request):
    pending = request.session.get('pending_registration')
    if not pending:
        return redirect('register')

    now = int(time.time())
    if now < pending['last_sent'] + settings.OTP_RESEND_COOLDOWN:
        messages.error(request, 'Please wait a few seconds before requesting a new code.')
        return redirect('verify_otp')
    if pending['resends'] >= settings.OTP_MAX_RESENDS:
        request.session.pop('pending_registration', None)
        messages.error(request, 'Too many resend requests. Please register again.')
        return redirect('register')

    resends = pending['resends'] + 1
    try:
        otp_utils.start_otp(request, pending['channel'], pending['target'], pending['data'])
    except Exception as e:
        print(f'OTP resend error: {e}')
        messages.error(request, 'Could not send the code. Please try again.')
        return redirect('verify_otp')
    request.session['pending_registration']['resends'] = resends
    request.session.modified = True
    messages.success(request, 'A new code has been sent.')
    return redirect('verify_otp')


# ==================================================
# FORGOT PASSWORD (OTP)
# ==================================================

RESET_MODELS = {'farmer': Farmer, 'company': Company, 'supplier': Supplier}


def forgot_password(request):
    if request.method == 'POST':
        role = request.POST.get('role', '')
        email = request.POST.get('email', '').strip().lower()
        channel = request.POST.get('verify_via', 'email')
        model = RESET_MODELS.get(role)
        if model is None or not email or channel not in ('email', 'mobile'):
            messages.error(request, 'Please choose your role, enter your email and a delivery option.')
            return render(request, 'forgot_password.html', {'posted': request.POST})

        user = model.objects.filter(email__iexact=email).first()
        if user:
            target = user.email if channel == 'email' else otp_utils.normalize_phone(user.phone)
        else:
            target = email
        try:
            # Unknown accounts get the same screen but no message is sent,
            # so nobody can use this form to find out who is registered.
            otp_utils.start_otp(request, channel, target,
                                {'role': role, 'user_id': user.id if user else None},
                                key='pending_reset', send=bool(user))
        except Exception as e:
            print(f'Reset OTP send error: {e}')
            messages.error(request, 'Could not send the verification code. Please try again.')
            return render(request, 'forgot_password.html', {'posted': request.POST})

        request.session['reset_display'] = (otp_utils.mask('email', email) if channel == 'email'
                                            else 'your registered mobile number')
        messages.success(request, 'If the account exists, a verification code has been sent.')
        return redirect('reset_password')
    return render(request, 'forgot_password.html')


def reset_password(request):
    """Enter the OTP + choose a new password."""
    pending = request.session.get('pending_reset')
    if not pending:
        messages.error(request, 'Your reset session has expired. Please start again.')
        return redirect('forgot_password')

    ctx = {'masked': request.session.get('reset_display', 'you'),
           'otp_length': settings.OTP_LENGTH,
           'cooldown': max(0, pending['last_sent'] + settings.OTP_RESEND_COOLDOWN - int(time.time()))}

    if request.method == 'POST':
        code = request.POST.get('otp', '').strip()
        new_pw = request.POST.get('new_password', '')
        confirm = request.POST.get('confirm_password', '')

        if time.time() > pending['expires_at']:
            request.session.pop('pending_reset', None)
            messages.error(request, 'The code has expired. Please start again.')
            return redirect('forgot_password')

        if not (code.isdigit() and otp_utils.check_otp(code, pending['otp_hash'])):
            pending['attempts'] += 1
            if pending['attempts'] >= settings.OTP_MAX_ATTEMPTS:
                request.session.pop('pending_reset', None)
                messages.error(request, 'Too many wrong attempts. Please start again.')
                return redirect('forgot_password')
            request.session['pending_reset'] = pending
            messages.error(request, f'Incorrect code. {settings.OTP_MAX_ATTEMPTS - pending["attempts"]} attempt(s) left.')
            return render(request, 'reset_password.html', ctx)

        if len(new_pw) < 6:
            messages.error(request, 'Password must be at least 6 characters.')
            return render(request, 'reset_password.html', ctx)
        if new_pw != confirm:
            messages.error(request, 'Passwords do not match.')
            return render(request, 'reset_password.html', ctx)

        d = pending['data']
        model = RESET_MODELS.get(d['role'])
        updated = model.objects.filter(id=d['user_id']).update(password=make_password(new_pw))
        request.session.pop('pending_reset', None)
        request.session.pop('reset_display', None)
        if not updated:
            messages.error(request, 'Could not reset the password. Please start again.')
            return redirect('forgot_password')
        messages.success(request, 'Password changed successfully. Please log in.')
        return redirect('login')

    return render(request, 'reset_password.html', ctx)


@require_POST
def reset_resend(request):
    pending = request.session.get('pending_reset')
    if not pending:
        return redirect('forgot_password')
    now = int(time.time())
    if now < pending['last_sent'] + settings.OTP_RESEND_COOLDOWN:
        messages.error(request, 'Please wait a few seconds before requesting a new code.')
        return redirect('reset_password')
    if pending['resends'] >= settings.OTP_MAX_RESENDS:
        request.session.pop('pending_reset', None)
        messages.error(request, 'Too many resend requests. Please start again.')
        return redirect('forgot_password')

    resends = pending['resends'] + 1
    try:
        otp_utils.start_otp(request, pending['channel'], pending['target'], pending['data'],
                            key='pending_reset', send=pending['data']['user_id'] is not None)
    except Exception as e:
        print(f'Reset OTP resend error: {e}')
        messages.error(request, 'Could not send the code. Please try again.')
        return redirect('reset_password')
    request.session['pending_reset']['resends'] = resends
    request.session.modified = True
    messages.success(request, 'If the account exists, a new code has been sent.')
    return redirect('reset_password')


# ==================================================
# PROFILE (farmer + company)
# ==================================================

MAX_PROFILE_IMAGE_BYTES = 2 * 1024 * 1024


def _check_profile_image(upload):
    """Return an error string if the uploaded photo is not acceptable."""
    if not allowed_file(upload.name):
        return 'Profile photo must be a PNG, JPG or GIF image.'
    if upload.size > MAX_PROFILE_IMAGE_BYTES:
        return 'Profile photo must be smaller than 2 MB.'
    try:
        from PIL import Image
        Image.open(upload).verify()
    except ImportError:
        pass
    except Exception:
        return 'That file is not a valid image.'
    upload.seek(0)
    return None


@login_required('farmer')
def farmer_profile(request):
    farmer = Farmer.objects.get(id=request.session['user_id'])
    if request.method == 'POST':
        p = request.POST
        name = p.get('name', '').strip()
        address = p.get('address', '').strip()
        crop_type = p.get('crop_type', '').strip() or None
        land_raw = p.get('land_size', '').strip()
        error = None

        land_size = None
        if not name or not address:
            error = 'Name and address are required.'
        elif land_raw:
            try:
                land_size = Decimal(land_raw)
                if not land_size.is_finite() or land_size < 0 or land_size >= 10 ** 8:
                    raise ValueError
                land_size = land_size.quantize(Decimal('0.01'))
            except (ValueError, ArithmeticError):
                error = 'Land size must be a valid positive number.'

        upload = request.FILES.get('profile_image')
        if not error and upload:
            error = _check_profile_image(upload)

        if error:
            messages.error(request, error)
            return render(request, 'Farmer/profile.html', {'farmer': farmer, 'posted': p})

        farmer.name, farmer.address = name, address
        farmer.crop_type, farmer.land_size = crop_type, land_size

        if upload:
            if farmer.profile_image:
                farmer.profile_image.delete(save=False)     # remove the old photo file
            ext = upload.name.rsplit('.', 1)[1].lower()
            upload.name = f'{uuid.uuid4().hex}.{ext}'
            farmer.profile_image = upload
        elif p.get('remove_image') and farmer.profile_image:
            farmer.profile_image.delete(save=False)
            farmer.profile_image = None

        farmer.save()
        request.session['user_name'] = farmer.name
        messages.success(request, 'Profile updated successfully.')
        return redirect('farmer_profile')
    return render(request, 'Farmer/profile.html', {'farmer': farmer})


@login_required('company')
def company_profile(request):
    company = Company.objects.get(id=request.session['user_id'])
    if request.method == 'POST':
        name = request.POST.get('company_name', '').strip()
        address = request.POST.get('address', '').strip()
        if not name or not address:
            messages.error(request, 'Company name and address are required.')
            return render(request, 'Company/profile.html', {'company': company, 'posted': request.POST})
        company.company_name, company.address = name, address
        company.save()
        request.session['user_name'] = company.company_name
        messages.success(request, 'Profile updated successfully.')
        return redirect('company_profile')
    return render(request, 'Company/profile.html', {'company': company})


# ==================================================
# FACE RECOGNITION API
# ==================================================

def get_admin_faces(request):
    """Returns the image URLs found in static/admin_faces."""
    folder = os.path.join(settings.BASE_DIR, 'static', 'admin_faces')
    faces = []
    if os.path.exists(folder):
        for f in os.listdir(folder):
            if f.lower().endswith(('.png', '.jpg', '.jpeg')):
                faces.append(static(f'admin_faces/{f}'))
    return JsonResponse({'status': 'success', 'faces': faces})


def setup_face(request):
    return render(request, 'setup_face.html')


@csrf_exempt
@require_POST
def save_admin_image(request):
    try:
        data = json.loads(request.body or '{}')
        image_data = data.get('image')
        if image_data:
            _, encoded = image_data.split(',', 1)
            folder = os.path.join(settings.BASE_DIR, 'static', 'admin_faces')
            os.makedirs(folder, exist_ok=True)
            filename = f'admin_{int(datetime.now().timestamp())}.jpg'
            with open(os.path.join(folder, filename), 'wb') as f:
                f.write(base64.b64decode(encoded))
            return JsonResponse({'status': 'success', 'message': 'Face saved successfully!'})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)
    return JsonResponse({'status': 'error', 'message': 'No image data'}, status=400)


# ==================================================
# ADMIN MODULE
# ==================================================

def admin_panel(request):
    """Direct URL access to the Admin Portal (/admin or /admin/)."""
    if request.session.get('role') == 'admin':
        return redirect('admin_dashboard')
    messages.info(request, 'Please log in with your Admin credentials to access the Admin Panel.')
    return redirect('login')


@login_required('admin')
def admin_dashboard(request):
    pending_payouts = CompanyPayoutRequest.objects.filter(status='Pending').count()
    approved_payout_amount = CompanyPayoutRequest.objects.filter(status='Approved').aggregate(t=Sum('amount'))['t'] or 0
    return render(request, 'Admin/admin_dashboard.html', {
        'total_farmers': Farmer.objects.count(),
        'total_companies': Company.objects.count(),
        'total_suppliers': Supplier.objects.count(),
        'total_requests': FertilizerRequest.objects.count(),
        'total_approved_requests': FertilizerRequest.objects.filter(status='Approved').count(),
        'total_waste': FarmWaste.objects.count(),
        'total_approved_waste': FarmWaste.objects.filter(status='Approved').count(),
        'total_purchases': WastePurchase.objects.count(),
        'total_hires': HireRequest.objects.count(),
        'pending_payouts': pending_payouts,
        'approved_payout_amount': approved_payout_amount,
    })


@login_required('admin')
def admin_candidates(request):
    """Central candidate management panel: view, filter, add, edit, delete farmers, suppliers, companies."""
    tab = request.GET.get('tab', 'farmers')
    q = request.GET.get('q', '').strip()

    farmers = Farmer.objects.order_by('-id')
    suppliers = Supplier.objects.order_by('-id')
    companies = Company.objects.order_by('-id')

    if q:
        farmers = farmers.filter(
            Q(name__icontains=q) | Q(email__icontains=q) | Q(phone__icontains=q) | Q(address__icontains=q)
        )
        suppliers = suppliers.filter(
            Q(name__icontains=q) | Q(email__icontains=q) | Q(supplier_id__icontains=q) |
            Q(phone__icontains=q) | Q(location__icontains=q) | Q(vehicle_type__icontains=q)
        )
        companies = companies.filter(
            Q(company_name__icontains=q) | Q(email__icontains=q) | Q(phone__icontains=q) | Q(address__icontains=q)
        )

    return render(request, 'Admin/manage_candidates.html', {
        'farmers': farmers,
        'suppliers': suppliers,
        'companies': companies,
        'farmers_count': Farmer.objects.count(),
        'suppliers_count': Supplier.objects.count(),
        'companies_count': Company.objects.count(),
        'active_tab': tab,
        'search_query': q,
    })


@login_required('admin')
@require_POST
def admin_add_farmer(request):
    p = request.POST
    name = p.get('name', '').strip()
    email = p.get('email', '').strip().lower()
    phone = p.get('phone', '').strip()
    password = p.get('password', '')
    address = p.get('address', '').strip()
    land_size = p.get('land_size', '').strip() or None
    crop_type = p.get('crop_type', '').strip() or None
    contract_status = p.get('contract_status', 'Pending')

    if not all([name, email, phone, password, address]):
        messages.error(request, 'Please fill in all required farmer fields.')
        return redirect('/admin/candidates?tab=farmers')
    if Farmer.objects.filter(email__iexact=email).exists():
        messages.error(request, 'A farmer with this email is already registered.')
        return redirect('/admin/candidates?tab=farmers')

    parsed_land = None
    if land_size:
        try:
            parsed_land = Decimal(land_size)
        except (ValueError, ArithmeticError):
            pass

    Farmer.objects.create(
        name=name, email=email, phone=phone, address=address,
        land_size=parsed_land, crop_type=crop_type,
        contract_status=contract_status, password=make_password(password),
        points=0
    )
    messages.success(request, f'Farmer "{name}" created successfully!')
    return redirect('/admin/candidates?tab=farmers')


@login_required('admin')
@require_POST
def admin_edit_farmer(request, farmer_id):
    farmer = Farmer.objects.filter(id=farmer_id).first()
    if not farmer:
        messages.error(request, 'Farmer not found.')
        return redirect('/admin/candidates?tab=farmers')

    p = request.POST
    farmer.name = p.get('name', '').strip() or farmer.name
    new_email = p.get('email', '').strip().lower()
    if new_email and new_email != farmer.email:
        if Farmer.objects.filter(email__iexact=new_email).exclude(id=farmer_id).exists():
            messages.error(request, 'Another farmer already uses this email.')
            return redirect('/admin/candidates?tab=farmers')
        farmer.email = new_email

    farmer.phone = p.get('phone', '').strip() or farmer.phone
    farmer.address = p.get('address', '').strip() or farmer.address
    farmer.crop_type = p.get('crop_type', '').strip() or farmer.crop_type
    farmer.contract_status = p.get('contract_status', farmer.contract_status)

    land_size = p.get('land_size', '').strip()
    if land_size:
        try:
            farmer.land_size = Decimal(land_size)
        except (ValueError, ArithmeticError):
            pass

    points = p.get('points', '').strip()
    if points:
        try:
            farmer.points = int(points)
        except ValueError:
            pass

    new_pw = p.get('password', '').strip()
    if new_pw:
        farmer.password = make_password(new_pw)

    farmer.save()
    messages.success(request, f'Farmer "{farmer.name}" updated successfully!')
    return redirect('/admin/candidates?tab=farmers')


@login_required('admin')
@require_POST
def admin_delete_farmer(request, farmer_id):
    farmer = Farmer.objects.filter(id=farmer_id).first()
    if farmer:
        name = farmer.name
        farmer.delete()
        messages.success(request, f'Farmer "{name}" deleted successfully.')
    else:
        messages.error(request, 'Farmer not found.')
    return redirect('/admin/candidates?tab=farmers')


@login_required('admin')
@require_POST
def admin_add_company(request):
    p = request.POST
    name = p.get('company_name', '').strip()
    email = p.get('email', '').strip().lower()
    phone = p.get('phone', '').strip()
    password = p.get('password', '')
    address = p.get('address', '').strip()

    if not all([name, email, phone, password, address]):
        messages.error(request, 'Please fill in all required company fields.')
        return redirect('/admin/candidates?tab=companies')
    if Company.objects.filter(email__iexact=email).exists():
        messages.error(request, 'A company with this email is already registered.')
        return redirect('/admin/candidates?tab=companies')

    Company.objects.create(
        company_name=name, email=email, phone=phone, address=address,
        password=make_password(password)
    )
    messages.success(request, f'Company "{name}" registered successfully!')
    return redirect('/admin/candidates?tab=companies')


@login_required('admin')
@require_POST
def admin_edit_company(request, company_id):
    company = Company.objects.filter(id=company_id).first()
    if not company:
        messages.error(request, 'Company not found.')
        return redirect('/admin/candidates?tab=companies')

    p = request.POST
    company.company_name = p.get('company_name', '').strip() or company.company_name
    new_email = p.get('email', '').strip().lower()
    if new_email and new_email != company.email:
        if Company.objects.filter(email__iexact=new_email).exclude(id=company_id).exists():
            messages.error(request, 'Another company already uses this email.')
            return redirect('/admin/candidates?tab=companies')
        company.email = new_email

    company.phone = p.get('phone', '').strip() or company.phone
    company.address = p.get('address', '').strip() or company.address

    new_pw = p.get('password', '').strip()
    if new_pw:
        company.password = make_password(new_pw)

    company.save()
    messages.success(request, f'Company "{company.company_name}" updated successfully!')
    return redirect('/admin/candidates?tab=companies')


@login_required('admin')
@require_POST
def admin_delete_company(request, company_id):
    company = Company.objects.filter(id=company_id).first()
    if company:
        name = company.company_name
        company.delete()
        messages.success(request, f'Company "{name}" deleted successfully.')
    else:
        messages.error(request, 'Company not found.')
    return redirect('/admin/candidates?tab=companies')


@login_required('admin')
@require_POST
def admin_add_supplier(request):
    p = request.POST
    name = p.get('name', '').strip()
    email = p.get('email', '').strip().lower()
    supplier_id = p.get('supplier_id', '').strip()
    phone = p.get('phone', '').strip()
    vehicle_type = p.get('vehicle_type', '').strip()
    vehicle_number = p.get('vehicle_number', '').strip()
    location = p.get('location', '').strip()
    licence_number = p.get('licence_number', '').strip()
    password = p.get('password', '')
    status = p.get('status', 'Available')

    if not all([name, email, supplier_id, phone, vehicle_type, location, licence_number, password]):
        messages.error(request, 'Please fill in all required supplier fields.')
        return redirect('/admin/candidates?tab=suppliers')
    if Supplier.objects.filter(email__iexact=email).exists():
        messages.error(request, 'A supplier with this email already exists.')
        return redirect('/admin/candidates?tab=suppliers')
    if Supplier.objects.filter(supplier_id=supplier_id).exists():
        messages.error(request, 'This supplier ID already exists.')
        return redirect('/admin/candidates?tab=suppliers')

    try:
        capacity = int(p.get('vehicle_capacity', '0'))
        price = Decimal(p.get('price_per_km', '0'))
    except (ValueError, ArithmeticError):
        messages.error(request, 'Vehicle capacity and price per km must be valid numbers.')
        return redirect('/admin/candidates?tab=suppliers')

    licence_image = request.FILES.get('licence_image')
    licence_image_path = None
    if licence_image:
        if allowed_file(licence_image.name):
            ext = licence_image.name.rsplit('.', 1)[1].lower()
            filename = f'licences/{uuid.uuid4().hex}.{ext}'
            licence_image_path = default_storage.save(filename, licence_image)

    Supplier.objects.create(
        name=name, email=email, supplier_id=supplier_id, phone=phone,
        vehicle_type=vehicle_type, vehicle_number=vehicle_number,
        vehicle_capacity=capacity, location=location, licence_number=licence_number,
        licence_image=licence_image_path, price_per_km=price, status=status,
        password=make_password(password)
    )
    messages.success(request, f'Supplier "{name}" added successfully!')
    return redirect('/admin/candidates?tab=suppliers')


@login_required('admin')
@require_POST
def admin_edit_supplier(request, supplier_id):
    supplier = Supplier.objects.filter(id=supplier_id).first()
    if not supplier:
        messages.error(request, 'Supplier not found.')
        return redirect('/admin/candidates?tab=suppliers')

    p = request.POST
    supplier.name = p.get('name', '').strip() or supplier.name
    new_email = p.get('email', '').strip().lower()
    if new_email and new_email != supplier.email:
        if Supplier.objects.filter(email__iexact=new_email).exclude(id=supplier_id).exists():
            messages.error(request, 'Another supplier already uses this email.')
            return redirect('/admin/candidates?tab=suppliers')
        supplier.email = new_email

    supplier.phone = p.get('phone', '').strip() or supplier.phone
    supplier.vehicle_type = p.get('vehicle_type', '').strip() or supplier.vehicle_type
    supplier.vehicle_number = p.get('vehicle_number', '').strip() or supplier.vehicle_number
    supplier.location = p.get('location', '').strip() or supplier.location
    supplier.licence_number = p.get('licence_number', '').strip() or supplier.licence_number
    supplier.status = p.get('status', supplier.status)

    capacity = p.get('vehicle_capacity', '').strip()
    if capacity:
        try:
            supplier.vehicle_capacity = int(capacity)
        except ValueError:
            pass

    price = p.get('price_per_km', '').strip()
    if price:
        try:
            supplier.price_per_km = Decimal(price)
        except (ValueError, ArithmeticError):
            pass

    new_licence = request.FILES.get('licence_image')
    if new_licence and allowed_file(new_licence.name):
        ext = new_licence.name.rsplit('.', 1)[1].lower()
        filename = f'licences/{uuid.uuid4().hex}.{ext}'
        supplier.licence_image = default_storage.save(filename, new_licence)

    new_pw = p.get('password', '').strip()
    if new_pw:
        supplier.password = make_password(new_pw)

    supplier.save()
    messages.success(request, f'Supplier "{supplier.name}" updated successfully!')
    return redirect('/admin/candidates?tab=suppliers')


@login_required('admin')
@require_POST
def admin_delete_supplier(request, supplier_id):
    supplier = Supplier.objects.filter(id=supplier_id).first()
    if supplier:
        name = supplier.name
        supplier.delete()
        messages.success(request, f'Supplier "{name}" deleted successfully.')
    else:
        messages.error(request, 'Supplier not found.')
    return redirect('/admin/candidates?tab=suppliers')


@login_required('admin')
@require_POST
def admin_toggle_supplier_status(request, supplier_id):
    supplier = Supplier.objects.filter(id=supplier_id).first()
    if supplier:
        supplier.status = 'Unavailable' if supplier.status == 'Available' else 'Available'
        supplier.save()
        messages.success(request, f'Supplier "{supplier.name}" status changed to {supplier.status}.')
    return redirect('/admin/candidates?tab=suppliers')


@login_required('admin')
@require_POST
def admin_delete_waste(request, waste_id):
    waste = FarmWaste.objects.filter(id=waste_id).first()
    if waste:
        waste.delete()
        messages.success(request, 'Waste listing deleted.')
    return redirect('manage_waste')


@login_required('admin')
@require_POST
def admin_delete_request(request, request_id):
    req = FertilizerRequest.objects.filter(id=request_id).first()
    if req:
        req.delete()
        messages.success(request, 'Fertilizer request deleted.')
    return redirect('manage_requests')


@login_required('admin')
def manage_waste(request):
    wastes = (FarmWaste.objects.annotate(farmer_name=F('farmer__name'), p=pending_first())
              .order_by('p', '-id'))
    return render(request, 'Admin/manage_waste.html', {'wastes': wastes})


@login_required('admin')
def manage_requests(request):
    requests_data = (FertilizerRequest.objects
                     .annotate(farmer_name=F('farmer__name'),
                               fertilizer_name=F('company_fertilizer__name'),
                               company_name=F('company_fertilizer__company__company_name'),
                               p=pending_first())
                     .order_by('p', '-id'))
    return render(request, 'Admin/manage_requests.html', {'requests': requests_data})


@login_required('admin')
@require_POST
def update_request(request):
    """Approve / reject a fertilizer request."""
    action = request.POST.get('action')
    status = 'Approved' if action == 'approve' else 'Rejected'
    try:
        FertilizerRequest.objects.filter(id=request.POST.get('request_id')).update(status=status)
        if action == 'approve':
            messages.success(request, f'Fertilizer Request {status}!')
        else:
            messages.error(request, f'Fertilizer Request {status}!')
    except Exception:
        messages.error(request, 'An error occurred while updating the request.')
    return redirect('manage_requests')


@login_required('admin')
def approve_waste(request, waste_id):
    FarmWaste.objects.filter(id=waste_id).update(status='Approved')
    messages.success(request, 'Waste listing approved!')
    return redirect('manage_waste')


@login_required('admin')
def reject_waste(request, waste_id):
    FarmWaste.objects.filter(id=waste_id).update(status='Rejected')
    messages.error(request, 'Waste listing rejected.')
    return redirect('manage_waste')


@login_required('admin')
def admin_report(request):
    revenue = WastePurchase.objects.aggregate(t=Sum('total_cost'))['t'] or 0
    return render(request, 'Admin/reports.html', {
        'total_requests': FertilizerRequest.objects.count(),
        'total_approved': FertilizerRequest.objects.filter(status='Approved').count(),
        'total_rejected': FertilizerRequest.objects.filter(status='Rejected').count(),
        'total_waste_sold': 0,
        'revenue': revenue,
    })


@login_required('admin')
def manage_pricing(request):
    if request.method == 'POST':
        action = request.POST.get('action')
        price = request.POST.get('price')
        unit = request.POST.get('unit', 'kg')
        if action == 'add':
            try:
                with transaction.atomic():
                    WastePricing.objects.create(
                        waste_type=request.POST.get('waste_type'),
                        price=Decimal(price),
                        unit=unit,
                    )
                messages.success(request, 'New waste type pricing added!')
            except Exception:
                messages.error(request, 'Waste type already exists or an error occurred.')
        elif action == 'update':
            try:
                WastePricing.objects.filter(id=request.POST.get('id')).update(
                    price=Decimal(price),
                    unit=unit,
                )
                messages.success(request, 'Pricing updated successfully!')
            except Exception:
                messages.error(request, 'Error updating price.')
    pricing_data = WastePricing.objects.order_by('-id')
    return render(request, 'Admin/manage_pricing.html', {'pricing_data': pricing_data})


@login_required('admin')
def admin_payout_requests(request):
    filter_status = request.GET.get('status', 'all')
    payouts = (CompanyPayoutRequest.objects.select_related('company')
               .annotate(p=Case(When(status='Pending', then=Value(0)), default=Value(1), output_field=IntegerField()))
               .order_by('p', '-created_at'))
    if filter_status in ['Pending', 'Approved', 'Rejected']:
        payouts = payouts.filter(status=filter_status)

    stats = {
        'total_requests': CompanyPayoutRequest.objects.count(),
        'pending_requests': CompanyPayoutRequest.objects.filter(status='Pending').count(),
        'approved_amount': CompanyPayoutRequest.objects.filter(status='Approved').aggregate(t=Sum('amount'))['t'] or 0,
        'total_points_redeemed': CompanyPayoutRequest.objects.filter(status='Approved').aggregate(tp=Sum('points'))['tp'] or 0,
    }
    return render(request, 'Admin/payout_requests.html', {
        'payouts': payouts,
        'stats': stats,
        'current_filter': filter_status,
    })


@login_required('admin')
@require_POST
def admin_update_payout(request, payout_id):
    action = request.POST.get('action')  # 'approve' or 'reject'
    admin_notes = request.POST.get('admin_notes', '').strip()
    try:
        with transaction.atomic():
            payout = CompanyPayoutRequest.objects.select_for_update().select_related('company').get(id=payout_id)
            if payout.status != 'Pending':
                messages.warning(request, f'This payout request is already {payout.status}.')
                return redirect('admin_payout_requests')

            if action == 'approve':
                payout.status = 'Approved'
                payout.admin_notes = admin_notes
                payout.processed_at = timezone.now()
                payout.save(update_fields=['status', 'admin_notes', 'processed_at'])
                messages.success(request, f'Payout #{payout.id} of ₹{payout.amount:,.2f} for {payout.company.company_name} approved!')
            elif action == 'reject':
                payout.status = 'Rejected'
                payout.admin_notes = admin_notes
                payout.processed_at = timezone.now()
                payout.save(update_fields=['status', 'admin_notes', 'processed_at'])
                # Refund points back to company
                company = payout.company
                company.points += payout.points
                company.save(update_fields=['points'])
                messages.info(request, f'Payout #{payout.id} rejected. {payout.points:,} PlayPoints refunded to {company.company_name}.')
    except CompanyPayoutRequest.DoesNotExist:
        messages.error(request, 'Payout request not found.')
    except Exception as e:
        messages.error(request, f'Error updating payout: {e}')

    return redirect('admin_payout_requests')


# ==================================================
# COMPANY MODULE
# ==================================================

@login_required('company')
def company_dashboard(request):
    company_id = request.session['user_id']
    company = Company.objects.get(id=company_id)
    mine = WastePurchase.objects.filter(company_id=company_id)
    stats = mine.aggregate(qty=Sum('quantity'), spent=Sum('total_cost'))
    package_orders = (FertilizerOrder.objects.filter(company=company)
                      .select_related('farmer', 'fertilizer').order_by('-date')[:5])
    recent_payouts = (CompanyPayoutRequest.objects.filter(company=company)
                      .order_by('-created_at')[:5])
    total_packages_sold = FertilizerOrder.objects.filter(company=company).count()
    total_fertilizers_listed = CompanyFertilizer.objects.filter(company=company).count()

    return render(request, 'Company/company_dashboard.html', {
        'company': company,
        'company_points': company.points,
        'points_in_inr': round(company.points / 10, 2),
        'available_waste': FarmWaste.objects.filter(status='Approved', quantity__gt=0).count(),
        'purchased_qty': stats['qty'] or 0,
        'total_spent': stats['spent'] or 0,
        'pending_orders': mine.count(),
        'total_packages_sold': total_packages_sold,
        'total_fertilizers_listed': total_fertilizers_listed,
        'recent_waste': (FarmWaste.objects.filter(status__in=['Approved', 'Sold'])
                         .annotate(farmer_name=F('farmer__name')).order_by('-id')[:5]),
        'purchase_history': (mine.annotate(waste_type=F('waste__waste_type'))
                             .order_by('-id')[:5]),
        'package_orders': package_orders,
        'recent_payouts': recent_payouts,
        **supplier_context('company', company_id),
    })


@login_required('company')
def purchase_waste(request):
    wastes = (FarmWaste.objects.filter(status='Approved', quantity__gt=0)
              .annotate(farmer_name=F('farmer__name')).order_by('-id'))
    return render(request, 'Company/purchase_waste.html', {'wastes': wastes})


@login_required('company')
@require_POST
def purchase_action(request):
    try:
        buy_qty = int(request.POST.get('purchase_quantity', '0'))
        waste_id = int(request.POST.get('waste_id', '0'))
    except ValueError:
        return redirect('purchase_waste')

    try:
        with transaction.atomic():
            waste = FarmWaste.objects.filter(id=waste_id).first()
            if waste and 0 < buy_qty <= waste.quantity:
                total_cost = buy_qty * waste.price
                points = int(total_cost * 10)
                waste.quantity -= buy_qty
                waste.status = 'Sold' if waste.quantity == 0 else 'Approved'
                waste.save(update_fields=['quantity', 'status'])
                Farmer.objects.filter(id=waste.farmer_id).update(points=F('points') + points)
                WastePurchase.objects.create(
                    waste=waste,
                    company_id=request.session['user_id'],
                    quantity=buy_qty,
                    total_cost=total_cost,
                    points_awarded=points,
                    status='Completed'
                )
                messages.success(request, f'Waste deal completed! The farmer received {points:,} ⭐ PlayPoints for this purchase.')
    except Exception:
        messages.error(request, 'Transaction failed.')
    return redirect('purchase_waste')


@login_required('company')
def view_waste(request):
    wastes = FarmWaste.objects.annotate(farmer_name=F('farmer__name')).order_by('-id')
    return render(request, 'Company/view_waste.html', {'wastes': wastes})


@login_required('company')
def purchase_history(request):
    history = (WastePurchase.objects.filter(company_id=request.session['user_id'])
               .annotate(waste_type=F('waste__waste_type'), farmer_name=F('waste__farmer__name'))
               .order_by('-id'))
    return render(request, 'Company/purchase_history.html', {'history': history})


@login_required('company')
def manage_fertilizers(request):
    company_id = request.session['user_id']
    company = Company.objects.get(id=company_id)
    if request.method == 'POST':
        action = request.POST.get('action', 'create')
        if action == 'delete':
            fert_id = request.POST.get('fertilizer_id')
            CompanyFertilizer.objects.filter(id=fert_id, company_id=company_id).delete()
            messages.success(request, 'Fertilizer package removed successfully.')
            return redirect('manage_fertilizers')

        try:
            name = request.POST.get('name', '').strip()
            description = request.POST.get('description', '').strip()
            price = Decimal(request.POST.get('price', '0'))
            package_weight = request.POST.get('package_weight', '25 kg').strip()
            quantity = int(request.POST.get('quantity', '1'))
            points_input = request.POST.get('points_price', '').strip()
            points_price = int(points_input) if points_input else int(price * 10)

            image = request.FILES.get('image')
            if image and not allowed_file(image.name):
                image = None

            CompanyFertilizer.objects.create(
                company=company,
                name=name,
                description=description,
                price=price,
                points_price=points_price,
                package_weight=package_weight,
                quantity=quantity,
                image=image,
            )
            messages.success(request, f'Organic Fertilizer Package "{name}" listed successfully with price {points_price:,} PlayPoints!')
        except Exception as e:
            messages.error(request, f'Error adding fertilizer package: {e}')
        return redirect('manage_fertilizers')

    fertilizers = CompanyFertilizer.objects.filter(company_id=company_id).order_by('-created_at')
    orders = FertilizerOrder.objects.filter(company=company).select_related('farmer', 'fertilizer').order_by('-date')
    return render(request, 'Company/manage_fertilizers.html', {
        'fertilizers': fertilizers,
        'orders': orders,
        'company': company,
    })


@login_required('company')
def company_payout_requests(request):
    company = Company.objects.get(id=request.session['user_id'])
    if request.method == 'POST':
        try:
            points_to_redeem = int(request.POST.get('points', '0'))
            payment_method = request.POST.get('payment_method', 'Bank Transfer').strip()
            account_details = request.POST.get('account_details', '').strip()

            if points_to_redeem <= 0:
                messages.error(request, 'Please enter a valid amount of PlayPoints to redeem.')
                return redirect('company_payout_requests')

            if points_to_redeem > company.points:
                messages.error(request, f'Insufficient points! You only have {company.points:,} PlayPoints available.')
                return redirect('company_payout_requests')

            if not account_details:
                messages.error(request, 'Please provide your bank or payment details for the payout.')
                return redirect('company_payout_requests')

            amount = Decimal(points_to_redeem) / Decimal(10)  # 10 points = ₹1

            with transaction.atomic():
                company.points -= points_to_redeem
                company.save(update_fields=['points'])

                CompanyPayoutRequest.objects.create(
                    company=company,
                    points=points_to_redeem,
                    amount=amount,
                    payment_method=payment_method,
                    account_details=account_details,
                    status='Pending',
                )
            messages.success(request, f'Payout request of ₹{amount:,.2f} for {points_to_redeem:,} PlayPoints submitted to Admin!')
            return redirect('company_payout_requests')
        except ValueError:
            messages.error(request, 'Invalid input provided.')
            return redirect('company_payout_requests')

    payouts = CompanyPayoutRequest.objects.filter(company=company).order_by('-created_at')
    return render(request, 'Company/payout_requests.html', {
        'company': company,
        'payouts': payouts,
        'points_in_inr': round(company.points / 10, 2),
    })


# ==================================================
# FARMER MODULE
# ==================================================

@login_required('farmer')
def farmer_dashboard(request):
    farmer = Farmer.objects.get(id=request.session['user_id'])
    completed_deals = (WastePurchase.objects.filter(waste__farmer=farmer, status='Completed')
                       .select_related('waste', 'company').order_by('-date')[:5])
    recent_package_orders = (FertilizerOrder.objects.filter(farmer=farmer)
                             .select_related('fertilizer', 'company').order_by('-date')[:5])
    featured_packages = (CompanyFertilizer.objects.filter(quantity__gt=0)
                         .select_related('company').order_by('-created_at')[:4])

    return render(request, 'Farmer/farmer_dashboard.html', {
        'farmer': farmer,
        'points_value_inr': round(farmer.points / 10, 2),
        'recent_waste': FarmWaste.objects.filter(farmer=farmer).order_by('-id')[:5],
        'recent_requests': FertilizerRequest.objects.filter(farmer=farmer).order_by('-id')[:5],
        'completed_deals': completed_deals,
        'recent_package_orders': recent_package_orders,
        'featured_packages': featured_packages,
        **supplier_context('farmer', farmer.id),
    })


@login_required('farmer')
def farmer_packages(request):
    farmer = Farmer.objects.get(id=request.session['user_id'])
    packages = (CompanyFertilizer.objects.filter(quantity__gt=0)
                .select_related('company').order_by('-created_at'))
    my_orders = (FertilizerOrder.objects.filter(farmer=farmer)
                 .select_related('fertilizer', 'company').order_by('-date'))
    return render(request, 'Farmer/packages.html', {
        'farmer': farmer,
        'packages': packages,
        'my_orders': my_orders,
        'points_value_inr': round(farmer.points / 10, 2),
    })


@login_required('farmer')
@require_POST
def farmer_buy_package(request):
    farmer = Farmer.objects.get(id=request.session['user_id'])
    try:
        package_id = int(request.POST.get('package_id', '0'))
        buy_qty = int(request.POST.get('quantity', '1'))
        delivery_address = request.POST.get('delivery_address', '').strip() or farmer.address or ''
        notes = request.POST.get('notes', '').strip()
    except ValueError:
        messages.error(request, 'Invalid package or quantity specified.')
        return redirect('farmer_packages')

    if buy_qty <= 0:
        messages.error(request, 'Quantity must be at least 1.')
        return redirect('farmer_packages')

    try:
        with transaction.atomic():
            pkg = CompanyFertilizer.objects.select_for_update().get(id=package_id)
            if pkg.quantity < buy_qty:
                messages.error(request, f'Only {pkg.quantity} units are in stock for "{pkg.name}".')
                return redirect('farmer_packages')

            cost_per_unit = pkg.effective_points_price
            total_points = cost_per_unit * buy_qty

            f_locked = Farmer.objects.select_for_update().get(id=farmer.id)
            if f_locked.points < total_points:
                diff = total_points - f_locked.points
                messages.error(request, f'Insufficient PlayPoints! You need {total_points:,} points but have {f_locked.points:,} points ({diff:,} more needed). Complete more waste deals to earn PlayPoints!')
                return redirect('farmer_packages')

            f_locked.points -= total_points
            f_locked.save(update_fields=['points'])

            pkg.quantity -= buy_qty
            pkg.save(update_fields=['quantity'])

            comp = Company.objects.select_for_update().get(id=pkg.company_id)
            comp.points += total_points
            comp.save(update_fields=['points'])

            FertilizerOrder.objects.create(
                farmer=f_locked,
                fertilizer=pkg,
                company=comp,
                quantity=buy_qty,
                points_spent=total_points,
                delivery_address=delivery_address,
                notes=notes,
                status='Completed'
            )
            messages.success(request, f'🎉 You purchased {buy_qty}x "{pkg.name}" for {total_points:,} PlayPoints! The company has received your order.')
    except CompanyFertilizer.DoesNotExist:
        messages.error(request, 'Fertilizer package not found.')
    except Exception as e:
        messages.error(request, f'Order failed: {e}')

    return redirect('farmer_packages')


@login_required('farmer')
def farmer_request(request):
    farmer = Farmer.objects.get(id=request.session['user_id'])

    if request.method == 'POST':
        fert_id = request.POST.get('company_fertilizer_id')
        if not (fert_id and fert_id != '0' and
                CompanyFertilizer.objects.filter(id=fert_id).exists()):
            fert_id = None
        try:
            FertilizerRequest.objects.create(
                farmer=farmer,
                crop_type=request.POST.get('crop_type'),
                quantity=int(request.POST.get('quantity')),
                harvest_date=request.POST.get('harvest_date'),
                status='Pending',
                company_fertilizer_id=fert_id,
            )
            messages.success(request, 'Fertilizer request submitted!')
        except Exception:
            messages.error(request, 'Could not submit the request. Please check the form.')

    available = (CompanyFertilizer.objects.filter(quantity__gt=0)
                 .annotate(company_name=F('company__company_name')))
    requests_data = (FertilizerRequest.objects.filter(farmer=farmer)
                     .annotate(fertilizer_name=F('company_fertilizer__name'),
                               company_name=F('company_fertilizer__company__company_name'))
                     .order_by('-id'))
    return render(request, 'Farmer/request_fertilizer.html', {
        'requests': requests_data, 'farmer': farmer, 'available_fertilizers': available,
    })


@login_required('farmer')
def add_waste(request):
    farmer_id = request.session['user_id']

    if request.method == 'POST':
        waste_type = request.POST.get('waste_type', '')
        image = request.FILES.get('image')
        if image and not allowed_file(image.name):
            image = None
        pricing = WastePricing.objects.filter(waste_type=waste_type).first()
        try:
            FarmWaste.objects.create(
                farmer_id=farmer_id,
                waste_type=waste_type,
                quantity=int(request.POST.get('quantity')),
                price=pricing.price if pricing else 0,
                description=request.POST.get('description', ''),
                image=image,
                status='Pending',
            )
            messages.success(request, 'Waste listing submitted successfully!')
        except Exception:
            messages.error(request, 'Could not submit the listing. Please check the form.')

    return render(request, 'Farmer/add_waste.html', {
        'wastes': FarmWaste.objects.filter(farmer_id=farmer_id).order_by('-id'),
        'waste_types': WastePricing.objects.all(),
    })


@login_required('farmer')
def farmer_review(request):
    if request.method == 'POST':
        try:
            FarmerReview.objects.create(farmer_id=request.session['user_id'],
                                        rating=int(request.POST.get('rating')),
                                        review_text=request.POST.get('review_text', ''))
            messages.success(request, 'Thank you! Your review has been submitted.')
        except Exception as e:
            messages.error(request, 'Failed to submit review.')
            print(f'Review error: {e}')
        return redirect('farmer_review')
    return render(request, 'Farmer/review.html')


# ==================================================
# SUPPLIER / TRANSPORT HIRING
# ==================================================

def supplier_context(role, user_id):
    """Template context for the 'Hire a Supplier' section on farmer/company dashboards."""
    if role == 'farmer':
        mine = HireRequest.objects.filter(farmer_id=user_id)
        # List all available farm waste in the system so the farmer can easily select it
        all_waste = FarmWaste.objects.exclude(status='Rejected').order_by('-id')
        options = [{'id': w.id, 'label': f'{w.waste_type} - {w.quantity} kg ({w.status})'}
                   for w in all_waste]
    else:
        mine = HireRequest.objects.filter(company_id=user_id)
        purchased = [{'id': pu.id,
                     'label': f'{pu.waste.waste_type} - {pu.quantity} kg '
                              f'(bought {pu.date:%d %b %Y})'}
                    for pu in WastePurchase.objects.filter(company_id=user_id)
                    .select_related('waste').order_by('-id')]
        if purchased:
            options = purchased
        else:
            options = [{'id': w.id, 'label': f'{w.waste_type} - {w.quantity} kg ({w.status})'}
                       for w in FarmWaste.objects.exclude(status='Rejected').order_by('-id')]
    return {
        'suppliers': Supplier.objects.order_by(
            Case(When(status='Available', then=Value(0)), default=Value(1),
                 output_field=IntegerField()), 'price_per_km'),
        'my_hires': mine.select_related('supplier', 'waste').order_by('-id')[:10],
        'hire_options': options,
        'hire_role': role,
    }


@login_required('supplier')
def supplier_dashboard(request):
    supplier = Supplier.objects.get(id=request.session['user_id'])
    hires = (supplier.hire_requests
             .select_related('farmer', 'company', 'waste', 'purchase')
             .order_by(pending_first(), '-id'))
    return render(request, 'Supplier/supplier_dashboard.html', {
        'supplier': supplier,
        'hires': hires,
        'pending_count': supplier.hire_requests.filter(status='Pending').count(),
        'accepted_count': supplier.hire_requests.filter(status='Accepted').count(),
        'completed_count': supplier.hire_requests.filter(status='Completed').count(),
    })


@login_required('supplier')
@require_POST
def supplier_toggle_status(request):
    supplier = Supplier.objects.get(id=request.session['user_id'])
    supplier.status = 'Unavailable' if supplier.status == 'Available' else 'Available'
    supplier.save(update_fields=['status'])
    messages.success(request, f'You are now marked {supplier.status}.')
    return redirect('supplier_dashboard')


@login_required('supplier')
@require_POST
def supplier_update_hire(request, hire_id):
    """Supplier accepts / declines / completes a hire request."""
    supplier = Supplier.objects.get(id=request.session['user_id'])
    hire = HireRequest.objects.filter(id=hire_id, supplier=supplier).first()
    action = request.POST.get('action')
    if hire is None:
        messages.error(request, 'Hire request not found.')
    elif action in ('accept', 'decline') and hire.status == 'Pending':
        hire.status = 'Accepted' if action == 'accept' else 'Declined'
        hire.save(update_fields=['status'])
        if action == 'accept':
            supplier.status = 'Unavailable'   # busy until the job is completed
            supplier.save(update_fields=['status'])
            messages.success(request, 'Request accepted. You are now marked Unavailable until you complete it.')
        else:
            messages.error(request, 'Request declined.')
    elif action == 'complete' and hire.status == 'Accepted':
        hire.status = 'Completed'
        hire.save(update_fields=['status'])
        supplier.status = 'Available'
        supplier.save(update_fields=['status'])
        messages.success(request, 'Job marked as completed. You are available again.')
    else:
        messages.error(request, 'This request cannot be updated.')
    return redirect('supplier_dashboard')


@require_POST
def hire_supplier(request):
    """Farmer or company hires a supplier (creates the request the supplier is notified of)."""
    role = request.session.get('role')
    if role not in ('farmer', 'company'):
        messages.error(request, 'Please login to access this page.')
        return redirect('login')
    back = 'farmer_dashboard' if role == 'farmer' else 'company_dashboard'
    user_id = request.session['user_id']

    pickup = request.POST.get('pickup_address', '').strip()
    drop = request.POST.get('drop_address', '').strip()
    notes = request.POST.get('notes', '').strip()
    if len(pickup) < 5:
        messages.error(request, 'Please enter a valid pickup address (at least 5 characters).')
        return redirect(back)
    if len(pickup) > 500 or len(drop) > 500 or len(notes) > 500:
        messages.error(request, 'Address / notes are too long (max 500 characters).')
        return redirect(back)

    try:
        supplier = Supplier.objects.get(id=request.POST.get('supplier_id'))
    except (Supplier.DoesNotExist, ValueError):
        messages.error(request, 'Selected supplier was not found.')
        return redirect(back)
    if supplier.status != 'Available':
        messages.error(request, f'{supplier.name} is currently unavailable. Please choose another supplier.')
        return redirect(back)

    # optional link to the farmer's waste listing / the company's purchase
    waste = purchase = None
    ref = request.POST.get('deal_ref', '')
    if ref:
        try:
            if role == 'farmer':
                waste = FarmWaste.objects.filter(id=ref).exclude(status='Rejected').first()
                if not waste:
                    raise FarmWaste.DoesNotExist
            else:
                purchase = WastePurchase.objects.select_related('waste').filter(
                    id=ref, company_id=user_id).first()
                if purchase:
                    waste = purchase.waste
                else:
                    waste = FarmWaste.objects.filter(id=ref).exclude(status='Rejected').first()
                    if not waste:
                        raise WastePurchase.DoesNotExist
        except (FarmWaste.DoesNotExist, WastePurchase.DoesNotExist, ValueError):
            messages.error(request, 'Selected waste / deal is invalid.')
            return redirect(back)

    requester = {'farmer_id': user_id} if role == 'farmer' else {'company_id': user_id}
    duplicate = HireRequest.objects.filter(
        supplier=supplier, status__in=['Pending', 'Accepted'], waste=waste, **requester).exists()
    if duplicate:
        messages.error(request, 'You already have an active hire request with this supplier for this waste.')
        return redirect(back)

    HireRequest.objects.create(supplier=supplier, waste=waste, purchase=purchase,
                               pickup_address=pickup, drop_address=drop, notes=notes,
                               **requester)
    messages.success(request, f'Hire request sent to {supplier.name}. They will see it on their dashboard.')
    return redirect(back)


# ==================================================
# CHATBOT
# ==================================================

@csrf_exempt
@require_POST
def chatbot(request):
    try:
        data = json.loads(request.body or '{}')
    except ValueError:
        data = {}
    user_message = (data.get('message') or '').strip()

    if not user_message:
        return JsonResponse({'reply': 'Please ask a question!'})
    if genai is None:
        return JsonResponse({'reply': 'Chatbot is unavailable: google-generativeai is not installed.'})
    if gemini_model is None:
        return JsonResponse({'reply': 'The AI is currently down because the Google Gemini API key is missing. Please add it to the .env file!'})

    try:
        reply = gemini_model.start_chat().send_message(user_message).text
    except Exception as e:
        print(f'Error calling Gemini: {e}')
        reply = 'Sorry, my AI connection is currently unavailable. Please ensure the API key is set properly and valid.'
    return JsonResponse({'reply': reply})
