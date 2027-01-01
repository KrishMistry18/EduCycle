"""
Public, session-isolated recruiter demo for EduCycle.

Guarantees:
- No marketplace record writes (demo state lives in request.session).
- No Stripe, Razorpay, or authenticated storage API calls. Product photographs
  use fixed public Cloudinary delivery URLs, requiring no API credentials.
- Zero exposure of real user accounts, emails, messages, or private listings.
- Clearly labeled synthetic sample catalog and simulated checkout.
"""
from decimal import Decimal
import uuid
from django.conf import settings
from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST


DEMO_CATALOG = [
    {
        'id': 'demo-algo',
        'name': 'Introduction to Algorithms (CLRS 4th Ed.)',
        'category': 'textbook',
        'category_display': 'Textbook',
        'condition_display': 'Like New',
        'price': '650.00',
        'stock': 2,
        'seller_name': 'Aarav P. (Demo Seller)',
        'desired_swap_item': 'Operating System Concepts Textbook',
        'description': 'Clean hardcover copy with zero highlighting. Ideal for Data Structures and Algorithms coursework.',
        'image_url': 'https://res.cloudinary.com/dphufuuhb/image/upload/media/item_images/algorithms_book_1780823773471.png',
    },
    {
        'id': 'demo-calc',
        'name': 'Casio fx-991EX Classwiz Scientific Calculator',
        'category': 'equipment',
        'category_display': 'Lab Equipment',
        'condition_display': 'Good',
        'price': '850.00',
        'stock': 3,
        'seller_name': 'Meera S. (Demo Seller)',
        'desired_swap_item': 'Mini Drafter or Engineering Drawing Kit',
        'description': 'Solar + battery scientific calculator, all keys responsive, includes slide-on hard cover.',
        'image_url': 'https://res.cloudinary.com/dphufuuhb/image/upload/media/item_images/casio_calculator_1780823738291.png',
    },
    {
        'id': 'demo-drafter',
        'name': 'Professional Mini Drafter (Engineering Graphics)',
        'category': 'equipment',
        'category_display': 'Lab Equipment',
        'condition_display': 'Like New',
        'price': '420.00',
        'stock': 2,
        'seller_name': 'Rohan K. (Demo Seller)',
        'desired_swap_item': 'Breadboard Kit',
        'description': 'Smooth steel arms and accurate protractor scale. Comes with carrying pouch.',
        'image_url': 'https://res.cloudinary.com/dphufuuhb/image/upload/media/item_images/mini_drafter_1780824465876.png',
    },
    {
        'id': 'demo-labcoat',
        'name': 'Chemistry Lab Coat & Safety Goggles Set',
        'category': 'equipment',
        'category_display': 'Lab Equipment',
        'condition_display': 'Good',
        'price': '320.00',
        'stock': 4,
        'seller_name': 'Ananya R. (Demo Seller)',
        'desired_swap_item': 'Graph Sheets / Lab Manual',
        'description': '100% cotton size M lab coat washed and pressed, paired with anti-fog safety goggles.',
        'image_url': 'https://res.cloudinary.com/dphufuuhb/image/upload/media/item_images/lab_coat_1780823751372.png',
    },
    {
        'id': 'demo-breadboard',
        'name': '830-Point Solderless Breadboard + Jumper Wires',
        'category': 'equipment',
        'category_display': 'Lab Equipment',
        'condition_display': 'New',
        'price': '240.00',
        'stock': 5,
        'seller_name': 'Dev M. (Demo Seller)',
        'desired_swap_item': 'Mechanical Pencil Set',
        'description': 'Unused breadboard bundle for digital logic and Arduino lab assignments.',
        'image_url': 'https://res.cloudinary.com/dphufuuhb/image/upload/media/item_images/breadboard_1780824385364.png',
    },
    {
        'id': 'demo-fridge',
        'name': 'Compact Hostel Mini-Fridge (50L)',
        'category': 'appliance',
        'category_display': 'Mini-Fridge/Appliance',
        'condition_display': 'Good',
        'price': '4200.00',
        'stock': 1,
        'seller_name': 'Kabir V. (Demo Seller)',
        'desired_swap_item': '',
        'description': 'Energy-efficient dorm fridge, quiet compressor, graduating senior moving out.',
        'image_url': 'https://res.cloudinary.com/dphufuuhb/image/upload/media/item_images/mini_fridge_1780823762670.png',
    },
    {
        'id': 'demo-mathset',
        'name': 'Advanced Engineering Drawing & Math Set',
        'category': 'textbook',
        'category_display': 'Textbook',
        'condition_display': 'Like New',
        'price': '380.00',
        'stock': 3,
        'seller_name': 'Priya N. (Demo Seller)',
        'desired_swap_item': 'Technical Folders',
        'description': 'Complete geometry instruments and reference sheets used for one semester.',
        'image_url': 'https://res.cloudinary.com/dphufuuhb/image/upload/media/item_images/math_set_1780823724516.png',
    },
    {
        'id': 'demo-board',
        'name': 'A2 Wooden Drawing Board with Clamp',
        'category': 'decor',
        'category_display': 'Room Decor',
        'condition_display': 'Good',
        'price': '550.00',
        'stock': 2,
        'seller_name': 'Nisha T. (Demo Seller)',
        'desired_swap_item': 'Set Squares',
        'description': 'Sturdy smooth drafting surface with T-square edge, ready for architecture or engineering labs.',
        'image_url': 'https://res.cloudinary.com/dphufuuhb/image/upload/media/item_images/drawing_board_1780824341469.png',
    },
]

