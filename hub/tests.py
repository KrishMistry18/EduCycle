"""
Comprehensive regression test suite for EduCycle security, marketplace
integrity, payment verification, swaps, uploads, chatbot honesty,
and public recruiter demo isolation.

Note: Tests run against Django's isolated SQLite test database. Conditional
atomic UPDATE checks (`stock_quantity__gte=qty`) are exercised here; real
PostgreSQL row-level locking (`SELECT ... FOR UPDATE`) must be verified
against PostgreSQL (e.g., Docker Compose Postgres or staging Supabase).
"""
from decimal import Decimal
import hashlib
import hmac
import io
import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image
from rest_framework.test import APIClient

from .forms import ItemForm
from .marketplace_service import (
    MarketplaceError,
    add_item_to_cart,
    cancel_order,
    checkout_cart,
    create_swap_proposal,
    respond_to_swap,
    transition_order_status,
)
from .models import (
    Cart,
    CartItem,
    Item,
    Message,
    Notification,
    Order,
    OrderItem,
    Payment,
    Review,
    SwapProposal,
    WebhookEvent,
)
from .validators import validate_uploaded_image


def _make_png_bytes(size=(16, 16), color=(100, 149, 237)):
    buf = io.BytesIO()
    img = Image.new('RGB', size, color=color)
    img.save(buf, format='PNG')
    return buf.getvalue()


class BaseMarketplaceTestCase(TestCase):
    def setUp(self):
        self.seller = User.objects.create_user(
            username='seller1', email='seller1@example.edu', password='StrongPassword!123'
        )
        self.buyer = User.objects.create_user(
            username='buyer1', email='buyer1@example.edu', password='StrongPassword!123'
        )
        self.other = User.objects.create_user(
            username='other1', email='other1@example.edu', password='StrongPassword!123'
        )
        self.item = Item.objects.create(
            name='CLRS Algorithms',
            description='Hardcover textbook in great condition for CS students.',
            category='textbook',
            condition='like_new',
            price=Decimal('499.99'),
            stock_quantity=2,
            seller=self.seller,
            is_active=True,
        )
        self.swap_item = Item.objects.create(
            name='Lab Coat Swap Only',
            description='Cotton lab coat available for swap only.',
            category='equipment',
            condition='good',
            price=None,
            stock_quantity=1,
            desired_swap_item='Mini Drafter',
            seller=self.buyer,
            is_active=True,
        )


