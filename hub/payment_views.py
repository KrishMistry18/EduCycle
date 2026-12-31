"""
Hardened payment handlers for Stripe, Razorpay, and Cash on Delivery.

Key security invariants:
- Monetary amounts are always derived from server-side Order/OrderItem records.
- Client-supplied prices, amounts, transaction IDs, and success flags are ignored.
- Online payment providers fail closed when SDKs, API keys, or webhook secrets
  are missing (no silent mock payments).
- Webhooks verify authentic signatures over raw request bytes and record event
  IDs in `WebhookEvent` for replay and duplicate-delivery protection.
- Cash on Delivery is tracked distinctly (`payment_status='cod_pending'`,
  `Payment.status='pending'`) and is never marked as a completed online payment.
"""
from decimal import Decimal
import hashlib
import hmac
import json
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import Order, Payment, WebhookEvent
from .services import NotificationService

logger = logging.getLogger(__name__)

try:
    import stripe
    STRIPE_SDK_INSTALLED = True
except ImportError:
    stripe = None
    STRIPE_SDK_INSTALLED = False

try:
    import razorpay
    RAZORPAY_SDK_INSTALLED = True
except ImportError:
    razorpay = None
    RAZORPAY_SDK_INSTALLED = False


def _order_total_decimal(order):
    """Recompute authoritative order total from immutable OrderItem snapshots."""
    total = Decimal('0.00')
    for oi in order.orderitem_set.all():
        total += oi.get_total_price()
    if total > Decimal('0.00'):
        return total.quantize(Decimal('0.01'))
    return Decimal(order.total_amount).quantize(Decimal('0.01'))


def _to_minor_units(amount_decimal):
    return int((Decimal(amount_decimal) * Decimal('100')).quantize(Decimal('1')))


def _stripe_configured():
    return bool(
        STRIPE_SDK_INSTALLED
        and getattr(settings, 'STRIPE_SECRET_KEY', '')
        and getattr(settings, 'STRIPE_PUBLISHABLE_KEY', '')
        and getattr(settings, 'STRIPE_WEBHOOK_SECRET', '')
    )


def _razorpay_configured():
    return bool(
        RAZORPAY_SDK_INSTALLED
        and getattr(settings, 'RAZORPAY_KEY_ID', '')
        and getattr(settings, 'RAZORPAY_KEY_SECRET', '')
        and getattr(settings, 'RAZORPAY_WEBHOOK_SECRET', '')
    )


def _stripe_mode():
    key = getattr(settings, 'STRIPE_SECRET_KEY', '')
    if key.startswith('sk_test_'):
        return 'test'
    if key.startswith('sk_live_'):
        return 'live'
    return 'unconfigured'


def _razorpay_mode():
    key = getattr(settings, 'RAZORPAY_KEY_ID', '')
    if key.startswith('rzp_test_'):
        return 'test'
    if key.startswith('rzp_live_'):
        return 'live'
    return 'unconfigured'


def _get_razorpay_client():
    return razorpay.Client(
        auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET)
    )


def _notify_order_confirmed(order):
    for oi in order.orderitem_set.select_related('item', 'item__seller').all():
        NotificationService.notify_item_sold(
            seller=oi.item.seller,
            buyer=order.buyer,
            item=oi.item,
            order=order,
        )
        NotificationService.notify_item_purchased(
            buyer=order.buyer,
            seller=oi.item.seller,
            item=oi.item,
            order=order,
        )


def verify_razorpay_webhook_signature(raw_body: bytes, received_signature: str, secret: str) -> bool:
    """Verify Razorpay HMAC-SHA256 webhook signature using constant-time comparison."""
    if not raw_body or not received_signature or not secret:
        return False
    expected = hmac.new(
        key=secret.encode('utf-8'),
        msg=raw_body,
        digestmod=hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected.lower(), received_signature.strip().lower())


def _record_webhook_event(provider, event_id, event_type):
    """Return True if event is newly recorded; False if duplicate/replay."""
    if not event_id:
        return False
    try:
        with transaction.atomic():
            WebhookEvent.objects.create(
                provider=provider,
                event_id=str(event_id)[:255],
                event_type=str(event_type)[:100],
            )
        return True
    except IntegrityError:
        return False