DEMO_INDEX = {item['id']: item for item in DEMO_CATALOG}


def _ensure_enabled():
    if not getattr(settings, 'ENABLE_PUBLIC_DEMO', True):
        raise Http404('Public demo is disabled.')


def _get_demo_stock(request):
    stock = request.session.get('demo_stock')
    if stock is None:
        stock = {item['id']: item['stock'] for item in DEMO_CATALOG}
        request.session['demo_stock'] = stock
    return stock


def _build_cart_summary(request):
    cart = request.session.get('demo_cart', {})
    items = []
    total = Decimal('0.00')
    for item_id, qty in cart.items():
        base = DEMO_INDEX.get(item_id)
        if not base:
            continue
        price = Decimal(base['price'])
        line_total = (price * Decimal(qty)).quantize(Decimal('0.01'))
        total += line_total
        items.append({
            'item': base,
            'quantity': qty,
            'line_total': line_total,
        })
    return items, total.quantize(Decimal('0.01'))


def demo_home(request):
    _ensure_enabled()
    query = request.GET.get('search', '').strip().lower()
    category = request.GET.get('category', '').strip()
    stock = _get_demo_stock(request)

    filtered = []
    for raw in DEMO_CATALOG:
        if category and raw['category'] != category:
            continue
        if query and query not in raw['name'].lower() and query not in raw['description'].lower() and query not in raw['category'].lower():
            continue
        entry = dict(raw)
        entry['available_stock'] = stock.get(raw['id'], raw['stock'])
        filtered.append(entry)

    _, cart_total = _build_cart_summary(request)
    return render(
        request,
        'hub/demo_home.html',
        {
            'items': filtered,
            'search_query': request.GET.get('search', '').strip(),
            'category_filter': category,
            'cart_count': sum(request.session.get('demo_cart', {}).values()),
            'cart_total': cart_total,
            'orders_count': len(request.session.get('demo_orders', [])),
        },
    )


def demo_item_detail(request, item_id):
    _ensure_enabled()
    raw = DEMO_INDEX.get(item_id)
    if not raw:
        raise Http404('Demo item not found.')
    stock = _get_demo_stock(request)
    item = dict(raw)
    item['available_stock'] = stock.get(item_id, raw['stock'])
    return render(request, 'hub/demo_item_detail.html', {'item': item})