class AuthAndAuthorizationTests(BaseMarketplaceTestCase):
    def test_fix_images_endpoint_removed(self):
        resp = self.client.get('/fix-images/')
        self.assertEqual(resp.status_code, 404)

    def test_login_blocks_open_redirect(self):
        resp = self.client.post(
            reverse('user_login'),
            {'username': 'buyer1', 'password': 'StrongPassword!123', 'next': 'https://evil.example/steal'},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], reverse('home'))

    def test_cross_user_item_edit_delete_blocked_html(self):
        self.client.force_login(self.other)
        edit_resp = self.client.post(reverse('item_edit', args=[self.item.id]), {'name': 'Hacked'})
        self.assertEqual(edit_resp.status_code, 404)
        del_resp = self.client.post(reverse('item_delete', args=[self.item.id]))
        self.assertEqual(del_resp.status_code, 404)
        self.item.refresh_from_db()
        self.assertEqual(self.item.name, 'CLRS Algorithms')

    def test_cross_user_item_edit_delete_blocked_api(self):
        api = APIClient()
        api.force_authenticate(user=self.other)
        patch_resp = api.patch(f'/api/items/{self.item.id}/', {'name': 'Hacked'}, format='json')
        self.assertEqual(patch_resp.status_code, 403)
        del_resp = api.delete(f'/api/items/{self.item.id}/')
        self.assertEqual(del_resp.status_code, 403)

    def test_public_items_api_does_not_leak_seller_email(self):
        api = APIClient()
        resp = api.get(f'/api/items/{self.item.id}/')
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn('email', resp.data['seller'])
        self.assertNotIn('seller1@example.edu', json.dumps(resp.data))

    def test_api_users_isolated_to_self(self):
        api = APIClient()
        api.force_authenticate(user=self.buyer)
        list_resp = api.get('/api/users/')
        self.assertEqual(list_resp.status_code, 200)
        results = list_resp.data['results']
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['username'], 'buyer1')
        detail_resp = api.get(f'/api/users/{self.seller.id}/')
        self.assertEqual(detail_resp.status_code, 404)

    def test_api_orders_read_only_prevents_forged_order(self):
        api = APIClient()
        api.force_authenticate(user=self.buyer)
        resp = api.post(
            '/api/orders/',
            {'seller': self.seller.id, 'total_amount': '0.01', 'status': 'confirmed'},
            format='json',
        )
        self.assertEqual(resp.status_code, 405)

    def test_cross_user_order_access_blocked(self):
        add_item_to_cart(self.buyer, self.item.id, 1)
        orders, _ = checkout_cart(self.buyer, 'Library Gate')
        order = orders[0]

        self.client.force_login(self.other)
        resp = self.client.get(reverse('order_detail', args=[order.id]))
        self.assertEqual(resp.status_code, 302)

        api = APIClient()
        api.force_authenticate(user=self.other)
        self.assertEqual(api.get(f'/api/orders/{order.id}/').status_code, 404)

    def test_notification_endpoints_require_post_and_isolate_users(self):
        notif = Notification.objects.create(
            user=self.seller,
            notification_type='item_added',
            title='Private Seller Alert',
            message='Secret message',
        )
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse('mark_notification_read', args=[notif.id])).status_code, 405)
        self.assertEqual(self.client.post(reverse('mark_notification_read', args=[notif.id])).status_code, 404)
        notif.refresh_from_db()
        self.assertFalse(notif.is_read)

    def test_chatbot_history_isolated_by_session(self):
        c1 = Client()
        c1.post(reverse('chatbot'), {'message': 'How do I buy?'})
        sid = c1.session['chat_session_id']

        c2 = Client()
        resp = c2.get(reverse('get_chat_history', args=[sid]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['messages'], [])

    def test_jwt_token_obtain_and_refresh(self):
        api = APIClient()
        resp = api.post('/api/token/', {'username': 'buyer1', 'password': 'StrongPassword!123'}, format='json')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('access', resp.data)
        self.assertIn('refresh', resp.data)
        refresh_resp = api.post('/api/token/refresh/', {'refresh': resp.data['refresh']}, format='json')
        self.assertEqual(refresh_resp.status_code, 200)
        self.assertIn('access', refresh_resp.data)


class MarketplaceIntegrityTests(BaseMarketplaceTestCase):
    def test_self_purchase_rejected(self):
        with self.assertRaises(MarketplaceError):
            add_item_to_cart(self.seller, self.item.id, 1)

    def test_swap_only_and_inactive_items_rejected_from_cart(self):
        with self.assertRaises(MarketplaceError):
            add_item_to_cart(self.other, self.swap_item.id, 1)
        self.item.is_active = False
        self.item.save()
        with self.assertRaises(MarketplaceError):
            add_item_to_cart(self.buyer, self.item.id, 1)

    def test_db_check_constraint_rejects_negative_price(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Item.objects.create(
                    name='Invalid Item',
                    description='Negative price test item',
                    category='other',
                    price=Decimal('-10.00'),
                    seller=self.seller,
                )

    def test_decimal_precision_and_immutable_price_snapshot(self):
        self.item.price = Decimal('199.95')
        self.item.save()
        add_item_to_cart(self.buyer, self.item.id, 2)
        orders, replayed = checkout_cart(self.buyer, 'Hostel A', phone_number='9999999999')
        self.assertFalse(replayed)
        order = orders[0]
        self.assertEqual(order.total_amount, Decimal('399.90'))

        # Mutate live listing price after order creation
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, 0)
        self.item.price = Decimal('999.00')
        self.item.save()

        oi = order.orderitem_set.first()
        self.assertEqual(oi.price_at_time, Decimal('199.95'))
        self.assertEqual(oi.get_total_price(), Decimal('399.90'))

    def test_overselling_prevented(self):
        add_item_to_cart(self.buyer, self.item.id, 2)
        with self.assertRaises(MarketplaceError):
            add_item_to_cart(self.buyer, self.item.id, 1)

        # Simulate another buyer emptying stock before checkout completes
        orders, _ = checkout_cart(self.buyer, 'Main Library')
        self.assertEqual(len(orders), 1)
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, 0)

        with self.assertRaises(MarketplaceError):
            add_item_to_cart(self.other, self.item.id, 1)

    def test_idempotent_checkout_prevents_duplicate_orders_and_double_deduction(self):
        add_item_to_cart(self.buyer, self.item.id, 1)
        orders1, replayed1 = checkout_cart(self.buyer, 'Block C', idempotency_key='idem-abc-123')
        orders2, replayed2 = checkout_cart(self.buyer, 'Block C', idempotency_key='idem-abc-123')
        self.assertFalse(replayed1)
        self.assertTrue(replayed2)
        self.assertEqual(orders1[0].id, orders2[0].id)
        self.assertEqual(Order.objects.filter(buyer=self.buyer).count(), 1)
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, 1)

    def test_cancellation_restores_stock_exactly_once(self):
        add_item_to_cart(self.buyer, self.item.id, 2)
        orders, _ = checkout_cart(self.buyer, 'Canteen')
        order = orders[0]
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, 0)

        cancel_order(order.id, self.buyer)
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, 2)

        # Second cancel attempt must be rejected and NOT double-restore stock
        with self.assertRaises(MarketplaceError):
            cancel_order(order.id, self.buyer)
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, 2)

    def test_order_status_transitions_enforced(self):
        add_item_to_cart(self.buyer, self.item.id, 1)
        orders, _ = checkout_cart(self.buyer, 'Canteen')
        order = orders[0]

        # Buyer cannot mark shipped
        with self.assertRaises(MarketplaceError):
            transition_order_status(order.id, self.buyer, 'confirmed')

        # Seller cannot jump pending -> delivered
        with self.assertRaises(MarketplaceError):
            transition_order_status(order.id, self.seller, 'delivered')

        transition_order_status(order.id, self.seller, 'confirmed')
        transition_order_status(order.id, self.seller, 'shipped')
        transition_order_status(order.id, self.seller, 'delivered')
        order.refresh_from_db()
        self.assertEqual(order.status, 'delivered')

        # Delivered orders cannot be cancelled
        with self.assertRaises(MarketplaceError):
            cancel_order(order.id, self.buyer)

    def test_review_eligibility_and_duplicate_prevention(self):
        self.client.force_login(self.other)
        resp = self.client.post(
            reverse('add_review', args=[self.item.id]),
            {'rating': 5, 'title': 'Fake', 'comment': 'Never bought it'},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Review.objects.count(), 0)

        # Buyer purchases & seller confirms order
        add_item_to_cart(self.buyer, self.item.id, 1)
        orders, _ = checkout_cart(self.buyer, 'Library')
        transition_order_status(orders[0].id, self.seller, 'confirmed')

        self.client.force_login(self.buyer)
        resp1 = self.client.post(
            reverse('add_review', args=[self.item.id]),
            {'rating': 5, 'title': 'Great book', 'comment': 'Matches description cleanly.'},
        )
        self.assertEqual(resp1.status_code, 302)
        self.assertEqual(Review.objects.filter(item=self.item, user=self.buyer).count(), 1)

        # Duplicate review blocked
        self.client.post(
            reverse('add_review', args=[self.item.id]),
            {'rating': 4, 'title': 'Again', 'comment': 'Second review'},
        )
        self.assertEqual(Review.objects.filter(item=self.item, user=self.buyer).count(), 1)

    def test_swap_proposal_ownership_and_atomic_acceptance(self):
        # Cannot offer someone else's item
        with self.assertRaises(MarketplaceError):
            create_swap_proposal(self.other, self.swap_item.id, self.item.id)

        proposal = create_swap_proposal(self.buyer, self.swap_item.id, self.item.id, 'Fair trade?')
        # Proposer cannot accept their own swap
        with self.assertRaises(MarketplaceError):
            respond_to_swap(proposal.id, self.buyer, 'accepted')

        respond_to_swap(proposal.id, self.seller, 'accepted')
        self.item.refresh_from_db()
        self.swap_item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, 1)
        self.assertEqual(self.swap_item.stock_quantity, 0)