class PaymentGateway:
    """Server-side payment provider helpers that fail closed when unconfigured."""

    @staticmethod
    def create_stripe_payment_intent(order, amount):
        if not _stripe_configured():
            return None
        stripe.api_key = settings.STRIPE_SECRET_KEY
        currency = getattr(settings, 'PAYMENT_CURRENCY', 'INR').lower()
        return stripe.PaymentIntent.create(
            amount=_to_minor_units(amount),
            currency=currency,
            metadata={
                'order_id': str(order.id),
                'user_id': str(order.buyer_id),
                'seller_id': str(order.seller_id),
            },
            idempotency_key=f'educycle_order_{order.id}_pi',
        )

    @staticmethod
    def create_razorpay_order(order, amount):
        if not _razorpay_configured():
            return None
        client = _get_razorpay_client()
        currency = getattr(settings, 'PAYMENT_CURRENCY', 'INR').upper()
        return client.order.create(
            data={
                'amount': _to_minor_units(amount),
                'currency': currency,
                'receipt': f'order_{order.id}',
                'notes': {
                    'order_id': str(order.id),
                    'user_id': str(order.buyer_id),
                    'seller_id': str(order.seller_id),
                },
            }
        )


@login_required
def payment_page(request, order_id):
    """Display honest payment options bound to the authenticated buyer's order."""
    order = get_object_or_404(Order, id=order_id, buyer=request.user)
    total_amount = _order_total_decimal(order)

    stripe_enabled = _stripe_configured()
    razorpay_enabled = _razorpay_configured()

    payment_options = {
        'stripe': {
            'enabled': stripe_enabled,
            'mode': _stripe_mode(),
            'name': 'Credit/Debit Card (Stripe)',
            'icon': 'fas fa-credit-card',
            'description': (
                f'Pay via Stripe ({_stripe_mode()} mode).'
                if stripe_enabled
                else 'Card payments are currently disabled (Stripe not configured).'
            ),
        },
        'razorpay': {
            'enabled': razorpay_enabled,
            'mode': _razorpay_mode(),
            'name': 'UPI & Wallets (Razorpay)',
            'icon': 'fas fa-mobile-alt',
            'description': (
                f'Pay via Razorpay ({_razorpay_mode()} mode).'
                if razorpay_enabled
                else 'UPI/wallet payments are currently disabled (Razorpay SDK/keys not configured).'
            ),
        },
        'cod': {
            'enabled': order.status == 'pending' and order.payment_status == 'unpaid',
            'name': 'Cash on Delivery',
            'icon': 'fas fa-money-bill-wave',
            'description': 'Reserve order now and pay in person on campus pickup (remains marked unpaid until collected).',
        },
    }

    return render(
        request,
        'hub/payment.html',
        {
            'order': order,
            'total_amount': total_amount,
            'payment_options': payment_options,
            'stripe_enabled': stripe_enabled,
            'razorpay_enabled': razorpay_enabled,
            'stripe_mode': _stripe_mode(),
            'razorpay_mode': _razorpay_mode(),
            'stripe_public_key': settings.STRIPE_PUBLISHABLE_KEY if stripe_enabled else '',
            'razorpay_key_id': settings.RAZORPAY_KEY_ID if razorpay_enabled else '',
        },
    )


@login_required
@require_POST
def create_payment_intent(request, order_id):
    """Create a Stripe PaymentIntent using server-authoritative order amount."""
    if not _stripe_configured():
        return JsonResponse(
            {'success': False, 'error': 'Stripe card payments are not configured on this server.'},
            status=503,
        )

    with transaction.atomic():
        order = get_object_or_404(
            Order.objects.select_for_update(),
            id=order_id,
            buyer=request.user,
        )
        if order.status != 'pending' or order.payment_status == 'paid':
            return JsonResponse(
                {'success': False, 'error': 'This order is not eligible for payment.'},
                status=400,
            )

        total_amount = _order_total_decimal(order)
        if total_amount <= Decimal('0.00'):
            return JsonResponse(
                {'success': False, 'error': 'Order total must be greater than zero.'},
                status=400,
            )

        try:
            intent = PaymentGateway.create_stripe_payment_intent(order, total_amount)
            if not intent:
                return JsonResponse(
                    {'success': False, 'error': 'Unable to initialize payment.'},
                    status=503,
                )
            currency = getattr(settings, 'PAYMENT_CURRENCY', 'INR').upper()
            Payment.objects.get_or_create(
                stripe_payment_intent_id=intent['id'],
                defaults={
                    'order': order,
                    'amount': total_amount,
                    'currency': currency,
                    'status': 'processing',
                    'payment_method': 'stripe',
                    'provider_order_id': intent['id'],
                },
            )
            order.payment_method = 'stripe'
            order.save(update_fields=['payment_method', 'updated_at'])
            return JsonResponse({
                'success': True,
                'client_secret': intent['client_secret'],
                'amount': _to_minor_units(total_amount),
                'currency': currency,
                'mode': _stripe_mode(),
            })
        except Exception as exc:
            logger.error('Stripe PaymentIntent creation failed for order %s: %s', order.id, exc)
            return JsonResponse(
                {'success': False, 'error': 'Payment initialization failed. Please try again.'},
                status=502,
            )


