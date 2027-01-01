"""
Transactional marketplace domain services.

Single source of truth for cart checkout, inventory reservation,
order state transitions, idempotency, cancellation stock restoration,
review eligibility, and atomic swap proposals.

Note on database locking:
- On PostgreSQL (production Supabase), `select_for_update()` acquires row-level
  locks within `transaction.atomic()`, preventing concurrent overselling.
- Combined with conditional `UPDATE ... WHERE stock_quantity >= qty` using
  `F()` expressions, overselling is also prevented even where row locking is
  unavailable (such as SQLite in local development).
"""
from decimal import Decimal
import uuid
from django.db import IntegrityError, transaction
from django.db.models import F
from .models import Cart, CartItem, Item, Order, OrderItem, SwapProposal


class MarketplaceError(Exception):
    """Domain validation error safe to show to end users."""


def _q(amount: Decimal) -> Decimal:
    return Decimal(amount).quantize(Decimal('0.01'))


def add_item_to_cart(user, item_id, quantity=1):
    """Validate and add/increment an item in the user's cart."""
    try:
        quantity = int(quantity)
    except (TypeError, ValueError):
        raise MarketplaceError('Quantity must be a valid positive integer.')
    if quantity <= 0:
        raise MarketplaceError('Quantity must be greater than zero.')
    if quantity > 50:
        raise MarketplaceError('Maximum quantity per item is 50.')

    try:
        item = Item.objects.get(id=item_id, is_active=True)
    except Item.DoesNotExist:
        raise MarketplaceError('This item is no longer available.')

    if item.seller_id == user.id:
        raise MarketplaceError('You cannot purchase your own listing.')

    if item.price is None or item.price <= Decimal('0.00'):
        raise MarketplaceError('This item is listed for swap/inquiry only and cannot be purchased.')

    if item.stock_quantity < 1:
        raise MarketplaceError('This item is currently out of stock.')

    with transaction.atomic():
        cart, _ = Cart.objects.get_or_create(user=user)
        cart_item, created = CartItem.objects.get_or_create(
            cart=cart,
            item=item,
            defaults={'quantity': min(quantity, item.stock_quantity)},
        )
        if not created:
            new_qty = cart_item.quantity + quantity
            if new_qty > item.stock_quantity:
                raise MarketplaceError(
                    f'Only {item.stock_quantity} unit(s) available for "{item.name}".'
                )
            cart_item.quantity = new_qty
            cart_item.save(update_fields=['quantity'])
        elif quantity > item.stock_quantity:
            raise MarketplaceError(
                f'Only {item.stock_quantity} unit(s) available for "{item.name}".'
            )

    return cart_item