class PaymentSecurityTests(BaseMarketplaceTestCase):
    def setUp(self):
        super().setUp()
        add_item_to_cart(self.buyer, self.item.id, 1)
        self.order = checkout_cart(self.buyer, 'Hostel Gate')[0][0]

    @override_settings(STRIPE_SECRET_KEY='', STRIPE_PUBLISHABLE_KEY='', STRIPE_WEBHOOK_SECRET='')
    def test_stripe_fails_closed_when_unconfigured(self):
        self.client.force_login(self.buyer)
        resp = self.client.post(reverse('create_payment_intent', args=[self.order.id]))
        self.assertEqual(resp.status_code, 503)
        self.assertFalse(resp.json()['success'])

    @override_settings(RAZORPAY_KEY_ID='', RAZORPAY_KEY_SECRET='', RAZORPAY_WEBHOOK_SECRET='')
    def test_razorpay_fails_closed_no_mock_order(self):
        self.client.force_login(self.buyer)
        resp = self.client.post(reverse('create_razorpay_order', args=[self.order.id]))
        self.assertEqual(resp.status_code, 503)
        self.assertFalse(resp.json()['success'])

    def test_cod_distinct_from_paid_online_and_idempotent(self):
        self.client.force_login(self.buyer)
        resp1 = self.client.post(reverse('process_cod_payment', args=[self.order.id]))
        self.assertEqual(resp1.status_code, 302)
        resp2 = self.client.post(reverse('process_cod_payment', args=[self.order.id]))
        self.assertEqual(resp2.status_code, 302)

        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, 'cod_pending')
        self.assertEqual(self.order.status, 'confirmed')
        self.assertEqual(Payment.objects.filter(order=self.order, payment_method='cod').count(), 1)
        self.assertEqual(Payment.objects.get(order=self.order).status, 'pending')

    @override_settings(STRIPE_WEBHOOK_SECRET='whsec_test_secret')
    def test_stripe_webhook_rejects_missing_or_forged_signature(self):
        resp_missing = self.client.post(
            reverse('stripe_webhook'), data='{}', content_type='application/json'
        )
        self.assertEqual(resp_missing.status_code, 400)

        resp_forged = self.client.post(
            reverse('stripe_webhook'),
            data='{"id":"evt_bad"}',
            content_type='application/json',
            HTTP_STRIPE_SIGNATURE='t=1,v1=deadbeef',
        )
        self.assertEqual(resp_forged.status_code, 400)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, 'unpaid')

    @override_settings(STRIPE_WEBHOOK_SECRET='whsec_test_secret', PAYMENT_CURRENCY='INR')
    @patch('hub.payment_views.stripe.Webhook.construct_event')
    def test_stripe_webhook_verifies_amount_currency_buyer_and_replay(self, mock_construct):
        # 1. Wrong amount rejected
        mock_construct.return_value = {
            'id': 'evt_wrong_amt',
            'type': 'payment_intent.succeeded',
            'data': {
                'object': {
                    'id': 'pi_wrong_amt',
                    'status': 'succeeded',
                    'amount_received': 100,  # tampered
                    'currency': 'inr',
                    'metadata': {'order_id': str(self.order.id), 'user_id': str(self.buyer.id)},
                }
            },
        }
        r_bad = self.client.post(
            reverse('stripe_webhook'),
            data='{}',
            content_type='application/json',
            HTTP_STRIPE_SIGNATURE='sig',
        )
        self.assertEqual(r_bad.status_code, 400)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, 'unpaid')

        # 2. Valid signed event confirms order
        valid_event = {
            'id': 'evt_valid_1',
            'type': 'payment_intent.succeeded',
            'data': {
                'object': {
                    'id': 'pi_valid_1',
                    'status': 'succeeded',
                    'amount_received': 49999,
                    'currency': 'inr',
                    'latest_charge': 'ch_123',
                    'metadata': {'order_id': str(self.order.id), 'user_id': str(self.buyer.id)},
                }
            },
        }
        mock_construct.return_value = valid_event
        r_ok = self.client.post(
            reverse('stripe_webhook'),
            data='{}',
            content_type='application/json',
            HTTP_STRIPE_SIGNATURE='sig',
        )
        self.assertEqual(r_ok.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, 'paid')
        self.assertEqual(self.order.status, 'confirmed')
        self.assertEqual(Payment.objects.filter(stripe_payment_intent_id='pi_valid_1').count(), 1)

        # 3. Replay of same event ID acknowledged without duplicate payment
        r_replay = self.client.post(
            reverse('stripe_webhook'),
            data='{}',
            content_type='application/json',
            HTTP_STRIPE_SIGNATURE='sig',
        )
        self.assertEqual(r_replay.status_code, 200)
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 1)
        self.assertEqual(WebhookEvent.objects.filter(provider='stripe', event_id='evt_valid_1').count(), 1)

    @override_settings(RAZORPAY_WEBHOOK_SECRET='rzp_whsec_test', PAYMENT_CURRENCY='INR')
    def test_razorpay_webhook_hmac_verification_and_replay(self):
        # Create expected server-side Payment record bound to Razorpay order ID
        Payment.objects.create(
            order=self.order,
            amount=self.order.total_amount,
            currency='INR',
            status='processing',
            payment_method='razorpay',
            provider_order_id='order_rzp_123',
        )
        payload = json.dumps({
            'event': 'payment.captured',
            'payload': {
                'payment': {
                    'entity': {
                        'id': 'pay_rzp_999',
                        'order_id': 'order_rzp_123',
                        'amount': 49999,
                        'currency': 'INR',
                        'status': 'captured',
                        'notes': {'order_id': str(self.order.id)},
                    }
                }
            },
        }).encode('utf-8')

        # Forged signature fails
        bad_resp = self.client.post(
            reverse('razorpay_webhook'),
            data=payload,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE='forged',
        )
        self.assertEqual(bad_resp.status_code, 400)

        # Valid HMAC signature succeeds
        sig = hmac.new(b'rzp_whsec_test', payload, hashlib.sha256).hexdigest()
        ok_resp = self.client.post(
            reverse('razorpay_webhook'),
            data=payload,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=sig,
            HTTP_X_RAZORPAY_EVENT_ID='rzp_evt_1',
        )
        self.assertEqual(ok_resp.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, 'paid')
        self.assertEqual(Payment.objects.get(provider_order_id='order_rzp_123').provider_payment_id, 'pay_rzp_999')

        # Replay is idempotent
        replay_resp = self.client.post(
            reverse('razorpay_webhook'),
            data=payload,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=sig,
            HTTP_X_RAZORPAY_EVENT_ID='rzp_evt_1',
        )
        self.assertEqual(replay_resp.status_code, 200)
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 1)

    def test_visiting_payment_page_never_marks_paid(self):
        self.client.force_login(self.buyer)
        resp = self.client.get(reverse('payment_page', args=[self.order.id]))
        self.assertEqual(resp.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, 'unpaid')

    def test_refund_rejects_get_and_uncompleted(self):
        payment = Payment.objects.create(
            order=self.order, amount=self.order.total_amount, status='pending', payment_method='cod'
        )
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(reverse('refund_payment', args=[payment.id])).status_code, 405)
        r = self.client.post(
            reverse('refund_payment', args=[payment.id]),
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(r.status_code, 400)


class FileUploadSecurityTests(TestCase):
    def test_rejects_fake_image_bytes(self):
        fake = SimpleUploadedFile('evil.png', b'<html><script>alert(1)</script></html>', content_type='image/png')
        with self.assertRaises(Exception):
            validate_uploaded_image(fake)

    def test_rejects_svg_extension(self):
        svg = SimpleUploadedFile('xss.svg', b'<svg xmlns="http://www.w3.org/2000/svg"></svg>', content_type='image/svg+xml')
        with self.assertRaises(Exception):
            validate_uploaded_image(svg)

    def test_accepts_valid_png(self):
        good = SimpleUploadedFile('book.png', _make_png_bytes(), content_type='image/png')
        self.assertIsNotNone(validate_uploaded_image(good))


class PublicDemoIsolationTests(TestCase):
    @override_settings(DEBUG=False, SERVE_MEDIA=False)
    def test_demo_catalog_uses_public_delivery_images(self):
        from .demo_views import DEMO_CATALOG

        expected_prefix = 'https://res.cloudinary.com/dphufuuhb/image/upload/media/item_images/'
        response = self.client.get(reverse('demo_home'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(DEMO_CATALOG), 8)
        self.assertEqual(len({item['image_url'] for item in DEMO_CATALOG}), 8)
        for item in DEMO_CATALOG:
            with self.subTest(item=item['id']):
                self.assertTrue(item['image_url'].startswith(expected_prefix))
                self.assertContains(response, f'src="{item["image_url"]}"')
                detail = self.client.get(reverse('demo_item_detail', args=[item['id']]))
                self.assertEqual(detail.status_code, 200)
                self.assertContains(detail, f'src="{item["image_url"]}"')

    def test_demo_full_flow_writes_zero_database_records(self):
        before = (
            Item.objects.count(),
            Order.objects.count(),
            OrderItem.objects.count(),
            Payment.objects.count(),
            Cart.objects.count(),
            User.objects.count(),
        )
        self.assertEqual(self.client.get(reverse('demo_home')).status_code, 200)
        self.assertEqual(self.client.get(reverse('demo_item_detail', args=['demo-algo'])).status_code, 200)
        self.assertEqual(self.client.post(reverse('demo_add_to_cart', args=['demo-algo'])).status_code, 302)
        self.assertEqual(self.client.get(reverse('demo_cart')).status_code, 200)
        self.assertEqual(
            self.client.post(reverse('demo_checkout'), {'pickup_point': 'Library', 'payment_mode': 'simulated_card'}).status_code,
            302,
        )
        orders_resp = self.client.get(reverse('demo_orders'))
        self.assertEqual(orders_resp.status_code, 200)
        self.assertContains(orders_resp, 'Simulated')

        # Reset restores initial session state
        self.assertEqual(self.client.post(reverse('demo_reset')).status_code, 302)
        self.assertNotIn('demo_orders', self.client.session)

        after = (
            Item.objects.count(),
            Order.objects.count(),
            OrderItem.objects.count(),
            Payment.objects.count(),
            Cart.objects.count(),
            User.objects.count(),
        )
        self.assertEqual(before, after)


class TemplateAndChatbotSmokeTests(BaseMarketplaceTestCase):
    def test_all_primary_pages_render_cleanly(self):
        for url in [
            reverse('home'),
            reverse('item_list'),
            reverse('item_detail', args=[self.item.id]),
            reverse('chatbot'),
            reverse('about_us'),
            reverse('help_center'),
            reverse('contact_us'),
            reverse('report_bug'),
            reverse('user_login'),
            reverse('register'),
        ]:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, f'Failed URL: {url}')

        # Authenticated pages + missing review templates now exist
        add_item_to_cart(self.buyer, self.item.id, 1)
        orders, _ = checkout_cart(self.buyer, 'Library')
        order = orders[0]
        review = Review.objects.create(
            item=self.item, user=self.buyer, rating=5, title='Solid', comment='Nice book', is_verified_purchase=True
        )
        self.client.force_login(self.buyer)
        for url in [
            reverse('profile'),
            reverse('cart'),
            reverse('orders'),
            reverse('order_detail', args=[order.id]),
            reverse('payment_page', args=[order.id]),
            reverse('payment_history'),
            reverse('swaps_list'),
            reverse('propose_swap', args=[self.item.id]),
            reverse('notifications'),
            reverse('edit_review', args=[review.id]),
            reverse('delete_review', args=[review.id]),
        ]:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, f'Failed auth URL: {url}')

    def test_chatbot_honestly_discloses_rule_based_behavior(self):
        resp = self.client.get(reverse('chatbot'))
        self.assertContains(resp, 'Rule-Based FAQ')
        post_resp = self.client.post(reverse('chatbot'), {'message': 'hello'})
        self.assertEqual(post_resp.status_code, 200)
        body = post_resp.json()['response'].lower()
        self.assertNotIn('openai', body)
        self.assertNotIn('gpt', body)