@login_required
@require_POST
def create_razorpay_order(request, order_id):
    """Create a Razorpay order using server-authoritative order amount. Fails closed if unavailable."""
    if not _razorpay_configured():
        return JsonResponse(
            {'success': False, 'error': 'Razorpay payments are not configured on this server.'},
            status=503,
        )

    with transaction.atomic():
        order = get_object_or_404(
            Order.objects.select_for_update(),
            id=order_id,
            buyer=request.user,
        )
        if order.status != 'pending' or order.payment_status == 'paid':
            return JsonResponse(
                {'success': False, 'error': 'This order is not eligible for payment.'},
                status=400,
            )

        total_amount = _order_total_decimal(order)
        if total_amount <= Decimal('0.00'):
            return JsonResponse(
                {'success': False, 'error': 'Order total must be greater than zero.'},
                status=400,
            )

        try:
            razorpay_order = PaymentGateway.create_razorpay_order(order, total_amount)
            if not razorpay_order:
                return JsonResponse(
                    {'success': False, 'error': 'Unable to initialize Razorpay order.'},
                    status=503,
                )
            Payment.objects.create(
                order=order,
                amount=total_amount,
                currency=razorpay_order['currency'].upper(),
                status='processing',
                payment_method='razorpay',
                provider_order_id=razorpay_order['id'],
            )
            order.payment_method = 'razorpay'
            order.save(update_fields=['payment_method', 'updated_at'])
            return JsonResponse({
                'success': True,
                'order_id': razorpay_order['id'],
                'amount': razorpay_order['amount'],
                'currency': razorpay_order['currency'],
                'mode': _razorpay_mode(),
            })
        except Exception as exc:
            logger.error('Razorpay order creation failed for order %s: %s', order.id, exc)
            return JsonResponse(
                {'success': False, 'error': 'Payment initialization failed. Please try again.'},
                status=502,
            )


@login_required
@require_POST
def process_cod_payment(request, order_id):
    """
    Confirm a Cash on Delivery reservation.
    COD orders are explicitly marked `payment_status='cod_pending'` and
    `Payment.status='pending'` so they are never confused with paid online orders.
    """
    with transaction.atomic():
        order = get_object_or_404(
            Order.objects.select_for_update(),
            id=order_id,
            buyer=request.user,
        )
        if order.payment_status == 'paid':
            messages.info(request, 'This order has already been paid online.')
            return redirect('order_detail', order_id=order.id)
        if order.status == 'cancelled':
            messages.error(request, 'Cancelled orders cannot be confirmed for Cash on Delivery.')
            return redirect('order_detail', order_id=order.id)
        if order.payment_method == 'cod' and order.payment_status == 'cod_pending':
            messages.info(request, 'Cash on Delivery is already confirmed for this order.')
            return redirect('order_detail', order_id=order.id)
        if order.status != 'pending':
            messages.error(request, 'This order cannot be converted to Cash on Delivery.')
            return redirect('order_detail', order_id=order.id)

        total_amount = _order_total_decimal(order)
        Payment.objects.create(
            order=order,
            amount=total_amount,
            currency=getattr(settings, 'PAYMENT_CURRENCY', 'INR').upper(),
            status='pending',
            payment_method='cod',
        )
        order.payment_method = 'cod'
        order.payment_status = 'cod_pending'
        order.status = 'confirmed'
        order.save(update_fields=['payment_method', 'payment_status', 'status', 'updated_at'])

    _notify_order_confirmed(order)
    messages.success(
        request,
        'Cash on Delivery order confirmed. Status remains unpaid until you pay on pickup.',
    )
    return redirect('order_detail', order_id=order.id)


