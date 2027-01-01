import logging
import uuid

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .chatbot import EduCycleChatbot
from .forms import ItemForm, UserLoginForm, UserRegistrationForm
from .marketplace_service import (
    MarketplaceError,
    add_item_to_cart,
    cancel_order as service_cancel_order,
    cancel_swap as service_cancel_swap,
    checkout_cart,
    create_swap_proposal,
    generate_idempotency_key,
    has_verified_purchase,
    respond_to_swap,
    transition_order_status,
)
from .models import Cart, CartItem, Item, Message, Order, Review, SwapProposal
from .services import NotificationService

logger = logging.getLogger(__name__)


def _client_ip(request):
    xff = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if xff:
        return xff.split(',')[0].strip()[:45]
    return (request.META.get('REMOTE_ADDR') or 'unknown')[:45]


def _rate_limited(key, limit, window_seconds=60):
    """Lightweight per-process cache rate limiter (best-effort on serverless)."""
    cache_key = f'rl:{key}'
    count = cache.get(cache_key)
    if count is None:
        cache.set(cache_key, 1, window_seconds)
        return False
    if count >= limit:
        return True
    try:
        cache.incr(cache_key)
    except ValueError:
        cache.set(cache_key, 1, window_seconds)
    return False


def home(request):
    items = Item.objects.filter(is_active=True).select_related('seller').order_by('-created_at')
    query = (request.GET.get('q') or request.GET.get('search') or '').strip()
    category = (request.GET.get('category') or '').strip()
    if query:
        items = items.filter(
            Q(name__icontains=query)
            | Q(description__icontains=query)
            | Q(category__icontains=query)
        )
    if category:
        items = items.filter(category=category)
    return render(
        request,
        'hub/item_list.html',
        {'items': items, 'search_query': query, 'category_filter': category},
    )


def register(request):
    if request.method == 'POST':
        if _rate_limited(f'register:{_client_ip(request)}', limit=10, window_seconds=300):
            messages.error(request, 'Too many registration attempts. Please try again in a few minutes.')
            return render(request, 'hub/register.html', {'form': UserRegistrationForm()}, status=429)

        form = UserRegistrationForm(request.POST)
        if form.is_valid():
            try:
                form.save()
                messages.success(request, 'Registration successful! Please log in with your credentials.')
                return redirect('user_login')
            except Exception as exc:
                logger.error('Registration error: %s', exc)
                messages.error(request, 'Registration failed due to an internal error. Please try again.')
        else:
            messages.error(request, 'Please correct the errors below.')
    else:
        form = UserRegistrationForm()
    return render(request, 'hub/register.html', {'form': form})


def user_login(request):
    next_url = request.POST.get('next') or request.GET.get('next') or ''
    if request.method == 'POST':
        if _rate_limited(f'login:{_client_ip(request)}', limit=15, window_seconds=300):
            messages.error(request, 'Too many login attempts. Please wait a few minutes and try again.')
            return render(request, 'hub/login.html', {'form': UserLoginForm(), 'next': next_url}, status=429)

        form = UserLoginForm(request.POST)
        if form.is_valid():
            identifier = form.cleaned_data.get('username').strip()
            password = form.cleaned_data.get('password')
            remember_me = form.cleaned_data.get('remember_me')

            user = authenticate(request, username=identifier, password=password)
            if user is None:
                user_obj = User.objects.filter(email__iexact=identifier).first()
                if user_obj is not None:
                    user = authenticate(request, username=user_obj.username, password=password)

            if user is not None:
                login(request, user)
                if not remember_me:
                    request.session.set_expiry(0)
                messages.success(request, f'Welcome back, {user.get_full_name() or user.username}!')
                if next_url and url_has_allowed_host_and_scheme(
                    url=next_url,
                    allowed_hosts={request.get_host()},
                    require_https=request.is_secure(),
                ):
                    return redirect(next_url)
                return redirect('home')
            else:
                messages.error(request, 'Invalid username/email or password.')
        else:
            messages.error(request, 'Please correct the errors below.')
    else:
        form = UserLoginForm()
    return render(request, 'hub/login.html', {'form': form, 'next': next_url})