@require_POST
def demo_add_to_cart(request, item_id):
    _ensure_enabled()
    raw = DEMO_INDEX.get(item_id)
    if not raw:
        raise Http404('Demo item not found.')
    stock = _get_demo_stock(request)
    available = stock.get(item_id, raw['stock'])
    cart = dict(request.session.get('demo_cart', {}))
    current_qty = int(cart.get(item_id, 0))
    if current_qty + 1 > available:
        messages.warning(request, f'Demo stock limit reached for "{raw["name"]}" ({available} available).')
    else:
        cart[item_id] = current_qty + 1
        request.session['demo_cart'] = cart
        request.session.modified = True
        messages.success(request, f'Added "{raw["name"]}" to your isolated demo cart.')
    return redirect('demo_cart')


def demo_cart(request):
    _ensure_enabled()
    cart_items, total = _build_cart_summary(request)
    return render(
        request,
        'hub/demo_cart.html',
        {'cart_items': cart_items, 'total': total},
    )


@require_POST
def demo_remove_from_cart(request, item_id):
    _ensure_enabled()
    cart = dict(request.session.get('demo_cart', {}))
    if item_id in cart:
        del cart[item_id]
        request.session['demo_cart'] = cart
        request.session.modified = True
        messages.info(request, 'Removed item from demo cart.')
    return redirect('demo_cart')


@require_POST
def demo_checkout(request):
    _ensure_enabled()
    cart_items, total = _build_cart_summary(request)
    if not cart_items:
        messages.warning(request, 'Your demo cart is empty.')
        return redirect('demo_cart')

    pickup_point = (request.POST.get('pickup_point') or 'Main Campus Library').strip()[:120]
    payment_mode = request.POST.get('payment_mode', 'simulated_card')
    if payment_mode not in ('simulated_card', 'simulated_cod'):
        payment_mode = 'simulated_card'

    stock = dict(_get_demo_stock(request))
    order_items = []
    for entry in cart_items:
        item_id = entry['item']['id']
        qty = entry['quantity']
        available = stock.get(item_id, 0)
        if qty > available:
            messages.error(request, f'Not enough demo stock for "{entry["item"]["name"]}".')
            return redirect('demo_cart')
        stock[item_id] = available - qty
        order_items.append({
            'name': entry['item']['name'],
            'quantity': qty,
            'price': entry['item']['price'],
            'line_total': str(entry['line_total']),
        })

    order = {
        'id': f'DEMO-{uuid.uuid4().hex[:6].upper()}',
        'created_at': timezone.now().strftime('%b %d, %Y %H:%M'),
        'pickup_point': pickup_point,
        'payment_mode': 'Simulated Online Payment (No Real Charge)' if payment_mode == 'simulated_card' else 'Simulated Cash on Delivery (Unpaid)',
        'status': 'Simulated — Confirmed',
        'total': str(total),
        'items': order_items,
    }

    orders = list(request.session.get('demo_orders', []))
    orders.insert(0, order)
    request.session['demo_orders'] = orders
    request.session['demo_stock'] = stock
    request.session['demo_cart'] = {}
    request.session.modified = True
    messages.success(
        request,
        f'Simulated order {order["id"]} placed in your isolated browser session. No real payment or database write occurred.',
    )
    return redirect('demo_orders')


def demo_orders(request):
    _ensure_enabled()
    return render(
        request,
        'hub/demo_orders.html',
        {'orders': request.session.get('demo_orders', [])},
    )


@require_POST
def demo_reset(request):
    _ensure_enabled()
    for key in ('demo_cart', 'demo_stock', 'demo_orders'):
        request.session.pop(key, None)
    request.session.modified = True
    messages.success(request, 'Demo session reset to initial synthetic catalog and stock.')
    return redirect('demo_home')