@csrf_exempt
@require_POST
def stripe_webhook(request):
    """Verify and process authentic Stripe webhook events with replay protection."""
    webhook_secret = getattr(settings, 'STRIPE_WEBHOOK_SECRET', '')
    if not STRIPE_SDK_INSTALLED or not webhook_secret:
        return HttpResponse('Stripe webhook not configured', status=503)

    payload = request.body
    sig_header = request.META.get('HTTP_STRIPE_SIGNATURE', '')
    if not sig_header:
        return HttpResponse('Missing signature', status=400)

    try:
        event = stripe.Webhook.construct_event(payload, sig_header, webhook_secret)
    except ValueError:
        return HttpResponse('Invalid payload', status=400)
    except stripe.SignatureVerificationError:
        return HttpResponse('Invalid signature', status=400)

    event_id = event.get('id')
    event_type = event.get('type', '')
    if not _record_webhook_event('stripe', event_id, event_type):
        # Already processed — acknowledge idempotently
        return HttpResponse(status=200)

    if event_type == 'payment_intent.succeeded':
        ok = handle_stripe_payment_success(event['data']['object'])
        if not ok:
            return HttpResponse('Verification failed', status=400)
    elif event_type == 'payment_intent.payment_failed':
        handle_stripe_payment_failure(event['data']['object'])

    return HttpResponse(status=200)


def handle_stripe_payment_success(payment_intent):
    """Verify amount, currency, buyer, status, and update Order/Payment atomically."""
    try:
        metadata = payment_intent.get('metadata') or {}
        order_id = int(metadata['order_id'])
        user_id = int(metadata['user_id'])
        pi_id = payment_intent['id']
        paid_minor = int(payment_intent.get('amount_received') or payment_intent.get('amount') or 0)
        currency = str(payment_intent.get('currency', '')).upper()
        pi_status = payment_intent.get('status')
    except (KeyError, TypeError, ValueError) as exc:
        logger.warning('Invalid Stripe PaymentIntent payload: %s', exc)
        return False

    if pi_status != 'succeeded':
        logger.warning('Ignoring Stripe PaymentIntent %s with status=%s', pi_id, pi_status)
        return False

    expected_currency = getattr(settings, 'PAYMENT_CURRENCY', 'INR').upper()
    if currency != expected_currency:
        logger.warning('Currency mismatch for Stripe PI %s: got %s expected %s', pi_id, currency, expected_currency)
        return False

    with transaction.atomic():
        try:
            order = Order.objects.select_for_update().get(id=order_id)
        except Order.DoesNotExist:
            logger.warning('Stripe PI %s references unknown order %s', pi_id, order_id)
            return False

        if order.buyer_id != user_id:
            logger.warning('Buyer mismatch for Stripe PI %s on order %s', pi_id, order_id)
            return False

        expected_minor = _to_minor_units(_order_total_decimal(order))
        if paid_minor != expected_minor:
            logger.warning(
                'Amount mismatch for Stripe PI %s on order %s: got %s expected %s',
                pi_id, order_id, paid_minor, expected_minor,
            )
            return False

        payment, created = Payment.objects.get_or_create(
            stripe_payment_intent_id=pi_id,
            defaults={
                'order': order,
                'amount': Decimal(paid_minor) / Decimal('100'),
                'currency': currency,
                'status': 'completed',
                'payment_method': 'stripe',
                'provider_order_id': pi_id,
                'provider_payment_id': payment_intent.get('latest_charge') or pi_id,
                'stripe_charge_id': payment_intent.get('latest_charge'),
            },
        )
        if not created:
            if payment.status == 'completed':
                return True
            payment.status = 'completed'
            payment.stripe_charge_id = payment_intent.get('latest_charge') or payment.stripe_charge_id
            payment.provider_payment_id = payment_intent.get('latest_charge') or pi_id
            payment.save(update_fields=['status', 'stripe_charge_id', 'provider_payment_id', 'updated_at'])

        if order.status == 'pending':
            order.status = 'confirmed'
        order.payment_status = 'paid'
        order.payment_method = 'stripe'
        order.save(update_fields=['status', 'payment_status', 'payment_method', 'updated_at'])

    _notify_order_confirmed(order)
    return True