def user_logout(request):
    logout(request)
    messages.success(request, 'You have been successfully logged out.')
    return redirect('user_login')


def item_list(request):
    items = Item.objects.filter(is_active=True).select_related('seller')
    search_query = (request.GET.get('search') or request.GET.get('q') or '').strip()
    if search_query:
        items = items.filter(
            Q(name__icontains=search_query)
            | Q(description__icontains=search_query)
            | Q(category__icontains=search_query)
        )
    category_filter = (request.GET.get('category') or '').strip()
    if category_filter:
        items = items.filter(category=category_filter)
    items = items.order_by('-created_at')
    return render(
        request,
        'hub/item_list.html',
        {
            'items': items,
            'search_query': search_query,
            'category_filter': category_filter,
        },
    )


def search_suggestions(request):
    query = (request.GET.get('q') or '').strip()
    if len(query) < 2:
        return JsonResponse({'suggestions': []})

    suggestions = []
    items = (
        Item.objects.filter(is_active=True)
        .filter(
            Q(name__icontains=query)
            | Q(description__icontains=query)
            | Q(category__icontains=query)
        )
        .values('name', 'category')
        .distinct()[:8]
    )
    for item in items:
        suggestions.append({'text': item['name'], 'category': item['category']})

    categories = (
        Item.objects.filter(is_active=True, category__icontains=query)
        .values_list('category', flat=True)
        .distinct()[:4]
    )
    for category in categories:
        suggestions.append({'text': f'Category: {category}', 'category': category})

    return JsonResponse({'suggestions': suggestions})


@login_required
def item_create(request):
    if request.method == 'POST':
        form = ItemForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                item = form.save(commit=False)
                item.seller = request.user
                item.save()
                NotificationService.notify_item_added(request.user, item)
                messages.success(request, 'Item listed successfully!')
                return redirect('item_detail', item_id=item.id)
            except Exception as exc:
                logger.error('Item creation error: %s', exc)
                messages.error(request, 'Failed to create item. Please try again.')
        else:
            messages.error(request, 'Please correct the errors below.')
    else:
        form = ItemForm()
    return render(request, 'hub/item_form.html', {'form': form})


def item_detail(request, item_id):
    item = get_object_or_404(Item.objects.select_related('seller'), id=item_id)
    related_items = (
        Item.objects.filter(category=item.category, is_active=True)
        .exclude(id=item.id)
        .order_by('-created_at')[:3]
    )
    can_review = False
    if request.user.is_authenticated and request.user != item.seller:
        can_review = (
            has_verified_purchase(request.user, item)
            and not Review.objects.filter(item=item, user=request.user).exists()
        )
    return render(
        request,
        'hub/item_detail.html',
        {
            'item': item,
            'items': related_items,
            'can_review': can_review,
        },
    )


@login_required
def send_message(request, item_id):
    item = get_object_or_404(Item.objects.select_related('seller'), id=item_id)
    if request.method == 'POST':
        content = (request.POST.get('content') or '').strip()
        if not content:
            messages.error(request, 'Message content cannot be empty.')
        elif len(content) > 2000:
            messages.error(request, 'Message cannot exceed 2000 characters.')
        elif item.seller_id == request.user.id:
            messages.error(request, 'You cannot send a message to yourself about your own listing.')
        else:
            Message.objects.create(
                sender=request.user,
                receiver=item.seller,
                item=item,
                content=content,
            )
            NotificationService.notify_message_received(
                receiver=item.seller,
                sender=request.user,
                item=item,
                message_content=content,
            )
            messages.success(request, 'Message sent to the seller!')
            return redirect('item_detail', item_id=item.id)
    return render(request, 'hub/send_message.html', {'item': item})


@login_required
def profile(request):
    user_items = Item.objects.filter(seller=request.user).order_by('-created_at')
    received_messages = (
        Message.objects.filter(receiver=request.user)
        .select_related('sender', 'item')
        .order_by('-timestamp')
    )
    sent_messages = (
        Message.objects.filter(sender=request.user)
        .select_related('receiver', 'item')
        .order_by('-timestamp')
    )
    return render(
        request,
        'hub/profile.html',
        {
            'user_items': user_items,
            'received_messages': received_messages,
            'sent_messages': sent_messages,
        },
    )