def checkout_cart(
    buyer,
    shipping_address,
    phone_number='',
    payment_method='pending',
    idempotency_key=None,
):
    """
    Atomically convert the buyer's cart into per-seller Order records.
    Returns (list_of_orders, was_replayed_bool).
    """
    shipping_address = (shipping_address or '').strip()
    phone_number = (phone_number or '').strip()
    if not shipping_address:
        raise MarketplaceError('Please provide a shipping or campus pickup address.')

    allowed_methods = {'pending', 'stripe', 'razorpay', 'cod'}
    if payment_method not in allowed_methods:
        payment_method = 'pending'

    if idempotency_key:
        idempotency_key = str(idempotency_key).strip()[:100] or None

    with transaction.atomic():
        # Idempotency check: return already-created orders for the same buyer+key
        if idempotency_key:
            existing_orders = list(
                Order.objects.filter(buyer=buyer, idempotency_key=idempotency_key)
                .order_by('id')
            )
            if existing_orders:
                return existing_orders, True

        cart, _ = Cart.objects.get_or_create(user=buyer)
        cart_items = list(
            cart.cartitem_set.select_related('item', 'item__seller').order_by('item_id')
        )
        if not cart_items:
            raise MarketplaceError('Your cart is empty.')

        # Lock items in deterministic ID order to prevent deadlocks on PostgreSQL
        item_ids = sorted({ci.item_id for ci in cart_items})
        locked_items = {
            item.id: item
            for item in Item.objects.select_for_update()
            .filter(id__in=item_ids)
            .order_by('id')
        }

        # Validate every cart item against locked authoritative DB state
        for ci in cart_items:
            item = locked_items.get(ci.item_id)
            if item is None or not item.is_active:
                raise MarketplaceError(f'"{ci.item.name}" is no longer available.')
            if item.seller_id == buyer.id:
                raise MarketplaceError(f'You cannot buy your own listing: "{item.name}".')
            if item.price is None or item.price <= Decimal('0.00'):
                raise MarketplaceError(
                    f'"{item.name}" is swap/inquiry only and cannot be checked out.'
                )
            if ci.quantity <= 0:
                raise MarketplaceError(f'Invalid quantity for "{item.name}".')
            if item.stock_quantity < ci.quantity:
                raise MarketplaceError(
                    f'Insufficient stock for "{item.name}". Only {item.stock_quantity} left.'
                )

        # Group validated items by seller
        by_seller = {}
        for ci in cart_items:
            item = locked_items[ci.item_id]
            by_seller.setdefault(item.seller_id, []).append((item, ci.quantity))

        created_orders = []
        multi_seller = len(by_seller) > 1

        for idx, (seller_id, entries) in enumerate(sorted(by_seller.items())):
            order_key = None
            if idempotency_key:
                # Primary order uses raw key; additional seller orders derive deterministic key
                order_key = idempotency_key if idx == 0 else f'{idempotency_key}:{seller_id}'
                if not multi_seller:
                    order_key = idempotency_key

            order = Order.objects.create(
                buyer=buyer,
                seller_id=seller_id,
                status='pending',
                payment_status='unpaid',
                total_amount=Decimal('0.00'),
                shipping_address=shipping_address,
                phone_number=phone_number,
                payment_method=payment_method,
                idempotency_key=order_key,
            )

            order_total = Decimal('0.00')
            for item, qty in entries:
                # Conditional atomic stock decrement prevents overselling
                updated = Item.objects.filter(
                    id=item.id,
                    is_active=True,
                    stock_quantity__gte=qty,
                ).update(stock_quantity=F('stock_quantity') - qty)
                if updated != 1:
                    raise MarketplaceError(
                        f'"{item.name}" went out of stock during checkout. Please try again.'
                    )

                unit_price = _q(item.price)
                oi = OrderItem.objects.create(
                    order=order,
                    item=item,
                    quantity=qty,
                    price_at_time=unit_price,
                )
                order_total += oi.get_total_price()

            order.total_amount = _q(order_total)
            order.save(update_fields=['total_amount'])
            created_orders.append(order)

        cart.cartitem_set.all().delete()
        return created_orders, False


def cancel_order(order_id, actor):
    """
    Cancel an order and restore item inventory exactly once.
    Allowed actors: buyer, seller, or staff.
    """
    with transaction.atomic():
        try:
            order = Order.objects.select_for_update().get(id=order_id)
        except Order.DoesNotExist:
            raise MarketplaceError('Order not found.')

        if not (actor.is_staff or actor.id in (order.buyer_id, order.seller_id)):
            raise MarketplaceError('You are not authorized to cancel this order.')

        if not order.can_transition_to('cancelled'):
            raise MarketplaceError(
                f'Order #{order.id} in status "{order.get_status_display()}" cannot be cancelled.'
            )

        order.status = 'cancelled'
        if not order.stock_restored:
            for oi in order.orderitem_set.select_related('item').all():
                Item.objects.filter(id=oi.item_id).update(
                    stock_quantity=F('stock_quantity') + oi.quantity
                )
            order.stock_restored = True
            order.save(update_fields=['status', 'stock_restored', 'updated_at'])
        else:
            order.save(update_fields=['status', 'updated_at'])

    return order


def transition_order_status(order_id, actor, new_status):
    """Advance order fulfillment status strictly following allowed transitions."""
    if new_status == 'cancelled':
        return cancel_order(order_id, actor)

    with transaction.atomic():
        try:
            order = Order.objects.select_for_update().get(id=order_id)
        except Order.DoesNotExist:
            raise MarketplaceError('Order not found.')

        if not (actor.is_staff or actor.id == order.seller_id):
            raise MarketplaceError('Only the seller can update order fulfillment status.')

        if not order.can_transition_to(new_status):
            raise MarketplaceError(
                f'Invalid status transition from "{order.status}" to "{new_status}".'
            )

        order.status = new_status
        order.save(update_fields=['status', 'updated_at'])

    return order