def handle_stripe_payment_failure(payment_intent):
    """Record failed Stripe payment without confirming the order."""
    try:
        metadata = payment_intent.get('metadata') or {}
        order_id = int(metadata['order_id'])
        pi_id = payment_intent['id']
        amount_minor = int(payment_intent.get('amount') or 0)
        currency = str(payment_intent.get('currency', 'INR')).upper()
    except (KeyError, TypeError, ValueError):
        return False

    with transaction.atomic():
        try:
            order = Order.objects.select_for_update().get(id=order_id)
        except Order.DoesNotExist:
            return False

        payment, created = Payment.objects.get_or_create(
            stripe_payment_intent_id=pi_id,
            defaults={
                'order': order,
                'amount': Decimal(amount_minor) / Decimal('100'),
                'currency': currency,
                'status': 'failed',
                'payment_method': 'stripe',
                'provider_order_id': pi_id,
            },
        )
        if not created and payment.status != 'completed':
            payment.status = 'failed'
            payment.save(update_fields=['status', 'updated_at'])

        if order.payment_status != 'paid':
            order.payment_status = 'failed'
            order.save(update_fields=['payment_status', 'updated_at'])

    return True


@csrf_exempt
@require_POST
def razorpay_webhook(request):
    """Verify HMAC-SHA256 Razorpay webhook signature and process idempotently."""
    webhook_secret = getattr(settings, 'RAZORPAY_WEBHOOK_SECRET', '')
    if not webhook_secret:
        return HttpResponse('Razorpay webhook not configured', status=503)

    sig_header = request.META.get('HTTP_X_RAZORPAY_SIGNATURE', '')
    if not verify_razorpay_webhook_signature(request.body, sig_header, webhook_secret):
        return HttpResponse('Invalid signature', status=400)

    try:
        data = json.loads(request.body.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return HttpResponse('Invalid JSON payload', status=400)

    event_type = data.get('event', '')
    event_id = (
        request.META.get('HTTP_X_RAZORPAY_EVENT_ID')
        or hashlib.sha256(request.body).hexdigest()
    )
    if not _record_webhook_event('razorpay', event_id, event_type):
        return HttpResponse(status=200)

    if event_type == 'payment.captured':
        entity = ((data.get('payload') or {}).get('payment') or {}).get('entity') or {}
        if not handle_razorpay_payment_success(entity):
            return HttpResponse('Verification failed', status=400)
    elif event_type == 'payment.failed':
        entity = ((data.get('payload') or {}).get('payment') or {}).get('entity') or {}
        handle_razorpay_payment_failure(entity)

    return HttpResponse(status=200)


def handle_razorpay_payment_success(payment_data):
    """Verify Razorpay payment entity matches our internal Order and provider order ID."""
    try:
        notes = payment_data.get('notes') or {}
        order_id = int(notes['order_id'])
        rzp_payment_id = payment_data['id']
        rzp_order_id = payment_data.get('order_id') or ''
        paid_minor = int(payment_data['amount'])
        currency = str(payment_data.get('currency', '')).upper()
        pay_status = payment_data.get('status')
    except (KeyError, TypeError, ValueError) as exc:
        logger.warning('Invalid Razorpay payload: %s', exc)
        return False

    if pay_status != 'captured':
        logger.warning('Ignoring Razorpay payment %s with status=%s', rzp_payment_id, pay_status)
        return False

    expected_currency = getattr(settings, 'PAYMENT_CURRENCY', 'INR').upper()
    if currency != expected_currency:
        logger.warning('Razorpay currency mismatch: got %s expected %s', currency, expected_currency)
        return False

    with transaction.atomic():
        try:
            order = Order.objects.select_for_update().get(id=order_id)
        except Order.DoesNotExist:
            return False

        # Ensure the provider order ID belongs to this internal order
        existing_order_payment = Payment.objects.filter(
            order=order,
            payment_method='razorpay',
            provider_order_id=rzp_order_id,
        ).first()
        if not rzp_order_id or not existing_order_payment:
            logger.warning(
                'Razorpay order_id mismatch for order %s: got %s', order_id, rzp_order_id
            )
            return False

        expected_minor = _to_minor_units(_order_total_decimal(order))
        if paid_minor != expected_minor:
            logger.warning(
                'Razorpay amount mismatch for order %s: got %s expected %s',
                order_id, paid_minor, expected_minor,
            )
            return False

        if existing_order_payment.status == 'completed':
            return True

        existing_order_payment.status = 'completed'
        existing_order_payment.provider_payment_id = rzp_payment_id
        existing_order_payment.save(update_fields=['status', 'provider_payment_id', 'updated_at'])

        if order.status == 'pending':
            order.status = 'confirmed'
        order.payment_status = 'paid'
        order.payment_method = 'razorpay'
        order.save(update_fields=['status', 'payment_status', 'payment_method', 'updated_at'])

    _notify_order_confirmed(order)
    return True


def handle_razorpay_payment_failure(payment_data):
    """Record failed Razorpay payment without confirming the order."""
    try:
        notes = payment_data.get('notes') or {}
        order_id = int(notes['order_id'])
        rzp_order_id = payment_data.get('order_id') or ''
        rzp_payment_id = payment_data.get('id')
    except (KeyError, TypeError, ValueError):
        return False

    with transaction.atomic():
        try:
            order = Order.objects.select_for_update().get(id=order_id)
        except Order.DoesNotExist:
            return False

        payment = Payment.objects.filter(
            order=order,
            payment_method='razorpay',
            provider_order_id=rzp_order_id,
        ).first()
        if payment and payment.status != 'completed':
            payment.status = 'failed'
            if rzp_payment_id:
                payment.provider_payment_id = rzp_payment_id
            payment.save(update_fields=['status', 'provider_payment_id', 'updated_at'])

        if order.payment_status != 'paid':
            order.payment_status = 'failed'
            order.save(update_fields=['payment_status', 'updated_at'])

    return True


@login_required
def payment_history(request):
    """View authenticated user's own payment history."""
    payments = (
        Payment.objects.filter(order__buyer=request.user)
        .select_related('order')
        .order_by('-created_at')
    )
    return render(request, 'hub/payment_history.html', {'payments': payments})


@login_required
@require_POST
def refund_payment(request, payment_id):
    """Request/process refund strictly for the buyer's own completed online payment."""
    wants_json = 'application/json' in request.headers.get('Accept', '') or request.headers.get('X-Requested-With') == 'XMLHttpRequest'

    with transaction.atomic():
        payment = get_object_or_404(
            Payment.objects.select_for_update().select_related('order'),
            id=payment_id,
            order__buyer=request.user,
        )
        if payment.status != 'completed':
            msg = 'Only completed online payments can be refunded.'
            if wants_json:
                return JsonResponse({'success': False, 'error': msg}, status=400)
            messages.error(request, msg)
            return redirect('payment_history')

        if payment.payment_method == 'stripe' and payment.stripe_payment_intent_id:
            if not _stripe_configured():
                msg = 'Stripe refund service is not configured on this server.'
                if wants_json:
                    return JsonResponse({'success': False, 'error': msg}, status=503)
                messages.error(request, msg)
                return redirect('payment_history')
            try:
                stripe.api_key = settings.STRIPE_SECRET_KEY
                stripe.Refund.create(
                    payment_intent=payment.stripe_payment_intent_id,
                    idempotency_key=f'educycle_refund_{payment.id}',
                )
            except Exception as exc:
                logger.error('Stripe refund failed for payment %s: %s', payment.id, exc)
                msg = 'Refund failed at payment provider.'
                if wants_json:
                    return JsonResponse({'success': False, 'error': msg}, status=502)
                messages.error(request, msg)
                return redirect('payment_history')
        else:
            msg = 'Automated refunds are not available for this payment provider. Contact support.'
            if wants_json:
                return JsonResponse({'success': False, 'error': msg}, status=400)
            messages.info(request, msg)
            return redirect('payment_history')

        payment.status = 'refunded'
        payment.save(update_fields=['status', 'updated_at'])
        payment.order.payment_status = 'refunded'
        payment.order.save(update_fields=['payment_status', 'updated_at'])

    if wants_json:
        return JsonResponse({'success': True, 'message': 'Payment refunded successfully.'})
    messages.success(request, 'Payment refunded successfully.')
    return redirect('payment_history')