@login_required
def item_edit(request, item_id):
    item = get_object_or_404(Item, id=item_id, seller=request.user)
    if request.method == 'POST':
        form = ItemForm(request.POST, request.FILES, instance=item)
        if form.is_valid():
            form.save()
            messages.success(request, 'Item updated successfully!')
            return redirect('profile')
        messages.error(request, 'Please correct the errors below.')
    else:
        form = ItemForm(instance=item)
    return render(request, 'hub/item_form.html', {'form': form, 'edit_mode': True, 'item': item})


@login_required
def item_delete(request, item_id):
    item = get_object_or_404(Item, id=item_id, seller=request.user)
    if request.method == 'POST':
        item.delete()
        messages.success(request, 'Item deleted successfully!')
        return redirect('profile')
    return render(request, 'hub/item_confirm_delete.html', {'item': item})


# ─── Cart Functionality ───────────────────────────────────────
@login_required
def cart(request):
    user_cart, _ = Cart.objects.get_or_create(user=request.user)
    cart_items = user_cart.cartitem_set.select_related('item', 'item__seller').all()
    total = user_cart.get_total_price()
    return render(
        request,
        'hub/cart.html',
        {'cart': user_cart, 'cart_items': cart_items, 'total': total},
    )


@login_required
@require_POST
def add_to_cart(request, item_id):
    try:
        item_entry = add_item_to_cart(
            user=request.user,
            item_id=item_id,
            quantity=request.POST.get('quantity', 1),
        )
        messages.success(request, f'Added "{item_entry.item.name}" to your cart!')
        return redirect('cart')
    except MarketplaceError as exc:
        messages.error(request, str(exc))
        return redirect('item_detail', item_id=item_id)


@login_required
@require_POST
def remove_from_cart(request, cart_id):
    cart_item = CartItem.objects.filter(id=cart_id, cart__user=request.user).select_related('item').first()
    if cart_item:
        name = cart_item.item.name
        cart_item.delete()
        messages.success(request, f'"{name}" removed from cart.')
    else:
        messages.error(request, 'Cart item not found.')
    return redirect('cart')


@login_required
@require_POST
def update_cart_quantity(request, cart_id):
    cart_item = CartItem.objects.filter(id=cart_id, cart__user=request.user).select_related('item').first()
    if not cart_item:
        messages.error(request, 'Cart item not found.')
        return redirect('cart')
    try:
        quantity = int(request.POST.get('quantity', 1))
    except (TypeError, ValueError):
        messages.error(request, 'Please enter a valid quantity.')
        return redirect('cart')

    if quantity <= 0:
        cart_item.delete()
        messages.success(request, 'Item removed from cart.')
    elif quantity > cart_item.item.stock_quantity:
        messages.error(
            request,
            f'Only {cart_item.item.stock_quantity} unit(s) available for "{cart_item.item.name}".',
        )
    else:
        cart_item.quantity = quantity
        cart_item.save(update_fields=['quantity'])
        messages.success(request, 'Cart updated.')
    return redirect('cart')


# ─── Checkout & Orders ────────────────────────────────────────
@login_required
def checkout(request):
    user_cart, _ = Cart.objects.get_or_create(user=request.user)
    cart_items = user_cart.cartitem_set.select_related('item', 'item__seller').all()

    if not cart_items.exists():
        messages.error(request, 'Your cart is empty.')
        return redirect('cart')

    total = user_cart.get_total_price()
    idempotency_key = request.POST.get('idempotency_key') or generate_idempotency_key()

    if request.method == 'POST':
        shipping_address = (request.POST.get('shipping_address') or '').strip()
        phone_number = (request.POST.get('phone_number') or '').strip()
        try:
            orders, replayed = checkout_cart(
                buyer=request.user,
                shipping_address=shipping_address,
                phone_number=phone_number,
                payment_method='pending',
                idempotency_key=idempotency_key,
            )
            if not replayed:
                for order in orders:
                    for oi in order.orderitem_set.select_related('item', 'item__seller').all():
                        NotificationService.notify_item_sold(
                            seller=oi.item.seller, buyer=request.user, item=oi.item, order=order
                        )
                        NotificationService.notify_item_purchased(
                            buyer=request.user, seller=oi.item.seller, item=oi.item, order=order
                        )
            return redirect('payment_page', order_id=orders[0].id)
        except MarketplaceError as exc:
            messages.error(request, str(exc))
            return render(
                request,
                'hub/checkout.html',
                {
                    'cart': user_cart,
                    'cart_items': cart_items,
                    'total': total,
                    'idempotency_key': idempotency_key,
                },
                status=400,
            )

    return render(
        request,
        'hub/checkout.html',
        {
            'cart': user_cart,
            'cart_items': cart_items,
            'total': total,
            'idempotency_key': idempotency_key,
        },
    )