def has_verified_purchase(user, item):
    """Return True if user has a confirmed/shipped/delivered order containing item."""
    if not user or not user.is_authenticated:
        return False
    return OrderItem.objects.filter(
        order__buyer=user,
        order__status__in=('confirmed', 'shipped', 'delivered'),
        item=item,
    ).exists()


def create_swap_proposal(proposer, offered_item_id, requested_item_id, message=''):
    """Validate and create a swap proposal between two distinct users' active items."""
    with transaction.atomic():
        try:
            offered = Item.objects.select_for_update().get(id=offered_item_id, is_active=True)
        except Item.DoesNotExist:
            raise MarketplaceError('Offered item not found or inactive.')

        try:
            requested = Item.objects.select_for_update().get(id=requested_item_id, is_active=True)
        except Item.DoesNotExist:
            raise MarketplaceError('Requested item not found or inactive.')

        if offered.seller_id != proposer.id:
            raise MarketplaceError('You can only offer an item that you own.')
        if requested.seller_id == proposer.id:
            raise MarketplaceError('You cannot propose a swap for your own item.')
        if offered.id == requested.id:
            raise MarketplaceError('Cannot swap an item for itself.')
        if offered.stock_quantity < 1 or requested.stock_quantity < 1:
            raise MarketplaceError('Both items must be in stock to propose a swap.')

        duplicate = SwapProposal.objects.filter(
            proposer=proposer,
            offered_item=offered,
            requested_item=requested,
            status='pending',
        ).exists()
        if duplicate:
            raise MarketplaceError('You already have a pending swap proposal for these items.')

        return SwapProposal.objects.create(
            proposer=proposer,
            receiver_id=requested.seller_id,
            offered_item=offered,
            requested_item=requested,
            message=(message or '').strip()[:300],
            status='pending',
        )


def respond_to_swap(proposal_id, actor, decision):
    """Receiver accepts or rejects a pending swap proposal atomically."""
    if decision not in ('accepted', 'rejected'):
        raise MarketplaceError('Decision must be "accepted" or "rejected".')

    with transaction.atomic():
        try:
            proposal = SwapProposal.objects.select_for_update().get(id=proposal_id)
        except SwapProposal.DoesNotExist:
            raise MarketplaceError('Swap proposal not found.')

        if proposal.receiver_id != actor.id:
            raise MarketplaceError('Only the receiving seller can respond to this swap proposal.')
        if proposal.status != 'pending':
            raise MarketplaceError('This swap proposal has already been resolved.')

        if decision == 'accepted':
            locked = {
                item.id: item
                for item in Item.objects.select_for_update()
                .filter(id__in=sorted([proposal.offered_item_id, proposal.requested_item_id]))
                .order_by('id')
            }
            offered = locked.get(proposal.offered_item_id)
            requested = locked.get(proposal.requested_item_id)
            if not offered or not requested or not offered.is_active or not requested.is_active:
                raise MarketplaceError('One of the items is no longer active.')
            if offered.stock_quantity < 1 or requested.stock_quantity < 1:
                raise MarketplaceError('One of the items is out of stock.')

            # Reserve 1 unit of each item atomically
            Item.objects.filter(id=offered.id, stock_quantity__gte=1).update(
                stock_quantity=F('stock_quantity') - 1
            )
            Item.objects.filter(id=requested.id, stock_quantity__gte=1).update(
                stock_quantity=F('stock_quantity') - 1
            )

        proposal.status = decision
        proposal.save(update_fields=['status', 'updated_at'])

    return proposal


def cancel_swap(proposal_id, actor):
    """Proposer cancels a pending swap proposal."""
    with transaction.atomic():
        try:
            proposal = SwapProposal.objects.select_for_update().get(id=proposal_id)
        except SwapProposal.DoesNotExist:
            raise MarketplaceError('Swap proposal not found.')

        if proposal.proposer_id != actor.id:
            raise MarketplaceError('Only the proposer can cancel this swap proposal.')
        if proposal.status != 'pending':
            raise MarketplaceError('Only pending swap proposals can be cancelled.')

        proposal.status = 'cancelled'
        proposal.save(update_fields=['status', 'updated_at'])

    return proposal


def generate_idempotency_key():
    return uuid.uuid4().hex
