"""
EduCycle Rule-Based Help Assistant.

NOTE: This assistant uses deterministic keyword/pattern matching and predefined
responses. It does NOT call an external LLM or claim generative AI capabilities.
"""
import random
from django.contrib.auth.models import User
from .models import ChatMessage, Item, Order


class EduCycleChatbot:
    def __init__(self):
        self.greetings = [
            'hello', 'hi', 'hey', 'good morning', 'good afternoon',
            'good evening', 'greetings',
        ]
        self.farewells = [
            'bye', 'goodbye', 'see you', 'thanks', 'thank you', 'exit', 'quit',
        ]
        self.help_keywords = [
            'help', 'guide', 'how', 'what', 'where', 'when', 'why', 'assist',
        ]

        self.conversation_flows = {
            'greeting': {
                'patterns': self.greetings,
                'responses': [
                    "Hello! I'm the EduCycle Help Assistant (rule-based FAQ bot). Ask me about buying, selling, swapping items, payments, reviews, safety tips, or account setup.",
                    "Hi there! I can answer common questions about using EduCycle's campus marketplace using keyword matching. What would you like help with?",
                ],
            },
            'farewell': {
                'patterns': self.farewells,
                'responses': [
                    "You're welcome! Come back anytime you need help navigating EduCycle.",
                    "Goodbye! Happy buying, selling, and swapping on EduCycle!",
                ],
            },
            'buying': {
                'patterns': ['buy', 'purchase', 'shop', 'order', 'checkout', 'cart'],
                'responses': [
                    "How to buy on EduCycle:\n\n1. Browse or search items on the homepage (filter by category).\n2. Open an item page to inspect description, condition, price, and stock.\n3. Add available items to your cart (you cannot buy your own listings).\n4. Proceed to Checkout with your campus pickup/shipping address.\n5. Confirm Cash on Delivery or an enabled online payment option (Stripe/Razorpay when configured).",
                ],
            },
            'selling': {
                'patterns': ['sell', 'list', 'add item', 'post item', 'create listing', 'upload item'],
                'responses': [
                    "How to sell an item:\n\n1. Log in and click 'Add Item' in the navigation bar.\n2. Enter title, category, condition, description, stock quantity, and price in INR (leave price blank if swap-only).\n3. Optionally list a desired swap item and upload JPG, PNG, or WEBP photos (max 5 MB).\n4. Manage your listings and orders from Profile and Orders.",
                ],
            },
            'swapping': {
                'patterns': ['swap', 'exchange', 'barter', 'trade'],
                'responses': [
                    "How item swapping works:\n\n1. Open another student's active listing and click 'Propose Swap'.\n2. Choose one of your own active in-stock listings to offer.\n3. Add a short note describing the exchange.\n4. The seller can accept or reject under 'Swaps'. Accepting reserves 1 unit of each item atomically.",
                ],
            },
            'account': {
                'patterns': ['account', 'profile', 'register', 'sign up', 'login', 'sign in'],
                'responses': [
                    "Account setup:\n\n• Click 'Sign Up' and fill in your name, username, email, student ID, department, year, and a strong password (8+ chars with upper/lower/number/symbol).\n• Log in with your username or email.\n• API clients can obtain JWT tokens at /api/token/ and refresh at /api/token/refresh/.",
                ],
            },
            'safety': {
                'patterns': ['safe', 'safety', 'meet', 'pickup', 'scam', 'fraud'],
                'responses': [
                    "Campus meetup safety tips:\n\n• Meet in well-lit public campus spaces (library, student center, canteen).\n• Inspect item condition carefully before handing over cash.\n• Keep communication inside EduCycle item messages.\n• Never share bank PINs, OTPs, or passwords.",
                ],
            },
            'payment': {
                'patterns': ['payment', 'pay', 'stripe', 'razorpay', 'cod', 'cash', 'upi'],
                'responses': [
                    "Supported payment modes:\n\n• Cash on Delivery (always available): Reserves your order and marks it 'Cash on Delivery (Pay on Pickup)' — never marked as paid online.\n• Stripe (card) & Razorpay (UPI/wallets): Enabled only when the server has valid SDKs, API keys, and webhook secrets configured. Otherwise they remain honestly disabled.",
                ],
            },
            'reviews': {
                'patterns': ['review', 'rating', 'star', 'feedback'],
                'responses': [
                    "Reviews and ratings:\n\n• Only buyers with a confirmed, shipped, or delivered order containing an item can post a review for it.\n• Each buyer may submit one review (1–5 stars) per item and can edit or delete their own review.",
                ],
            },
            'categories': {
                'patterns': ['category', 'categories', 'types of items', 'products'],
                'responses': [
                    "EduCycle categories:\n\n• Textbooks\n• Lab Equipment\n• Room Decor\n• Mini-Fridge / Appliance\n• Other campus essentials",
                ],
            },
            'demo': {
                'patterns': ['demo', 'sandbox', 'try without', 'recruiter'],
                'responses': [
                    "Public Recruiter Demo:\n\nVisit /demo/ to explore an isolated sample marketplace with synthetic data, search/filters, cart, simulated checkout (no real payments), and a reset button. Nothing in /demo/ touches production database records.",
                ],
            },
            'contact': {
                'patterns': ['contact', 'support', 'bug', 'issue', 'problem'],
                'responses': [
                    "Support options:\n\n• Help Center: /help/\n• Contact Form: /contact/\n• Bug Report Form: /report-bug/\n\nNote: This chatbot is a rule-based FAQ helper — it cannot look up private order details or send live support tickets.",
                ],
            },
        }

    def get_response(self, user_message, session_id):
        cleaned = (user_message or '').strip()[:1000]
        ChatMessage.objects.create(
            session_id=session_id,
            message_type='user',
            content=cleaned,
        )
        response = self._process_message(cleaned.lower())
        ChatMessage.objects.create(
            session_id=session_id,
            message_type='bot',
            content=response,
        )
        return response

    def _process_message(self, message):
        if any(g in message for g in self.greetings):
            return random.choice(self.conversation_flows['greeting']['responses'])
        if any(f in message for f in self.farewells):
            return random.choice(self.conversation_flows['farewell']['responses'])

        for topic, flow in self.conversation_flows.items():
            if topic in ('greeting', 'farewell'):
                continue
            if any(pattern in message for pattern in flow['patterns']):
                return random.choice(flow['responses'])

        if any(word in message for word in ['stats', 'statistics', 'how many', 'count']):
            return self.get_quick_stats()
        if any(word in message for word in self.help_keywords):
            return self._get_help_response()

        return (
            "I'm a rule-based FAQ assistant and didn't recognize that phrase. "
            "Try asking about: buying, selling, swapping, payments, reviews, safety, "
            "categories, accounts, or the public demo (/demo/)."
        )

    def _get_help_response(self):
        return (
            "I'm the EduCycle rule-based FAQ assistant. I match keywords for:\n\n"
            "• Buying & Checkout\n"
            "• Selling & Listings\n"
            "• Item Swaps\n"
            "• Payments (COD / Stripe / Razorpay)\n"
            "• Verified-Purchase Reviews\n"
            "• Campus Meetup Safety\n"
            "• Accounts & JWT API\n"
            "• Public Recruiter Demo (/demo/)\n"
            "• Live Marketplace Counts"
        )

    def get_conversation_history(self, session_id):
        return ChatMessage.objects.filter(session_id=session_id).order_by('timestamp')[:100]

    def get_suggested_questions(self):
        return [
            "How do I buy items?",
            "How do I sell items?",
            "How do item swaps work?",
            "What payment methods are supported?",
            "How do reviews work?",
            "Is there a public demo?",
            "Campus meetup safety tips",
            "Show marketplace stats",
        ]

    def get_welcome_message(self):
        return (
            "Welcome to the EduCycle Help Assistant!\n\n"
            "Note: I'm a deterministic, rule-based FAQ helper (no external LLM/generative AI). "
            "Pick a quick question below or ask about buying, selling, swapping, payments, "
            "reviews, safety, or the public demo."
        )

    def get_quick_stats(self):
        try:
            total_items = Item.objects.filter(is_active=True).count()
            total_users = User.objects.count()
            total_orders = Order.objects.count()
            return (
                f"Live marketplace counts: {total_items} active listings, "
                f"{total_users} registered accounts, {total_orders} orders."
            )
        except Exception:
            return "Marketplace counts are currently unavailable."