@login_required
def orders(request):
    buyer_orders = (
        Order.objects.filter(buyer=request.user)
        .select_related('seller')
        .prefetch_related('orderitem_set__item')
        .order_by('-created_at')
    )
    seller_orders = (
        Order.objects.filter(seller=request.user)
        .select_related('buyer')
        .prefetch_related('orderitem_set__item')
        .order_by('-created_at')
    )
    return render(
        request,
        'hub/orders.html',
        {'bought_orders': buyer_orders, 'sold_orders': seller_orders},
    )


@login_required
def order_detail(request, order_id):
    order = get_object_or_404(
        Order.objects.select_related('buyer', 'seller', 'seller__userprofile'),
        id=order_id,
    )
    if not (request.user.is_staff or request.user.id in (order.buyer_id, order.seller_id)):
        messages.error(request, 'You do not have permission to view this order.')
        return redirect('orders')

    order_items = order.orderitem_set.select_related('item').all()
    next_statuses = sorted(Order.ALLOWED_STATUS_TRANSITIONS.get(order.status, set()))
    return render(
        request,
        'hub/order_detail.html',
        {
            'order': order,
            'order_items': order_items,
            'can_cancel': order.can_transition_to('cancelled'),
            'can_manage_fulfillment': request.user.id == order.seller_id or request.user.is_staff,
            'next_statuses': [s for s in next_statuses if s != 'cancelled'],
        },
    )


@login_required
@require_POST
def cancel_order_view(request, order_id):
    try:
        order = service_cancel_order(order_id, request.user)
        messages.success(request, f'Order #{order.id} cancelled and item stock restored.')
    except MarketplaceError as exc:
        messages.error(request, str(exc))
    return redirect('order_detail', order_id=order_id)


@login_required
@require_POST
def update_order_status_view(request, order_id):
    new_status = (request.POST.get('status') or '').strip()
    try:
        order = transition_order_status(order_id, request.user, new_status)
        NotificationService.notify_order_status_update(order.buyer, order, order.status)
        messages.success(request, f'Order #{order.id} updated to {order.get_status_display()}.')
    except MarketplaceError as exc:
        messages.error(request, str(exc))
    return redirect('order_detail', order_id=order_id)


# ─── Swap Proposals ───────────────────────────────────────────
@login_required
def swaps_list(request):
    received = (
        SwapProposal.objects.filter(receiver=request.user)
        .select_related('proposer', 'offered_item', 'requested_item')
        .order_by('-created_at')
    )
    sent = (
        SwapProposal.objects.filter(proposer=request.user)
        .select_related('receiver', 'offered_item', 'requested_item')
        .order_by('-created_at')
    )
    return render(request, 'hub/swaps.html', {'received_swaps': received, 'sent_swaps': sent})


@login_required
def propose_swap_view(request, item_id):
    requested_item = get_object_or_404(Item.objects.select_related('seller'), id=item_id, is_active=True)
    if requested_item.seller_id == request.user.id:
        messages.error(request, 'You cannot propose a swap for your own listing.')
        return redirect('item_detail', item_id=item_id)

    my_items = Item.objects.filter(seller=request.user, is_active=True, stock_quantity__gte=1).order_by('-created_at')
    if request.method == 'POST':
        try:
            create_swap_proposal(
                proposer=request.user,
                offered_item_id=request.POST.get('offered_item_id'),
                requested_item_id=requested_item.id,
                message=request.POST.get('message', ''),
            )
            messages.success(request, 'Swap proposal sent!')
            return redirect('swaps_list')
        except MarketplaceError as exc:
            messages.error(request, str(exc))

    return render(
        request,
        'hub/propose_swap.html',
        {'requested_item': requested_item, 'my_items': my_items},
    )