class DynamicFolderCloudinaryStorageTests(TestCase):
    """
    Tests for DynamicFolderCloudinaryStorage using mocked Cloudinary SDK/HTTP calls
    and a fake non-secret test URI (zero live Cloudinary API calls).
    """

    FAKE_URI = 'cloudinary://000000000000000:fake_test_secret_not_real@dphufuuhb'

    def _get_storage(self):
        import os
        import cloudinary
        with patch.dict(os.environ, {'CLOUDINARY_URL': self.FAKE_URI}):
            from .storage import DynamicFolderCloudinaryStorage
            cloudinary.config(
                cloud_name='dphufuuhb',
                api_key='000000000000000',
                api_secret='fake_test_secret_not_real',
                secure=True,
            )
            return DynamicFolderCloudinaryStorage()

    def test_settings_selects_custom_storage_when_cloudinary_url_set(self):
        import os
        import importlib
        import EduCycle.settings as app_settings
        with patch.dict(os.environ, {'CLOUDINARY_URL': self.FAKE_URI}, clear=False):
            importlib.reload(app_settings)
            try:
                self.assertEqual(
                    app_settings.STORAGES['default']['BACKEND'],
                    'hub.storage.DynamicFolderCloudinaryStorage',
                )
                self.assertEqual(app_settings.CLOUDINARY_ASSET_FOLDER, 'media/item_images')
                self.assertFalse(app_settings.CLOUDINARY_ALLOW_DELETE)
                self.assertIn('cloudinary_storage', app_settings.INSTALLED_APPS)
            finally:
                os.environ.pop('CLOUDINARY_URL', None)
                importlib.reload(app_settings)

    @patch('cloudinary.uploader.upload')
    def test_upload_uses_asset_folder_unique_name_and_overwrite_false(self, mock_upload):
        storage = self._get_storage()
        seen_public_ids = []

        def fake_upload(content, **opts):
            seen_public_ids.append(opts['public_id'])
            return {
                'public_id': f"{opts['asset_folder']}/{opts['public_id']}",
                'asset_folder': opts['asset_folder'],
            }

        mock_upload.side_effect = fake_upload

        f1 = SimpleUploadedFile('book.png', _make_png_bytes(), content_type='image/png')
        f2 = SimpleUploadedFile('book.png', _make_png_bytes(), content_type='image/png')
        r1 = storage._save('item_images/book.png', f1)
        r2 = storage._save('item_images/book.png', f2)

        self.assertEqual(mock_upload.call_count, 2)
        for call in mock_upload.call_args_list:
            opts = call.kwargs
            self.assertEqual(opts['asset_folder'], 'media/item_images')
            self.assertTrue(opts['use_asset_folder_as_public_id_prefix'])
            self.assertTrue(opts['unique_filename'])
            self.assertFalse(opts['overwrite'])
            self.assertNotIn('folder', opts)

        self.assertNotEqual(seen_public_ids[0], seen_public_ids[1])
        self.assertTrue(r1.startswith('media/item_images/book_'))
        self.assertTrue(r2.startswith('media/item_images/book_'))
        self.assertNotEqual(r1, r2)

    @patch('cloudinary.uploader.upload')
    def test_bare_filename_and_prefixed_path_route_to_media_item_images(self, mock_upload):
        storage = self._get_storage()
        mock_upload.return_value = {'public_id': 'media/item_images/photo_abc123'}

        storage._save('photo.png', SimpleUploadedFile('photo.png', _make_png_bytes(), content_type='image/png'))
        self.assertEqual(mock_upload.call_args.kwargs['asset_folder'], 'media/item_images')

        storage._save(
            'media/item_images/photo.png',
            SimpleUploadedFile('photo.png', _make_png_bytes(), content_type='image/png'),
        )
        self.assertEqual(mock_upload.call_args.kwargs['asset_folder'], 'media/item_images')

    def test_existing_url_compatibility_including_root_folder_assets(self):
        storage = self._get_storage()

        # Legacy Django DB value: item_images/<file>
        legacy_url = storage.url('item_images/ipad_air_1780823712450.png')
        self.assertTrue(legacy_url.startswith('https://res.cloudinary.com/dphufuuhb/'))
        self.assertIn('/media/item_images/ipad_air_1780823712450.png', legacy_url)
        self.assertNotIn('/media/media/', legacy_url)

        # Already prefixed public_id (saved by DynamicFolderCloudinaryStorage)
        prefixed_url = storage.url('media/item_images/book_abc123def456')
        self.assertIn('/media/item_images/book_abc123def456', prefixed_url)
        self.assertNotIn('/media/media/', prefixed_url)

        # Root-folder asset (no directory separator): preserved without prepending media/
        root_url = storage.url('my_demo_sample_image')
        self.assertTrue(root_url.endswith('/my_demo_sample_image'))
        self.assertNotIn('/media/my_demo_sample_image', root_url)

        # Absolute URL stored verbatim
        abs_url = 'https://res.cloudinary.com/dphufuuhb/image/upload/v123/legacy_root.png'
        self.assertEqual(storage.url(abs_url), abs_url)

    def test_empty_file_and_bad_response_error_handling(self):
        storage = self._get_storage()
        empty = SimpleUploadedFile('empty.png', b'', content_type='image/png')
        with self.assertRaises(ValueError):
            storage._save('item_images/empty.png', empty)

        import cloudinary.exceptions
        with patch('cloudinary.uploader.upload', side_effect=cloudinary.exceptions.Error('Unauthorized')):
            with self.assertRaises(cloudinary.exceptions.Error):
                storage._save(
                    'item_images/book.png',
                    SimpleUploadedFile('book.png', _make_png_bytes(), content_type='image/png'),
                )

        with patch('cloudinary.uploader.upload', return_value={}):
            with self.assertRaises(RuntimeError):
                storage._save(
                    'item_images/book.png',
                    SimpleUploadedFile('book.png', _make_png_bytes(), content_type='image/png'),
                )

    @patch('requests.head')
    def test_exists_handles_status_codes_and_timeouts(self, mock_head):
        import requests
        storage = self._get_storage()

        mock_head.return_value.status_code = 200
        self.assertTrue(storage.exists('item_images/ipad_air_1780823712450.png'))
        self.assertIn('timeout', mock_head.call_args.kwargs)

        mock_head.return_value.status_code = 404
        self.assertFalse(storage.exists('item_images/missing.png'))

        mock_head.return_value.status_code = 403
        with self.assertRaises(RuntimeError):
            storage.exists('item_images/forbidden.png')

        mock_head.side_effect = requests.Timeout('timeout')
        with self.assertRaises(RuntimeError):
            storage.exists('item_images/slow.png')

    @override_settings(CLOUDINARY_ALLOW_DELETE=False)
    @patch('cloudinary.uploader.destroy')
    def test_delete_is_skipped_by_default_and_listdir_disabled(self, mock_destroy):
        storage = self._get_storage()
        self.assertFalse(storage.delete('media/item_images/book_abc123'))
        mock_destroy.assert_not_called()
        with self.assertRaises(NotImplementedError):
            storage.listdir('media/item_images')

    @patch('cloudinary.uploader.destroy')
    @patch('cloudinary.uploader.upload')
    def test_item_create_and_edit_image_replacement_without_destroy(self, mock_upload, mock_destroy):
        storage = self._get_storage()
        counter = {'n': 0}

        def fake_upload(content, **opts):
            counter['n'] += 1
            return {'public_id': f"media/item_images/item_{counter['n']}_{opts['public_id']}"}

        mock_upload.side_effect = fake_upload

        seller = User.objects.create_user(
            username='cldseller', email='cldseller@example.edu', password='StrongPassword!123'
        )
        self.client.force_login(seller)

        with patch('django.core.files.storage.default_storage._wrapped', storage), \
             patch('hub.models.Item._meta.get_field', wraps=Item._meta.get_field):
            img_field = Item._meta.get_field('image1')
            orig_storage = img_field.storage
            img_field.storage = storage
            try:
                resp_create = self.client.post(
                    reverse('item_create'),
                    {
                        'name': 'Engineering Mechanics',
                        'description': 'Clean textbook with solved examples.',
                        'category': 'textbook',
                        'condition': 'like_new',
                        'price': '350.00',
                        'stock_quantity': 1,
                        'image1': SimpleUploadedFile('mech.png', _make_png_bytes(), content_type='image/png'),
                    },
                )
                self.assertEqual(resp_create.status_code, 302)
                created = Item.objects.get(name='Engineering Mechanics')
                first_name = created.image1.name
                self.assertTrue(first_name.startswith('media/item_images/'))

                # Replace image on edit — uploads new unique asset, never deletes old one
                resp_edit = self.client.post(
                    reverse('item_edit', args=[created.id]),
                    {
                        'name': 'Engineering Mechanics (Updated)',
                        'description': 'Clean textbook with solved examples.',
                        'category': 'textbook',
                        'condition': 'good',
                        'price': '320.00',
                        'stock_quantity': 1,
                        'image1': SimpleUploadedFile('mech2.png', _make_png_bytes(), content_type='image/png'),
                    },
                )
                self.assertEqual(resp_edit.status_code, 302)
                created.refresh_from_db()
                self.assertNotEqual(created.image1.name, first_name)
                self.assertEqual(mock_upload.call_count, 2)
                mock_destroy.assert_not_called()
            finally:
                img_field.storage = orig_storage