@login_required
@require_POST
def respond_swap_view(request, proposal_id):
    decision = (request.POST.get('status') or '').strip()
    try:
        respond_to_swap(proposal_id, request.user, decision)
        messages.success(request, f'Swap proposal {decision}.')
    except MarketplaceError as exc:
        messages.error(request, str(exc))
    return redirect('swaps_list')


@login_required
@require_POST
def cancel_swap_view(request, proposal_id):
    try:
        service_cancel_swap(proposal_id, request.user)
        messages.success(request, 'Swap proposal cancelled.')
    except MarketplaceError as exc:
        messages.error(request, str(exc))
    return redirect('swaps_list')


# ─── Support Pages ────────────────────────────────────────────
def about_us(request):
    return render(request, 'hub/about_us.html')


def contact_us(request):
    if request.method == 'POST':
        messages.success(
            request,
            'Form received for demonstration purposes (email delivery is not configured in this deployment).',
        )
        return redirect('contact_us')
    return render(request, 'hub/contact_us.html')


def report_bug(request):
    if request.method == 'POST':
        messages.success(
            request,
            'Bug report recorded in this request (issue tracker email forwarding is not configured in this deployment).',
        )
        return redirect('report_bug')
    return render(request, 'hub/report_bug.html')


def help_center(request):
    return render(request, 'hub/help_center.html')


# ─── Review System ────────────────────────────────────────────
@login_required
def add_review(request, item_id):
    item = get_object_or_404(Item, id=item_id)

    if item.seller_id == request.user.id:
        messages.error(request, 'You cannot review your own listing.')
        return redirect('item_detail', item_id=item_id)

    if not has_verified_purchase(request.user, item):
        messages.error(request, 'Only buyers with a confirmed purchase can review this item.')
        return redirect('item_detail', item_id=item_id)

    if Review.objects.filter(item=item, user=request.user).exists():
        messages.error(request, 'You have already reviewed this item.')
        return redirect('item_detail', item_id=item_id)

    if request.method == 'POST':
        rating_raw = request.POST.get('rating', '')
        title = (request.POST.get('title') or '').strip()[:255]
        comment = (request.POST.get('comment') or '').strip()[:2000]
        try:
            rating = int(rating_raw)
            if rating < 1 or rating > 5:
                raise ValueError('Rating out of range')
        except (TypeError, ValueError):
            messages.error(request, 'Rating must be between 1 and 5.')
            return render(request, 'hub/add_review.html', {'item': item}, status=400)

        if not title or not comment:
            messages.error(request, 'Please fill in all fields.')
            return render(request, 'hub/add_review.html', {'item': item}, status=400)

        review = Review.objects.create(
            item=item,
            user=request.user,
            rating=rating,
            title=title,
            comment=comment,
            is_verified_purchase=True,
        )
        NotificationService.notify_review_received(item.seller, request.user, item, review)
        messages.success(request, 'Review added successfully!')
        return redirect('item_detail', item_id=item_id)

    return render(request, 'hub/add_review.html', {'item': item})


@login_required
def edit_review(request, review_id):
    review = get_object_or_404(Review, id=review_id, user=request.user)
    if request.method == 'POST':
        title = (request.POST.get('title') or '').strip()[:255]
        comment = (request.POST.get('comment') or '').strip()[:2000]
        try:
            rating = int(request.POST.get('rating', ''))
            if rating < 1 or rating > 5:
                raise ValueError('Rating out of range')
        except (TypeError, ValueError):
            messages.error(request, 'Rating must be between 1 and 5.')
            return render(request, 'hub/edit_review.html', {'review': review}, status=400)

        if not title or not comment:
            messages.error(request, 'Please fill in all fields.')
            return render(request, 'hub/edit_review.html', {'review': review}, status=400)

        review.rating = rating
        review.title = title
        review.comment = comment
        review.save(update_fields=['rating', 'title', 'comment', 'updated_at'])
        messages.success(request, 'Review updated successfully!')
        return redirect('item_detail', item_id=review.item_id)

    return render(request, 'hub/edit_review.html', {'review': review})


@login_required
def delete_review(request, review_id):
    review = get_object_or_404(Review, id=review_id, user=request.user)
    if request.method == 'POST':
        item_id = review.item_id
        review.delete()
        messages.success(request, 'Review deleted successfully!')
        return redirect('item_detail', item_id=item_id)
    return render(request, 'hub/delete_review.html', {'review': review})


# ─── Notifications ────────────────────────────────────────────
@login_required
def notifications(request):
    items = NotificationService.get_user_notifications(request.user)
    return render(request, 'hub/notifications.html', {'notifications': items})


@login_required
@require_POST
def mark_notification_read(request, notification_id):
    if NotificationService.mark_notification_read(notification_id, request.user):
        return JsonResponse({'success': True})
    return JsonResponse({'success': False, 'error': 'Notification not found'}, status=404)


@login_required
@require_POST
def mark_all_notifications_read(request):
    NotificationService.mark_all_notifications_read(request.user)
    return JsonResponse({'success': True})


# ─── Rule-Based Help Assistant ────────────────────────────────
def _get_or_create_chat_session_id(request):
    session_id = request.session.get('chat_session_id')
    if not session_id:
        session_id = f'chat_{uuid.uuid4().hex}'
        request.session['chat_session_id'] = session_id
    return session_id


def chatbot(request):
    session_id = _get_or_create_chat_session_id(request)
    if request.method == 'POST':
        if _rate_limited(f'chat:{_client_ip(request)}', limit=30, window_seconds=60):
            return JsonResponse(
                {'response': 'Rate limit exceeded. Please wait a moment.', 'success': False},
                status=429,
            )
        message = (request.POST.get('message') or '').strip()
        if not message:
            return JsonResponse(
                {'response': 'Please enter a message to get help.', 'session_id': session_id, 'success': False},
                status=400,
            )
        try:
            bot = EduCycleChatbot()
            response = bot.get_response(message, session_id)
            return JsonResponse({'response': response, 'session_id': session_id, 'success': True})
        except Exception as exc:
            logger.error('Chatbot error: %s', exc)
            return JsonResponse(
                {
                    'response': "I'm sorry, I couldn't process that right now. Please try again shortly.",
                    'session_id': session_id,
                    'success': False,
                },
                status=500,
            )

    try:
        bot = EduCycleChatbot()
        return render(
            request,
            'hub/chatbot.html',
            {
                'suggested_questions': bot.get_suggested_questions(),
                'welcome_message': bot.get_welcome_message(),
                'quick_stats': bot.get_quick_stats(),
                'chat_session_id': session_id,
            },
        )
    except Exception as exc:
        logger.warning('Chatbot page fallback: %s', exc)
        return render(
            request,
            'hub/chatbot.html',
            {
                'suggested_questions': [
                    'How do I buy items?',
                    'How do I sell items?',
                    'How do item swaps work?',
                    'Is there a public demo?',
                ],
                'welcome_message': (
                    "Welcome to the EduCycle Help Assistant (rule-based FAQ bot). "
                    "Ask about buying, selling, swapping, or try the public demo at /demo/."
                ),
                'quick_stats': 'Marketplace counts are currently unavailable.',
                'chat_session_id': session_id,
            },
        )


def get_chat_history(request, session_id):
    """Return chat history ONLY for the caller's own session ID (prevents IDOR)."""
    own_session_id = request.session.get('chat_session_id')
    if not own_session_id or session_id != own_session_id:
        return JsonResponse({'messages': []})

    try:
        bot = EduCycleChatbot()
        history = bot.get_conversation_history(own_session_id)
        msgs = [
            {
                'type': msg.message_type,
                'content': msg.content,
                'timestamp': msg.timestamp.strftime('%H:%M'),
            }
            for msg in history
        ]
        return JsonResponse({'messages': msgs})
    except Exception as exc:
        logger.warning('Chat history unavailable: %s', exc)
        return JsonResponse({'messages': []})
